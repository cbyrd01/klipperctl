"""Moonraker keeps the last job in print_stats after it ends. Only its state says so."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.unit.fake_moonraker import FakeMoonraker, RefusedError
from tests.unit.test_command_results import needs_client_0_3, run

QUERY = "POST /printer/objects/query"
ENDED = ["complete", "cancelled", "error"]


@pytest.fixture(autouse=True)
def no_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MOONRAKER_URL", raising=False)
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)


def job(state: str, filename: str = "benchy.gcode", progress: float = 0.0) -> dict[str, Any]:
    return {
        "eventtime": 1101.5,
        "status": {
            "extruder": {"temperature": 24.8, "target": 0.0, "power": 0.0},
            "heater_bed": {"temperature": 24.1, "target": 0.0, "power": 0.0},
            "print_stats": {
                "filename": filename,
                "total_duration": 4901.2,
                "print_duration": 4823.7,
                "filament_used": 5210.4,
                "state": state,
                "message": "",
                "info": {"total_layer": None, "current_layer": None},
            },
            "virtual_sdcard": {
                "file_path": None,
                "progress": progress,
                "is_active": state == "printing",
                "file_position": 0,
                "file_size": 0,
            },
        },
    }


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    fake.results["GET /printer/info"] = {
        "state": "ready",
        "state_message": "Printer is ready",
        "hostname": "voron",
        "software_version": "v0.13.0-1",
    }
    fake.results["GET /server/info"] = {"klippy_connected": True, "klippy_state": "ready"}
    fake.results["POST /printer/print/cancel"] = "ok"
    yield fake
    fake.stop()


class TestStatus:
    @needs_client_0_3
    @pytest.mark.parametrize(
        ("state", "label"), [("printing", "Printing:"), ("paused", "Paused:")]
    )
    def test_current_print(self, server: FakeMoonraker, state: str, label: str) -> None:
        server.results[QUERY] = job(state, progress=0.456)
        lines = run(server, "printer", "status").stdout.splitlines()
        assert f"{label} benchy.gcode" in " ".join(" ".join(lines).split())
        assert "  Progress: 45.6%" in lines
        assert "  Duration: 1h 20m 23s" in lines
        assert "Last print" not in " ".join(lines)

    @needs_client_0_3
    @pytest.mark.parametrize("state", ENDED)
    def test_last_print(self, server: FakeMoonraker, state: str) -> None:
        server.results[QUERY] = job(state)
        result = run(server, "printer", "status")
        assert result.exit_code == 0
        assert f"  Last print: benchy.gcode ({state})" in result.stdout.splitlines()
        assert "  Duration:   1h 20m 23s" in result.stdout.splitlines()
        assert "Printing" not in result.stdout
        assert "Progress" not in result.stdout

    def test_selected_file(self, server: FakeMoonraker) -> None:
        """A file that is loaded but not started. Or a client that doesn't know the state."""
        server.results[QUERY] = job("standby")
        result = run(server, "printer", "status")
        assert "File:" in result.stdout
        assert "benchy.gcode" in result.stdout
        assert "Printing" not in result.stdout

    def test_no_print(self, server: FakeMoonraker) -> None:
        server.results[QUERY] = job("standby", filename="")
        result = run(server, "printer", "status")
        for word in ("Printing", "Last print", "File:", "Duration"):
            assert word not in result.stdout

    @needs_client_0_3
    def test_json_adds_the_state(self, server: FakeMoonraker) -> None:
        server.results[QUERY] = job("cancelled")
        data = json.loads(run(server, "--json", "printer", "status").stdout)
        assert data["print_state"] == "cancelled"
        assert data["state"] == "ready"
        assert set(data) == {
            "state",
            "state_message",
            "hostname",
            "software_version",
            "klippy_connected",
            "klippy_state",
            "filename",
            "progress",
            "print_duration",
            "temperatures",
            "print_state",
        }

    @needs_client_0_3
    def test_json_while_klipper_is_down(self, server: FakeMoonraker) -> None:
        server.results["GET /printer/info"] = {"state": "error", "state_message": "mcu"}
        server.results[QUERY] = RefusedError(503, "Klippy Host not connected")
        data = json.loads(run(server, "--json", "printer", "status").stdout)
        assert data["print_state"] is None


class TestCancelQuestion:
    @pytest.mark.parametrize("state", [*ENDED, "standby"])
    def test_does_not_name_a_print_that_ended(
        self, server: FakeMoonraker, monkeypatch: pytest.MonkeyPatch, state: str
    ) -> None:
        monkeypatch.setattr("klipperctl.output.has_terminal", lambda: True)
        server.results[QUERY] = job(state)
        result = run(server, "print", "cancel", input="n\n")
        assert "Cancel the current print?" in result.stderr
        assert "benchy" not in result.stderr

    @pytest.mark.parametrize("state", ["printing", "paused"])
    def test_names_the_current_print(
        self, server: FakeMoonraker, monkeypatch: pytest.MonkeyPatch, state: str
    ) -> None:
        monkeypatch.setattr("klipperctl.output.has_terminal", lambda: True)
        server.results[QUERY] = job(state, progress=0.456)
        result = run(server, "print", "cancel", input="n\n")
        assert "'benchy.gcode' at 45.6%" in result.stderr


@pytest.mark.parametrize("jobs", [31.0, 31, 0])
def test_total_jobs_is_a_whole_number(server: FakeMoonraker, jobs: float) -> None:
    """Moonraker reads its totals from REAL columns after a restart."""
    server.results["GET /server/history/totals"] = {
        "job_totals": {
            "total_jobs": jobs,
            "total_time": 118236.4,
            "total_print_time": 101011.9,
            "total_filament_used": 98231.7,
            "longest_job": 21032.5,
            "longest_print": 20011.3,
        },
        "auxiliary_totals": [],
    }
    lines = run(server, "history", "totals").stdout.splitlines()
    assert f"  Total Jobs:     {int(jobs)}" in lines
