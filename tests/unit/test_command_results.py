"""Commands with the real client against a fake Moonraker: what is sent, shown and returned.

The answers have the shapes of Moonraker v0.11.0.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

import moonraker_client
import pytest
from click.testing import CliRunner, Result
from moonraker_client import JsonRpcError

from klipperctl.cli import cli
from tests.unit.fake_moonraker import FakeMoonraker, RefusedError

needs_client_0_3 = pytest.mark.skipif(
    moonraker_client.__version__ < "0.3", reason="fixed in moonraker-client 0.3.0"
)


@pytest.fixture(autouse=True)
def no_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MOONRAKER_URL", raising=False)
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    yield fake
    fake.stop()


def run(server: FakeMoonraker, *args: str, input: str | None = None) -> Result:
    # click 8.1 mixes stderr into stdout unless told otherwise. Later versions never do.
    separate = (
        {"mix_stderr": False} if "mix_stderr" in inspect.signature(CliRunner).parameters else {}
    )
    runner = CliRunner(**separate)  # type: ignore[arg-type]
    return runner.invoke(cli, ["--url", server.url, *args], input=input)


class TestPower:
    @needs_client_0_3
    @pytest.mark.parametrize("action", ["on", "off"])
    def test_set(self, server: FakeMoonraker, action: str) -> None:
        server.results["POST /machine/device_power/device"] = {"printer": action}
        result = run(server, "power", action, "printer", "--yes")
        assert result.exit_code == 0, result.output
        assert server.requests[0][1] == {"device": "printer", "action": action}

    @needs_client_0_3
    def test_shows_the_state_that_the_device_ended_up_in(self, server: FakeMoonraker) -> None:
        server.results["POST /machine/device_power/device"] = {"printer": "error"}
        assert "printer: error" in run(server, "power", "on", "printer", "--yes").stdout

    def test_status_of_one_device(self, server: FakeMoonraker) -> None:
        server.results["GET /machine/device_power/device"] = {"printer": "off"}
        assert "printer: off" in run(server, "power", "status", "printer").stdout


@needs_client_0_3
def test_login(server: FakeMoonraker) -> None:
    server.results["POST /access/login"] = {"username": "me", "token": "t" * 40}
    result = run(server, "auth", "login", "--username", "me", "--password", "secret")
    assert result.exit_code == 0
    assert server.requests[0][1] == {"username": "me", "password": "secret"}


def test_logs_rollover_of_all_applications(server: FakeMoonraker) -> None:
    server.results["POST /server/logs/rollover"] = {"rolled_over": ["moonraker"], "failed": {}}
    assert run(server, "server", "logs-rollover").exit_code == 0
    assert server.requests[0][1] in (None, {})


class TestTemperatures:
    def test_all(self, server: FakeMoonraker) -> None:
        sensors = {
            "extruder": {"temperature": 200.0, "target": 210.0, "power": 0.5},
            "heater_generic chamber": {"temperature": 45.0, "target": 50.0, "power": 0.2},
            "temperature_sensor mcu": {"temperature": 38.5},
        }
        server.results["GET /printer/objects/list"] = {"objects": [*sensors, "toolhead"]}
        server.results["POST /printer/objects/query"] = {"status": sensors}
        result = run(server, "--json", "printer", "temps", "--all")
        assert set(json.loads(result.stdout)) == set(sensors)
        assert set(server.requests[-1][1]["objects"]) == set(sensors)

    @needs_client_0_3
    @pytest.mark.parametrize("command", [["printer", "temps"], ["print", "progress"]])
    def test_unreachable_printer_is_an_error(
        self, server: FakeMoonraker, command: list[str]
    ) -> None:
        """An empty table or "No active print." would read as an idle printer."""
        server.stop()
        result = run(server, *command)
        assert result.exit_code == 2
        assert "Cannot connect" in result.stderr

    @needs_client_0_3
    def test_klipper_error(self, server: FakeMoonraker) -> None:
        server.results["POST /printer/objects/query"] = RefusedError(
            503, "Klippy Host not connected"
        )
        result = run(server, "print", "progress")
        assert result.exit_code == 1
        assert "Klippy Host not connected" in result.stderr


def test_watch_continues_after_a_lost_connection(server: FakeMoonraker) -> None:
    outcomes: list[Any] = [
        {"status": {"extruder": {"temperature": 21.0}}},
        RefusedError(503, "Klippy Host not connected"),
        {"status": {"extruder": {"temperature": 22.0}}},
    ]

    def next_outcome(_seconds: float) -> None:
        outcomes.pop(0)
        if not outcomes:
            raise KeyboardInterrupt
        server.results["POST /printer/objects/query"] = outcomes[0]

    server.results["POST /printer/objects/query"] = outcomes[0]
    with patch("klipperctl.output.time.sleep", next_outcome):
        result = run(server, "printer", "temps", "--watch")
    assert result.exit_code == 0
    assert "21.0" in result.stdout
    assert "22.0" in result.stdout
    assert "Klippy Host not connected" in result.stderr


class TestPeripherals:
    RESULTS: ClassVar[dict[str, Any]] = {
        "GET /machine/peripherals/usb": {
            "usb_devices": [{"device_num": 3, "description": "Logitech Webcam C270"}]
        },
        "GET /machine/peripherals/serial": {
            "serial_devices": [{"device_path": "/dev/ttyACM0", "driver_name": "cdc_acm"}]
        },
        "GET /machine/peripherals/video": {
            "v4l2_devices": [{"device_path": "/dev/video0", "camera_name": "unicam"}],
            "libcamera_devices": [{"libcamera_id": "/base/soc/i2c0mux", "model": "imx219"}],
        },
        "GET /machine/peripherals/canbus": {
            "can_uuids": [{"uuid": "11AABBCCDD", "application": "Klipper"}]
        },
    }

    def test_lists_every_type(self, server: FakeMoonraker) -> None:
        server.results.update(self.RESULTS)
        text = run(server, "system", "peripherals").stdout
        for expected in ("C270", "/dev/ttyACM0", "/dev/video0", "imx219", "11AABBCCDD"):
            assert expected in text

    def test_says_why_a_type_is_missing(self, server: FakeMoonraker) -> None:
        """Without a can0 interface the CAN query is an error. The other types still count."""
        server.results.update(self.RESULTS)
        server.results["GET /machine/peripherals/canbus"] = RefusedError(400, "No can0 interface")
        result = run(server, "system", "peripherals")
        assert result.exit_code == 0
        assert "C270" in result.stdout
        assert "No can0 interface" in result.stdout

    def test_error_for_the_requested_type(self, server: FakeMoonraker) -> None:
        server.results["GET /machine/peripherals/canbus"] = RefusedError(400, "No can0 interface")
        result = run(server, "system", "peripherals", "--type", "canbus")
        assert result.exit_code == 1
        assert "No can0 interface" in result.stderr

    def test_unreachable_printer(self, server: FakeMoonraker) -> None:
        server.stop()
        assert run(server, "system", "peripherals").exit_code == 2


def test_update_status_shows_pending_system_packages(server: FakeMoonraker) -> None:
    server.results["GET /machine/update/status"] = {
        "version_info": {"system": {"package_count": 4, "package_list": ["a", "b", "c", "d"]}}
    }
    text = run(server, "update", "status").stdout
    assert "4 packages" in text
    assert "up to date" not in text


def test_logs_watch_uses_the_clock_of_the_printer(server: FakeMoonraker) -> None:
    """A printer without a battery-backed clock can be hours behind."""
    hours_ago = time.time() - 7200
    first = {"message": "old line", "time": hours_ago, "type": "response"}
    second = {"message": "new line", "time": hours_ago + 1, "type": "response"}
    server.results["GET /server/gcode_store"] = {"gcode_store": [first]}

    def print_a_line(_seconds: float) -> None:
        if len(server.requests) > 1:
            raise KeyboardInterrupt
        server.results["GET /server/gcode_store"] = {"gcode_store": [first, second]}

    with patch("klipperctl.commands.server.time.sleep", print_a_line):
        text = run(server, "server", "logs", "--watch").stdout
    assert text.count("old line") == 1
    assert text.count("new line") == 1


class TestTransfers:
    @pytest.mark.parametrize(
        ("answer", "expected"),
        [
            ({"print_started": True, "print_queued": False}, "Print started."),
            ({"print_started": False, "print_queued": True}, "Print queued."),
        ],
    )
    def test_upload_and_print(
        self, server: FakeMoonraker, tmp_path: Path, answer: dict[str, bool], expected: str
    ) -> None:
        gcode = tmp_path / "a.gcode"
        gcode.write_text("G28\n")
        server.results["POST /server/files/upload"] = {"item": {"path": "a.gcode"}, **answer}
        assert expected in run(server, "files", "upload", str(gcode), "--print").stdout

    def test_download_to_stdout_is_the_file(self, server: FakeMoonraker) -> None:
        content = b"G28\nG1 X10\n\xff"
        server.results["GET /server/files/gcodes/a.gcode"] = content
        assert run(server, "files", "download", "a.gcode").stdout_bytes == content


def test_timeout_does_not_invite_a_second_attempt(server: FakeMoonraker) -> None:
    from moonraker_client.exceptions import MoonrakerTimeoutError

    with patch(
        "moonraker_client.MoonrakerClient._request", side_effect=MoonrakerTimeoutError("t")
    ):
        result = run(server, "printer", "gcode", "G28")
    assert result.exit_code == 2
    assert "may still be running it" in " ".join(result.stderr.split())


def test_failed_rollover_is_an_error(server: FakeMoonraker) -> None:
    server.results["POST /server/logs/rollover"] = {
        "rolled_over": ["moonraker"],
        "failed": {"klipper": "Cannot rollover log while printing"},
    }
    result = run(server, "server", "logs-rollover")
    assert result.exit_code == 1
    assert "while printing" in result.stderr


class TestConsole:
    def invoke(self, server: FakeMoonraker, identify: AsyncMock) -> Result:
        connection = AsyncMock(on=MagicMock(side_effect=KeyboardInterrupt), identify=identify)
        connection.__aenter__.return_value = connection
        with patch("klipperctl.client.build_async_client", return_value=connection):
            try:
                return run(server, "server", "console")
            finally:
                # asyncio.run() leaves no loop behind, and on Python 3.9 later tests need one.
                asyncio.set_event_loop(asyncio.new_event_loop())

    def test_does_not_register_as_an_agent(self, server: FakeMoonraker) -> None:
        """Moonraker accepts one agent per name, so a second console was refused."""
        identify = AsyncMock()
        self.invoke(server, identify)
        assert identify.call_args[1]["client_type"] == "other"

    @pytest.mark.parametrize(
        ("error", "exit_code", "text"),
        [
            (JsonRpcError(-32602, "Unauthorized"), 2, "--api-key"),
            (JsonRpcError(400, "Connection already identified"), 1, "already identified"),
        ],
    )
    def test_refused(
        self, server: FakeMoonraker, error: Exception, exit_code: int, text: str
    ) -> None:
        result = self.invoke(server, AsyncMock(side_effect=error))
        assert result.exit_code == exit_code
        assert text in result.stderr
