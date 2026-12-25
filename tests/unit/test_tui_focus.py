"""Typing goes to the text field when a screen with one opens, and not to the shortcuts."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("textual")

from textual.widgets import Button, Input

from klipperctl.tui.app import KlipperApp
from klipperctl.tui.screens.commands import ConfirmModal, InputFormScreen
from klipperctl.tui.screens.console import ConsoleScreen
from klipperctl.tui.screens.dashboard import DashboardScreen
from tests.unit.fake_moonraker import FakeMoonraker

pytestmark = pytest.mark.asyncio

TYPED = ["m", "1", "1", "7", "space", "q"]


@pytest.fixture(autouse=True)
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    fake.results = {
        "POST /printer/objects/query": {"status": {}},
        "GET /server/gcode_store": {},
        "POST /printer/gcode/script": "ok",
    }
    yield fake
    fake.stop()


async def test_console(server: FakeMoonraker) -> None:
    """ "q" used to quit the TUI, after "m" had opened the command menu."""
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("c")
        await pilot.pause()
        for _ in range(2):  # the screen is kept, so also when it opens again
            assert isinstance(app.screen, ConsoleScreen)
            await pilot.press(*TYPED)
            assert isinstance(app.screen, ConsoleScreen)
            assert app.screen.query_one(Input).value == "m117 q"
            app.screen.query_one(Input).value = ""
            await pilot.press("escape")
            await pilot.pause()
            assert isinstance(app.screen, DashboardScreen)
            await pilot.press("c")
            await pilot.pause()


async def test_form(server: FakeMoonraker) -> None:
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(80, 24)) as pilot:
        fields = [("GCode", "", True), ("Other", "", False)]
        await app.push_screen(InputFormScreen("Send", fields, lambda values: None))
        await pilot.pause()
        await pilot.press(*TYPED, "tab", "x")
        assert [field.value for field in app.screen.query(Input)] == ["m117 q", "x"]


async def test_dashboard_keeps_its_shortcuts(server: FakeMoonraker) -> None:
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        assert not isinstance(app.focused, Input)
        await pilot.press("m")
        await pilot.pause()
        assert not isinstance(app.screen, DashboardScreen)


async def test_confirmation_focus_is_unchanged(server: FakeMoonraker) -> None:
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.push_screen(ConfirmModal("Sure?"))
        await pilot.pause()
        assert isinstance(app.focused, Button)
