"""The temperatures of the last minutes, for the charts of the dashboard."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from typing import Any, NamedTuple

#: Seconds that the charts show.
WINDOW = 600.0

# The oldest column needs the sample before it, to draw the line up to the edge.
_KEEP = WINDOW + 30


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

    def add(self, now: float, readings: Mapping[str, tuple[float, float | None]]) -> None:
        """Add the ``(temperature, target)`` of one poll."""
        for name, (temperature, target) in readings.items():
            samples = self._samples.setdefault(name, deque())
            while samples and samples[-1].time > now:  # the clock was set back
                samples.pop()
            samples.append(Sample(now, temperature, target or 0.0))
            while samples[0].time < now - _KEEP:
                samples.popleft()

    def load(self, now: float, store: Any, since: float = 0.0) -> None:
        """Take over an answer of ``/server/temperature_store``, received at ``now``.

        It has one value per second. Samples from other times stay: older ones if Moonraker
        has restarted, and newer ones if a poll was faster. Nothing from before ``since`` is
        taken over: Moonraker repeats the last values while Klipper is gone, and the gap
        in our own samples is right.
        """
        if not isinstance(store, dict):
            return
        for name, sensor in store.items():
            values = sensor.get("temperatures") if isinstance(sensor, dict) else None
            if not isinstance(values, list):
                continue
            targets = sensor.get("targets")
            loaded = _parse(now, values, targets if isinstance(targets, list) else [])
            loaded = [sample for sample in loaded if sample.time > since]
            if not loaded:
                continue
            known = self._samples.get(name, ())
            self._samples[name] = deque(
                [
                    *(s for s in known if s.time < loaded[0].time),
                    *loaded,
                    *(s for s in known if s.time > loaded[-1].time),
                ]
            )


def _parse(now: float, values: list[Any], targets: list[Any]) -> list[Sample]:
    samples = []
    for age in range(min(len(values), int(_KEEP)) - 1, -1, -1):
        temperature = values[-1 - age]
        target = targets[-1 - age] if age < len(targets) else 0.0
        if _is_number(temperature):
            samples.append(Sample(now - age, temperature, target if _is_number(target) else 0.0))
    return samples


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)
