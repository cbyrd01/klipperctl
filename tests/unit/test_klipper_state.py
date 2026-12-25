"""Klipper's own state comes first when it isn't ready.

After a shutdown, Klipper's print_stats still says "paused" and the heaters keep their
targets, although their power is off. Only ``webhooks`` (and /printer/info) tell.
"""

from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.unit.fake_moonraker import FakeMoonraker, RefusedError
from tests.unit.test_command_results import run

QUERY = "POST /printer/objects/query"
SHUTDOWN = {"state": "shutdown", "state_message": "Shutdown due to webhooks request"}
ERROR = {"state": "error", "state_message": "Option 'x' is not valid\nin [/home/pi]\n"}
STARTUP = {"state": "startup", "state_message": "\nPrinter is not ready\nThe klippy host"}
READY = {"state": "ready", "state_message": "Printer is ready"}
STATUS: dict[str, Any] = {
    "extruder": {"temperature": 187.3, "target": 210.0, "power": 0.0},
    "heater_bed": {"temperature": 58.2, "target": 60.0, "power": 0.0},
    "print_stats": {
        "filename": "benchy.gcode",
        "print_duration": 4823.7,
        "state": "paused",
        "message": "",
    },
    "virtual_sdcard": {"progress": 0.456},
}

# What Klipper answers for objects it doesn't have: no fields, or null for those asked for.
MISSING: dict[str, Any] = {
    "extruder": {"temperature": None, "target": None},
    "heater_bed": {"temperature": None, "target": None},
    "print_stats": {},
    "virtual_sdcard": {"progress": None},
}


