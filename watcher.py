"""
DeClawrean filesystem watcher (YOU-17).

Polls openclaw.json for changes (hash-based) and triggers pre-save
snapshots. Also detects OpenClaw version updates.

Uses simple stat/hash polling — no inotify or watchdog dependency.
"""
from __future__ import annotations

import logging
import signal
import sys
import time
from typing import Optional

from .hooks import (
    get_config_hash,
    on_version_change,
    pre_config_change,
)
from .config import load_config

logger = logging.getLogger(__name__)

DEFAULT_POLL_INTERVAL = 30  # seconds between polls


def watch(
    poll_interval: int = DEFAULT_POLL_INTERVAL,
    openclaw_dir: Optional[str] = None,
) -> None:
    """Poll openclaw.json for changes and trigger backups.

    Runs until interrupted (SIGINT/SIGTERM). Designed to be run as a
    foreground process or via systemd.

    Detection logic:
      1. Hash openclaw.json every poll_interval seconds.
      2. If hash differs from last seen, trigger a "config-change" backup.
      3. Also check OpenClaw version field — trigger "version-update" on change.
    """
    if openclaw_dir is None:
        try:
            config = load_config()
            openclaw_dir = config.openclaw_dir
        except Exception:
            openclaw_dir = str(__import__("pathlib").Path.home() / ".openclaw")

    logger.info("declawrean watch: monitoring %s/openclaw.json (poll every %ds)", openclaw_dir, poll_interval)

    last_hash = get_config_hash(openclaw_dir)
    running = True

    def _stop(signum, frame):
        nonlocal running
        logger.info("declawrean watch: received signal %d, stopping", signum)
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    while running:
        try:
            time.sleep(poll_interval)
        except (KeyboardInterrupt, SystemExit):
            break

        if not running:
            break

        # Check config hash
        current_hash = get_config_hash(openclaw_dir)
        if current_hash and current_hash != last_hash:
            if last_hash is not None:
                logger.info("declawrean watch: openclaw.json changed (hash %s -> %s)", last_hash[:8], current_hash[:8])
                tag = pre_config_change(trigger="config-change")
                if tag:
                    logger.info("declawrean watch: snapshot taken — %s", tag)
            last_hash = current_hash

        # Check version change (separate from config hash — version may change
        # along with other config, and we want the specific trigger label)
        on_version_change()

    logger.info("declawrean watch: stopped")
