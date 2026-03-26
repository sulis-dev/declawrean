"""
DeClawrean CLI entry point (YOU-14).

Commands:
  declawrean init               First-time setup wizard
  declawrean backup             Manual snapshot
  declawrean restore [tag]      Rollback to a snapshot
  declawrean list               Show available snapshots
  declawrean schedule set FREQ  Update backup schedule
  declawrean schedule disable   Disable scheduled backups
  declawrean status             Last backup, next run, storage info
  declawrean watch              Monitor openclaw.json for changes
  declawrean hook pre-save      Trigger pre-save snapshot (for integrations)
"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import click

from .config import Config, GiteaConfig, ScheduleConfig, config_exists, load_config, save_config, CONFIG_FILE
from .restore import list_snapshots, restore_snapshot
from .scheduler import (
    freq_to_cron,
    get_schedule_status,
    parse_frequency,
    schedule_disable,
    schedule_set,
)
from .snapshot import create_snapshot
from .storage.gitea import GiteaBackend, GiteaError


# ── CLI root ──────────────────────────────────────────────────────────────────

@click.group()
@click.version_option()
def cli():
    """DeClawrean — OpenClaw Time Machine backup & restore."""


# ── init ──────────────────────────────────────────────────────────────────────

@cli.command()
@click.option("--non-interactive", is_flag=True, help="Use defaults without prompting.")
def init(non_interactive: bool):
    """First-time setup wizard."""
    if config_exists():
        click.echo(f"Config already exists at {CONFIG_FILE}")
        if not non_interactive:
            if not click.confirm("Re-run setup? This will overwrite your config."):
                return

    click.echo("")
    click.echo("Welcome to DeClawrean setup!")
    click.echo("=" * 40)

    if non_interactive:
        config = Config()
    else:
        config = _run_wizard()

    # Manifest preview
    if not non_interactive:
        click.echo("\n-- Manifest preview --")
        click.echo(f"Files that would be backed up from {config.openclaw_dir}:")
        _show_manifest_preview(config)
        if not click.confirm("\nLooks good? Continue with this config?", default=True):
            click.echo("Setup aborted. Re-run `declawrean init` to start over.")
            sys.exit(0)

    # Test Gitea connection
    click.echo("\nTesting Gitea connection...")
    backend = GiteaBackend(
        url=config.gitea.url,
        username=config.gitea.username,
        token=config.gitea.token,
        repo=config.gitea.repo,
    )
    try:
        backend.ensure_repo()
        click.echo(click.style("  ✓ Gitea connected and repo ready", fg="green"))
    except GiteaError as e:
        click.echo(click.style(f"  ✗ Gitea connection failed: {e}", fg="red"))
        if not non_interactive:
            if not click.confirm("Continue anyway?"):
                sys.exit(1)

    save_config(config)
    click.echo(f"\nConfig saved to {CONFIG_FILE}")

    # Offer first snapshot
    if not non_interactive and click.confirm("\nRun first snapshot now?", default=True):
        click.echo("")
        ctx = click.get_current_context()
        ctx.invoke(backup, trigger="init")
    else:
        click.echo("\nSetup complete. Run `declawrean backup` to take your first snapshot.")


def _run_wizard() -> Config:
    """Interactive setup wizard."""
    config = Config()

    click.echo("\n-- OpenClaw directory --")
    openclaw_dir = click.prompt(
        "OpenClaw directory",
        default=config.openclaw_dir,
    )
    config.openclaw_dir = openclaw_dir

    click.echo("\n-- Gitea storage --")
    config.gitea.url = click.prompt("Gitea URL", default=config.gitea.url)
    config.gitea.username = click.prompt("Gitea admin username", default=config.gitea.username)
    config.gitea.token = click.prompt(
        "Gitea personal access token",
        default=config.gitea.token or "",
        hide_input=True,
    )
    config.gitea.repo = click.prompt("Backup repo name", default=config.gitea.repo)

    click.echo("\n-- GitHub mirror (optional) --")
    click.echo("  Snapshots will be mirrored to a private GitHub repo after each Gitea push.")
    pat = click.prompt(
        "GitHub personal access token (leave blank to skip)",
        default=config.github_pat or "",
        hide_input=True,
    )
    config.github_pat = pat.strip()
    if config.github_pat:
        config.github_repo = click.prompt(
            "GitHub repo (e.g. username/openclaw-backups)",
            default=config.github_repo or "",
        ).strip()

    click.echo("\n-- Snapshot options --")
    config.include_sessions = click.confirm(
        "Include agent session history? (~69MB per agent, off by default)", default=False
    )
    config.include_media = click.confirm(
        "Include media files? (can be large, off by default)", default=False
    )

    click.echo("\n-- Schedule --")
    if click.confirm("Enable automatic backups?", default=True):
        freq = click.prompt(
            "Backup frequency (e.g. 6h, 12h, 24h, 1d)",
            default="6h",
        )
        try:
            parse_frequency(freq)
            config.schedule.enabled = True
            config.schedule.frequency = freq
        except ValueError as e:
            click.echo(click.style(f"  Invalid frequency: {e}. Skipping schedule.", fg="yellow"))
            config.schedule.enabled = False

    return config


def _show_manifest_preview(config: Config) -> int:
    """Print a grouped summary of files that would be snapshotted. Returns file count."""
    from .snapshot import _collect_files
    openclaw_dir = Path(config.openclaw_dir)
    if not openclaw_dir.exists():
        click.echo(click.style(f"  Directory not found: {openclaw_dir}", fg="yellow"))
        return 0

    files = _collect_files(openclaw_dir, config.include_sessions, config.include_media)

    # Group by top-level directory for a compact preview
    top_counts: dict[str, int] = {}
    for f in files:
        rel = f.relative_to(openclaw_dir)
        top = rel.parts[0] if len(rel.parts) > 1 else str(rel)
        top_counts[top] = top_counts.get(top, 0) + 1

    click.echo(f"\n  {'DIRECTORY':<40}  FILES")
    click.echo(f"  {'-'*40}  -----")
    for top, count in sorted(top_counts.items()):
        click.echo(f"  {top:<40}  {count}")
    click.echo(f"  {'-'*40}  -----")
    click.echo(f"  {'TOTAL':<40}  {len(files)}")

    return len(files)


# ── backup ────────────────────────────────────────────────────────────────────

@cli.command()
@click.option("--trigger", default="manual", help="Trigger type (manual, scheduled).")
@click.option("--include-sessions", is_flag=True, default=None, help="Include session history.")
@click.option("--include-media", is_flag=True, default=None, help="Include media files.")
@click.option("--dry-run", is_flag=True, help="Show what would be snapshotted without pushing.")
def backup(trigger: str, include_sessions: Optional[bool], include_media: Optional[bool], dry_run: bool):
    """Create a manual snapshot and push to Gitea."""
    config = _require_config()

    # Override config with CLI flags if provided
    if include_sessions is not None:
        config.include_sessions = include_sessions
    if include_media is not None:
        config.include_media = include_media

    click.echo(f"Creating snapshot of {config.openclaw_dir}...")

    with tempfile.TemporaryDirectory(prefix="declawrean_") as tmp:
        tmp_path = Path(tmp)
        try:
            archive_path, metadata = create_snapshot(config, trigger=trigger, staging_dir=tmp_path)
        except FileNotFoundError as e:
            _die(str(e))
        except Exception as e:
            _die(f"Snapshot failed: {e}")

        click.echo(f"  {metadata['file_count']} files archived")
        click.echo(f"  Archive size: {_fmt_size(archive_path.stat().st_size)}")
        click.echo(f"  Hash: {metadata['snapshot_hash'][:12]}...")

        if dry_run:
            click.echo(click.style("\nDry run — snapshot NOT pushed to Gitea.", fg="yellow"))
            click.echo(f"Tag would be: {metadata['tag']}")
            return

        # Push to Gitea (primary)
        click.echo("\nPushing to Gitea...")
        try:
            backend = _make_backend(config)
            tag = backend.push_snapshot(archive_path, metadata)
        except GiteaError as e:
            _die(f"Push failed: {e}")

        click.echo(click.style(f"  ✓ Snapshot pushed: {tag}", fg="green"))

        # Mirror to GitHub (secondary — non-fatal if it fails)
        if config.github_pat and config.github_repo:
            click.echo("\nMirroring to GitHub...")
            try:
                from .storage.github import GitHubBackend
                gh = GitHubBackend(pat=config.github_pat, repo=config.github_repo)
                metadata_path = archive_path.parent / (
                    archive_path.stem.replace("snapshot_", "declawrean_") + "_meta.json"
                )
                # Write metadata JSON for upload
                import json as _json
                metadata_path.write_text(_json.dumps(metadata, indent=2))
                release_url = gh.push_snapshot(
                    tag=tag,
                    archive_path=archive_path,
                    metadata_path=metadata_path,
                    release_name=f"Snapshot {tag.split('/')[-1].replace('_', ' ')} [mirror]",
                )
                click.echo(click.style(f"  ✓ Mirrored to GitHub: {release_url}", fg="green"))
            except Exception as gh_err:
                click.echo(click.style(
                    f"  ⚠ GitHub mirror failed (non-fatal): {gh_err}", fg="yellow"
                ))


# ── restore ───────────────────────────────────────────────────────────────────

@cli.command()
@click.argument("tag", required=False)
@click.option("--dry-run", is_flag=True, help="Show what would be restored without writing.")
@click.option("--skip-pre-backup", is_flag=True, help="Skip pre-restore safety snapshot.")
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt.")
def restore(tag: Optional[str], dry_run: bool, skip_pre_backup: bool, yes: bool):
    """Restore OpenClaw config from a snapshot. Use 'declawrean list' to see available tags."""
    config = _require_config()

    if not tag:
        # Show list and ask user to pick
        snapshots = list_snapshots(config, limit=10)
        if not snapshots:
            _die("No snapshots found.")
        click.echo("Available snapshots:")
        for i, s in enumerate(snapshots):
            ts = s.get("timestamp", "")[:19].replace("T", " ")
            trigger = s.get("trigger", "?")
            click.echo(f"  [{i}] {s['tag']}  ({ts}, {trigger})")
        choice = click.prompt("Enter tag or index", default="0")
        try:
            idx = int(choice)
            tag = snapshots[idx]["tag"]
        except (ValueError, IndexError):
            tag = choice

    if dry_run:
        click.echo(f"Dry run — showing what would be restored from: {tag}")
    else:
        click.echo(f"Restoring from: {tag}")
        if not skip_pre_backup:
            click.echo("  (A pre-restore safety snapshot will be created first)")
        if not yes and not click.confirm("Proceed with restore?"):
            click.echo("Aborted.")
            return

    try:
        result = restore_snapshot(
            config,
            tag=tag,
            dry_run=dry_run,
            skip_pre_backup=skip_pre_backup,
        )
    except Exception as e:
        _die(f"Restore failed: {e}")

    if dry_run:
        click.echo(click.style(
            f"\nDry run complete: {result['files_restored']} files would be restored, "
            f"{result['files_skipped']} unchanged.",
            fg="yellow",
        ))
        return

    click.echo(click.style(
        f"\n✓ Restore complete: {result['files_restored']} files restored.",
        fg="green",
    ))
    if result.get("pre_backup_tag"):
        click.echo(f"  Safety backup: {result['pre_backup_tag']}")
    if result.get("openclaw_json_restored"):
        click.echo(click.style(
            "\n  openclaw.json was restored — restart OpenClaw gateway for changes to take effect.",
            fg="yellow",
        ))


# ── list ──────────────────────────────────────────────────────────────────────

@cli.command("list")
@click.option("--limit", default=20, help="Max snapshots to show.")
@click.option("--json", "as_json", is_flag=True, help="Output as JSON.")
def list_cmd(limit: int, as_json: bool):
    """Show available snapshots."""
    config = _require_config()

    try:
        snapshots = list_snapshots(config, limit=limit)
    except GiteaError as e:
        _die(f"Could not fetch snapshots: {e}")

    if not snapshots:
        click.echo("No snapshots found.")
        return

    if as_json:
        click.echo(json.dumps(snapshots, indent=2))
        return

    click.echo(f"{'TAG':<40}  {'TIMESTAMP':<20}  {'TRIGGER':<12}  {'FILES':<8}  HOST")
    click.echo("-" * 100)
    for s in snapshots:
        ts = s.get("timestamp", "")[:19].replace("T", " ")
        click.echo(
            f"{s['tag']:<40}  {ts:<20}  "
            f"{s.get('trigger','?'):<12}  "
            f"{str(s.get('file_count','?')):<8}  "
            f"{s.get('host','?')}"
        )


# ── schedule ──────────────────────────────────────────────────────────────────

@cli.group()
def schedule():
    """Manage automated backup schedule."""


@schedule.command("set")
@click.argument("frequency")
def schedule_set_cmd(frequency: str):
    """
    Set backup frequency.

    FREQUENCY formats: 1h, 6h, 12h, 24h, 1d, 7d, 1w
    """
    config = _require_config()
    try:
        cron_expr = schedule_set(config, frequency)
    except ValueError as e:
        _die(str(e))
    except Exception as e:
        _die(f"Failed to set schedule: {e}")

    click.echo(click.style(
        f"✓ Schedule set: every {frequency} (cron: {cron_expr})",
        fg="green",
    ))


@schedule.command("disable")
def schedule_disable_cmd():
    """Disable automated backups."""
    config = _require_config()
    schedule_disable(config)
    click.echo(click.style("✓ Scheduled backups disabled.", fg="yellow"))


# ── status ────────────────────────────────────────────────────────────────────

@cli.command()
def status():
    """Show backup status: last snapshot, schedule, storage."""
    config = _require_config()

    click.echo("DeClawrean Status")
    click.echo("=" * 40)

    # Schedule
    sched = get_schedule_status(config)
    if sched["enabled"]:
        cron_str = sched["cron_expr"] or "unknown"
        in_crontab = " (active in crontab)" if sched["in_crontab"] else " (missing from crontab!)"
        click.echo(f"Schedule: every {sched['frequency']} [{cron_str}]{in_crontab}")
    else:
        click.echo("Schedule: disabled")

    # Last snapshot from Gitea
    click.echo("\nFetching latest snapshot info...")
    try:
        snapshots = list_snapshots(config, limit=1)
        if snapshots:
            latest = snapshots[0]
            ts = latest.get("timestamp", "")[:19].replace("T", " ")
            click.echo(f"Last backup: {latest['tag']}")
            click.echo(f"  Timestamp: {ts}")
            click.echo(f"  Trigger:   {latest.get('trigger', '?')}")
            click.echo(f"  Host:      {latest.get('host', '?')}")
            click.echo(f"  Files:     {latest.get('file_count', '?')}")
            click.echo(f"  Hash:      {latest.get('snapshot_hash', '')[:12]}...")
        else:
            click.echo("Last backup: none")
    except GiteaError as e:
        click.echo(click.style(f"Last backup: (could not fetch — {e})", fg="yellow"))

    # Gitea info
    click.echo(f"\nGitea:  {config.gitea.url}")
    click.echo(f"Repo:   {config.gitea.username}/{config.gitea.repo}")
    if config.github_pat and config.github_repo:
        click.echo(f"GitHub: https://github.com/{config.github_repo} (mirror ✓)")
    else:
        click.echo("GitHub: not configured")
    click.echo(f"Config: {CONFIG_FILE}")


# ── helpers ───────────────────────────────────────────────────────────────────

def _require_config() -> Config:
    """Load config or exit with a helpful message."""
    if not config_exists():
        click.echo(
            click.style(
                "No config found. Run `declawrean init` to set up DeClawrean.",
                fg="red",
            )
        )
        sys.exit(1)
    return load_config()


def _make_backend(config: Config) -> GiteaBackend:
    g = config.gitea
    return GiteaBackend(url=g.url, username=g.username, token=g.token, repo=g.repo)


def _die(msg: str) -> None:
    click.echo(click.style(f"Error: {msg}", fg="red"), err=True)
    sys.exit(1)


def _fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"



# ── watch ────────────────────────────────────────────────────────────────────

@cli.command()
@click.option("--interval", default=30, help="Poll interval in seconds (default: 30).")
def watch(interval: int):
    """Monitor openclaw.json for changes and trigger backups automatically.

    Polls the config file hash every INTERVAL seconds. When a change is
    detected, creates a snapshot with trigger 'config-change'. Also detects
    OpenClaw version updates and labels those 'version-update-X.Y.Z'.

    Runs until Ctrl-C or SIGTERM. Suitable for systemd or background use.
    """
    import logging
    from .watcher import watch as run_watch

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    config = _require_config()
    click.echo(f"Watching {config.openclaw_dir}/openclaw.json (poll every {interval}s)")
    click.echo("Press Ctrl-C to stop.")
    run_watch(poll_interval=interval, openclaw_dir=config.openclaw_dir)


# ── hook ─────────────────────────────────────────────────────────────────────

@cli.group()
def hook():
    """Lifecycle hooks for OpenClaw integration."""


@hook.command("pre-save")
@click.option("--trigger", default="pre-save", help="Trigger label for metadata.")
@click.option("--force", is_flag=True, help="Skip debounce check.")
def hook_pre_save(trigger: str, force: bool):
    """Trigger a pre-save snapshot before config changes.

    Called by Mission Control before config.patch/config.set/config.apply
    RPC calls to the OpenClaw gateway. Debounced to at most one snapshot
    per 5 minutes unless --force is used.

    Exit codes: 0 = snapshot taken, 1 = debounced/skipped, 2 = error.
    """
    from .hooks import pre_config_change

    tag = pre_config_change(trigger=trigger, force=force)
    if tag:
        click.echo(click.style(f"✓ Pre-save snapshot: {tag}", fg="green"))
        sys.exit(0)
    else:
        click.echo("Skipped (debounced or no config found).")
        sys.exit(1)


@hook.command("version-check")
def hook_version_check():
    """Check for OpenClaw version changes and snapshot if detected.

    Exit codes: 0 = version changed and snapshot taken, 1 = no change.
    """
    from .hooks import on_version_change

    tag = on_version_change()
    if tag:
        click.echo(click.style(f"✓ Version change snapshot: {tag}", fg="green"))
        sys.exit(0)
    else:
        click.echo("No version change detected.")
        sys.exit(1)


if __name__ == "__main__":
    cli()
