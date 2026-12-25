"""The temperature panel of the dashboard, against a fake Moonraker."""

from __future__ import annotations

import asyncio
import re
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from click.testing import CliRunner

pytest.importorskip("textual")

from klipperctl.tui.app import KlipperApp
from tests.unit.fake_moonraker import FakeMoonraker, RefusedError

pytestmark = pytest.mark.asyncio

QUERY = "POST /printer/objects/query"
STORE = "GET /server/temperature_store"
BRAILLE = re.compile(f"[{chr(0x2801)}-{chr(0x28FF)}]")
READY = {"state": "ready", "state_message": "Printer is ready"}
SMALL, LARGE = (80, 24), (150, 40)


def heater(temperature: float, target: float) -> dict[str, float]:
    return {"temperature": temperature, "target": target}


def stored(temperature: float, target: float, seconds: int = 1200) -> dict[str, list[float]]:
    return {
        "temperatures": [temperature] * seconds,
        "targets": [target] * seconds,
        "powers": [0.4] * seconds,
    }


@pytest.fixture(autouse=True)
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("TERM", "xterm-256color")
    for name in ("MOONRAKER_URL", "MOONRAKER_API_KEY", "KLIPPERCTL_NO_CHARTS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    status = {
        "extruder": heater(210.1, 210.0),
        "heater_bed": heater(60.2, 60.0),
        "webhooks": READY,
        "heaters": {"available_sensors": ["heater_bed", "extruder"]},
    }
    fake.results = {
        QUERY: {"status": status},
        STORE: {"extruder": stored(210.0, 210.0), "heater_bed": stored(60.0, 60.0)},
        "GET /server/gcode_store": {},
        "GET /printer/info": READY,
    }
    yield fake
    fake.stop()


def make_app(server: FakeMoonraker, **options: Any) -> KlipperApp:
    return KlipperApp(printer_url=server.url, poll_interval=0.1, timeout=5, **options)


def panel(app: KlipperApp) -> list[str]:
    """What the terminal shows of the temperature panel."""
    region = app.screen.query_one("#right-panel").region
    strips = app.screen._compositor.render_strips()[region.y : region.bottom]
    return [strip.text[region.x : region.right].strip("│┌┐└┘─ ").rstrip() for strip in strips]


async def until(condition: Callable[[], bool], timeout: float = 4) -> bool:
    for _ in range(int(timeout / 0.02)):
        if condition():
            return True
        await asyncio.sleep(0.02)
    return condition()


async def shows(app: KlipperApp, *texts: str) -> str:
    assert await until(lambda: all(t in "\n".join(panel(app)) for t in texts)), "\n".join(
        panel(app)
    )
    return "\n".join(panel(app))


def asked(server: FakeMoonraker) -> int:
    return sum(line.split("?")[0] == STORE for line, _ in server.requests)


@pytest.mark.parametrize("size", [SMALL, (100, 29), LARGE])
async def test_every_heater_is_visible(server: FakeMoonraker, size: tuple[int, int]) -> None:
    """At 80x24, one row of the hotend was left, and the bed wasn't visible."""
    app = make_app(server)
    async with app.run_test(size=size):
        text = await shows(app, "Hotend 210.1 °C  target 210", "Bed", "60.2 °C  target 60")
        assert "+0.1" in text
        assert "+0.2" in text
        assert BRAILLE.search(text)
        assert "10 min ago" in text
        for label in ("205", "210", "215"):
            assert f"{label} ┤" in text


async def test_history_is_there_from_the_start(server: FakeMoonraker) -> None:
    app = make_app(server)
    async with app.run_test(size=LARGE):
        await shows(app, "10 min ago")
        lines = panel(app)

        def full() -> bool:
            row = next(line for line in panel(app) if line.startswith("210 ┤"))
            return len(BRAILLE.findall(row)) >= 60

        assert await until(full), "\n".join(lines)


async def test_history_is_loaded_once_per_connection(server: FakeMoonraker) -> None:
    app = make_app(server)
    app._history_gap = 0.5
    async with app.run_test(size=LARGE) as pilot:
        assert await until(lambda: asked(server) == 1)
        await pilot.pause(1)
        assert asked(server) == 1
        good, server.results[QUERY] = server.results[QUERY], RefusedError(502, "gone")
        await pilot.pause(1)
        server.results[QUERY] = good
        app._reset_poll_backoff()
        assert await until(lambda: asked(server) == 2)
        await pilot.pause(0.5)
        assert asked(server) == 2


async def test_history_is_loaded_when_klipper_has_started(server: FakeMoonraker) -> None:
    """Before that, Moonraker doesn't know the sensors."""
    server.results[QUERY]["status"]["webhooks"] = {"state": "startup", "state_message": ""}
    server.results[STORE] = {}
    app = make_app(server)
    async with app.run_test(size=LARGE) as pilot:
        await pilot.pause(0.5)
        before = asked(server)
        server.results[QUERY]["status"]["webhooks"] = READY
        assert await until(lambda: asked(server) == before + 1)


