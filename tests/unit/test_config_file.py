"""The config file survives odd names, broken contents and a failed write."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner, Result

from klipperctl.cli import cli
from klipperctl.config import load_config, save_config


@pytest.fixture(autouse=True)
def config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MOONRAKER_URL", raising=False)
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)
    return tmp_path / "klipperctl" / "config.toml"


def run(*args: str) -> Result:
    return CliRunner().invoke(cli, list(args))


@pytest.mark.parametrize(
    "name", ["voron", "my printer", "voron.local", 'a "b"', "käse", "x]y", "", "tab\there"]
)
def test_any_printer_name(name: str) -> None:
    """A name with a space or a dot used to make every later command fail."""
    assert run("config", "add-printer", name, "http://a.test").exit_code == 0
    assert load_config() == {"default_printer": name, "printers": {name: {"url": "http://a.test"}}}


def test_control_characters_in_values() -> None:
    config = {"note": "line 1\nline 2\t\x1b\x7f\\"}
    save_config(config)
    assert load_config() == config


def test_broken_file_is_a_usage_error(config_path: Path) -> None:
    config_path.parent.mkdir()
    config_path.write_text("[printers.my printer]\n")
    result = run("config", "show")
    assert result.exit_code == 2
    assert str(config_path) in "".join(result.output.split())


def test_failed_write_keeps_the_old_file(config_path: Path) -> None:
    save_config({"a": 1})
    failure = patch("klipperctl.config._write_toml", side_effect=OSError("disk full"))
    with failure, pytest.raises(OSError, match="disk full"):
        save_config({"a": 2})
    assert load_config() == {"a": 1}
    assert os.listdir(config_path.parent) == ["config.toml"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_file_is_never_readable_by_others(config_path: Path) -> None:
    from klipperctl import config as module

    modes: list[int] = []
    write = module._write_toml

    def spy(f, data, prefix=""):  # type: ignore[no-untyped-def]
        modes.append(os.fstat(f.fileno()).st_mode & 0o777)
        write(f, data, prefix)

    old = os.umask(0o022)
    try:
        with patch("klipperctl.config._write_toml", spy):
            save_config({"a": 1})
    finally:
        os.umask(old)
    assert modes == [0o600]
    assert config_path.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges")
def test_symlink_stays_a_symlink(config_path: Path, tmp_path: Path) -> None:
    """The file can be a link into a dotfiles repository."""
    target = tmp_path / "dotfiles.toml"
    target.write_text("a = 1\n")
    config_path.parent.mkdir()
    config_path.symlink_to(target)
    save_config({"a": 2})
    assert config_path.is_symlink()
    assert "a = 2" in target.read_text()


def test_first_printer_is_reported_as_default() -> None:
    result = run("--json", "config", "add-printer", "voron", "http://a.test")
    assert json.loads(result.output)["default"] is True
    result = run("--json", "config", "add-printer", "ender", "http://b.test")
    assert json.loads(result.output)["default"] is False
    assert "Set as default" in run("config", "add-printer", "x", "http://c", "--default").output
