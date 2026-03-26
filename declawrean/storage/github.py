"""DeClawrean GitHub storage backend — mirror uploads to GitHub Releases."""
from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path
from typing import TYPE_CHECKING

import requests

if TYPE_CHECKING:
    pass

GITHUB_API = "https://api.github.com"


class GitHubBackend:
    """Push snapshots to GitHub Releases as a secondary mirror."""

    def __init__(self, pat: str, repo: str) -> None:
        """
        Args:
            pat:  GitHub personal access token (needs `repo` scope).
            repo: Full repo name, e.g. "sulis-dev/openclaw-backups".
        """
        self.pat = pat
        self.repo = repo
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {pat}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })

    # ── internal helpers ──────────────────────────────────────────────────

    def _get(self, path: str, **kwargs) -> requests.Response:
        return self._session.get(f"{GITHUB_API}{path}", **kwargs)

    def _post(self, path: str, **kwargs) -> requests.Response:
        return self._session.post(f"{GITHUB_API}{path}", **kwargs)

    def _delete(self, path: str, **kwargs) -> requests.Response:
        return self._session.delete(f"{GITHUB_API}{path}", **kwargs)

    def _require_ok(self, resp: requests.Response, context: str) -> dict:
        if not resp.ok:
            raise RuntimeError(
                f"GitHub API error ({context}): {resp.status_code} — {resp.text[:300]}"
            )
        return resp.json() if resp.content else {}

    # ── public interface ──────────────────────────────────────────────────

    def health_check(self) -> bool:
        """Return True if the repo is accessible with the given PAT."""
        resp = self._get(f"/repos/{self.repo}")
        return resp.ok

    def push_snapshot(
        self,
        tag: str,
        archive_path: Path,
        metadata_path: Path,
        *,
        release_name: str | None = None,
    ) -> str:
        """Upload a snapshot archive + metadata to a GitHub Release.

        Returns the HTML URL of the created release.
        """
        # Create the release (tag = declawrean/YYYY-MM-DD_HH-MM-SS)
        body = {
            "tag_name": tag,
            "name": release_name or f"Snapshot {tag.split('/')[-1].replace('_', ' ')}",
            "body": f"DeClawrean automated backup\nFiles: {archive_path.name}",
            "draft": False,
            "prerelease": False,
        }
        resp = self._post(f"/repos/{self.repo}/releases", json=body)
        release = self._require_ok(resp, "create release")
        upload_url = release["upload_url"].split("{")[0]  # strip {?name,label}
        release_url = release["html_url"]

        # Upload archive
        self._upload_asset(upload_url, archive_path)
        # Upload metadata
        self._upload_asset(upload_url, metadata_path)

        return release_url

    def _upload_asset(self, upload_url: str, path: Path) -> None:
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        with open(path, "rb") as fh:
            data = fh.read()
        resp = self._session.post(
            upload_url,
            params={"name": path.name},
            headers={"Content-Type": mime},
            data=data,
            timeout=300,
        )
        if not resp.ok:
            raise RuntimeError(
                f"GitHub asset upload failed ({path.name}): {resp.status_code} — {resp.text[:200]}"
            )

    def list_snapshots(self) -> list[dict]:
        """Return list of snapshots from GitHub Releases (newest first)."""
        resp = self._get(f"/repos/{self.repo}/releases", params={"per_page": 100})
        releases = self._require_ok(resp, "list releases")
        snapshots = []
        for r in releases:
            tag = r.get("tag_name", "")
            if not tag.startswith("declawrean/"):
                continue
            # Parse metadata from release body
            assets = r.get("assets", [])
            asset_names = [a["name"] for a in assets]
            snapshots.append({
                "tag": tag,
                "name": r["name"],
                "created_at": r["created_at"],
                "html_url": r["html_url"],
                "assets": asset_names,
            })
        return snapshots

    def delete_snapshot(self, tag: str) -> bool:
        """Delete a release by tag. Returns True if deleted."""
        resp = self._get(f"/repos/{self.repo}/releases/tags/{tag}")
        if resp.status_code == 404:
            return False
        release = self._require_ok(resp, "find release")
        del_resp = self._delete(f"/repos/{self.repo}/releases/{release['id']}")
        return del_resp.ok
