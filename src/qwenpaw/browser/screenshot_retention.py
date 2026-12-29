# -*- coding: utf-8 -*-
"""Find and remove old screenshots written by the unified browser.

Screenshots share a directory with the user's own files, so only regular
files with the exact name produced by ``screenshot_filename`` are ever
considered. Subdirectories and symlinks are left alone.
"""

from __future__ import annotations

import hashlib
import logging
import re
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

SECONDS_PER_DAY = 86400

# A running task can still need the path of a screenshot it just took, and
# other sessions may write to the same directory.
MIN_AGE_SECONDS = 600

_FILENAME = re.compile(r"browser_screenshot_[0-9a-f]{8}\.png")


@dataclass(frozen=True)
class Screenshot:
    """One persisted browser screenshot."""

    path: Path
    size: int
    mtime: float


@dataclass
class PruneResult:
    """Screenshots removed from a directory and those that failed."""

    removed: list[Screenshot] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def screenshot_filename(image: bytes) -> str:
    """Return the content-based file name for PNG bytes."""
    return f"browser_screenshot_{hashlib.sha256(image).hexdigest()[:8]}.png"


def list_screenshots(directory: Path) -> list[Screenshot]:
    """Return the browser screenshots directly in *directory*, newest first."""
    found = []
    for path in directory.iterdir():
        if not _FILENAME.fullmatch(path.name):
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(info.st_mode):
            found.append(Screenshot(path, info.st_size, info.st_mtime))
    found.sort(key=lambda shot: (shot.mtime, shot.path.name), reverse=True)
    return found


def select_expired(
    screenshots: list[Screenshot],
    *,
    retention_days: float = 0,
    max_count: int = 0,
    now: float | None = None,
) -> list[Screenshot]:
    """Select from a newest-first list; a limit of 0 is disabled."""
    now = time.time() if now is None else now
    expired = []
    for index, shot in enumerate(screenshots):
        age = now - shot.mtime
        if age < MIN_AGE_SECONDS:
            continue
        too_old = retention_days > 0 and age > retention_days * SECONDS_PER_DAY
        if too_old or 0 < max_count <= index:
            expired.append(shot)
    return expired


def remove_screenshots(screenshots: list[Screenshot]) -> PruneResult:
    """Delete the given screenshots, continuing past individual failures."""
    result = PruneResult()
    for shot in screenshots:
        try:
            shot.path.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            result.errors.append(f"{shot.path}: {exc}")
        else:
            result.removed.append(shot)
    return result


def prune_configured(directory: Path) -> None:
    """Apply the ``browser`` retention settings to *directory*.

    Never raises: cleanup must not fail the screenshot that triggered it.
    """
    from ..config.utils import load_config

    try:
        config = load_config().browser
        retention_days = config.screenshot_retention_days
        max_count = config.screenshot_max_count
        if not retention_days and not max_count:
            return
        result = remove_screenshots(
            select_expired(
                list_screenshots(directory),
                retention_days=retention_days,
                max_count=max_count,
            ),
        )
    except Exception:
        logger.warning(
            f"Browser screenshot cleanup failed in {directory}",
            exc_info=True,
        )
        return
    if result.removed:
        logger.info(
            f"Removed {len(result.removed)} old browser screenshot(s) "
            f"from {directory}",
        )
    for error in result.errors:
        logger.warning(f"Could not remove browser screenshot {error}")
