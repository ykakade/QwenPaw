# -*- coding: utf-8 -*-
"""Maintenance commands for files written by the unified browser."""

from __future__ import annotations

from pathlib import Path

import click


def _agent_directories(agent_id: str | None) -> list[Path]:
    """Return the default screenshot directories of the local agents."""
    from ..config.config import load_agent_config
    from ..config.utils import load_config
    from ..services.project_directory import (
        agent_project_dirs_from_config,
        resolve_effective_project_dirs,
    )

    profiles = load_config().agents.profiles
    if agent_id is not None and agent_id not in profiles:
        raise click.ClickException(f"Unknown agent: {agent_id}")
    found: list[Path] = []
    for name in [agent_id] if agent_id is not None else list(profiles):
        workspace = Path(profiles[name].workspace_dir).expanduser()
        found.append(workspace)
        try:
            # Screenshots go to the primary project directory only.
            project = resolve_effective_project_dirs(
                workspace,
                agent_project_dirs=agent_project_dirs_from_config(
                    load_agent_config(name),
                ),
            ).primary_path
        except Exception as exc:
            click.echo(
                f"Skipping the project directory of {name}: {exc}",
                err=True,
            )
            continue
        found.append(project)
    return found


def _existing_directories(candidates: list[Path]) -> list[Path]:
    """Resolve directories and drop missing and repeated ones."""
    resolved = (path.resolve() for path in candidates if path.is_dir())
    return list(dict.fromkeys(resolved))


@click.group("browser")
def browser_group() -> None:
    """Maintain files written by the browser tool."""


@browser_group.command("prune-screenshots")
@click.option(
    "--older-than",
    "days",
    type=click.FloatRange(min=0, min_open=True),
    help="Remove screenshots older than this many days.",
)
@click.option(
    "--keep",
    type=click.IntRange(min=1),
    help="Keep only this many of the newest screenshots per directory.",
)
@click.option(
    "--agent-id",
    help="Only this agent; the default is every local agent.",
)
@click.option(
    "--dir",
    "directories",
    multiple=True,
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Use this directory instead of the agents' own. Repeatable.",
)
@click.option(
    "--dry-run/--apply",
    default=True,
    help="Preview (default) or delete the files.",
)
def prune_screenshots_cmd(
    days: float | None,
    keep: int | None,
    agent_id: str | None,
    directories: tuple[Path, ...],
    dry_run: bool,
) -> None:
    """Remove old browser screenshots.

    Without --older-than or --keep, the limits come from the browser section
    of config.json.
    """
    from ..browser.screenshot_retention import (
        list_screenshots,
        remove_screenshots,
        select_expired,
    )
    from ..config.utils import load_config

    if directories and agent_id is not None:
        raise click.UsageError("--dir and --agent-id cannot be combined")
    if days is None and keep is None:
        config = load_config().browser
        days = config.screenshot_retention_days
        keep = config.screenshot_max_count
    if not days and not keep:
        raise click.UsageError(
            "Pass --older-than or --keep, or set "
            "browser.screenshot_retention_days or "
            "browser.screenshot_max_count",
        )

    count = size = 0
    errors: list[str] = []
    for directory in _existing_directories(
        list(directories) or _agent_directories(agent_id),
    ):
        try:
            shots = select_expired(
                list_screenshots(directory),
                retention_days=days or 0,
                max_count=keep or 0,
            )
        except OSError as exc:
            errors.append(f"{directory}: {exc}")
            continue
        if not dry_run:
            result = remove_screenshots(shots)
            shots = result.removed
            errors.extend(result.errors)
        for shot in shots:
            click.echo(str(shot.path))
        count += len(shots)
        size += sum(shot.size for shot in shots)

    total = f"{count} screenshot(s), {size / (1024 * 1024):.1f} MiB"
    if dry_run:
        click.echo(f"Dry run: {total} to remove. Rerun with --apply.")
    else:
        click.echo(f"Removed {total}.")
    for error in errors:
        click.echo(f"Error: {error}", err=True)
    if errors:
        raise SystemExit(1)
