"""
DeClawrean configuration management.

Config file: ~/.declawrean/config.json
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

CONFIG_DIR = Path.home() / ".declawrean"
CONFIG_FILE = CONFIG_DIR / "config.json"
DEFAULT_OPENCLAW_DIR = Path.home() / ".openclaw"


@dataclass
class GiteaConfig:
    url: str = "http://localhost:3020"
    username: str = "declawrean"
    token: str = ""
    repo: str = "openclaw-backups"


@dataclass
class ScheduleConfig:
    enabled: bool = False
    frequency: str = "6h"  # e.g. "1h", "6h", "12h", "24h", "1d"


@dataclass
class Config:
    openclaw_dir: str = str(DEFAULT_OPENCLAW_DIR)
    gitea: GiteaConfig = field(default_factory=GiteaConfig)
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)
    include_sessions: bool = False
    include_media: bool = False
    github_pat: str = ""        # GitHub PAT for mirror backend
    github_repo: str = ""       # GitHub repo, e.g. "sulis-dev/openclaw-backups"

    def to_dict(self) -> dict:
        return {
            "openclaw_dir": self.openclaw_dir,
            "gitea": asdict(self.gitea),
            "schedule": asdict(self.schedule),
            "include_sessions": self.include_sessions,
            "include_media": self.include_media,
            "github_pat": self.github_pat,
            "github_repo": self.github_repo,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Config":
        gitea_data = data.get("gitea", {})
        schedule_data = data.get("schedule", {})
        return cls(
            openclaw_dir=data.get("openclaw_dir", str(DEFAULT_OPENCLAW_DIR)),
            gitea=GiteaConfig(**gitea_data) if gitea_data else GiteaConfig(),
            schedule=ScheduleConfig(**schedule_data) if schedule_data else ScheduleConfig(),
            include_sessions=data.get("include_sessions", False),
            include_media=data.get("include_media", False),
            github_pat=data.get("github_pat", ""),
            github_repo=data.get("github_repo", ""),
        )


def load_config() -> Config:
    """Load config from disk, returning defaults if not found."""
    if not CONFIG_FILE.exists():
        return Config()
    try:
        with open(CONFIG_FILE) as f:
            data = json.load(f)
        return Config.from_dict(data)
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        raise RuntimeError(f"Config file is corrupted: {CONFIG_FILE}\n{e}") from e


def save_config(config: Config) -> None:
    """Save config to disk."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(config.to_dict(), f, indent=2)


def config_exists() -> bool:
    return CONFIG_FILE.exists()
