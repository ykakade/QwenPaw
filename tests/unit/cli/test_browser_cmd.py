# -*- coding: utf-8 -*-
"""Tests for ``qwenpaw browser prune-screenshots``."""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from qwenpaw.browser import screenshot_retention as retention
from qwenpaw.cli.browser_cmd import browser_group
from qwenpaw.cli.main import cli
from qwenpaw.config import config as config_module
from qwenpaw.config import utils as config_utils
from qwenpaw.config.config import BrowserConfig


def _shot(directory: Path, index: int, days: float) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"browser_screenshot_{index:08x}.png"
    path.write_bytes(b"png")
    stamp = time.time() - days * retention.SECONDS_PER_DAY
    os.utime(path, (stamp, stamp))
    return path


def _run(*args: str):
    return CliRunner().invoke(browser_group, ["prune-screenshots", *args])


@pytest.fixture(name="config")
def _config(tmp_path, monkeypatch):
    """Two agents; ``coder`` also has a default project directory."""
    config = SimpleNamespace(
        browser=BrowserConfig(),
        agents=SimpleNamespace(
            profiles={
                name: SimpleNamespace(workspace_dir=str(tmp_path / name))
                for name in ("default", "coder")
            },
        ),
    )
    project = tmp_path / "project"
    project.mkdir()
    agents = {
        "default": SimpleNamespace(project_dirs=[], project_dir=None),
        "coder": SimpleNamespace(
            project_dirs=[{"path": str(project)}],
            project_dir=None,
        ),
    }
    monkeypatch.setattr(config_utils, "load_config", lambda: config)
    monkeypatch.setattr(config_module, "load_agent_config", agents.__getitem__)
    return config


def test_command_is_registered():
    result = CliRunner().invoke(cli, ["browser", "--help"])
    assert result.exit_code == 0, result.output
    assert "prune-screenshots" in result.output


def test_preview_is_the_default(tmp_path):
    old = _shot(tmp_path, 1, 8)
    result = _run("--dir", str(tmp_path), "--older-than", "7")
    assert result.exit_code == 0, result.output
    assert old.name in result.output and "Dry run: 1" in result.output
    assert old.exists()


def test_apply_removes_only_selected(tmp_path):
    shots = [_shot(tmp_path, i, i) for i in range(1, 4)]
    result = _run("--dir", str(tmp_path), "--keep", "2", "--apply")
    assert result.exit_code == 0, result.output
    assert "Removed 1 screenshot(s)" in result.output
    assert [shot.exists() for shot in shots] == [True, True, False]


@pytest.mark.usefixtures("config")
def test_covers_every_workspace_and_default_project(tmp_path):
    shots = [
        _shot(tmp_path / name, 1, 8)
        for name in ("default", "coder", "project")
    ]
    result = _run("--older-than", "7", "--apply")
    assert result.exit_code == 0, result.output
    assert not any(shot.exists() for shot in shots)


@pytest.mark.usefixtures("config")
def test_agent_id_limits_the_scope(tmp_path):
    other = _shot(tmp_path / "default", 1, 8)
    project = _shot(tmp_path / "project", 1, 8)
    result = _run("--agent-id", "coder", "--older-than", "7", "--apply")
    assert result.exit_code == 0, result.output
    assert other.exists() and not project.exists()

    unknown = _run("--agent-id", "nobody", "--older-than", "7")
    assert unknown.exit_code == 1 and "Unknown agent" in unknown.output


def test_limits_default_to_the_config(tmp_path, config):
    old = _shot(tmp_path / "default", 1, 8)
    unset = _run("--apply")
    assert unset.exit_code == 2 and "--older-than" in unset.output
    assert old.exists()

    config.browser = BrowserConfig(screenshot_retention_days=7)
    result = _run("--apply")
    assert result.exit_code == 0, result.output
    assert not old.exists()


def test_failed_removal_exits_nonzero(tmp_path, monkeypatch):
    _shot(tmp_path, 1, 8)

    def denied(self, *_args, **_kwargs):
        raise PermissionError(f"{self.name} is in use")

    monkeypatch.setattr(Path, "unlink", denied)
    result = _run("--dir", str(tmp_path), "--older-than", "7", "--apply")
    assert result.exit_code == 1
    assert "is in use" in result.output and "Removed 0" in result.output


def test_dir_and_agent_id_conflict(tmp_path):
    result = _run("--dir", str(tmp_path), "--agent-id", "a", "--keep", "1")
    assert result.exit_code == 2 and "cannot be combined" in result.output
