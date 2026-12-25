"""The dashboard after a print ended."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from textual.widgets import Label

from klipperctl.tui.app import KlipperApp
from klipperctl.tui.widgets.status import PrinterStatusWidget
from tests.unit.fake_moonraker import FakeMoonraker
from tests.unit.test_last_print import ENDED, QUERY, job
from tests.unit.test_tui_printer import shown, until

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    fake.results["GET /server/gcode_store"] = {"gcode_store": []}
    yield fake
    fake.stop()


async def dashboard(server: FakeMoonraker) -> tuple[str, str]:
    """The file line and the time line."""
    app = KlipperApp(printer_url=server.url, poll_interval=0.05, timeout=5)
    async with app.run_test(size=(120, 40)) as pilot:
        widget = app.screen.query_one("#printer-status", PrinterStatusWidget)
        assert await until(lambda: widget.filename == "benchy.gcode")
        await pilot.pause(0.1)
        return (
            shown(widget.query_one("#file-value", Label)),
            shown(widget.query_one("#time-value", Label)),
        )


@pytest.mark.parametrize("state", ENDED)
async def test_last_print(server: FakeMoonraker, state: str) -> None:
    server.results[QUERY] = job(state, progress=0.5)  # an error leaves the progress
    file, time = await dashboard(server)
    assert file == "Last print: benchy.gcode"
    assert time == "Elapsed: 1h 20m 23s  |  ETA: --"


@pytest.mark.parametrize("state", ["printing", "paused"])
async def test_current_print(server: FakeMoonraker, state: str) -> None:
    server.results[QUERY] = job(state, progress=0.5)
    file, time = await dashboard(server)
    assert file == "File: benchy.gcode"
    assert time == "Elapsed: 1h 20m 23s  |  ETA: 1h 20m 23s"
