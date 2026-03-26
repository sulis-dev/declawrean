"""
DeClawrean restore engine (YOU-12).

Fetches a snapshot from Gitea by tag, validates the hash,
writes files back to their source paths.

Safety:
  - Auto-backup of current state before overwriting.
  - Dry-run mode — show what would change without touching anything.
  - Atomic write (write to tmp, then rename).
  - Notes if openclaw.json was restored (gateway restart needed).
"""
from __future__ import annotations

import hashlib
import shutil
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import Config
from .snapshot import create_snapshot
from .storage.gitea import GiteaBackend, GiteaError


class RestoreError(Exception):
    pass


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _pre_restore_backup(config: Config) -> Optional[str]:
    """Create a safety snapshot of current state before restoring."""
    try:
        archive_path, metadata = create_snapshot(config, trigger="pre-restore")
        backend = _make_backend(config)
        tag = backend.push_snapshot(archive_path, metadata)
        return tag
    except Exception as e:
        # Non-fatal: warn but continue
        return None


def _make_backend(config: Config) -> GiteaBackend:
    g = config.gitea
    return GiteaBackend(url=g.url, username=g.username, token=g.token, repo=g.repo)


def restore_snapshot(
    config: Config,
    tag: str,
    dry_run: bool = False,
    skip_pre_backup: bool = False,
) -> dict:
    """
    Restore a snapshot identified by tag.

    Returns a result dict:
      {
        "tag": str,
        "files_restored": int,
        "files_skipped": int,   # unchanged files in dry-run
        "pre_backup_tag": str | None,
        "openclaw_json_restored": bool,
        "dry_run": bool,
      }
    """
    openclaw_dir = Path(config.openclaw_dir)
    backend = _make_backend(config)

    # Fetch snapshot to temp dir
    with tempfile.TemporaryDirectory(prefix="declawrean_restore_") as tmp:
        tmp_path = Path(tmp)
        archive_path, metadata = backend.fetch_snapshot(tag, tmp_path)

        # Validate archive hash
        expected_hash = metadata.get("snapshot_hash", "")
        if expected_hash:
            actual_hash = _sha256_file(archive_path)
            if actual_hash != expected_hash:
                raise RestoreError(
                    f"Archive hash mismatch!\n"
                    f"  Expected: {expected_hash}\n"
                    f"  Got:      {actual_hash}\n"
                    "The snapshot may be corrupted."
                )

        # Pre-restore safety backup
        pre_backup_tag = None
        if not dry_run and not skip_pre_backup:
            pre_backup_tag = _pre_restore_backup(config)

        # Extract archive to a staging area
        extract_dir = tmp_path / "extracted"
        extract_dir.mkdir()
        with tarfile.open(archive_path, "r:gz") as tar:
            tar.extractall(path=extract_dir)

        # Walk extracted files and restore
        files_restored = 0
        files_skipped = 0
        openclaw_json_restored = False

        for src_file in sorted(extract_dir.rglob("*")):
            if not src_file.is_file():
                continue

            rel = src_file.relative_to(extract_dir)
            dest_file = openclaw_dir / rel

            if dry_run:
                # Check if file differs
                if dest_file.exists() and _sha256_file(src_file) == _sha256_file(dest_file):
                    files_skipped += 1
                else:
                    files_restored += 1
                continue

            # Ensure parent dir exists
            dest_file.parent.mkdir(parents=True, exist_ok=True)

            # Atomic write: tmp → rename
            tmp_dest = dest_file.with_suffix(dest_file.suffix + ".declawrean_tmp")
            shutil.copy2(src_file, tmp_dest)
            tmp_dest.replace(dest_file)
            files_restored += 1

            if str(rel) == "openclaw.json":
                openclaw_json_restored = True

    return {
        "tag": tag,
        "files_restored": files_restored,
        "files_skipped": files_skipped,
        "pre_backup_tag": pre_backup_tag,
        "openclaw_json_restored": openclaw_json_restored,
        "dry_run": dry_run,
    }


def list_snapshots(config: Config, limit: int = 20) -> list[dict]:
    """Return list of available snapshots from Gitea, newest first."""
    backend = _make_backend(config)
    return backend.list_snapshots(limit=limit)
