"""The live tests only run against a printer that somebody named."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import pytest_collection_modifyitems

FUNCTIONAL = sorted((Path(__file__).parent.parent / "functional").glob("*.py"))


def skipped(functional_flag: bool) -> list[bool]:
    markers: dict[str, list[Any]] = {"live": [], "unit": []}
    items = [
        SimpleNamespace(keywords={"functional"}, add_marker=markers["live"].append),
        SimpleNamespace(keywords=set(), add_marker=markers["unit"].append),
    ]
    config = SimpleNamespace(getoption=lambda _name: functional_flag)
    pytest_collection_modifyitems(config, items)  # type: ignore[arg-type]
    return [bool(markers["live"]), bool(markers["unit"])]


@pytest.mark.parametrize(
    ("flag", "url", "live_is_skipped"),
    [(True, "http://a.test", False), (True, "", True), (False, "http://a.test", True)],
)
def test_needs_the_flag_and_a_url(
    monkeypatch: pytest.MonkeyPatch, flag: bool, url: str, live_is_skipped: bool
) -> None:
    monkeypatch.setenv("MOONRAKER_URL", url)
    assert skipped(flag) == [live_is_skipped, False]


@pytest.mark.parametrize("path", FUNCTIONAL, ids=lambda path: path.name)
def test_no_fixed_address(path: Path) -> None:
    assert not re.search(r"https?://|localhost|:7125", path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", FUNCTIONAL, ids=lambda path: path.name)
def test_connections_use_the_api_key(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    calls = re.findall(r"(?:MoonrakerClient|KlipperApp)\(([^)]+)\)", source)
    assert [call for call in calls if "url=" in call and "api_key=" not in call] == []
