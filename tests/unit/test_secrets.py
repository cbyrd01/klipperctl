"""Keys, tokens and passwords stay out of the output."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from klipperctl.config import load_config, save_config
from tests.unit.fake_moonraker import FakeMoonraker
from tests.unit.test_command_results import run

KEY = "0123456789abcdef0123456789abcdef"
MASK = "********"


@pytest.fixture(autouse=True)
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MOONRAKER_URL", raising=False)
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)
    save_config(
        {
            "default_printer": "voron",
            "api_key": KEY,
            "printers": {
                "voron": {"url": "http://voron", "api_key": KEY},
                "ender": {"url": "http://ender"},
            },
        }
    )


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    yield fake
    fake.stop()


@pytest.mark.parametrize("command", ["show", "printers"])
@pytest.mark.parametrize("json_flag", [[], ["--json"]])
def test_config_output_has_no_key(
    server: FakeMoonraker, command: str, json_flag: list[str]
) -> None:
    result = run(server, *json_flag, "config", command)
    assert result.exit_code == 0
    assert KEY[:4] not in result.output


def test_config_json_says_which_printers_have_a_key(server: FakeMoonraker) -> None:
    shown = json.loads(run(server, "--json", "config", "show").stdout)
    assert shown["printers"] == {
        "voron": {"url": "http://voron", "api_key": MASK},
        "ender": {"url": "http://ender"},
    }
    assert shown["default_printer"] == "voron"
    assert json.loads(run(server, "--json", "config", "printers").stdout) == shown["printers"]


def test_config_file_keeps_the_key(server: FakeMoonraker) -> None:
    run(server, "config", "show")
    run(server, "config", "use", "ender")
    assert load_config()["printers"]["voron"]["api_key"] == KEY


@pytest.mark.parametrize("json_flag", [[], ["--json"]])
def test_config_set_does_not_repeat_a_key(server: FakeMoonraker, json_flag: list[str]) -> None:
    result = run(server, *json_flag, "config", "set", "api_key", "feedbeef")
    assert "feedbeef" not in result.output
    assert load_config()["api_key"] == "feedbeef"
    assert "voron2" in run(server, *json_flag, "config", "set", "default_printer", "voron2").stdout


@pytest.mark.parametrize("json_flag", [[], ["--json"]])
def test_server_config(server: FakeMoonraker, json_flag: list[str]) -> None:
    sections = {
        "server": {"host": "0.0.0.0", "port": 7125},
        "authorization": {"enable_api_key": True},
        "mqtt": {"username": "me", "password": "hunter2", "password_file": "/home/pi/pw"},
        "power lamp": {"type": "homeassistant", "token": "{secrets.home.token}"},
        "power plug": {"type": "smartthings", "token": "hunter3"},
        "machine": {"sudo_password": "hunter4"},
        "ldap": {"bind_password": "hunter5"},
        "notifier phone": {"url": "tgram://hunter6/chat", "events": "*"},
        "update_manager x": {"password": None},
    }
    server.results["GET /server/config"] = {
        "config": sections,
        "orig": sections,
        "files": [{"filename": "moonraker.conf", "sections": list(sections)}],
    }
    result = run(server, *json_flag, "server", "config")
    assert result.exit_code == 0
    assert "hunter" not in result.output
    for visible in ("7125", "/home/pi/pw", "{secrets.home.token}", "me", MASK):
        assert visible in result.stdout
    if json_flag:
        shown = json.loads(result.stdout)
        assert shown["config"]["authorization"] == {"enable_api_key": True}
        assert shown["config"]["update_manager x"] == {"password": None}
        assert shown["files"][0]["sections"] == list(sections)


@pytest.mark.parametrize("json_flag", [[], ["--json"]])
def test_login_shows_no_token(server: FakeMoonraker, json_flag: list[str]) -> None:
    server.results["POST /access/login"] = {
        "username": "me",
        "token": "aaaa.bbbb.cccc",
        "refresh_token": "dddd.eeee.ffff",
        "action": "user_logged_in",
        "source": "moonraker",
    }
    result = run(server, *json_flag, "auth", "login", "--username", "me", "--password", "hunter2")
    assert result.exit_code == 0
    assert "aaaa" not in result.output
    assert "dddd" not in result.output
    if json_flag:
        assert json.loads(result.stdout) == {
            "username": "me",
            "action": "user_logged_in",
            "source": "moonraker",
            "stored": False,
        }
    else:
        assert "not stored" in " ".join(result.stdout.split())


def test_login_help_says_that_nothing_is_stored(server: FakeMoonraker) -> None:
    text = " ".join(run(server, "auth", "login", "--help").output.split())
    assert "Nothing is stored" in text
    assert "--api-key" in text


@pytest.mark.parametrize("json_flag", [[], ["--json"]])
def test_api_key_lookup_shows_the_key(server: FakeMoonraker, json_flag: list[str]) -> None:
    server.results["GET /access/api_key"] = KEY
    assert KEY in run(server, *json_flag, "auth", "api-key").stdout
