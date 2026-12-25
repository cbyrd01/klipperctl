"""Draws the temperature of a heater over time, with a scale and a time axis.

The line is made of braille characters, which have 2x4 dots per cell. In a scale of 10 °C
and 7 rows, a dot is 0.4 °C.
"""

from __future__ import annotations

import math

from rich.text import Text

from klipperctl.output import printable
from klipperctl.tui.history import WINDOW, Sample

#: Columns of the scale at the left.
GUTTER = 5

_SPANS = (10, 20, 50, 100, 200, 250, 300, 400, 500, 1000, 2000)
_DOTS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))

Cell = tuple[str, str]


class Scale:
    """The range of temperatures that a chart shows.

    It grows at once when a value doesn't fit, and shrinks only after a while, so that the
    chart doesn't jump.
    """

    SHRINK_AFTER = 30.0  # seconds

    def __init__(self) -> None:
        self._range: tuple[float, float] | None = None
        self._too_large_since: float | None = None

    def update(self, now: float, values: list[float], target: float) -> tuple[float, float]:
        """The range for the visible values and the current target (0 if there is none)."""
        needed = [*values, target] if target > 0 else values or [20.0]
        ideal = _ideal_range(min(needed), max(needed), target)
        if self._range is None or min(needed) < self._range[0] or max(needed) > self._range[1]:
            self._range = ideal
        if ideal == self._range:
            self._too_large_since = None
        elif self._too_large_since is None:
            self._too_large_since = now
        elif now - self._too_large_since >= self.SHRINK_AFTER:
            self._range, self._too_large_since = ideal, None
        return self._range


def _ideal_range(lowest: float, highest: float, target: float) -> tuple[float, float]:
    if target > 0:  # in the middle, if everything is close to it
        middle = round(target)
        for half in (5, 10):
            if middle - half <= lowest and highest <= middle + half:
                return middle - half, middle + half
    for span in _SPANS:
        low = math.floor(lowest / (span / 2)) * span // 2
        if highest <= low + span:
            return low, low + span
    return lowest, highest


def draw_line(
    samples: list[Sample],
    now: float,
    columns: int,
    rows: int,
    low: float,
    high: float,
    gap: float,
) -> list[list[Cell]]:
    """The line and the target as rows of ``(character, style)``, newest at the right.

    Samples more than ``gap`` seconds apart are not connected.
    """
    width, height = columns * 2, rows * 4
    seconds_per_dot = WINDOW / width
    newest = math.floor(now / seconds_per_dot)
    dots = [[0] * columns for _ in range(rows)]
    targets = [0.0] * columns

    def to_y(value: float) -> int:
        y = round((height - 1) * (1 - (value - low) / (high - low)))
        return max(0, min(height - 1, y))

    def mark(x: int, y_from: int, y_to: int, target: float) -> None:
        if not 0 <= x < width:
            return
        for y in range(min(y_from, y_to), max(y_from, y_to) + 1):
            dots[y // 4][x // 2] |= _DOTS[y % 4][x % 2]
        targets[x // 2] = target

    previous: tuple[int, Sample] | None = None
    for sample in samples:
        x = width - 1 - (newest - math.floor(sample.time / seconds_per_dot))
        y = to_y(sample.temperature)
        if previous is None or sample.time - previous[1].time > gap:
            mark(x, y, y, sample.target)
        else:
            old_x, old = previous
            last_y = to_y(old.temperature)
            steps = max(1, x - old_x)
            for step in range(1, steps + 1):
                part = old.temperature + (sample.temperature - old.temperature) * step / steps
                mark(x - steps + step, last_y, to_y(part), sample.target)
                last_y = to_y(part)
        previous = x, sample

    cells: list[list[Cell]] = [[(" ", "")] * columns for _ in range(rows)]
    for column, target in enumerate(targets):
        if low <= target <= high and target > 0:
            cells[to_y(target) // 4][column] = ("╌", "magenta")
        for row in range(rows):
            if dots[row][column]:
                cells[row][column] = (chr(0x2800 + dots[row][column]), "bold")
    return cells


def render_chart(
    samples: list[Sample],
    now: float,
    width: int,
    rows: int,
    low: float,
    high: float,
    gap: float,
    style: str = "",
) -> Text:
    """The chart with its scale, and the time axis below: ``rows + 1`` lines."""
    columns = width - GUTTER
    labels = {0: high, rows // 2: (low + high) / 2, rows - 1: low}
    text = Text()
    for number, row in enumerate(draw_line(samples, now, columns, rows, low, high, gap)):
        label = f"{labels[number]:>3.0f} ┤" if number in labels else "    │"
        text.append(label, style="dim")
        for char, cell_style in row:
            text.append(char, style=style if cell_style == "bold" else cell_style)
        text.append("\n")
    text.append("    └" + _time_axis(columns), style="dim")
    return text


def _time_axis(columns: int) -> str:
    axis = ["─"] * columns
    start, middle = f"{WINDOW / 60:.0f} min ago", f"{WINDOW / 120:.0f} min"
    axis[: len(start)] = start
    half = columns // 2
    if half > len(start) and half + len(middle) < columns - 3:
        axis[half : half + len(middle)] = middle
    axis[-3:] = "now"
    return "".join(axis)


def friendly_name(name: str) -> str:
    """Short label for a Klipper heater or sensor."""
    if name == "heater_bed":
        return "Bed"
    if name.startswith("extruder"):
        return f"Hotend {name[len('extruder') :]}".strip()
    kind, _, own_name = name.partition(" ")
    if kind in ("heater_generic", "temperature_sensor"):
        return printable(own_name)
    if kind == "temperature_fan":
        return f"Fan ({printable(own_name)})"
    return printable(name)


def line_style(temperature: float | None, target: float) -> str:
    """Green at the target, yellow on the way, cyan without one."""
    if target <= 0:
        return "cyan"
    at_target = temperature is not None and abs(temperature - target) < 3
    return "bold green" if at_target else "bold yellow"


def _trend(samples: list[Sample]) -> float:
    """Degrees per second over the last ten seconds, or 0 if they aren't known."""
    if not samples:
        return 0.0
    newest = samples[-1]
    recent = [s for s in samples if 5 <= newest.time - s.time <= 12]
    if not recent:
        return 0.0
    return (newest.temperature - recent[0].temperature) / (newest.time - recent[0].time)


def reading(
    label: str,
    temperature: float | None,
    target: float | None,
    *,
    samples: list[Sample],
    width: int,
    heaters_off: bool = False,
) -> Text:
    """One line with the numbers, and as many details as fit.

    ``temperature`` is None before the first measurement. ``target`` is 0 for a heater that is
    off, and None for a sensor.
    """
    number = "  --.- °C" if temperature is None else f" {temperature:5.1f} °C"
    if len(label) + len(number) > width:
        label = label[: max(0, width - len(number) - 1)] + "…"
    active = target if target and not heaters_off else 0.0
    text = Text()
    text.append(label, style="bold")
    text.append(number, style=line_style(temperature, active))
    details: list[Cell] = []
    if active:
        details.append((f"target {active:.0f}", "magenta"))
        if temperature is not None:
            details.append((f"{temperature - active:+.1f}", ""))
    elif target is not None:
        details.append((f"off (was {target:.0f})" if target else "off", "dim"))
    trend = _trend(samples) if temperature is not None else 0.0
    if target is not None and abs(trend) >= 0.1:
        details.append((f"{trend:+.1f}/s", ""))
    for detail, style in details:
        if text.cell_len + 2 + len(detail) > width:
            break
        text.append("  ")
        text.append(detail, style=style)
    return text
