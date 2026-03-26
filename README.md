<p align="center">
  <img src="assets/mascot.jpg" width="200" alt="DeClawrean mascot" />
</p>

<h1 align="center">🦞⏰ DeClawrean — Time Machine Backup for OpenClaw</h1>

<p align="center">
  <em>Back up your OpenClaw config before something breaks it.</em>
</p>

<p align="center">
  <a href="https://clawhub.ai/skills/declawrean"><img src="https://img.shields.io/badge/clawhub-declawrean-blueviolet" alt="ClawHub" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python 3.10+" />
</p>

---

DeClawrean snapshots your entire OpenClaw configuration on a schedule and stores it in a self-hosted Gitea instance (with optional GitHub mirror). If anything ever breaks — an update, a bad config edit, a corrupted file — you roll back with a single command. Works even when OpenClaw itself is completely broken.

---

## ✨ Features

- **Automatic snapshots** — configurable schedule (1h, 6h, 12h, 24h, or any cron expression)
- **Full config backup** — `openclaw.json`, agent configs, `MEMORY.md`, `SOUL.md`, workspace memory files, scripts, and skills
- **One-command restore** — `declawrean restore` rolls back to any previous snapshot
- **Standalone CLI** — works even when OpenClaw is down (pure Python, no gateway dependency)
- **Self-hosted first** — Gitea as primary storage, GitHub as optional offsite mirror
- **Pre-restore safety** — automatically backs up current state before overwriting anything
- **Pre-save hooks** — optionally trigger a snapshot before risky config changes

---

## 🚀 Quick Start

### Prerequisites

- Python 3.10+
- `pipx` (`pip install pipx`)
- A running [Gitea](https://gitea.io) instance (self-hosted, Docker recommended) **or** a GitHub account

### Install

```bash
# From ClawHub (once published)
clawhub install declawrean

# Or directly from GitHub
pipx install git+https://github.com/sulis-dev/declawrean

# Or clone and install locally
git clone https://github.com/sulis-dev/declawrean
cd declawrean
bash install.sh
```

### First run

```bash
declawrean init
```

The wizard will ask for your Gitea URL and token (and optionally a GitHub PAT), then take an immediate first snapshot.

---

## 📋 Commands

| Command | What it does |
|---|---|
| `declawrean init` | First-time setup wizard |
| `declawrean backup` | Take a snapshot right now |
| `declawrean restore` | Restore from a snapshot (interactive list) |
| `declawrean restore "declawrean/2026-01-01_12-00-00"` | Restore a specific snapshot |
| `declawrean list` | Show all available snapshots |
| `declawrean status` | Show last backup, schedule, and storage info |
| `declawrean schedule set 12h` | Set automatic backup every 12 hours |
| `declawrean schedule set 6h` | Set automatic backup every 6 hours |
| `declawrean schedule disable` | Turn off automatic backups |

---

## 📦 What gets backed up

| Included | Excluded |
|---|---|
| `openclaw.json` (full config) | `node_modules/` |
| Agent configs & auth profiles | Log files |
| `MEMORY.md`, `SOUL.md`, `AGENTS.md` | Session history (optional, off by default) |
| `memory/` (daily memory files) | Media files (optional, off by default) |
| `scripts/` (automation scripts) | Large regenerable DBs (e.g. policy SQLite) |
| `data/` (history files) | MC agent workspace dirs |
| `skills/` (custom skills) | |

Typical snapshot: **~215MB, ~2,400 files**.

---

## 🔄 Restoring after OpenClaw breaks

### OpenClaw running but config is broken

```bash
declawrean list          # see available snapshots
declawrean restore       # pick from the list
openclaw gateway restart # apply the restored config
```

### Full machine rebuild (fresh OpenClaw install)

```bash
# 1. Fresh OpenClaw install
npm install -g openclaw
openclaw gateway start

# 2. Install DeClawrean
pipx install git+https://github.com/sulis-dev/declawrean

# 3. Configure with your Gitea/GitHub details
declawrean init

# 4. Restore
declawrean restore

# 5. Restart gateway
openclaw gateway restart
```

---

## 🏠 Self-hosting Gitea (recommended)

The quickest way to run Gitea locally with Docker:

```yaml
# docker-compose.yml
services:
  gitea:
    image: gitea/gitea:latest
    ports:
      - "127.0.0.1:3020:3000"
    volumes:
      - gitea_data:/data
    restart: always

volumes:
  gitea_data:
```

```bash
docker compose up -d
# Then visit http://localhost:3020 to set up admin account
```

Then run `declawrean init` and point it at `http://localhost:3020`.

---

## ☁️ GitHub mirror (optional)

During `declawrean init`, you can provide a GitHub PAT and repo name. After that, every snapshot is mirrored to GitHub Releases automatically after the Gitea push. GitHub mirror failure never blocks the local backup.

Snapshots appear under the **Releases** tab of your GitHub repo (not in the file tree).

---

## ⏰ Schedule options

```bash
declawrean schedule set 1h    # every hour
declawrean schedule set 6h    # every 6 hours
declawrean schedule set 12h   # every 12 hours (recommended)
declawrean schedule set 24h   # once a day
declawrean schedule set "0 9 * * 1"  # every Monday at 9am (any cron expression)
declawrean schedule disable   # turn off
```

Schedule is managed via crontab. Run `declawrean status` to see the current schedule and last backup.

---

## 🔧 Configuration

Config lives at `~/.declawrean/config.json`:

```json
{
  "openclaw_dir": "~/.openclaw",
  "gitea": {
    "url": "http://localhost:3020",
    "username": "declawrean",
    "token": "YOUR_GITEA_TOKEN",
    "repo": "openclaw-backups"
  },
  "schedule": {
    "enabled": true,
    "frequency": "12h"
  },
  "github_pat": "YOUR_GITHUB_PAT",
  "github_repo": "your-username/openclaw-backups"
}
```

---

## 📋 Requirements

- Python 3.10+
- `pipx`
- Gitea (self-hosted) or GitHub account
- OpenClaw (any recent version)

---

## 🤝 Contributing

PRs welcome! This was built in a single day as part of the OpenClaw ecosystem. If you add features (S3 backend, encryption, web UI), open a PR.

---

## 📄 License

MIT — see [LICENSE](LICENSE)

---

<p align="center">Built with ❤️ for the OpenClaw community · <a href="https://clawhub.ai">clawhub.ai</a></p>
