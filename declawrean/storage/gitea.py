"""
DeClawrean Gitea storage backend (YOU-10).

Uses Gitea Releases API to store snapshot archives as binary release assets.
Each snapshot = one release, tagged declawrean/YYYY-MM-DD_HH-MM-SS,
with the .tar.gz archive and delorean.json metadata attached.

This handles large archives (100MB+) without hitting HTTP body limits.
"""
from __future__ import annotations

import base64
import json
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional


class GiteaError(Exception):
    pass


class GiteaBackend:
    def __init__(self, url: str, username: str, token: str, repo: str):
        self.base_url = url.rstrip("/")
        self.username = username
        self.token = token
        self.repo = repo
        self._api_headers = {
            "Authorization": f"token {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    # ── Low-level HTTP helpers ────────────────────────────────────────────────

    def _request(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        url = f"{self.base_url}/api/v1{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, headers=self._api_headers, method=method)
        try:
            with urllib.request.urlopen(req) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            body_text = e.read().decode(errors="replace")
            raise GiteaError(f"Gitea {method} {path} → {e.code}: {body_text}") from e

    def _get(self, path: str) -> dict:
        return self._request("GET", path)

    def _post(self, path: str, body: dict) -> dict:
        return self._request("POST", path, body)

    def _upload_asset(self, release_id: int, file_path: Path, content_type: str = "application/octet-stream") -> dict:
        """Upload a file as a release asset using multipart/form-data."""
        url = (
            f"{self.base_url}/api/v1/repos/{self.username}/{self.repo}"
            f"/releases/{release_id}/assets"
        )
        file_data = file_path.read_bytes()
        filename = file_path.name

        # Build multipart body manually
        boundary = "DeClawreanBoundary1234567890"
        body_parts = []
        body_parts.append(f"--{boundary}\r\n".encode())
        body_parts.append(
            f'Content-Disposition: form-data; name="attachment"; filename="{filename}"\r\n'.encode()
        )
        body_parts.append(f"Content-Type: {content_type}\r\n\r\n".encode())
        body_parts.append(file_data)
        body_parts.append(f"\r\n--{boundary}--\r\n".encode())
        multipart_body = b"".join(body_parts)

        headers = {
            "Authorization": f"token {self.token}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        }
        req = urllib.request.Request(url, data=multipart_body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise GiteaError(f"Asset upload failed: {e.code} {e.read().decode(errors='replace')}") from e

    # ── Repo bootstrap ────────────────────────────────────────────────────────

    def ensure_repo(self) -> None:
        """Create the backup repo if it doesn't exist yet."""
        try:
            self._get(f"/repos/{self.username}/{self.repo}")
        except GiteaError:
            self._post("/user/repos", {
                "name": self.repo,
                "private": True,
                "description": "OpenClaw configuration backups (DeClawrean)",
                "auto_init": True,
                "default_branch": "main",
            })

    # ── Snapshot push ─────────────────────────────────────────────────────────

    def push_snapshot(self, archive_path: Path, metadata: dict) -> str:
        """
        Push a snapshot to Gitea as a release with binary attachments.

        Creates a release tagged with the snapshot tag, uploads:
          - <archive>.tar.gz  (the actual snapshot)
          - delorean.json     (metadata)

        Returns the tag name.
        """
        self.ensure_repo()

        tag = metadata["tag"]  # e.g. "declawrean/2026-03-26_10-00-00"
        ts = metadata["timestamp"][:19].replace("T", " ")
        release_name = f"Snapshot {ts} [{metadata['trigger']}]"

        # Create the release
        release = self._post(
            f"/repos/{self.username}/{self.repo}/releases",
            {
                "tag_name": tag,
                "name": release_name,
                "body": json.dumps(metadata, indent=2),
                "draft": False,
                "prerelease": False,
            },
        )
        release_id = release["id"]

        # Upload archive
        self._upload_asset(release_id, archive_path, "application/gzip")

        # Write delorean.json to temp file and upload
        with tempfile.NamedTemporaryFile(
            mode="w", suffix="delorean.json", delete=False, prefix="declawrean_"
        ) as f:
            json.dump(metadata, f, indent=2)
            meta_tmp = Path(f.name)
        try:
            self._upload_asset(release_id, meta_tmp, "application/json")
        finally:
            meta_tmp.unlink(missing_ok=True)

        return tag

    # ── List snapshots ────────────────────────────────────────────────────────

    def list_snapshots(self, limit: int = 50) -> list[dict]:
        """
        Return list of snapshot metadata dicts, newest first.
        Reads from Gitea releases. Falls back to parsing release body if
        asset download fails.
        """
        try:
            releases = self._get(
                f"/repos/{self.username}/{self.repo}/releases?limit={limit}&page=1"
            )
        except GiteaError:
            return []

        snapshots = []
        for rel in releases:
            tag_name = rel.get("tag_name", "")
            if not tag_name.startswith("declawrean/"):
                continue

            # Try to parse metadata from release body first (fast path)
            body = rel.get("body", "")
            meta = None
            try:
                meta = json.loads(body)
            except (json.JSONDecodeError, ValueError):
                pass

            # Fall back to downloading delorean.json asset
            if meta is None:
                meta = self._fetch_delorean_asset(rel)

            if meta is None:
                meta = {
                    "tag": tag_name,
                    "timestamp": rel.get("created_at", ""),
                    "trigger": "unknown",
                    "host": "unknown",
                    "snapshot_hash": "",
                    "file_count": 0,
                }

            snapshots.append(meta)

        snapshots.sort(key=lambda m: m.get("timestamp", ""), reverse=True)
        return snapshots

    def _fetch_delorean_asset(self, release: dict) -> Optional[dict]:
        """Download and parse the delorean.json asset from a release."""
        for asset in release.get("assets", []):
            if asset.get("name", "").endswith("delorean.json"):
                dl_url = asset.get("browser_download_url", "")
                if not dl_url:
                    continue
                req = urllib.request.Request(
                    dl_url,
                    headers={"Authorization": f"token {self.token}"},
                )
                try:
                    with urllib.request.urlopen(req) as resp:
                        return json.loads(resp.read())
                except Exception:
                    return None
        return None

    # ── Fetch snapshot ────────────────────────────────────────────────────────

    def fetch_snapshot(self, tag: str, dest_dir: Path) -> tuple[Path, dict]:
        """
        Download a snapshot archive and metadata to dest_dir.

        Returns (archive_path, metadata_dict).
        """
        dest_dir.mkdir(parents=True, exist_ok=True)

        # Find the release by tag
        encoded_tag = urllib.parse.quote(tag, safe="")
        try:
            release = self._get(
                f"/repos/{self.username}/{self.repo}/releases/tags/{encoded_tag}"
            )
        except GiteaError as e:
            raise GiteaError(f"Snapshot not found: {tag}\n{e}") from e

        # Parse metadata
        body = release.get("body", "")
        meta = None
        try:
            meta = json.loads(body)
        except (json.JSONDecodeError, ValueError):
            pass
        if meta is None:
            meta = self._fetch_delorean_asset(release)
        if meta is None:
            raise GiteaError(f"Could not load delorean.json metadata for tag: {tag}")

        # Find and download the archive asset
        archive_path = None
        for asset in release.get("assets", []):
            name = asset.get("name", "")
            if name.endswith(".tar.gz"):
                dl_url = asset["browser_download_url"]
                archive_path = dest_dir / name
                self._download_file(dl_url, archive_path)
                break

        if archive_path is None:
            raise GiteaError(f"No .tar.gz asset found for release: {tag}")

        return archive_path, meta

    def _download_file(self, url: str, dest: Path) -> None:
        """Download a file from url to dest path."""
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"token {self.token}"},
        )
        try:
            with urllib.request.urlopen(req) as resp:
                dest.write_bytes(resp.read())
        except urllib.error.HTTPError as e:
            raise GiteaError(f"Download failed {url}: {e.code}") from e
