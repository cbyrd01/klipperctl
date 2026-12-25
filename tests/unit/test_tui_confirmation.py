"""The TUI asks once, and passes --yes so that the command doesn't ask again."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

pytest.importorskip("textual")

from klipperctl.tui.app import KlipperApp
from klipperctl.tui.screens.commands import (
    ConfirmModal,
    PrinterCommandScreen,
    SelectionScreen,
    ServerCommandScreen,
    SystemCommandScreen,
    UpdateCommandScreen,
)
from tests.unit.fake_moonraker import FakeMoonraker

pytestmark = pytest.mark.asyncio

# Screen, menu entry, chosen item (None if there is no list), expected command.
COMMANDS: list[tuple[Any, str, str | None, list[str]]] = [
    (PrinterCommandScreen, "restart", None, ["printer", "restart"]),
    (PrinterCommandScreen, "firmware-restart", None, ["printer", "firmware-restart"]),
    (PrinterCommandScreen, "emergency-stop", None, ["printer", "emergency-stop"]),
    (ServerCommandScreen, "restart", None, ["server", "restart"]),
    (SystemCommandScreen, "service-restart", "klipper", ["system", "service", "restart"]),
    (SystemCommandScreen, "service-stop", "klipper", ["system", "service", "stop"]),
    (UpdateCommandScreen, "upgrade", "klipper", ["update", "upgrade", "--name"]),
    (UpdateCommandScreen, "rollback", "klipper", ["update", "rollback"]),
    (UpdateCommandScreen, "recover", "klipper", ["update", "recover"]),
]


@pytest.fixture(autouse=True)
def no_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    yield fake
    fake.stop()


@pytest.mark.parametrize("answer", [True, False])
@pytest.mark.parametrize(("screen_class", "entry", "item", "command"), COMMANDS)
async def test_asks_once(
    server: FakeMoonraker,
    screen_class: Any,
    entry: str,
    item: str | None,
    command: list[str],
    answer: bool,
) -> None:
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(160, 50)) as pilot:
        screen = screen_class()
        await app.push_screen(screen)

        def list_items(_fetch: Any, callback: Any) -> None:
            callback([(item, item)])

        with (
            patch.object(app, "run_cli_command") as run,
            patch.object(app, "fetch_api_list", list_items),
        ):
            screen._run_command(entry)
            await pilot.pause()
            if item:
                assert isinstance(app.screen, SelectionScreen)
                app.screen.dismiss(item)
                await pilot.pause()
            run.assert_not_called()
            assert isinstance(app.screen, ConfirmModal)
            if item:
                assert item in app.screen._message
            await pilot.click("#confirm-yes" if answer else "#confirm-no")
            await pilot.pause()
            assert app.screen is screen
        if answer:
            run.assert_called_once()
            assert run.call_args.args[0] == [*command, *([item] if item else []), "--yes"]
        else:
            run.assert_not_called()


async def test_starting_a_service_does_not_ask(server: FakeMoonraker) -> None:
    app = KlipperApp(printer_url=server.url, poll_interval=9)
    async with app.run_test(size=(160, 50)) as pilot:
        screen = SystemCommandScreen()
        await app.push_screen(screen)
        with (
            patch.object(app, "run_cli_command") as run,
            patch.object(app, "fetch_api_list", lambda _fetch, done: done([("a", "a")])),
        ):
            screen._run_command("service-start")
            await pilot.pause()
            app.screen.dismiss("a")
            await pilot.pause()
        assert run.call_args.args[0] == ["system", "service", "start", "a"]