@pytest.mark.parametrize(
    "store",
    [
        {},
        None,
        [],
        {"extruder": {}},
        {"extruder": {"temperatures": None}},
        {"extruder": {"temperatures": [None, "x"], "targets": [1]}},
        RefusedError(404, "Not Found"),
        RefusedError(500, "Internal"),
        b"not json",
    ],
)
async def test_without_history(server: FakeMoonraker, store: Any) -> None:
    """The chart starts empty. That is no error for the user."""
    server.results[STORE] = store
    app = make_app(server)
    with patch.object(app, "notify") as notify:
        async with app.run_test(size=LARGE) as pilot:
            assert await until(lambda: asked(server) == 1)
            await pilot.pause(0.4)
            text = await shows(app, "Hotend 210.1 °C", "10 min ago")
            assert 1 <= len(BRAILLE.findall(text)) <= 8
    notify.assert_not_called()


async def test_heater_without_target_and_sensors(server: FakeMoonraker) -> None:
    status = server.results[QUERY]["status"]
    status["extruder"] = heater(24.3, 0.0)
    status["heater_bed"] = heater(23.9, 0.0)
    status["temperature_sensor raspberry_pi"] = {"temperature": 48.7, "target": None}
    status["heater_generic chamber"] = heater(31.0, 0.0)
    status["temperature_fan exhaust"] = heater(33.5, 40.0)
    status["temperature_sensor broken"] = {"temperature": None, "target": None}
    status["heaters"]["available_sensors"] = [name for name in status if name != "heaters"]
    server.results[STORE] = {"extruder": stored(24.3, 0.0), "heater_bed": stored(23.9, 0.0)}
    app = make_app(server)
    async with app.run_test(size=LARGE):
        text = await shows(app, "raspberry_pi", "chamber", "exhaust")
        lines = [" ".join(line.split()) for line in text.splitlines()]
        assert "Hotend 24.3 °C off" in lines
        assert "chamber 31.0 °C off" in lines
        assert "raspberry_pi 48.7 °C" in lines  # a sensor can't be off
        assert any(line.startswith("Fan (exhaust) 33.5 °C target 40") for line in lines)
        assert "broken" not in text
        assert "20 ┤" in text
        assert "30 ┤" in text
        assert "╌" not in text


async def test_many_sensors_leave_room_for_all_heaters(server: FakeMoonraker) -> None:
    status = server.results[QUERY]["status"]
    names = [f"temperature_sensor s{number}" for number in range(20)]
    status.update({name: {"temperature": 30.0, "target": None} for name in names})
    status["heaters"]["available_sensors"] += names
    app = make_app(server)
    async with app.run_test(size=SMALL):
        text = await shows(app, "Hotend", "Bed", "s0", "more")
        assert re.search(r"\d+ more", text)


