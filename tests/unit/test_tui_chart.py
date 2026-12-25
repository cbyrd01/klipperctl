"""The temperature chart: history, scale and drawing, without a running app."""

from __future__ import annotations

import pytest

pytest.importorskip("textual")

from klipperctl.tui.history import Sample, TemperatureHistory
from klipperctl.tui.widgets.heater_chart import (
    Scale,
    draw_line,
    friendly_name,
    reading,
    render_chart,
)

NOW = 100_000.0
GAP = 6.0
BLANK = chr(0x2800)


def steady(value: float, target: float = 0.0, seconds: int = 600, step: int = 2) -> list[Sample]:
    return [Sample(NOW - s, value, target) for s in range(seconds, -1, -step)]


class TestHistory:
    def test_add(self) -> None:
        history = TemperatureHistory()
        history.add(NOW, {"extruder": (21.0, 0.0), "temperature_sensor pi": (40.0, None)})
        assert history.samples("extruder") == [Sample(NOW, 21.0, 0.0)]
        assert history.samples("temperature_sensor pi") == [Sample(NOW, 40.0, 0.0)]
        assert history.samples("unknown") == []

    def test_forgets_what_the_chart_no_longer_shows(self) -> None:
        history = TemperatureHistory()
        for second in range(0, 2000, 2):
            history.add(NOW + second, {"extruder": (21.0, 0.0)})
        assert 300 <= len(history.samples("extruder")) < 330

    def test_ignores_samples_from_before_the_clock_was_set_back(self) -> None:
        history = TemperatureHistory()
        history.add(NOW + 3600, {"extruder": (99.0, 0.0)})
        history.add(NOW, {"extruder": (21.0, 0.0)})
        assert [s.temperature for s in history.samples("extruder")] == [21.0]

    def test_load(self) -> None:
        """One value per second, the newest last."""
        history = TemperatureHistory()
        history.load(NOW, {"extruder": {"temperatures": [1.0, 2.0, 3.0], "targets": [0, 5, 5]}})
        assert history.samples("extruder") == [
            Sample(NOW - 2, 1.0, 0.0),
            Sample(NOW - 1, 2.0, 5.0),
            Sample(NOW, 3.0, 5.0),
        ]

    def test_load_keeps_only_ten_minutes(self) -> None:
        history = TemperatureHistory()
        history.load(NOW, {"extruder": {"temperatures": [20.0] * 5000}})
        assert 600 <= len(history.samples("extruder")) < 640

    def test_load_fills_only_the_time_without_own_samples(self) -> None:
        """Klipper keeps the targets after a shutdown, so the store has them too."""
        history = TemperatureHistory()
        for second in (-100, -1, 1):
            history.add(NOW + second, {"extruder": (50.0, 0.0)})
        store = {"extruder": {"temperatures": [20.0] * 4, "targets": [210.0] * 4}}
        history.load(NOW, store, since=NOW - 100)
        assert [(s.time - NOW, s.target) for s in history.samples("extruder")] == [
            (-100, 0.0),
            (-3, 210.0),
            (-2, 210.0),
            (-1, 0.0),
            (1, 0.0),
        ]

    def test_load_keeps_a_known_gap(self) -> None:
        """Moonraker repeats the last values while Klipper is gone."""
        history = TemperatureHistory()
        history.add(NOW - 50, {"extruder": (50.0, 0.0)})
        history.load(NOW, {"extruder": {"temperatures": [20.0] * 100}}, since=NOW - 3)
        assert [s.time - NOW for s in history.samples("extruder")] == [-50, -2, -1, 0]

    def test_load_fills_the_time_before_the_first_answer(self) -> None:
        """Klipper answered from -3 on, but had no values until -1."""
        history = TemperatureHistory()
        history.add(NOW, {"extruder": (50.0, 0.0)})
        store = {"extruder": {"temperatures": [20.0] * 7}}
        history.load(NOW, store, since=NOW - 1.5, before=NOW - 3.5)
        assert [s.time - NOW for s in history.samples("extruder")] == [-6, -5, -4, -1, 0]

    def test_load_fills_nothing_twice(self) -> None:
        history = TemperatureHistory()
        store = {"extruder": {"temperatures": [20.0] * 4}}
        history.load(NOW, store, since=0.0, before=NOW)
        assert [s.time - NOW for s in history.samples("extruder")] == [-3, -2, -1, 0]

    def test_load_skips_missing_values(self) -> None:
        """A sensor can report none for a while."""
        history = TemperatureHistory()
        history.load(NOW, {"x": {"temperatures": [1.0, None, 3.0], "targets": [None]}})
        assert [s.time - NOW for s in history.samples("x")] == [-2, 0]

    def test_zero_is_no_measurement(self) -> None:
        """Klipper reports exactly 0.0 until a heater or sensor has its first measurement."""
        history = TemperatureHistory()
        history.add(NOW, {"extruder": (None, 0.0)})
        assert history.samples("extruder") == []
        history.load(NOW, {"extruder": {"temperatures": [195.0, 0.0, 0.0, 190.0]}})
        assert [s.temperature for s in history.samples("extruder")] == [195.0, 190.0]


