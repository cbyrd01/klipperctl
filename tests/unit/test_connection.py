"""Which URL and API key a command uses, and what it says when they are wrong."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner, Result
from moonraker_client.exceptions import MoonrakerAuthError, MoonrakerConnectionError

from klipperctl.cli import cli

CONFIG = """
default_printer = "voron"

[printers.voron]
url = "http://voron.test:7125"
api_key = "voron-key"

[printers.ender]
url = "http://ender.test"
api_key = "ender-key"

[printers.open]
url = "http://open.test:7125"
"""


@pytest.fixture(autouse=True)
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MOONRAKER_URL", raising=False)
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)
    path = tmp_path / "klipperctl" / "config.toml"
    path.parent.mkdir()
    path.write_text(CONFIG)
    return path


def run(*args: str, error: Exception | None = None) -> tuple[Result, MagicMock]:
    """Run a command with the HTTP client replaced. Returns the constructor's mock too."""
    with patch("klipperctl.client.MoonrakerClient") as factory:
        factory.return_value.printer_info.side_effect = error
        factory.return_value.printer_info.return_value = {"state": "ready"}
        result = CliRunner().invoke(cli, [*args, "printer", "info"])
    return result, factory


def connection(*args: str) -> tuple[str, str | None]:
    result, factory = run(*args)
    assert factory.called, result.output
    kwargs = factory.call_args[1]
    return kwargs["base_url"], kwargs["api_key"]


class TestSavedKey:
    def test_default_profile(self) -> None:
        assert connection() == ("http://voron.test:7125", "voron-key")

    def test_is_not_sent_to_another_url(self) -> None:
        assert connection("--url", "http://other.test:7125") == ("http://other.test:7125", None)

    def test_is_not_sent_to_another_url_from_the_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MOONRAKER_URL", "http://other.test:7125")
        assert connection() == ("http://other.test:7125", None)

    def test_is_not_sent_to_another_port_or_scheme(self) -> None:
        assert connection("--url", "http://voron.test:7126")[1] is None
        assert connection("--url", "https://voron.test:7125")[1] is None

    def test_belongs_to_the_profile_with_that_url(self) -> None:
        assert connection("--url", "http://ender.test")[1] == "ender-key"

    @pytest.mark.parametrize(
        "url", ["http://voron.test:7125/", "HTTP://Voron.Test:7125", "http://voron.test:7125"]
    )
    def test_ignores_spelling_of_the_url(self, url: str) -> None:
        assert connection("--url", url)[1] == "voron-key"

    def test_ignores_an_explicit_default_port(self) -> None:
        assert connection("--url", "http://ender.test:80/")[1] == "ender-key"

    def test_a_given_key_wins(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MOONRAKER_API_KEY", "env-key")
        assert connection()[1] == "env-key"
        assert connection("--api-key", "flag-key")[1] == "flag-key"


class TestPrinterOption:
    def test_selects_a_profile(self) -> None:
        assert connection("--printer", "ender") == ("http://ender.test", "ender-key")

    def test_beats_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MOONRAKER_URL", "http://env.test:7125")
        monkeypatch.setenv("MOONRAKER_API_KEY", "env-key")
        assert connection("--printer", "ender") == ("http://ender.test", "ender-key")

    def test_url_flag_beats_it(self) -> None:
        assert connection("--printer", "ender", "--url", "http://other.test") == (
            "http://other.test",
            None,
        )

    def test_api_key_flag_beats_the_saved_key(self) -> None:
        assert connection("--printer", "ender", "--api-key", "flag-key")[1] == "flag-key"

    def test_profile_without_a_key(self) -> None:
        assert connection("--printer", "open") == ("http://open.test:7125", None)

    def test_does_not_get_the_key_from_the_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """That key belongs to another printer."""
        monkeypatch.setenv("MOONRAKER_API_KEY", "env-key")
        assert connection("--printer", "open")[1] is None
        monkeypatch.setenv("MOONRAKER_URL", "http://env.test:7125")
        assert connection("--printer", "open")[1] is None

    def test_gets_the_key_from_the_environment_for_the_same_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MOONRAKER_URL", "http://open.test:7125/")
        monkeypatch.setenv("MOONRAKER_API_KEY", "env-key")
        assert connection("--printer", "open")[1] == "env-key"

    def test_unknown_profile_is_an_error(self) -> None:
        result, factory = run("--printer", "vorn")
        assert result.exit_code == 2
        assert "vorn" in result.output
        assert "voron" in result.output
        factory.assert_not_called()

    def test_profile_without_a_url_is_an_error(self, config: Path) -> None:
        config.write_text('[printers.broken]\napi_key = "k"\n')
        result, factory = run("--printer", "broken")
        assert result.exit_code == 2
        factory.assert_not_called()


class TestTui:
    @pytest.fixture(autouse=True)
    def _needs_textual(self) -> None:
        pytest.importorskip("textual")

    def tui(self, *args: str) -> tuple[Result, MagicMock]:
        with patch("klipperctl.tui.app.KlipperApp") as app:
            result = CliRunner().invoke(cli, list(args))
        return result, app

    def test_saved_key_is_not_sent_to_another_url(self) -> None:
        _, app = self.tui("--url", "http://other.test:7125", "tui")
        assert app.call_args[1]["api_key"] is None

    @pytest.mark.parametrize(
        "args",
        [
            ["tui", "--printer", "ender"],
            ["--printer", "ender", "tui"],
        ],
    )
    def test_printer(self, args: list[str]) -> None:
        _, app = self.tui(*args)
        assert app.call_args[1]["printer_url"] == "http://ender.test"
        assert app.call_args[1]["api_key"] == "ender-key"

    def test_unknown_printer_is_an_error(self) -> None:
        result, app = self.tui("tui", "--printer", "vorn")
        assert result.exit_code == 2
        app.assert_not_called()


class TestMessages:
    def output(self, *args: str, error: Exception) -> str:
        result, _ = run(*args, error=error)
        assert result.exit_code == 2
        stderr = (getattr(result, "stderr_bytes", None) or b"").decode()
        return " ".join((result.output + stderr).split())

    def test_auth_error_gives_the_reason_and_the_ways_to_send_a_key(self) -> None:
        text = self.output(error=MoonrakerAuthError("Invalid API Key [x]", status_code=401))
        assert "Invalid API Key [x]" in text
        assert "--api-key" in text
        assert "MOONRAKER_API_KEY" in text
        assert "auth login" not in text

    def test_connection_error_names_the_url_from_the_config(self) -> None:
        text = self.output(error=MoonrakerConnectionError("refused"))
        assert "http://voron.test:7125" in text

    def test_connection_error_names_the_url_from_the_profile(self) -> None:
        text = self.output("--printer", "ender", error=MoonrakerConnectionError("refused"))
        assert "http://ender.test" in text