@pytest.fixture(autouse=True)
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    for name in ("MOONRAKER_URL", "MOONRAKER_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    fake.results["GET /server/gcode_store"] = {}
    set_state(fake, SHUTDOWN)
    yield fake
    fake.stop()


def set_state(server: FakeMoonraker, webhooks: dict[str, str]) -> None:
    """What Moonraker answers while Klipper is connected and in this state."""
    server.results["GET /printer/info"] = {**webhooks, "hostname": "voron"}
    server.results["GET /server/info"] = {
        "klippy_connected": True,
        "klippy_state": webhooks["state"],
    }
    server.results[QUERY] = {"status": {**copy.deepcopy(STATUS), "webhooks": webhooks}}


def disconnect(server: FakeMoonraker) -> None:
    refused = RefusedError(503, "Klippy Host not connected")
    server.results[QUERY] = server.results["GET /printer/info"] = refused
    server.results["GET /server/info"] = {
        "klippy_connected": False,
        "klippy_state": "disconnected",
    }


class TestPrinterStatus:
    def test_shutdown(self, server: FakeMoonraker) -> None:
        lines = [
            " ".join(line.split()) for line in run(server, "printer", "status").stdout.splitlines()
        ]
        assert lines[1] == "State: shutdown"
        assert lines[2] == "Message: Shutdown due to webhooks request"
        assert "Interrupted: benchy.gcode" in lines
        text = " ".join(lines)
        assert "Paused" not in text
        assert "off (was 210.0°C)" in text
        assert "off (was 60.0°C)" in text

    def test_print_that_had_ended(self, server: FakeMoonraker) -> None:
        server.results[QUERY]["status"]["print_stats"]["state"] = "complete"
        out = run(server, "printer", "status").stdout
        assert "Last print: benchy.gcode (complete)" in out
        assert "Interrupted" not in out

    def test_heater_that_was_off(self, server: FakeMoonraker) -> None:
        server.results[QUERY]["status"]["extruder"]["target"] = 0.0
        server.results[QUERY]["status"]["heater_bed"]["target"] = 0.0
        assert "was" not in run(server, "printer", "status").stdout

    @pytest.mark.parametrize("webhooks", [READY, ERROR])
    def test_heater_that_the_printer_does_not_have(
        self, server: FakeMoonraker, webhooks: dict[str, str]
    ) -> None:
        set_state(server, webhooks)
        server.results[QUERY]["status"].update(MISSING)
        result = run(server, "printer", "status")
        assert result.exit_code == 0, result.output
        assert "extruder" not in result.stdout
        data = json.loads(run(server, "--json", "printer", "status").stdout)
        assert data["temperatures"] == {}

    @pytest.mark.parametrize("command", ["status", "temps"])
    def test_json_leaves_out_a_heater_without_values(
        self, server: FakeMoonraker, command: str
    ) -> None:
        """0.3.0 printed null in one command and 0.0 in the other."""
        set_state(server, READY)
        server.results[QUERY]["status"]["heater_bed"] = MISSING["heater_bed"]
        data = json.loads(run(server, "--json", "printer", command).stdout)
        temperatures = data["temperatures"] if command == "status" else data
        assert temperatures == {"extruder": {"current": 187.3, "target": 210.0, "power": 0.0}}

    def test_ready(self, server: FakeMoonraker) -> None:
        set_state(server, READY)
        out = run(server, "printer", "status").stdout
        assert "Paused:" in out
        assert "off (was" not in out

    def test_json_has_the_raw_values(self, server: FakeMoonraker) -> None:
        data = json.loads(run(server, "--json", "printer", "status").stdout)
        assert data["state"] == "shutdown"
        assert data["print_state"] == "paused"
        assert data["temperatures"]["extruder"]["target"] == 210.0


class TestPrinterTemps:
    def test_shutdown(self, server: FakeMoonraker) -> None:
        out = run(server, "printer", "temps").stdout
        assert out.splitlines()[0] == "Klipper is shut down: Shutdown due to webhooks request"
        assert "off (was 210.0°C)" in out
        assert "off (was 60.0°C)" in out

    @pytest.mark.parametrize("args", [(), ("--all",)])
    def test_config_error(self, server: FakeMoonraker, args: tuple[str, ...]) -> None:
        """It used to print an empty table."""
        set_state(server, ERROR)
        server.results[QUERY]["status"].update(MISSING)
        server.results["GET /printer/objects/list"] = {"objects": ["webhooks"]}
        result = run(server, "printer", "temps", *args)
        assert result.exit_code == 0
        assert " ".join(result.stdout.split()) == (
            "Klipper reports an error: Option 'x' is not valid in [/home/pi]"
        )

    def test_ready(self, server: FakeMoonraker) -> None:
        set_state(server, READY)
        out = run(server, "printer", "temps").stdout
        assert "Klipper" not in out
        assert "off" not in out
        assert "210.0°C" in out

    def test_one_request(self, server: FakeMoonraker) -> None:
        run(server, "printer", "temps")
        assert [line for line, _ in server.requests] == [QUERY]

    @pytest.mark.parametrize("webhooks", [READY, SHUTDOWN])
    def test_json_has_the_raw_values(
        self, server: FakeMoonraker, webhooks: dict[str, str]
    ) -> None:
        set_state(server, webhooks)
        assert json.loads(run(server, "--json", "printer", "temps").stdout) == {
            "extruder": {"current": 187.3, "target": 210.0, "power": 0.0},
            "heater_bed": {"current": 58.2, "target": 60.0, "power": 0.0},
        }


async def until(condition: Callable[[], bool], timeout: float = 4) -> bool:
    for _ in range(int(timeout / 0.02)):
        if condition():
            return True
        await asyncio.sleep(0.02)
    return condition()


def visible(app: Any) -> list[str]:
    """What the terminal shows."""
    return [
        " ".join(strip.text.replace("│", " ").split())
        for strip in app.screen._compositor.render_strips()
    ]


async def shows(app: Any, *texts: str) -> None:
    def found() -> bool:
        return all(text in "\n".join(visible(app)) for text in texts)

    assert await until(found), "\n".join(visible(app))


def make_app(server: FakeMoonraker) -> Any:
    """Call it in the test: on Python 3.9 the app belongs to the event loop it is made in."""
    pytest.importorskip("textual")
    from klipperctl.tui.app import KlipperApp

    return KlipperApp(printer_url=server.url, poll_interval=0.1, timeout=5)


@pytest.mark.asyncio
class TestDashboard:
    @pytest.mark.parametrize("size", [(80, 24), (150, 40)])
    async def test_shutdown(self, server: FakeMoonraker, size: tuple[int, int]) -> None:
        app = make_app(server)
        async with app.run_test(size=size):
            await shows(app, "Klipper is shut down: Shutdown due to webhooks request")
            lines = visible(app)
            assert lines[1].startswith("Klipper is shut down")  # below the title
            await shows(app, "State: shutdown", "Interrupted: benchy.gcode", "off (was 210)")
            text = "\n".join(visible(app))
            assert "paused" not in text
            assert "/ 210" not in text

    async def test_goes_away_when_klipper_is_ready_again(self, server: FakeMoonraker) -> None:
        app = make_app(server)
        async with app.run_test(size=(150, 40)):
            await shows(app, "Klipper is shut down")
            set_state(server, READY)
            await shows(app, f"Connected: {server.url}", "State: paused", "File: benchy.gcode")
            assert "shut down" not in "\n".join(visible(app))
            assert "was 210" not in "\n".join(visible(app))

    @pytest.mark.parametrize(
        ("webhooks", "text"),
        [
            (ERROR, "Klipper reports an error: Option 'x' is not valid in [/home/pi]"),
            (STARTUP, "Klipper is starting: Printer is not ready The klippy host"),
            ({"state": "odd", "state_message": ""}, "Klipper is not ready (odd)"),
        ],
    )
    async def test_other_states(
        self, server: FakeMoonraker, webhooks: dict[str, str], text: str
    ) -> None:
        set_state(server, webhooks)
        # After a config error, Klipper knows none of the other objects.
        server.results[QUERY] = {"status": {**MISSING, "webhooks": webhooks}}
        app = make_app(server)
        async with app.run_test(size=(80, 24)):
            await shows(app, text, f"State: {webhooks['state']}")

    async def test_printer_without_a_bed(self, server: FakeMoonraker) -> None:
        set_state(server, READY)
        server.results[QUERY]["status"]["heater_bed"] = MISSING["heater_bed"]
        app = make_app(server)
        async with app.run_test(size=(150, 40)):
            await shows(app, "Hotend", "187.3")
            assert "Bed" not in "\n".join(visible(app))

    async def test_answer_that_arrives_while_quitting(self, server: FakeMoonraker) -> None:
        app = make_app(server)
        async with app.run_test(size=(80, 24)):
            await shows(app, "Klipper is shut down")
        assert not app.screen_stack
        app._on_poll_data({"webhooks": SHUTDOWN})
        app._on_poll_data({"_error": "gone"})
        app._keep_stop_message_on_top()

    async def test_klipper_not_connected(self, server: FakeMoonraker) -> None:
        disconnect(server)
        app = make_app(server)
        async with app.run_test(size=(80, 24)):
            await shows(app, "Klipper is not connected to Moonraker", "State: disconnected")

    async def test_klipper_refuses_the_query(self, server: FakeMoonraker) -> None:
        server.results[QUERY] = RefusedError(400, "Internal Error on WebRequest")
        app = make_app(server)
        async with app.run_test(size=(80, 24)):
            await shows(app, "Klipper is shut down: Shutdown due to webhooks request")

    async def test_refused_query_of_a_ready_printer(self, server: FakeMoonraker) -> None:
        set_state(server, READY)
        server.results[QUERY] = RefusedError(400, "Bad query")
        app = make_app(server)
        async with app.run_test(size=(150, 40)):
            await shows(app, "No status from", "Bad query")

    async def test_unreachable_moonraker_wins(self, server: FakeMoonraker) -> None:
        app = make_app(server)
        async with app.run_test(size=(80, 24)):
            await shows(app, "Klipper is shut down")
            server.results[QUERY] = RefusedError(401, "Unauthorized")
            for path in ("/printer/info", "/server/info"):
                server.results[f"GET {path}"] = RefusedError(401, "Unauthorized")
            await shows(app, "No status from")
            assert "shut down" not in visible(app)[1]
