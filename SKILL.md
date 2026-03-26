---
name: declawrean
description: >
  DeClawrean — OpenClaw Time Machine. Backup and restore your OpenClaw
  configuration (~/.openclaw/) to a self-hosted Gitea instance with optional
  GitHub mirror. Use when you need to snapshot config before risky changes,
  restore after an update breaks things, or set up automated scheduled backups.
  Run `declawrean init` first to configure storage.
---

# DeClawrean — OpenClaw Time Machine

Automated backup and restore for your OpenClaw configuration.

## Prerequisites

- Python 3.10+ and `pipx`
- A running [Gitea](https://gitea.io) instance (Docker recommended) **or** a GitHub account

## Install

```bash
bash install.sh
# or: pipx install git+https://github.com/sulis-dev/declawrean
```

## First-time setup

```bash
declawrean init
```

The wizard configures your Gitea URL, token, backup frequency, and optional GitHub mirror — then takes an immediate first snapshot.

## Commands

```bash
declawrean backup                    # snapshot now
declawrean restore                   # restore from list (interactive)
declawrean restore "declawrean/TAG"  # restore specific snapshot
declawrean list                      # show all snapshots
declawrean status                    # last backup, schedule, storage
declawrean schedule set 12h          # auto-backup every 12 hours
declawrean schedule disable          # turn off auto-backup
```

## Restore after full OpenClaw failure

```bash
# 1. Fresh OpenClaw install + gateway running
# 2. Install DeClawrean: pipx install git+https://github.com/sulis-dev/declawrean
# 3. Run: declawrean init  (point at Gitea or GitHub)
# 4. Run: declawrean restore
# 5. Run: openclaw gateway restart
```

## What gets backed up

- `openclaw.json` — full gateway config
- Agent configs and auth profiles
- `MEMORY.md`, `SOUL.md`, `AGENTS.md`, `USER.md`, `TOOLS.md`
- `memory/` daily files, `scripts/`, `data/`, `skills/`

## Config file

`~/.declawrean/config.json` — created by `declawrean init`.
Contains Gitea URL/token and optional GitHub PAT. Never commit this file.
