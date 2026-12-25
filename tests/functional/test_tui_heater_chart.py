"""Functional tests for the temperature panel of the dashboard against live Moonraker.

They run the real ``KlipperApp`` with Textual's ``run_test`` pilot and check that the
readings, the history and a changed target reach the screen. The test that heats sets the
hotend's target back to 0.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable

import pytest

from tests.functional._harness import API_KEY

pytest.importorskip("textual")

from klipperctl.tui.app import KlipperApp
from klipperctl.tui.widgets.temperatures import TemperatureWidget

pytestmark = [pytest.mark.functional, pytest.mark.asyncio]


async def _wait_for(pilot, condition: Callable[[], bool], timeout: float = 12.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        await pilot.pause(delay=0.2)
    return condition()


def _panel(app: KlipperApp) -> TemperatureWidget:
    return app.screen.query_one("#temperatures", TemperatureWidget)


async def test_dashboard_shows_heaters_with_history(
    moonraker_url: str, printer_ready: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chart starts with the values that Moonraker has stored."""
    monkeypatch.setenv("TERM", "xterm-256color")
    app = KlipperApp(printer_url=moonraker_url, poll_interval=1.0, api_key=API_KEY)
    async with app.run_test(size=(120, 40)) as pilot:
        assert await _wait_for(
            pilot, lambda: {"extruder", "heater_bed"} <= {*_panel(app)._heater_data}
        )
        assert await _wait_for(pilot, lambda: app._history_loaded)
        samples = app._history.samples("extruder")
        assert len(samples) > 5
        assert samples[-1].time - samples[0].time > 5

        text = _panel(app).render().plain
        assert "Hotend" in text
        assert "Bed" in text
        assert "10 min ago" in text


async def test_setting_hotend_target_reflects_in_chart(
    moonraker_url: str, printer_ready: bool
) -> None:
    """A target set by another client is on the screen after the next poll."""
    from moonraker_client import MoonrakerClient
    from moonraker_client.helpers import set_hotend_temp

    app = KlipperApp(printer_url=moonraker_url, poll_interval=1.0, api_key=API_KEY)
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            assert await _wait_for(pilot, lambda: "extruder" in _panel(app)._heater_data)
            with MoonrakerClient(base_url=moonraker_url, timeout=15.0, api_key=API_KEY) as client:
                set_hotend_temp(client, 35.0)
            assert await _wait_for(pilot, lambda: "target 35" in _panel(app).render().plain)
            assert app._history.samples("extruder")[-1].target == pytest.approx(35.0, abs=0.5)
    finally:
        with (
            contextlib.suppress(Exception),
            MoonrakerClient(base_url=moonraker_url, timeout=15.0, api_key=API_KEY) as client,
        ):
            set_hotend_temp(client, 0.0)
