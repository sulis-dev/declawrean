"""
DeClawrean core snapshot engine (YOU-9).

Scans the openclaw directory, applies manifest include/exclude rules,
creates a tar.gz archive + delorean.json metadata.
Standalone — no OpenClaw runtime dependency.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import socket
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import Config

# Directories/patterns ALWAYS excluded from snapshots
ALWAYS_EXCLUDE = {
    "logs",             # rotated logs
    "openclaw.json.bak", # already captured in snapshot
    "update-check.json",
}

# Within the workspace, only back up these critical files/dirs (not the whole 19GB)
WORKSPACE_INCLUDE = {
    "MEMORY.md",
    "SOUL.md",
    "AGENTS.md",
    "USER.md",
    "TOOLS.md",
    "IDENTITY.md",
    "HEARTBEAT.md",
    "BOOTSTRAP.md",
    "memory",       # daily memory files (~6MB)
    "scripts",      # automation scripts (~3MB)
    "data",         # care report history (~44KB)
    "skills",       # custom skills (~17MB)
    # Excluded: "rag" — 7.2GB policy SQLite DB, regenerable, too large
}

# Directories conditionally included (off by default)
SESSIONS_DIRS = "agents/*/sessions"  # ~69MB per main agent

# Media dir — include only if include_media=True
MEDIA_DIR = "media"


def _should_exclude(rel_path: str, include_sessions: bool, include_media: bool) -> bool:
    """Return True if this path should be excluded from the snapshot."""
    parts = Path(rel_path).parts
    if not parts:
        return False

    top = parts[0]

    # Always-excluded top-level dirs/files
    if top in ALWAYS_EXCLUDE:
        return True
    if top.startswith("workspace-"):  # workspace-named dirs (MC agent workspaces)
        return True

    # The main workspace dir: include only critical files, not the whole 19GB
    if top == "workspace":
        if len(parts) < 2:
            return False  # the dir itself — let os.walk descend
        second = parts[1]
        # Allow whitelisted top-level workspace items
        if second in WORKSPACE_INCLUDE:
            return False
        # Allow files directly in workspace root (e.g. MEMORY.md)
        if len(parts) == 2:
            return second not in WORKSPACE_INCLUDE
        return True  # exclude everything else inside workspace
    if top.startswith("openclaw.json.bak"):
        return True
    if top.startswith("update-check.json"):
        return True
    if top.startswith("openclaw-mission-control"):  # source code, not config
        return True

    # Sessions: agents/<name>/sessions/
    if not include_sessions and top == "agents" and len(parts) >= 3 and parts[2] == "sessions":
        return True

    # Media
    if not include_media and top == "media":
        return True

    return False


def _collect_files(openclaw_dir: Path, include_sessions: bool, include_media: bool) -> list[Path]:
    """Walk the openclaw directory and return all files to include."""
    files = []
    for root, dirs, filenames in os.walk(openclaw_dir, followlinks=False):
        root_path = Path(root)
        rel_root = root_path.relative_to(openclaw_dir)

        # Prune excluded directories (modifies dirs in-place to skip subtrees)
        dirs[:] = [
            d for d in dirs
            if not _should_exclude(str(rel_root / d), include_sessions, include_media)
        ]

        for filename in filenames:
            rel_file = rel_root / filename
            if not _should_exclude(str(rel_file), include_sessions, include_media):
                files.append(root_path / filename)

    return sorted(files)


def _sha256_of_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _sha256_of_archive(path: Path) -> str:
    return _sha256_of_file(path)


def create_snapshot(
    config: Config,
    trigger: str = "manual",
    staging_dir: Optional[Path] = None,
) -> tuple[Path, dict]:
    """
    Create a snapshot archive of the openclaw directory.

    Returns:
        (archive_path, metadata_dict)

    The archive is written to staging_dir (or a temp dir if None).
    Caller is responsible for cleaning up if staging_dir was None.
    """
    openclaw_dir = Path(config.openclaw_dir)
    if not openclaw_dir.exists():
        raise FileNotFoundError(f"OpenClaw directory not found: {openclaw_dir}")

    timestamp = datetime.now(timezone.utc)
    tag = f"declawrean/{timestamp.strftime('%Y-%m-%d_%H-%M-%S')}"

    # Collect files
    files = _collect_files(openclaw_dir, config.include_sessions, config.include_media)

    # Determine output location
    own_staging = staging_dir is None
    if own_staging:
        staging_dir = Path(tempfile.mkdtemp(prefix="declawrean_"))

    archive_name = f"snapshot_{timestamp.strftime('%Y%m%d_%H%M%S')}.tar.gz"
    archive_path = staging_dir / archive_name

    # Create tar.gz
    with tarfile.open(archive_path, "w:gz") as tar:
        for file_path in files:
            rel = file_path.relative_to(openclaw_dir)
            tar.add(file_path, arcname=str(rel))

    # Compute archive hash
    archive_hash = _sha256_of_archive(archive_path)

    # Attempt to read openclaw version from openclaw.json
    openclaw_version = _read_openclaw_version(openclaw_dir)

    metadata = {
        "tag": tag,
        "timestamp": timestamp.isoformat(),
        "trigger": trigger,
        "host": socket.gethostname(),
        "openclaw_version": openclaw_version,
        "snapshot_hash": archive_hash,
        "file_count": len(files),
        "include_sessions": config.include_sessions,
        "include_media": config.include_media,
    }

    # Write metadata alongside archive
    meta_path = staging_dir / "delorean.json"
    with open(meta_path, "w") as f:
        json.dump(metadata, f, indent=2)

    return archive_path, metadata


def _read_openclaw_version(openclaw_dir: Path) -> Optional[str]:
    """Try to read the openclaw version from openclaw.json."""
    config_file = openclaw_dir / "openclaw.json"
    if not config_file.exists():
        return None
    try:
        with open(config_file) as f:
            data = json.load(f)
        # Try common locations for version field
        return (
            data.get("version")
            or data.get("app", {}).get("version")
            or None
        )
    except Exception:
        return None
