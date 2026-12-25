"""The temperatures of the last minutes, for the charts of the dashboard."""

from __future__ import annotations

import math
import sys
from collections import deque
from collections.abc import Mapping
from typing import Any, NamedTuple, Optional

#: Seconds that the charts show.
WINDOW = 600.0

#: Klipper's temperature of a heater or sensor before the first measurement. It says that it
#: is ready up to a second or so earlier.
UNMEASURED = 0.0

# The oldest column needs the sample before it, to draw the line up to the edge.
_KEEP = WINDOW + 30


#: ``(temperature, target)``. No temperature: not measured yet. No target: a sensor.
Reading = tuple[Optional[float], Optional[float]]


class Sample(NamedTuple):
    time: float  # seconds, wall clock, so that a sleeping computer leaves a gap
    temperature: float
    target: float  # 0 is off, or a sensor


class TemperatureHistory:
    """Samples per heater and sensor, from polls and from Moonraker's temperature store."""

    def __init__(self) -> None:
        self._samples: dict[str, deque[Sample]] = {}

    def samples(self, name: str) -> list[Sample]:
        """The samples of a heater or sensor, oldest first."""
        return list(self._samples.get(name, ()))

    def add(self, now: float, readings: Mapping[str, Reading]) -> None:
        """Add the ``(temperature, target)`` of one poll."""
        for name, (temperature, target) in readings.items():
            if temperature is None:
                continue
            samples = self._samples.setdefault(name, deque())
            while samples and samples[-1].time > now:  # the clock was set back
                samples.pop()
            samples.append(Sample(now, temperature, target or 0.0))
            while samples[0].time < now - _KEEP:
                samples.popleft()

    def load(
        self,
        now: float,
        store: Any,
        since: float = 0.0,
        stopped: bool = False,
        before: float = 0.0,
    ) -> None:
        """Take over an answer of ``/server/temperature_store``, received at ``now``.

        It has one value per second. They fill the time between ``since``, the last answer
        before a gap, and our next own sample. Our own samples are better: Moonraker repeats
        the last values while Klipper is gone.

        ``before``: Take the values from before this time too, the first answer that we got. The
        time from there to ``since`` stays as we saw it, also if there were no values.

        ``stopped``: Klipper has shut down. It keeps the targets, and so does the store, but the
        heaters are off. Their targets end where the power went to 0, or are left out if the
        store doesn't show that.
        """
        if not isinstance(store, dict):
            return
        off = _seconds_without_power(store) if stopped else 0
        for name, sensor in store.items():
            values = sensor.get("temperatures") if isinstance(sensor, dict) else None
            if not isinstance(values, list):
                continue
            targets = _list(sensor, "targets")
            if off and targets and targets[-1]:
                targets = [*targets[:-off], *[0.0] * min(off, len(targets))]
            loaded = _parse(now, values, targets)
            known = self._samples.get(name, ())
            start = min(before, since, known[0].time if known else math.inf)
            older = [sample for sample in loaded if sample.time < start]
            earlier = [sample for sample in known if sample.time <= since]
            after = [sample for sample in known if sample.time > since]
            end = after[0].time if after else math.inf
            filled = [sample for sample in loaded if since < sample.time < end]
            self._samples[name] = deque([*older, *earlier, *filled, *after])


def _list(sensor: Any, field: str) -> list[Any]:
    values = sensor.get(field) if isinstance(sensor, dict) else None
    return values if isinstance(values, list) else []


def _seconds_without_power(store: dict[str, Any]) -> int:
    """How long no heater has had power, at the end of the store.

    All of them stop together, so the one that had power last tells when. Before the stop,
    a heater above its target has no power either. If one still has power in its last value,
    the time of the stop isn't known, and the answer is longer than any store.
    """
    runs = []
    for sensor in store.values():
        targets, powers = _list(sensor, "targets"), _list(sensor, "powers")
        if targets and targets[-1] and powers:
            runs.append(
                next((n for n, power in enumerate(reversed(powers)) if power), len(powers))
            )
    return min(runs, default=0) or sys.maxsize


def _parse(now: float, values: list[Any], targets: list[Any]) -> list[Sample]:
    samples = []
    for age in range(min(len(values), int(_KEEP)) - 1, -1, -1):
        temperature = values[-1 - age]
        target = targets[-1 - age] if age < len(targets) else 0.0
        if _is_number(temperature) and temperature != UNMEASURED:
            samples.append(Sample(now - age, temperature, target if _is_number(target) else 0.0))
    return samples


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
