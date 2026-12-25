"""Commands for optional parts of Moonraker, on a printer that doesn't use them."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from moonraker_client import MoonrakerClient

from tests.unit.fake_moonraker import FakeMoonraker, RefusedError
from tests.unit.test_command_results import run

INFO = "GET /server/info"
# What Moonraker answers for an endpoint that no component registered.
UNREGISTERED = RefusedError(
    404,
    "Not Found",
    "Traceback (most recent call last):\n\n"
    '  File "/home/pi/moonraker-env/lib/python3.11/site-packages/tornado/web.py", line 1848,'
    " in _execute\n    result = await result\n             ^^^^^^^^^^^^\n\n"
    '  File "/home/pi/moonraker/moonraker/components/application.py", line 1070, in prepare\n'
    "    raise tornado.web.HTTPError(404)\n\n"
    "tornado.web.HTTPError: HTTP 404: Not Found\n",
)
CORE = ["database", "file_manager", "authorization", "machine", "job_queue", "history", "webcam"]

COMMANDS = [
    (["power", "list"], "GET /machine/device_power/devices", "power"),
    (["power", "status", "--all"], "GET /machine/device_power/devices", "power"),
    (["power", "status", "lamp"], "GET /machine/device_power/device", "power"),
    (["power", "on", "lamp", "--yes"], "POST /machine/device_power/device", "power"),
    (["power", "off", "lamp", "--yes"], "POST /machine/device_power/device", "power"),
    (["update", "status"], "GET /machine/update/status", "update_manager"),
    (["update", "status", "--refresh"], "POST /machine/update/refresh", "update_manager"),
    (["update", "upgrade", "--yes"], "POST /machine/update/upgrade", "update_manager"),
    (
        ["update", "rollback", "klipper", "--yes"],
        "POST /machine/update/rollback",
        "update_manager",
    ),
    (["update", "recover", "klipper", "--yes"], "POST /machine/update/recover", "update_manager"),
]
all_commands = pytest.mark.parametrize(
    ("args", "request_line", "component"), COMMANDS, ids=[" ".join(args) for args, *_ in COMMANDS]
)


@pytest.fixture(autouse=True)
def no_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MOONRAKER_URL", raising=False)
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)


def info(*components: str, failed: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "klippy_connected": True,
        "klippy_state": "ready",
        "components": [*CORE, *components],
        "failed_components": list(failed),
        "registered_directories": ["config", "logs", "gcodes"],
        "warnings": [],
        "websocket_count": 1,
        "moonraker_version": "v0.11.0-11-gabcdef0",
        "missing_klippy_requirements": [],
        "api_version": [1, 5, 0],
        "api_version_string": "1.5.0",
    }


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    for _, request_line, _ in COMMANDS:
        fake.results[request_line] = UNREGISTERED
    fake.results[INFO] = info()
    yield fake
    fake.stop()


def text(value: str) -> str:
    return " ".join(value.split())


@all_commands
def test_names_the_component(
    server: FakeMoonraker, args: list[str], request_line: str, component: str
) -> None:
    result = run(server, *args)
    assert result.exit_code == 1
    assert f"Moonraker's {component} component isn't configured" in text(result.stderr)
    section = {"power": "a [power NAME]", "update_manager": "an [update_manager]"}[component]
    assert f"It needs {section} section in moonraker.conf." in text(result.stderr)
    assert "404" not in result.stderr
    assert [line.split("?")[0] for line, _ in server.requests] == [request_line, INFO]


def test_as_json(server: FakeMoonraker) -> None:
    result = run(server, "--json", "power", "list")
    assert result.exit_code == 1
    assert result.stdout == ""
    error = json.loads(result.stderr)
    assert error["code"] == 1
    assert "[power NAME]" in error["error"]


def test_component_that_failed_to_load(server: FakeMoonraker) -> None:
    server.results[INFO] = info(failed=("update_manager",))
    result = run(server, "update", "status")
    assert result.exit_code == 1
    assert "couldn't load its update_manager component" in text(result.stderr)
    assert "moonraker.log" in result.stderr


@pytest.mark.parametrize(
    "answer",
    [
        info("power", "update_manager"),
        {},
        {"components": None},
        "text",
        RefusedError(500, "Internal Server Error"),
        b"<html>proxy</html>",
    ],
    ids=["loaded", "empty", "null", "text", "error", "not JSON"],
)
@pytest.mark.parametrize("args", [["power", "list"], ["update", "status"]], ids=" ".join)
def test_other_causes_of_a_404(server: FakeMoonraker, args: list[str], answer: Any) -> None:
    server.results[INFO] = answer
    result = run(server, *args)
    assert result.exit_code == 1
    assert "404" in result.stderr
    assert "component" not in result.stderr


def test_unknown_updater(server: FakeMoonraker) -> None:
    server.results[INFO] = info("update_manager")
    server.results["POST /machine/update/rollback"] = RefusedError(404, "Updater x not available")
    result = run(server, "update", "rollback", "x", "--yes")
    assert result.exit_code == 1
    assert "Updater x not available" in text(result.stderr)


def test_other_errors_ask_nothing_more(server: FakeMoonraker) -> None:
    server.results["GET /machine/device_power/device"] = RefusedError(
        400, "No valid device named lamp"
    )
    result = run(server, "power", "status", "lamp")
    assert result.exit_code == 1
    assert "No valid device named lamp" in text(result.stderr)
    assert len(server.requests) == 1


def tui_lists() -> list[tuple[Callable[[Any], Any], str]]:
    pytest.importorskip("textual")
    from klipperctl.tui.screens import commands

    return [
        (commands._fetch_power_devices, "power"),
        (commands._fetch_update_components, "update_manager"),
    ]


def test_lists_in_the_tui(server: FakeMoonraker) -> None:
    for fetch, component in tui_lists():
        with MoonrakerClient(server.url) as client, pytest.raises(Exception) as caught:
            fetch(client)
        assert f"{component} component isn't configured" in str(caught.value)