def store_of(**heaters: tuple[list[float], list[float]]) -> dict[str, dict[str, list[float]]]:
    """A temperature store from ``(targets, powers)``."""
    return {
        name: {"temperatures": [50.0] * len(targets), "targets": targets, "powers": powers}
        for name, (targets, powers) in heaters.items()
    }


class TestLoadAfterAStop:
    """Klipper keeps the targets after an emergency stop, but sets the power to 0."""

    def targets(self, store: dict[str, dict[str, list[float]]], name: str) -> list[float]:
        history = TemperatureHistory()
        history.load(NOW, store, stopped=True)
        return [s.target for s in history.samples(name)]

    def test_target_ends_with_the_power(self) -> None:
        store = store_of(extruder=([200.0] * 5, [0.4, 0.0, 0.4, 0.0, 0.0]))
        assert self.targets(store, "extruder") == [200, 200, 200, 0, 0]

    def test_the_heater_that_was_on_last_marks_the_stop(self) -> None:
        """The bed was above its target, so its power was 0 before the stop too."""
        store = store_of(
            extruder=([200.0] * 5, [0.4, 0.4, 0.4, 0.0, 0.0]),
            heater_bed=([60.0] * 5, [0.0] * 5),
        )
        assert self.targets(store, "heater_bed") == [60, 60, 60, 0, 0]

    def test_no_target_when_the_stop_is_not_in_the_store(self) -> None:
        """Without measurements, Klipper doesn't update the power either."""
        store = store_of(
            extruder=([200.0] * 3, [0.4] * 3), heater_bed=([60.0, 60.0, 0.0], [0.4, 0.4, 0.0])
        )
        assert self.targets(store, "extruder") == [0, 0, 0]
        assert self.targets(store, "heater_bed") == [60, 60, 0]

    def test_power_does_not_matter_while_klipper_is_ready(self) -> None:
        history = TemperatureHistory()
        history.load(NOW, store_of(extruder=([200.0] * 3, [0.0] * 3)))
        assert [s.target for s in history.samples("extruder")] == [200, 200, 200]


class TestScale:
    @pytest.mark.parametrize(
        ("values", "target", "expected"),
        [
            ([209.8, 210.3], 210.0, (205, 215)),
            ([206.0, 210.3], 210.0, (205, 215)),
            ([204.0, 210.3], 210.0, (200, 220)),
            ([25.0, 214.0], 210.0, (0, 250)),
            ([24.1, 24.4], 0.0, (20, 30)),
            ([29.8, 30.3], 0.0, (25, 35)),
            ([-3.0, 1.0], 0.0, (-5, 5)),
            ([60.0], 212.5, (0, 250)),
            ([25.0, 262.0], 260.0, (0, 300)),
        ],
    )
    def test_range(
        self, values: list[float], target: float, expected: tuple[float, float]
    ) -> None:
        assert Scale().update(NOW, values, target) == expected

    def test_grows_at_once_and_shrinks_later(self) -> None:
        scale = Scale()
        assert scale.update(NOW, [210.0], 210.0) == (205, 215)
        assert scale.update(NOW + 2, [203.0, 210.0], 210.0) == (200, 220)
        for second in range(4, 32, 2):
            assert scale.update(NOW + second, [210.0], 210.0) == (200, 220)
        assert scale.update(NOW + 34, [210.0], 210.0) == (205, 215)

    def test_does_not_shrink_while_values_come_and_go(self) -> None:
        scale = Scale()
        for second in range(0, 200, 20):
            assert scale.update(NOW + second, [203.0], 210.0) == (200, 220)
            assert scale.update(NOW + second + 10, [210.0], 210.0) == (200, 220)


def columns_with_a_line(rows: list[str]) -> set[int]:
    return {x for row in rows for x, char in enumerate(row) if BLANK < char <= chr(0x28FF)}


