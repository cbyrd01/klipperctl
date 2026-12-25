"""The temperature panel of the dashboard: numbers for all, and charts where they fit."""

from __future__ import annotations

from typing import NamedTuple

from rich.text import Text
from textual.widget import Widget

from klipperctl.tui.history import Reading, TemperatureHistory
from klipperctl.tui.widgets.heater_chart import (
    Scale,
    friendly_name,
    line_style,
    reading,
    render_chart,
)

#: They get a chart even when they are off.
_MAIN_HEATERS = ("extruder", "heater_bed")
_HEATERS = ("extruder", "heater_bed", "heater_generic")

_MIN_ROWS, _MAX_ROWS = 5, 11  # odd, so that the middle of the scale has a row
_MIN_WIDTH = 28

Readings = dict[str, Reading]


class Plan(NamedTuple):
    """Which heaters get a chart, and how many rows of it."""

    charts: tuple[str, ...]
    rows: int
    blank_lines: bool


def plan_charts(heaters: list[str], lines: int, height: int) -> Plan:
    """Fit charts below the ``lines`` of numbers, for the first heaters if not for all."""
    free = height - lines
    for count in range(len(heaters), 0, -1):
        rows = free // count - 1  # one for the time axis
        rows = min(_MAX_ROWS, rows - 1 + rows % 2)
        if rows >= _MIN_ROWS:
            blank_lines = free - count * (rows + 1) >= count
            return Plan(tuple(heaters[:count]), rows, blank_lines)
    return Plan((), 0, False)


class TemperatureWidget(Widget):
    """Shows the temperature of each heater and sensor.

    The numbers of all of them come first. Charts get the rows that are left.
    """

    DEFAULT_CSS = """
    TemperatureWidget {
        height: 100%;
        padding: 0 1;
        border: solid $primary;
        border-title-style: bold;
    }
    """

    BORDER_TITLE = "Temperatures"

    def __init__(self, charts: bool = True, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self._charts_enabled = charts
        self._heater_data: Readings = {}
        self._heaters_off = False
        self._history = TemperatureHistory()
        self._now = 0.0
        self._gap = 6.0
        self._scales: dict[str, Scale] = {}

    def update_temperatures(
        self,
        heaters: Readings,
        heaters_off: bool = False,
        history: TemperatureHistory | None = None,
        now: float = 0.0,
        gap: float = 6.0,
    ) -> None:
        """Show new readings.

        Args:
            heaters: ``(temperature, target)`` by Klipper's name. The temperature is None
                before the first measurement. The target is 0 for a heater that is off, and
                None for a sensor.
            heaters_off: Klipper isn't ready. It keeps the targets, but not the power.
            history: The samples for the charts.
            now: The time at the right edge of the charts.
            gap: Samples more than this many seconds apart are not connected.
        """
        self._heater_data = dict(heaters)
        self._heaters_off = heaters_off
        if history is not None:
            self._history = history
        self._now = now
        self._gap = gap
        self.refresh()

    def render(self) -> Text:
        size = self.content_size
        return self._render_panel(size.width, size.height)

    def _render_panel(self, width: int, height: int) -> Text:
        if not self._heater_data:
            return Text("Waiting for data...", style="dim")
        names = sorted(self._heater_data, key=_order)
        charted = [name for name in names if self._can_have_chart(name)]
        # With room for one chart only, a heater that is on is more interesting.
        charted.sort(key=lambda name: not self._target(name))
        plan = Plan((), 0, False)
        if self._charts_enabled and width >= _MIN_WIDTH:
            plan = plan_charts(charted, len(names), height)

        labels = {name: friendly_name(name) for name in names}
        label_width = min(16, max(len(label) for label in labels.values()))
        lines: list[Text] = []
        for name in names:
            temperature, target = self._heater_data[name]
            samples = self._history.samples(name)
            lines.append(
                reading(
                    labels[name][:label_width].ljust(label_width),
                    temperature,
                    target,
                    samples=samples,
                    width=width,
                    heaters_off=self._heaters_off,
                )
            )
            if name in plan.charts:
                values = [s.temperature for s in samples]
                if temperature is not None:
                    values.append(temperature)
                active = self._target(name)
                low, high = self._scales.setdefault(name, Scale()).update(
                    self._now, values, active
                )
                style = line_style(temperature, active)
                chart = render_chart(
                    samples, self._now, width, plan.rows, low, high, self._gap, style
                )
                lines.extend(chart.split("\n"))
                if plan.blank_lines:
                    lines.append(Text())
        if height == 1:
            del lines[1:]
        elif len(lines) > height > 0:
            hidden = len(lines) - height + 1
            lines[height - 1 :] = [Text(f"… {hidden} more", style="dim")]
        return Text("\n").join(lines)

    def _target(self, name: str) -> float:
        return 0.0 if self._heaters_off else self._heater_data[name][1] or 0.0

    def _can_have_chart(self, name: str) -> bool:
        if name in _MAIN_HEATERS:
            return True
        return name.startswith(_HEATERS) and self._target(name) > 0


def _order(name: str) -> tuple[int, str]:
    """Hotends, bed, other heaters, then the rest."""
    for position, kind in enumerate(_HEATERS):
        if name.startswith(kind):
            return position, name
    return len(_HEATERS), name
