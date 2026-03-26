"""
DeClawrean scheduler and cron integration (YOU-13).

Manages a crontab entry to trigger `declawrean backup --trigger scheduled`.
Config stored in ~/.declawrean/config.json under `schedule`.

Supported frequency formats: 1h, 6h, 12h, 24h, 1d, 2d, 7d, 1w
"""
from __future__ import annotations

import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import Config, ScheduleConfig, load_config, save_config

# Marker used to identify our crontab entry
CRON_MARKER = "# declawrean-backup"

FREQ_PATTERN = re.compile(r"^(\d+)(h|d|w)$")


def parse_frequency(freq: str) -> tuple[int, str]:
    """
    Parse frequency string like '6h', '1d', '1w'.
    Returns (value, unit) where unit is 'h', 'd', or 'w'.
    Raises ValueError on invalid input.
    """
    m = FREQ_PATTERN.match(freq.strip().lower())
    if not m:
        raise ValueError(
            f"Invalid frequency '{freq}'. "
            "Use formats like: 1h, 6h, 12h, 24h, 1d, 7d, 1w"
        )
    value, unit = int(m.group(1)), m.group(2)
    if unit == "h" and value > 24:
        raise ValueError("Hourly frequency must be 1–24h")
    if unit == "d" and value > 31:
        raise ValueError("Daily frequency must be 1–31d")
    if unit == "w" and value > 4:
        raise ValueError("Weekly frequency must be 1–4w")
    return value, unit


def freq_to_cron(freq: str) -> str:
    """Convert a frequency string to a cron expression."""
    value, unit = parse_frequency(freq)
    if unit == "h":
        if 24 % value == 0:
            # Aligned hours: e.g. 6h → "0 */6 * * *"
            return f"0 */{value} * * *"
        else:
            return f"0 */{value} * * *"
    elif unit == "d":
        # Run at 2am every N days
        if value == 1:
            return "0 2 * * *"
        return f"0 2 */{value} * *"
    elif unit == "w":
        days = value * 7
        return f"0 2 1/{days} * *"
    raise ValueError(f"Unsupported unit: {unit}")


def _get_declawrean_path() -> str:
    """Return the path to the declawrean binary."""
    path = shutil.which("declawrean")
    return path or "declawrean"


def _read_crontab() -> str:
    """Read current user crontab, return empty string if none."""
    result = subprocess.run(
        ["crontab", "-l"],
        capture_output=True,
        text=True,
    )
    if result.returncode == 0:
        return result.stdout
    # "no crontab for user" is exit code 1 — that's fine
    return ""


def _write_crontab(content: str) -> None:
    """Write crontab content."""
    proc = subprocess.run(
        ["crontab", "-"],
        input=content,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Failed to write crontab: {proc.stderr}")


def _remove_declawrean_entries(crontab: str) -> str:
    """Remove any existing declawrean entries from crontab text."""
    lines = crontab.splitlines(keepends=True)
    filtered = [
        line for line in lines
        if CRON_MARKER not in line
    ]
    return "".join(filtered)


def schedule_set(config: Config, freq: str) -> str:
    """
    Set/update the backup schedule.
    Returns the cron expression that was set.
    """
    # Validate
    parse_frequency(freq)
    cron_expr = freq_to_cron(freq)
    declawrean_bin = _get_declawrean_path()

    # Build crontab line
    cron_line = (
        f"{cron_expr} {declawrean_bin} backup --trigger scheduled "
        f"{CRON_MARKER}\n"
    )

    current = _read_crontab()
    cleaned = _remove_declawrean_entries(current)
    new_crontab = cleaned.rstrip("\n") + "\n" + cron_line

    _write_crontab(new_crontab)

    # Update config
    config.schedule.enabled = True
    config.schedule.frequency = freq
    save_config(config)

    return cron_expr


def schedule_disable(config: Config) -> None:
    """Remove the backup schedule from crontab."""
    current = _read_crontab()
    cleaned = _remove_declawrean_entries(current)
    _write_crontab(cleaned)

    config.schedule.enabled = False
    save_config(config)


def get_schedule_status(config: Config) -> dict:
    """
    Return current schedule status.
    {
        "enabled": bool,
        "frequency": str,
        "cron_expr": str | None,
        "in_crontab": bool,
    }
    """
    enabled = config.schedule.enabled
    freq = config.schedule.frequency
    cron_expr = None
    in_crontab = False

    if freq:
        try:
            cron_expr = freq_to_cron(freq)
        except ValueError:
            pass

    if enabled:
        current = _read_crontab()
        in_crontab = CRON_MARKER in current

    return {
        "enabled": enabled,
        "frequency": freq,
        "cron_expr": cron_expr,
        "in_crontab": in_crontab,
    }