class TestLine:
    def draw(self, samples: list[Sample], low: float = 205, high: float = 215) -> list[str]:
        cells = draw_line(samples, NOW, columns=30, rows=5, low=low, high=high, gap=GAP)
        return ["".join(char for char, _ in row) for row in cells]

    def test_flat_line_covers_the_width_in_the_middle_row(self) -> None:
        rows = self.draw(steady(210.0))
        assert columns_with_a_line(rows) == set(range(30))
        assert columns_with_a_line([rows[2]]) == set(range(30))

    def test_position(self) -> None:
        assert columns_with_a_line([self.draw(steady(215.0))[0]]) == set(range(30))
        assert columns_with_a_line([self.draw(steady(205.0))[4]]) == set(range(30))

    def test_small_difference_is_small(self) -> None:
        """60.2 with target 60 used to be a row above the target line, which was 2 °C."""
        rows = self.draw(steady(60.2, 60.0), 55, 65)
        assert columns_with_a_line([rows[2]]) == set(range(30))

    def test_short_dip_is_visible(self) -> None:
        """A column is 20 s here."""
        samples = [
            s._replace(temperature=206.0) if s.time == NOW - 300 else s for s in steady(210.0)
        ]
        assert columns_with_a_line([self.draw(samples)[4]])

    def test_few_samples_are_on_the_right(self) -> None:
        assert columns_with_a_line(self.draw(steady(210.0, seconds=30))) == {28, 29}

    def test_gap_stays_a_gap(self) -> None:
        samples = [s for s in steady(210.0) if not NOW - 400 < s.time < NOW - 200]
        assert columns_with_a_line(self.draw(samples)) == {*range(0, 10), *range(19, 30)}

    def test_slow_samples_are_connected(self) -> None:
        cells = draw_line(steady(210.0, step=5), NOW, 300, 5, 205, 215, GAP)
        assert columns_with_a_line(["".join(c for c, _ in row) for row in cells]) == set(
            range(300)
        )

    def test_target_line_is_only_where_there_was_a_target(self) -> None:
        samples = [s._replace(target=210.0 if s.time > NOW - 300 else 0.0) for s in steady(206.0)]
        row = self.draw(samples)[2]
        assert set(row[:14]) == {" "}
        assert set(row[16:]) == {"╌"}

    def test_line_does_not_move_between_updates(self) -> None:
        """Values must not jump between columns while the time goes on."""
        ramp = [Sample(NOW - s, 215 - s / 60, 0.0) for s in range(600, -1, -2)]
        one = draw_line(ramp, NOW, 30, 5, 205, 215, GAP)
        two = draw_line(ramp, NOW + 1, 30, 5, 205, 215, GAP)
        assert [row[:29] for row in one] == [row[:29] for row in two]


class TestText:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("extruder", "Hotend"),
            ("extruder1", "Hotend 1"),
            ("heater_bed", "Bed"),
            ("heater_generic chamber", "chamber"),
            ("temperature_sensor raspberry_pi", "raspberry_pi"),
            ("temperature_fan exhaust", "Fan (exhaust)"),
            ("tmc2240 stepper_x", "tmc2240 stepper_x"),
        ],
    )
    def test_friendly_name(self, name: str, expected: str) -> None:
        assert friendly_name(name) == expected

    @pytest.mark.parametrize(
        ("width", "expected"),
        [
            (60, "Hotend 150.0 °C  target 210  -60.0  +1.3/s"),
            (36, "Hotend 150.0 °C  target 210  -60.0"),
            (30, "Hotend 150.0 °C  target 210"),
            (16, "Hotend 150.0 °C"),
        ],
    )
    def test_reading_fits(self, width: int, expected: str) -> None:
        samples = [Sample(NOW - s, 150 - 1.3 * s, 210.0) for s in range(20, -1, -2)]
        text = reading("Hotend", 150.0, 210.0, samples=samples, width=width)
        assert text.plain == expected

    def test_reading_without_a_measurement(self) -> None:
        samples = [Sample(NOW - s, 150 - 1.3 * s, 210.0) for s in range(20, -1, -2)]
        text = reading("Hotend", None, 210.0, samples=samples, width=60)
        assert text.plain == "Hotend  --.- °C  target 210"

    def test_reading_without_a_trend(self) -> None:
        text = reading("Hotend", 210.0, 210.0, samples=steady(210.0), width=60)
        assert text.plain == "Hotend 210.0 °C  target 210  +0.0"

    @pytest.mark.parametrize(
        ("target", "off", "expected"),
        [
            (0.0, False, "Bed  24.0 °C  off"),
            (None, False, "Bed  24.0 °C"),
            (60.0, True, "Bed  24.0 °C  off (was 60)"),
            (0.0, True, "Bed  24.0 °C  off"),
            (None, True, "Bed  24.0 °C"),
        ],
    )
    def test_reading_off(self, target: float | None, off: bool, expected: str) -> None:
        text = reading("Bed", 24.0, target, samples=[], width=60, heaters_off=off)
        assert text.plain == expected

    def test_chart_has_a_scale_and_a_time_axis(self) -> None:
        lines = render_chart(steady(210.0, 210.0), NOW, 36, 7, 205, 215, GAP).plain.split("\n")
        assert len(lines) == 8
        assert all(len(line) == 36 for line in lines)
        assert [line[:5] for line in lines[:7]] == [
            "215 ┤",
            "    │",
            "    │",
            "210 ┤",
            "    │",
            "    │",
            "205 ┤",
        ]
        assert lines[7].startswith("    └10 min ago")
        assert "5 min" in lines[7]
        assert lines[7].endswith("now")
