"""The commands that asked before 0.3.0. Scripts can pipe the answer to these."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.unit.fake_moonraker import FakeMoonraker, RefusedError
from tests.unit.test_command_results import run

# Command, the request that carries it out, and a part of the question.
COMMANDS = [
    (["files", "delete", "a.gcode"], "DELETE /server/files/gcodes/a.gcode", "'a.gcode'"),
    (["files", "rmdir", "gcodes/old"], "DELETE /server/files/directory", "'gcodes/old'"),
    (["history", "reset-totals"], "POST /server/history/reset_totals", "totals"),
    (["power", "on", "lamp"], "POST /machine/device_power/device", "'lamp'"),
    (["power", "off", "lamp"], "POST /machine/device_power/device", "'lamp'"),
    (["print", "cancel"], "POST /printer/print/cancel", "Cancel"),
    (["system", "shutdown"], "POST /machine/shutdown", "shut down"),
    (["system", "reboot"], "POST /machine/reboot", "reboot"),
]
all_commands = pytest.mark.parametrize(
    ("args", "request_line", "question"),
    COMMANDS,
    ids=[" ".join(args[:2]) for args, *_ in COMMANDS],
)
json_modes = pytest.mark.parametrize("json_flag", [[], ["--json"]], ids=["text", "json"])


@pytest.fixture(autouse=True)
def no_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MOONRAKER_URL", raising=False)
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    for _, request_line, _ in COMMANDS:
        fake.results[request_line] = {"lamp": "on"}
    fake.results["POST /printer/objects/query"] = {"status": {}}
    yield fake
    fake.stop()


def sent(server: FakeMoonraker) -> list[str]:
    return [line.split("?")[0] for line, _ in server.requests]


@all_commands
@json_modes
def test_no_answer(
    server: FakeMoonraker, args: list[str], request_line: str, question: str, json_flag: list[str]
) -> None:
    """For example from cron, or with </dev/null."""
    result = run(server, *json_flag, *args)
    assert result.exit_code == 2
    assert result.stdout == ""
    assert sent(server) == []
    assert "--yes" in result.stderr
    if json_flag:
        error = json.loads(result.stderr)
        assert error["code"] == 2
        assert question in error["error"]


@all_commands
@json_modes
@pytest.mark.parametrize("answer", ["y\n", "Yes\r\n", "y"])
def test_piped_yes(
    server: FakeMoonraker,
    args: list[str],
    request_line: str,
    question: str,
    json_flag: list[str],
    answer: str,
) -> None:
    result = run(server, *json_flag, *args, input=answer)
    assert result.exit_code == 0, result.output
    assert sent(server) == [request_line]
    if json_flag:
        json.loads(result.stdout)
        assert result.stderr == ""
    else:
        assert question in result.stderr
        assert "[y/N]" not in result.stdout


@all_commands
@pytest.mark.parametrize("answer", ["n\n", "\n"])
def test_piped_no(
    server: FakeMoonraker, args: list[str], request_line: str, question: str, answer: str
) -> None:
    result = run(server, *args, input=answer)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert sent(server) == []


@all_commands
@json_modes
def test_on_a_terminal(
    server: FakeMoonraker,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    request_line: str,
    question: str,
    json_flag: list[str],
) -> None:
    monkeypatch.setattr("klipperctl.output.has_terminal", lambda: True)
    result = run(server, *json_flag, *args, input="y\n")
    assert result.exit_code == 0, result.output
    assert sent(server)[-1] == request_line
    assert question in result.stderr
    assert "[y/N]" not in result.stdout
    if json_flag:
        json.loads(result.stdout)


def test_dev_null(server: FakeMoonraker) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "klipperctl", "--url", server.url, "files", "delete", "x"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 2
    assert result.stdout == ""
    assert "--yes" in result.stderr
    assert server.requests == []


def test_cancel_names_the_print(server: FakeMoonraker, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("klipperctl.output.has_terminal", lambda: True)
    server.results["POST /printer/objects/query"] = {
        "status": {
            "print_stats": {"filename": "part.gcode", "state": "printing"},
            "virtual_sdcard": {"progress": 0.5},
        }
    }
    result = run(server, "print", "cancel", input="n\n")
    assert result.exit_code == 1
    assert "part.gcode" in result.stderr


def test_cancel_asks_when_the_progress_is_unknown(
    server: FakeMoonraker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Klipper can refuse the query. That must not keep anyone from cancelling."""
    monkeypatch.setattr("klipperctl.output.has_terminal", lambda: True)
    server.results["POST /printer/objects/query"] = RefusedError(400, "Klipper is confused")
    result = run(server, "print", "cancel", input="y\n")
    assert result.exit_code == 0
    assert "Cancel the current print?" in result.stderr
