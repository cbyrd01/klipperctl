"""The TUI against a fake Moonraker: a printer that hangs, and text that it sends."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from textual.widgets import Input, Label, RichLog, Static

from klipperctl.config import save_config
from klipperctl.tui.app import KlipperApp
from klipperctl.tui.screens.commands import (
    AuthCommandScreen,
    ConfigCommandScreen,
    ConfirmModal,
    FilesCommandScreen,
    HistoryCommandScreen,
    InputFormScreen,
    SelectionScreen,
    ServerCommandScreen,
)
from klipperctl.tui.widgets.dashboard_console import DashboardConsoleWidget
from tests.unit.fake_moonraker import FakeMoonraker, RefusedError

pytestmark = pytest.mark.asyncio

QUERY = "POST /printer/objects/query"
STORE = "GET /server/gcode_store"
NAME = "a [/home/pi] [red]b"


@pytest.fixture(autouse=True)
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    fake.results = {QUERY: {"status": {}}, STORE: {"gcode_store": []}}
    yield fake
    fake.stop()


@pytest.fixture
def hang(server: FakeMoonraker) -> Iterator[Callable[[], Any]]:
    """A result that doesn't arrive until the test ends."""
    release = threading.Event()

    def wait() -> dict[str, Any]:
        release.wait(10)
        return {}

    yield wait
    release.set()


def sent(server: FakeMoonraker, key: str) -> int:
    return sum(request.split("?")[0] == key for request, _ in server.requests)


async def until(condition: Callable[[], bool], timeout: float = 3) -> bool:
    for _ in range(int(timeout / 0.02)):
        if condition():
            return True
        await asyncio.sleep(0.02)
    return condition()


def shown(widget: Label | Static) -> str:
    return widget.render_line(0).text.strip()


async def test_one_status_request_at_a_time(
    server: FakeMoonraker, hang: Callable[[], Any]
) -> None:
    server.results[QUERY] = hang
    app = KlipperApp(printer_url=server.url, poll_interval=0.05, timeout=5)
    async with app.run_test() as pilot:
        await pilot.pause(0.6)
        assert sent(server, QUERY) == 1


async def test_one_console_request_at_a_time(
    server: FakeMoonraker, hang: Callable[[], Any]
) -> None:
    server.results[STORE] = hang
    app = KlipperApp(printer_url=server.url, poll_interval=9, timeout=5)
    async with app.run_test() as pilot:
        widget = app.screen.query_one("#dash-console", DashboardConsoleWidget)
        await until(lambda: sent(server, STORE) == 1)  # the history
        for _ in range(5):
            widget._poll_tail()
            await pilot.pause(0.05)
        assert sent(server, STORE) == 2


async def test_hung_printer_is_reported(server: FakeMoonraker, hang: Callable[[], Any]) -> None:
    """A poll used to be cancelled by the next one before it could time out."""
    server.results[QUERY] = hang
    app = KlipperApp(printer_url=server.url, poll_interval=0.05, timeout=0.3)
    async with app.run_test():
        assert await until(lambda: app._last_poll_error is not None)


@pytest.mark.parametrize("how", ["menu", "console"])
async def test_command_is_sent_while_others_hang(server: FakeMoonraker, how: str) -> None:
    server.results["POST /printer/emergency_stop"] = "ok"
    server.results["POST /printer/gcode/script"] = "ok"
    release = threading.Event()
    app = KlipperApp(printer_url=server.url, poll_interval=9, timeout=5)
    try:
        async with app.run_test():
            for _ in range(40):  # more than the default thread pool has
                app.fetch_api_list(lambda client: release.wait(10) and [], lambda items: None)
            await asyncio.sleep(0.1)
            if how == "menu":
                app.run_cli_command(["printer", "emergency-stop", "--yes"], "Stop")
                key = "POST /printer/emergency_stop"
            else:
                app.send_gcode("M112")
                key = "POST /printer/gcode/script"
            arrived = await until(lambda: sent(server, key) == 1)
            release.set()
            assert arrived
    finally:
        release.set()


