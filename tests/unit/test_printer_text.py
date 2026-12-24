"""Text from the printer is shown as it is: no markup, no terminal control codes."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.unit.fake_moonraker import FakeMoonraker, RefusedError
from tests.unit.test_command_results import run

SHOWN = "a [/b] [red]c :x:"
SENT = SHOWN + "\x1b[2J"  # clears the screen


@pytest.fixture(autouse=True)
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("COLUMNS", "200")
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    yield fake
    fake.stop()


STATUS = {"print_stats": {"filename": SENT, "state": SENT, "message": SENT}}
JOB = {"filename": SENT, "status": SENT, "job_id": "1", "metadata": {"slicer": SENT}}
UPDATE = {"version": SENT, "remote_version": SENT}
SERVICE = {"service_state": {SENT: {"active_state": SENT, "sub_state": SENT}}}

CASES: list[tuple[str, dict[str, Any]]] = [
    ("server config", {"GET /server/config": {"config": {SENT: {SENT: SENT}}}}),
    ("server info", {"GET /server/info": {"klippy_state": SENT, "failed_components": [SENT]}}),
    ("server logs", {"GET /server/gcode_store": {"gcode_store": [{"message": SENT, "time": 1}]}}),
    (
        "server announcements",
        {"GET /server/announcements/list": {"entries": [{"title": SENT, "description": SENT}]}},
    ),
    ("files list", {"GET /server/files/list": [{"path": SENT, "size": 1, "modified": 1}]}),
    ("files info a", {"GET /server/files/metadata": {"filename": SENT, "slicer": SENT}}),
    ("history list", {"GET /server/history/list": {"count": 1, "jobs": [JOB]}}),
    ("history show 1", {"GET /server/history/job": {"job": JOB}}),
    (
        "queue status",
        {"GET /server/job_queue/status": {"queue_state": SENT, "queued_jobs": [JOB]}},
    ),
    ("printer info", {"GET /printer/info": {"state_message": SENT}}),
    ("printer objects", {"GET /printer/objects/list": {"objects": [SENT]}}),
    ("printer query a", {"POST /printer/objects/query": {"status": {SENT: {SENT: SENT}}}}),
    ("printer gcode-help", {"GET /printer/gcode/help": {SENT: SENT}}),
    ("printer endstops", {"GET /printer/query_endstops/status": {SENT: SENT}}),
    (
        "printer status",
        {
            "GET /printer/info": {"state": SENT, "state_message": SENT, "hostname": SENT},
            "GET /server/info": {"klippy_state": SENT},
            "POST /printer/objects/query": {"status": STATUS},
        },
    ),
    ("print progress", {"POST /printer/objects/query": {"status": STATUS}}),
    ("update status", {"GET /machine/update/status": {"version_info": {SENT: UPDATE}}}),
    ("power list", {"GET /machine/device_power/devices": {"devices": [{"device": SENT}]}}),
    ("power status a", {"GET /machine/device_power/device": {SENT: SENT}}),
    ("system services", {"GET /machine/system_info": {"system_info": SERVICE}}),
    ("system info", {"GET /machine/system_info": {"system_info": {"cpu_info": {"model": SENT}}}}),
    ("auth whoami", {"GET /access/user": {"username": SENT}}),
    ("auth info", {"GET /access/info": {"default_source": SENT}}),
]


@pytest.mark.parametrize(("command", "results"), CASES, ids=[command for command, _ in CASES])
def test_shown_as_it_is(server: FakeMoonraker, command: str, results: dict[str, Any]) -> None:
    server.results.update(results)
    result = run(server, *command.split())
    assert result.exit_code == 0, repr(result.exception)
    assert SHOWN in result.stdout
    assert "\x1b" not in result.stdout


def test_error_message(server: FakeMoonraker) -> None:
    server.results["GET /printer/info"] = RefusedError(400, SENT)
    result = run(server, "printer", "info")
    assert result.exit_code == 1
    assert SHOWN in result.stderr
    assert "\x1b" not in result.stderr


@pytest.mark.parametrize(
    ("command", "key"),
    [
        (
            ["files", "delete", "part[/b].gcode", "--yes"],
            "DELETE /server/files/gcodes/part[/b].gcode",
        ),
        (["files", "mkdir", "gcodes/[/b]"], "POST /server/files/directory"),
    ],
)
def test_names_given_by_the_user(server: FakeMoonraker, command: list[str], key: str) -> None:
    server.results[key] = {}
    server.results["DELETE /server/files/gcodes/part%5B/b%5D.gcode"] = {}
    result = run(server, *command)
    assert result.exit_code == 0, repr(result.exception)
    assert "[/b]" in result.stdout
