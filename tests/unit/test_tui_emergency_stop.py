"""The emergency stop of the TUI: one key on every screen, one request per press."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("textual")

from textual.binding import Binding
from textual.widgets import Input, ListView
from textual.widgets._footer import FooterKey

from klipperctl.tui.app import KlipperApp
from klipperctl.tui.screens.commands import (
    ConfirmModal,
    InputFormScreen,
    PrinterCommandScreen,
    ResultModal,
    SelectionScreen,
)
from klipperctl.tui.stop import STOP_KEY, PressFilter, StopMessage
from tests.unit.fake_moonraker import FakeMoonraker, RefusedError

pytestmark = pytest.mark.asyncio

STOP = "POST /printer/emergency_stop"
QUERY = "POST /printer/objects/query"
SMALL = (80, 24)


@pytest.fixture(autouse=True)
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    fake.results = {QUERY: {"status": {}}, "GET /server/gcode_store": {}, STOP: "ok"}
    yield fake
    fake.stop()


@pytest.fixture
def release() -> Iterator[threading.Event]:
    """Set at the end of the test, for results that hang until then."""
    event = threading.Event()
    yield event
    event.set()


def make_app(server: FakeMoonraker, timeout: float = 5) -> KlipperApp:
    return KlipperApp(printer_url=server.url, poll_interval=9, timeout=timeout)


def stops(server: FakeMoonraker) -> int:
    return sum(request == STOP for request, _ in server.requests)


def visible(app: KlipperApp) -> str:
    """What the terminal shows, as one line."""
    lines = [strip.text for strip in app.screen._compositor.render_strips()]
    return " ".join(" ".join(lines).split())


async def until(condition: Any, timeout: float = 4) -> bool:
    for _ in range(int(timeout / 0.02)):
        if condition():
            return True
        await asyncio.sleep(0.02)
    return bool(condition())


async def shows(app: KlipperApp, *words: str) -> None:
    """Wait for a message. It is wrapped, so look for single words."""
    assert await until(lambda: all(word in visible(app) for word in words)), visible(app)


def form() -> InputFormScreen:
    return InputFormScreen("Form", [("Name", "", True)], lambda values: None)


SCREENS: dict[str, Any] = {
    "dashboard": None,
    "console": "console",
    "menu": "commands",
    "commands": PrinterCommandScreen,
    "form": form,
    "selection": lambda: SelectionScreen("Choose", [("a", "a")]),
    "confirmation": lambda: ConfirmModal("Sure?"),
    "result": lambda: ResultModal("Result", "text"),
}


async def open_screen(app: KlipperApp, pilot: Any, name: str) -> None:
    screen = SCREENS[name]
    if screen is not None:
        await app.push_screen(screen if isinstance(screen, str) else screen())
    await pilot.pause()


class TestKey:
    @pytest.mark.parametrize("name", SCREENS)
    async def test_stops_from_every_screen(self, server: FakeMoonraker, name: str) -> None:
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            await open_screen(app, pilot, name)
            screen = app.screen
            await pilot.press(STOP_KEY)
            assert await until(lambda: stops(server) == 1)
            await shows(app, "Stopped.", "confirmed")
            assert app.screen is screen
        assert stops(server) == 1

    @pytest.mark.parametrize("name", ["dashboard", "console", "form"])
    async def test_in_a_text_field(self, server: FakeMoonraker, name: str) -> None:
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            await open_screen(app, pilot, name)
            field = app.screen.query(Input).first()
            field.focus()
            await pilot.press("G", "2", STOP_KEY, "8")
            assert app.focused is field
            assert await until(lambda: stops(server) == 1)
            assert field.value == "G28"

    async def test_while_requests_hang(
        self, server: FakeMoonraker, release: threading.Event
    ) -> None:
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            for _ in range(40):  # more than the default thread pool has
                app.fetch_api_list(lambda client: release.wait(10) and [], lambda items: None)
            await pilot.pause(0.1)
            await pilot.press(STOP_KEY)
            arrived = await until(lambda: stops(server) == 1)
            release.set()
            assert arrived

    @pytest.mark.parametrize("name", SCREENS)
    async def test_is_in_the_footer(self, server: FakeMoonraker, name: str) -> None:
        """At the start, because a narrow terminal cuts off the end."""
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            await open_screen(app, pilot, name)
            await pilot.pause()
            key = app.screen.query(FooterKey).first()
            assert "EMERGENCY STOP" in str(key.description)
            assert "EMERGENCY STOP" in visible(app)

    async def test_no_widget_or_screen_uses_the_key(self, server: FakeMoonraker) -> None:
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            for name in SCREENS:
                await open_screen(app, pilot, name)
                for widget in [app.screen, *app.screen.query("*")]:
                    for binding in widget._bindings.key_to_bindings.get(STOP_KEY, []):
                        assert isinstance(binding, Binding)
                        assert binding.action == "app.emergency_stop"


class TestMenu:
    async def test_stops_at_once(self, server: FakeMoonraker) -> None:
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            screen = PrinterCommandScreen()
            await app.push_screen(screen)
            entries = screen.query_one(ListView)
            entries.focus()
            entries.index = [name for name, _ in screen.commands].index("emergency-stop")
            await pilot.pause()
            await pilot.press("enter")
            assert await until(lambda: stops(server) == 1)
            assert app.screen is screen
            await shows(app, "Stopped.")
        assert stops(server) == 1


class TestPresses:
    async def test_holding_the_key_sends_one_request(
        self, server: FakeMoonraker, release: threading.Event
    ) -> None:
        server.results[STOP] = lambda: release.wait(10) and "ok"
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            await pilot.press(*[STOP_KEY] * 30)
            await until(lambda: stops(server) > 1, timeout=0.3)
            assert stops(server) == 1

    async def test_second_press_while_the_first_hangs(
        self, server: FakeMoonraker, release: threading.Event
    ) -> None:
        answers = [lambda: release.wait(10) and "ok", lambda: "ok"]
        server.results[STOP] = lambda: answers.pop(0)()
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            await pilot.press(STOP_KEY)
            assert await until(lambda: stops(server) == 1)
            await pilot.pause(1.2)
            await pilot.press(STOP_KEY)
            assert await until(lambda: stops(server) == 2)
            await shows(app, "Stopped.")

    @pytest.mark.parametrize(
        ("gaps", "sent"),
        [
            ([], 1),
            ([0.5, *[0.09] * 50], 1),  # held, macOS defaults
            ([0.25, *[0.03] * 200], 1),  # held, fast repeat
            ([1.5], 2),  # two presses
            ([0.09, 0.09, 1.5], 2),  # held, then pressed again
            ([0.3] * 6, 4),  # hammering on the key must not be mistaken for holding it
        ],
    )
    async def test_filter(self, gaps: list[float], sent: int) -> None:
        presses = PressFilter()
        now = 100.0
        accepted = [presses.accept(now)]
        for gap in gaps:
            now += gap
            accepted.append(presses.accept(now))
        assert accepted[0]
        assert sum(accepted) == sent


class TestResult:
    async def test_sent(self, server: FakeMoonraker, release: threading.Event) -> None:
        server.results[STOP] = lambda: release.wait(10) and "ok"
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            await pilot.press(STOP_KEY)
            await shows(app, "Sent.", "Waiting")

    async def test_advice_comes_before_the_timeout(
        self, server: FakeMoonraker, release: threading.Event, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(KlipperApp, "_STOP_PATIENCE", 0.2)
        server.results[STOP] = lambda: release.wait(10) and "ok"
        app = make_app(server, timeout=30)
        async with app.run_test(size=SMALL) as pilot:
            await pilot.press(STOP_KEY)
            await shows(app, "answer", "again", "power")
            release.set()  # late, but it did stop
            await shows(app, "Stopped.")
            assert "again" not in visible(app)

    @pytest.mark.parametrize("name", ["dashboard", "form", "confirmation"])
    async def test_no_answer(
        self, server: FakeMoonraker, release: threading.Event, name: str
    ) -> None:
        server.results[STOP] = lambda: release.wait(10) and "ok"
        app = make_app(server, timeout=0.3)
        async with app.run_test(size=SMALL) as pilot:
            await open_screen(app, pilot, name)
            await pilot.press(STOP_KEY)
            await shows(app, "answer", "again", "power")
        assert stops(server) == 1

    async def test_unreachable(self, server: FakeMoonraker) -> None:
        app = KlipperApp(printer_url="http://127.0.0.1:1", poll_interval=9, timeout=1)
        async with app.run_test(size=SMALL) as pilot:
            await pilot.press(STOP_KEY)
            await shows(app, "answer", "again", "power")

    async def test_refused(self, server: FakeMoonraker) -> None:
        server.results[STOP] = RefusedError(503, "Klippy [/tmp/x] gone")
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            await pilot.press(STOP_KEY)
            await shows(app, "Failed.", "again", "power", "[/tmp/x]")
        assert stops(server) == 1

    async def test_stays_visible_over_a_dialog_and_other_messages(
        self, server: FakeMoonraker
    ) -> None:
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            await pilot.press(STOP_KEY)
            await shows(app, "Stopped.")
            await app.push_screen(ResultModal("Result", "late " * 300))
            for number in range(4):
                app.notify(f"Another problem {number}, with a text of some length", timeout=60)
            await pilot.pause(0.3)
            await shows(app, "Stopped.")

    async def test_moves_to_the_next_screen_until_a_click(self, server: FakeMoonraker) -> None:
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            await open_screen(app, pilot, "confirmation")
            await pilot.press(STOP_KEY)
            await shows(app, "Stopped.")
            app.pop_screen()
            await shows(app, "Stopped.", "Temperatures")
            await pilot.click(StopMessage)
            assert await until(lambda: "Stopped." not in visible(app))

    async def test_older_failure_does_not_hide_the_stop(
        self, server: FakeMoonraker, release: threading.Event
    ) -> None:
        def fail() -> Any:
            release.wait(10)
            raise RefusedError(503, "gone")

        def first() -> Any:
            try:
                return fail()
            except RefusedError as error:
                return error

        answers = [first, lambda: "ok"]
        server.results[STOP] = lambda: answers.pop(0)()
        app = make_app(server)
        async with app.run_test(size=SMALL) as pilot:
            await pilot.press(STOP_KEY)
            assert await until(lambda: stops(server) == 1)
            await pilot.pause(1.2)
            await pilot.press(STOP_KEY)
            await shows(app, "Stopped.")
            release.set()
            await pilot.pause(0.3)
            assert "Stopped." in visible(app)
            assert "Failed." not in visible(app)