@pytest.mark.parametrize("how", ["option", "linux"])
async def test_numbers_only(
    server: FakeMoonraker, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    if how == "linux":  # the console, whose fonts have no braille
        monkeypatch.setenv("TERM", "linux")
    app = make_app(server, charts=how != "option")
    async with app.run_test(size=LARGE) as pilot:
        await shows(app, "Hotend 210.1 °C  target 210", "Bed")
        await pilot.pause(0.5)
        assert not BRAILLE.search("\n".join(panel(app)))
        assert "┤" not in "\n".join(panel(app))


@pytest.mark.parametrize(
    ("args", "environ", "charts"),
    [
        ([], {}, True),
        (["--no-charts"], {}, False),
        ([], {"KLIPPERCTL_NO_CHARTS": "1"}, False),
        ([], {"KLIPPERCTL_NO_CHARTS": "0"}, True),
    ],
)
async def test_option(args: list[str], environ: dict[str, str], charts: bool) -> None:
    from klipperctl.cli import cli

    with patch("klipperctl.tui.app.KlipperApp") as app:
        result = CliRunner().invoke(cli, ["tui", *args], env=environ)
    assert result.exit_code == 0, result.output
    assert app.call_args.kwargs["charts"] is charts


async def test_console_is_smaller_in_a_short_terminal(server: FakeMoonraker) -> None:
    app = make_app(server)
    async with app.run_test(size=(80, 29)) as pilot:
        console = app.screen.query_one("#dash-console")
        await pilot.pause()
        assert console.region.height == 8
        await pilot.resize_terminal(80, 30)
        assert await until(lambda: console.region.height == 14)
        await pilot.resize_terminal(80, 24)
        assert await until(lambda: console.region.height == 8)


async def test_other_screens_do_not_make_a_gap(server: FakeMoonraker) -> None:
    """The dashboard isn't drawn below another screen, but the values are kept."""
    server.results[STORE] = {}
    app = make_app(server)
    async with app.run_test(size=LARGE) as pilot:
        await shows(app, "Hotend")
        await app.push_screen("commands")
        await pilot.pause(0.6)
        before = len(app._history.samples("extruder"))
        await pilot.pause(0.6)
        assert len(app._history.samples("extruder")) > before


async def test_target_ends_when_klipper_shuts_down(server: FakeMoonraker) -> None:
    app = make_app(server)
    async with app.run_test(size=LARGE):
        await shows(app, "target 210")
        server.results[QUERY]["status"]["webhooks"] = {
            "state": "shutdown",
            "state_message": "",
        }
        await shows(app, "off (was 210)", "off (was 60)")
        assert app._history.samples("extruder")[-1].target == 0


async def test_no_line_to_zero_after_a_restart(server: FakeMoonraker) -> None:
    """Klipper is ready before the first measurement, and reports 0.0 until then."""
    status = server.results[QUERY]["status"]
    server.results[STORE] = {
        name: {"temperatures": [195.0] * 300 + [0.0, 0.0], "targets": [0.0] * 302}
        for name in ("extruder", "heater_bed")
    }
    status["extruder"] = status["heater_bed"] = heater(0.0, 0.0)
    app = make_app(server)
    async with app.run_test(size=LARGE) as pilot:
        await shows(app, "Hotend  --.- °C  off", "Bed     --.- °C  off")
        assert await until(lambda: len(app._history.samples("extruder")) == 300)
        status["extruder"] = heater(194.0, 0.0)
        text = await shows(app, "Hotend 194.0 °C  off", "Bed     --.- °C  off")
        await pilot.pause(0.3)
        assert min(s.temperature for s in app._history.samples("extruder")) == 194.0
        assert not any(line.startswith("0 ┤") for line in panel(app))
        assert "/s" not in text


async def test_target_ends_at_a_stop_before_the_start(server: FakeMoonraker) -> None:
    server.results[QUERY]["status"]["webhooks"] = {"state": "shutdown", "state_message": ""}
    for sensor in server.results[STORE].values():
        sensor["powers"][-120:] = [0.0] * 120
    app = make_app(server)
    async with app.run_test(size=LARGE):
        await shows(app, "off (was 210)")
        assert await until(lambda: len(app._history.samples("extruder")) > 600)
        samples = app._history.samples("extruder")
        last = max(s.time for s in samples if s.target)
        assert 118 <= samples[-1].time - last <= 126


async def test_one_row_shows_the_hotend(server: FakeMoonraker) -> None:
    """It used to say only that there is more."""
    app = make_app(server)
    async with app.run_test(size=(80, 14)):
        text = await shows(app, "Hotend 210.1 °C  target 210")
        assert "more" not in text


@pytest.mark.parametrize("values", ["none", "unmeasured", "measured"])
async def test_history_when_klipper_becomes_ready_later(
    server: FakeMoonraker, values: str
) -> None:
    """Started during a restart, the TUI never got the values from before it."""
    status = server.results[QUERY]["status"]
    ready, store = dict(status), server.results[STORE]
    status["webhooks"] = {"state": "startup", "state_message": ""}
    if values == "none":
        del status["extruder"], status["heater_bed"], status["heaters"]
    elif values == "unmeasured":
        status["extruder"] = status["heater_bed"] = heater(0.0, 0.0)
    server.results[STORE] = {}
    app = make_app(server)
    async with app.run_test(size=LARGE) as pilot:
        assert await until(lambda: app._klipper_state == "startup")
        first = app._last_answer
        await pilot.pause(3)
        assert app._klipper_state == "startup"
        last = app._last_answer
        server.results[STORE] = store
        server.results[QUERY]["status"] = ready
        assert await until(lambda: len(app._history.samples("extruder")) > 600)
        samples = app._history.samples("extruder")
        assert samples == sorted(samples)
        if values != "measured":  # Moonraker repeats old values in this time
            assert not [s for s in samples if first < s.time < last - 0.2]


@pytest.mark.parametrize("how", ["refuses", "hangs"])
async def test_outage(server: FakeMoonraker, how: str) -> None:
    """One request at a time, one message, and the history once when it's over."""
    good = server.results[QUERY]
    lock = threading.Lock()
    running, most = 0, 0

    def hang() -> Any:
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
        time.sleep(1)
        with lock:
            running -= 1
        return RefusedError(504, "Timeout")

    app = make_app(server)
    app._history_gap = 1.0
    with patch.object(app, "notify") as notify:
        async with app.run_test(size=LARGE) as pilot:
            assert await until(lambda: asked(server) == 1)
            server.results[QUERY] = hang if how == "hangs" else RefusedError(502, "gone")
            await pilot.pause(3)
            assert notify.call_count == 1
            assert most == (1 if how == "hangs" else 0)
            server.results[QUERY] = good
            assert await until(lambda: asked(server) == 2, timeout=8)
            await pilot.pause(1)
            assert asked(server) == 2
            assert notify.call_count == 1
