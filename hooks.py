"""
DeClawrean lifecycle hooks (YOU-17).

Provides pre-save backup triggers and version-change detection for
integration with OpenClaw gateway events.  Designed to be called from:
  1. Mission Control before config.patch / config.set / config.apply RPCs
  2. The `declawrean watch` polling loop
  3. Any external caller (systemd unit, cron, shell wrapper)

Debouncing: at most one hook-triggered snapshot per DEBOUNCE_SECONDS.
"""
from __future__ import annotations

import json
import logging
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional

from .config import Config, load_config
from .snapshot import create_snapshot
from .storage.gitea import GiteaBackend, GiteaError

logger = logging.getLogger(__name__)

DEBOUNCE_SECONDS = 300  # 5 min minimum between hook-triggered snapshots
_STATE_FILE = Path.home() / ".declawrean" / "hook_state.json"


# ── State persistence ────────────────────────────────────────────────────────

def _load_state() -> dict:
    if _STATE_FILE.exists():
        try:
            return json.loads(_STATE_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _save_state(state: dict) -> None:
    _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    _STATE_FILE.write_text(json.dumps(state, indent=2))


# ── Debounce check ───────────────────────────────────────────────────────────

def _is_debounced() -> bool:
    """Return True if a hook-triggered snapshot happened within DEBOUNCE_SECONDS."""
    state = _load_state()
    last = state.get("last_hook_snapshot_ts", 0)
    return (time.time() - last) < DEBOUNCE_SECONDS


def _record_snapshot() -> None:
    state = _load_state()
    state["last_hook_snapshot_ts"] = time.time()
    _save_state(state)


# ── Core hook: pre-config-change backup ──────────────────────────────────────

def pre_config_change(
    trigger: str = "pre-save",
    force: bool = False,
) -> Optional[str]:
    """Take a snapshot before an OpenClaw config change.

    Args:
        trigger: Label stored in snapshot metadata (e.g. "pre-save",
                 "config-patch", "version-update").
        force: If True, skip debounce check.

    Returns:
        The snapshot tag string if a snapshot was taken, None if debounced/skipped.
    """
    if not force and _is_debounced():
        logger.info("declawrean hook: debounced (last snapshot < %ds ago)", DEBOUNCE_SECONDS)
        return None

    try:
        config = load_config()
    except Exception as e:
        logger.error("declawrean hook: failed to load config: %s", e)
        return None

    try:
        with tempfile.TemporaryDirectory(prefix="declawrean_hook_") as tmp:
            archive_path, metadata = create_snapshot(
                config, trigger=trigger, staging_dir=Path(tmp)
            )
            backend = _make_backend(config)
            tag = backend.push_snapshot(archive_path, metadata)
            _record_snapshot()
            logger.info("declawrean hook: snapshot pushed — %s (%d files)", tag, metadata["file_count"])
            return tag
    except FileNotFoundError as e:
        logger.error("declawrean hook: openclaw dir missing: %s", e)
        return None
    except GiteaError as e:
        logger.error("declawrean hook: gitea push failed: %s", e)
        return None
    except Exception as e:
        logger.error("declawrean hook: unexpected error: %s", e)
        return None


# ── Version-change detection ─────────────────────────────────────────────────

def detect_version_change(openclaw_dir: Optional[str] = None) -> Optional[str]:
    """Check if the OpenClaw version has changed since last check.

    Returns the new version string if changed, None otherwise.
    """
    if openclaw_dir is None:
        try:
            config = load_config()
            openclaw_dir = config.openclaw_dir
        except Exception:
            openclaw_dir = str(Path.home() / ".openclaw")

    config_file = Path(openclaw_dir) / "openclaw.json"
    if not config_file.exists():
        return None

    try:
        with open(config_file) as f:
            data = json.load(f)
        current_version = (
            data.get("version")
            or data.get("app", {}).get("version")
            or data.get("meta", {}).get("version")
            or data.get("meta", {}).get("lastTouchedVersion")
        )
    except Exception:
        return None

    if current_version is None:
        return None

    state = _load_state()
    last_version = state.get("last_openclaw_version")

    if last_version != current_version:
        state["last_openclaw_version"] = current_version
        _save_state(state)
        if last_version is not None:
            # Version actually changed (not first run)
            logger.info(
                "declawrean hook: OpenClaw version changed %s -> %s",
                last_version, current_version,
            )
            return current_version
    return None


def on_version_change() -> Optional[str]:
    """Detect version change and trigger a backup if found.

    Returns the snapshot tag if a backup was taken, None otherwise.
    """
    new_version = detect_version_change()
    if new_version:
        return pre_config_change(trigger=f"version-update-{new_version}")
    return None


# ── Config hash tracking (for watcher) ───────────────────────────────────────

def get_config_hash(openclaw_dir: Optional[str] = None) -> Optional[str]:
    """Return a fast hash of openclaw.json for change detection."""
    import hashlib

    if openclaw_dir is None:
        try:
            config = load_config()
            openclaw_dir = config.openclaw_dir
        except Exception:
            openclaw_dir = str(Path.home() / ".openclaw")

    config_file = Path(openclaw_dir) / "openclaw.json"
    if not config_file.exists():
        return None

    try:
        h = hashlib.sha256()
        with open(config_file, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


# ── CLI-callable entry point ─────────────────────────────────────────────────

def trigger_backup_cli(trigger: str = "pre-save", force: bool = False) -> int:
    """Entry point for subprocess/CLI callers. Returns 0 on success, 1 on skip, 2 on error."""
    tag = pre_config_change(trigger=trigger, force=force)
    if tag:
        return 0
    return 1


# ── Helper ───────────────────────────────────────────────────────────────────

def _make_backend(config: Config) -> GiteaBackend:
    g = config.gitea
    return GiteaBackend(url=g.url, username=g.username, token=g.token, repo=g.repo)