async def test_timeout_says_the_command_may_be_running(
    server: FakeMoonraker, hang: Callable[[], Any]
) -> None:
    server.results["POST /printer/gcode/script"] = hang
    app = KlipperApp(printer_url=server.url, poll_interval=9, timeout=0.3)
    messages: list[str] = []
    async with app.run_test():
        with patch.object(app, "notify", lambda message, **kwargs: messages.append(message)):
            app.run_cli_command(["printer", "gcode", "G28"], "GCode")
            assert await until(lambda: bool(messages))
    assert "still be running" in " ".join(messages[0].split())


async def test_dashboard_says_when_the_status_is_old(server: FakeMoonraker) -> None:
    app = KlipperApp(printer_url=server.url, poll_interval=0.05, timeout=5)
    async with app.run_test(size=(160, 50)) as pilot:
        bar = app.screen.query_one("#connection-bar", Static)
        await until(lambda: sent(server, QUERY) > 1)
        assert shown(bar) == f"Connected: {server.url}"
        server.results[QUERY] = RefusedError(503, "Klippy [/tmp/x] not ready")
        assert await until(lambda: "No status" in shown(bar)), shown(bar)
        assert "Klippy [/tmp/x] not ready" in shown(bar)
        server.results[QUERY] = {"status": {}}
        assert await until(lambda: shown(bar) == f"Connected: {server.url}")
        await pilot.pause()


async def test_status_text_is_shown_as_it_is(server: FakeMoonraker) -> None:
    server.results[QUERY] = {
        "status": {"print_stats": {"state": "printing", "message": NAME, "filename": NAME}}
    }
    app = KlipperApp(printer_url=server.url, poll_interval=0.1)
    async with app.run_test(size=(160, 50)):
        state = app.screen.query_one("#state-value", Label)
        file = app.screen.query_one("#file-value", Label)
        assert await until(lambda: NAME in shown(state) and NAME in shown(file)), shown(state)


async def test_ipv6_address_is_shown() -> None:
    app = KlipperApp(printer_url="http://[::1]:7125", poll_interval=9)
    with patch.object(KlipperApp, "poll_printer"):
        async with app.run_test(size=(160, 50)):
            bar = app.screen.query_one("#connection-bar", Static)
            assert shown(bar) == "Connected: http://[::1]:7125"


async def test_console_text_is_shown_as_it_is(server: FakeMoonraker) -> None:
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(160, 50)) as pilot:
        widget = app.screen.query_one("#dash-console", DashboardConsoleWidget)
        log = widget.query_one("#console-log", RichLog)
        log.clear()
        text = NAME + "\x1b[2J"
        widget.append_command(text)
        widget.append_result(text)
        widget.append_result(text, is_error=True)
        widget.append_info(text)
        for kind in ("command", "response"):
            entry = {"message": text, "time": 1.0, "type": kind}
            widget.append_live_entry(entry)
            widget.append_history_entry(entry)
        await pilot.pause()
        lines = [line.text for line in log.lines]
    assert len(lines) == 8
    assert all(NAME in line for line in lines), lines
    assert not any("\x1b" in line for line in lines)


async def test_list_names_are_shown_as_they_are(server: FakeMoonraker) -> None:
    names = [NAME, "part[1].gcode", "[draft] x.gcode", "x[/].gcode"]
    server.results["GET /server/files/list"] = [
        {"path": name, "size": 1, "modified": len(names) - i} for i, name in enumerate(names)
    ]
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(160, 50)):
        screen = FilesCommandScreen()
        await app.push_screen(screen)
        screen._run_command("info")
        assert await until(lambda: isinstance(app.screen, SelectionScreen))
        assert await until(lambda: len(app.screen.query("#selection-list Label")) == len(names))
        labels = list(app.screen.query("#selection-list Label").results(Label))
        assert await until(lambda: [shown(label) for label in labels] == names)


