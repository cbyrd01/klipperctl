"""Shared test fixtures for klipperctl."""

from __future__ import annotations

import os

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--functional",
        action="store_true",
        default=False,
        help="Run functional tests against a live Moonraker server",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    reason = ""
    if not config.getoption("--functional"):
        reason = "Need --functional flag to run"
    elif not os.environ.get("MOONRAKER_URL"):
        reason = "MOONRAKER_URL is not set"
    if reason:
        skip = pytest.mark.skip(reason=reason)
        for item in items:
            if "functional" in item.keywords:
                item.add_marker(skip)
