# -*- coding: utf-8 -*-
"""Retention limits for screenshots persisted by the unified browser."""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from qwenpaw.browser import screenshot_retention as retention
from qwenpaw.browser.control_link import cdp_verbs
from qwenpaw.config import utils as config_utils
from qwenpaw.config.config import BrowserConfig

DAY = retention.SECONDS_PER_DAY


def _shot(directory: Path, index: int, age: float) -> Path:
    path = directory / f"browser_screenshot_{index:08x}.png"
    path.write_bytes(b"png")
    stamp = time.time() - age
    os.utime(path, (stamp, stamp))
    return path


@pytest.fixture(name="capture")
def _capture(tmp_path, monkeypatch):
    """Persist one screenshot into tmp_path with the given settings."""

    async def capture(**settings) -> Path:
        config = SimpleNamespace(browser=BrowserConfig(**settings))
        monkeypatch.setattr(config_utils, "load_config", lambda: config)
        result = await cdp_verbs.persist_screenshot_async(b"new capture")
        return Path(result["path"])

    monkeypatch.setattr(cdp_verbs, "get_tool_base_dir", lambda: tmp_path)
    return capture


@pytest.mark.asyncio
async def test_screenshots_are_kept_by_default(tmp_path, capture):
    old = _shot(tmp_path, 1, 400 * DAY)
    new = await capture()
    assert old.exists() and new.exists()


@pytest.mark.asyncio
async def test_capture_removes_screenshots_past_retention(tmp_path, capture):
    expired = _shot(tmp_path, 1, 8 * DAY)
    recent = _shot(tmp_path, 2, 6 * DAY)
    new = await capture(screenshot_retention_days=7)
    assert not expired.exists()
    assert recent.exists() and new.exists()


@pytest.mark.asyncio
async def test_capture_enforces_max_count_newest_first(tmp_path, capture):
    shots = [_shot(tmp_path, i, i * DAY) for i in range(1, 5)]
    new = await capture(screenshot_max_count=3)
    assert new.exists()
    assert [shot.exists() for shot in shots] == [True, True, False, False]


@pytest.mark.asyncio
async def test_max_count_spares_recent_captures(tmp_path, capture):
    """A burst of captures stays readable by the task that took them."""
    recent = [_shot(tmp_path, i, i * 10) for i in range(1, 5)]
    old = _shot(tmp_path, 9, DAY)
    await capture(screenshot_max_count=1)
    assert all(shot.exists() for shot in recent)
    assert not old.exists()


@pytest.mark.asyncio
async def test_only_generated_screenshots_are_removed(tmp_path, capture):
    names = [
        "logo.png",
        "browser_screenshot_final.png",
        "browser_screenshot_00000001.png.bak",
        "my_browser_screenshot_00000001.png",
        "browser_screenshot_000000001.png",
    ]
    others = [tmp_path / name for name in names]
    nested = tmp_path / "docs"
    nested.mkdir()
    others.append(nested / "browser_screenshot_00000001.png")
    for path in others:
        path.write_bytes(b"user file")
        os.utime(path, (0, 0))
    folder = tmp_path / "browser_screenshot_00000002.png"
    folder.mkdir()
    os.utime(folder, (0, 0))

    await capture(screenshot_retention_days=1, screenshot_max_count=1)
    assert all(path.exists() for path in [*others, folder])


@pytest.mark.asyncio
async def test_symlinks_are_left_alone(tmp_path, capture):
    target = tmp_path / "original.png"
    target.write_bytes(b"user file")
    link = tmp_path / "browser_screenshot_00000001.png"
    try:
        link.symlink_to(target)
        os.utime(link, (0, 0), follow_symlinks=False)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not supported here")
    await capture(screenshot_retention_days=1)
    assert link.is_symlink() and target.exists()


@pytest.mark.asyncio
async def test_cleanup_failure_does_not_fail_the_capture(
    tmp_path,
    capture,
    monkeypatch,
):
    _shot(tmp_path, 1, 8 * DAY)

    def denied(_directory):
        raise PermissionError("denied")

    monkeypatch.setattr(retention, "list_screenshots", denied)
    new = await capture(screenshot_retention_days=7)
    assert new.read_bytes() == b"new capture"


def test_removal_continues_after_a_failure(tmp_path, monkeypatch):
    locked = _shot(tmp_path, 1, DAY)
    other = _shot(tmp_path, 2, 2 * DAY)
    unlink = Path.unlink

    def guarded(self, *args, **kwargs):
        if self == locked:
            raise PermissionError("in use")
        return unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", guarded)
    result = retention.remove_screenshots(retention.list_screenshots(tmp_path))
    assert [shot.path for shot in result.removed] == [other]
    assert len(result.errors) == 1 and "in use" in result.errors[0]


@pytest.mark.parametrize(
    "setting",
    ["screenshot_retention_days", "screenshot_max_count"],
)
def test_negative_limits_are_rejected(setting):
    with pytest.raises(ValidationError):
        BrowserConfig.model_validate({setting: -1})