FORMS = [
    (HistoryCommandScreen, "show", ["12"], ["history", "show", "12"]),
    (ServerCommandScreen, "dismiss", ["a/b"], ["server", "dismiss", "a/b"]),
    (
        ConfigCommandScreen,
        "add-printer",
        ["voron", "http://a.test", "key"],
        ["config", "add-printer", "voron", "http://a.test", "--api-key", "key"],
    ),
]


@pytest.mark.parametrize(("screen_class", "command", "values", "expected"), FORMS)
async def test_form(
    server: FakeMoonraker, screen_class: Any, command: str, values: list[str], expected: list[str]
) -> None:
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(160, 50)) as pilot:
        screen = screen_class()
        await app.push_screen(screen)
        screen._run_command(command)
        await pilot.pause()
        for field, value in zip(app.screen.query(Input), values):
            field.value = value
        with patch.object(app, "run_cli_command") as run:
            await pilot.click("#form-submit")
            await pilot.pause()
        assert run.call_args.args[0] == expected


@pytest.mark.parametrize(
    ("screen_class", "command", "hidden"),
    [
        (AuthCommandScreen, "login", [False, True]),
        (ConfigCommandScreen, "add-printer", [False, False, True]),
    ],
)
async def test_secrets_are_hidden(
    server: FakeMoonraker, screen_class: Any, command: str, hidden: list[bool]
) -> None:
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(160, 50)) as pilot:
        screen = screen_class()
        await app.push_screen(screen)
        screen._run_command(command)
        await pilot.pause()
        assert [field.password for field in app.screen.query(Input)] == hidden


@pytest.mark.parametrize("answer", ["#confirm-yes", "#confirm-no"])
async def test_rmdir_asks_after_the_path_is_known(server: FakeMoonraker, answer: str) -> None:
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(160, 50)) as pilot:
        screen = FilesCommandScreen()
        await app.push_screen(screen)
        screen._run_command("rmdir")
        await pilot.pause()
        assert isinstance(app.screen, InputFormScreen)
        app.screen.query_one(Input).value = "gcodes/old"
        with patch.object(app, "run_cli_command") as run:
            await pilot.click("#form-submit")
            await pilot.pause()
            run.assert_not_called()
            assert isinstance(app.screen, ConfirmModal)
            assert "gcodes/old" in app.screen._message
            await pilot.click(answer)
            await pilot.pause()
        if answer == "#confirm-yes":
            expected = ["files", "rmdir", "gcodes/old", "--force", "--yes"]
            assert run.call_args.args[0] == expected
        else:
            run.assert_not_called()


async def test_download_is_saved(server: FakeMoonraker, tmp_path: Path) -> None:
    """It used to show the file in a dialog and save nothing."""
    server.results["GET /server/files/list"] = [{"path": "a/part.gcode"}]
    server.results["GET /server/files/gcodes/a/part.gcode"] = b"G28\n"
    target = tmp_path / "part.gcode"
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(160, 50)) as pilot:
        screen = FilesCommandScreen()
        await app.push_screen(screen)
        screen._run_command("download")
        assert await until(lambda: isinstance(app.screen, SelectionScreen))
        await pilot.pause()
        app.screen.dismiss("a/part.gcode")
        await pilot.pause()
        assert isinstance(app.screen, InputFormScreen)
        app.screen.query_one(Input).value = str(target)
        await pilot.click("#form-submit")
        assert await until(target.exists)
    assert target.read_bytes() == b"G28\n"


async def test_choosing_a_default_says_that_the_session_stays(server: FakeMoonraker) -> None:
    """The menu said "Switch active printer", but commands still went to the first one."""
    save_config({"printers": {"voron": {"url": "http://a.test"}}})
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(160, 50)) as pilot:
        screen = ConfigCommandScreen()
        await app.push_screen(screen)
        assert "next start" in dict(screen.commands)["use"]
        screen._run_command("use")
        await pilot.pause()
        assert "next start" in app.screen._title  # type: ignore[attr-defined]
