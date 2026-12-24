"""Commands that interrupt a print or change the software ask first."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.unit.fake_moonraker import FakeMoonraker
from tests.unit.test_command_results import run

# Command, and the request that carries it out.
COMMANDS = [
    (["update", "upgrade"], "POST /machine/update/upgrade"),
    (["update", "upgrade", "--name", "klipper"], "POST /machine/update/upgrade"),
    (["update", "rollback", "klipper"], "POST /machine/update/rollback"),
    (["update", "recover", "klipper"], "POST /machine/update/recover"),
    (["system", "service", "restart", "klipper"], "POST /machine/services/restart"),
    (["system", "service", "stop", "klipper"], "POST /machine/services/stop"),
    (["server", "restart"], "POST /server/restart"),
    (["printer", "restart"], "POST /printer/restart"),
    (["printer", "firmware-restart", "--no-wait"], "POST /printer/firmware_restart"),
]
all_commands = pytest.mark.parametrize(
    ("args", "request_line"), COMMANDS, ids=[" ".join(args) for args, _ in COMMANDS]
)


@pytest.fixture(autouse=True)
def no_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MOONRAKER_URL", raising=False)
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    for _, request_line in COMMANDS:
        fake.results[request_line] = "ok"
    yield fake
    fake.stop()


@all_commands
def test_yes_skips_the_question(server: FakeMoonraker, args: list[str], request_line: str) -> None:
    result = run(server, *args, "--yes")
    assert result.exit_code == 0, result.output
    assert [line for line, _ in server.requests] == [request_line]


@all_commands
def test_refuses_without_a_terminal(
    server: FakeMoonraker, args: list[str], request_line: str
) -> None:
    result = run(server, *args)
    assert result.exit_code == 2
    assert "--yes" in result.stderr
    assert result.stdout == ""
    assert server.requests == []


def test_refusal_as_json(server: FakeMoonraker) -> None:
    result = run(server, "--json", "printer", "restart")
    assert result.exit_code == 2
    assert result.stdout == ""
    error = json.loads(result.stderr)
    assert error["code"] == 2
    assert "--yes" in error["error"]


def test_does_not_wait_for_an_open_pipe(server: FakeMoonraker) -> None:
    """A cron job or a service can have a stdin that never ends."""
    process = subprocess.Popen(
        [sys.executable, "-m", "klipperctl", "--url", server.url, "printer", "restart"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert process.wait(10) == 2
    finally:
        process.kill()
        process.communicate()
    assert server.requests == []


class TestOnATerminal:
    @pytest.fixture(autouse=True)
    def terminal(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("klipperctl.output.has_terminal", lambda: True)

    @pytest.mark.parametrize("answer", ["y\n", "YES\n"])
    def test_accepts(self, server: FakeMoonraker, answer: str) -> None:
        result = run(server, "--json", "printer", "restart", input=answer)
        assert result.exit_code == 0
        assert json.loads(result.stdout) == {"result": "ok"}
        assert "Restart Klipper?" in result.stderr
        assert "[y/N]" in result.stderr
        assert [line for line, _ in server.requests] == ["POST /printer/restart"]

    @pytest.mark.parametrize("answer", ["n\n", "\n", "what\n", ""])
    @all_commands
    def test_declines(
        self, server: FakeMoonraker, args: list[str], request_line: str, answer: str
    ) -> None:
        result = run(server, *args, input=answer)
        assert result.exit_code == 1
        assert result.stdout == ""
        assert server.requests == []


def test_starting_a_service_does_not_ask(server: FakeMoonraker) -> None:
    server.results["POST /machine/services/start"] = "ok"
    assert run(server, "system", "service", "start", "klipper").exit_code == 0


class TestEmergencyStop:
    @pytest.fixture(autouse=True)
    def stops(self, server: FakeMoonraker) -> None:
        server.results["POST /printer/emergency_stop"] = "ok"

    @pytest.mark.parametrize("yes", [[], ["--yes"]])
    @pytest.mark.parametrize("json_flag", [[], ["--json"]])
    def test_stops_at_once(
        self, server: FakeMoonraker, yes: list[str], json_flag: list[str]
    ) -> None:
        result = run(server, *json_flag, "printer", "emergency-stop", *yes)
        assert result.exit_code == 0
        assert [line for line, _ in server.requests] == ["POST /printer/emergency_stop"]
        if json_flag:
            assert json.loads(result.stdout) == {"result": "ok"}

    def write_config(self, tmp_path: Path, content: str) -> None:
        (tmp_path / "klipperctl").mkdir()
        (tmp_path / "klipperctl" / "config.toml").write_text(content)

    @pytest.mark.parametrize("content", ["not toml", 'printers = "x"', "[printers]\nvoron = 1"])
    @pytest.mark.parametrize("source", ["flag", "environment"])
    def test_a_broken_config_file_does_not_stop_it(
        self,
        server: FakeMoonraker,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        content: str,
        source: str,
    ) -> None:
        self.write_config(tmp_path, content)
        if source == "flag":
            result = run(server, "printer", "emergency-stop")
        else:
            monkeypatch.setenv("MOONRAKER_URL", server.url)
            from click.testing import CliRunner

            from klipperctl.cli import cli

            result = CliRunner().invoke(cli, ["printer", "emergency-stop"])
        assert result.exit_code == 0, result.output
        assert [line for line, _ in server.requests] == ["POST /printer/emergency_stop"]

    def test_sends_the_key_despite_a_broken_config_file(
        self, server: FakeMoonraker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.write_config(tmp_path, "not toml")
        monkeypatch.setenv("MOONRAKER_API_KEY", "k")
        run(server, "printer", "emergency-stop")
        assert server.headers[0].get("X-Api-Key") == "k"

    def test_does_not_guess_the_printer(self, tmp_path: Path) -> None:
        """Without the config file there is no way to know which printer was meant."""
        from click.testing import CliRunner

        from klipperctl.cli import cli

        self.write_config(tmp_path, "not toml")
        for args in ([], ["--printer", "voron"]):
            result = CliRunner().invoke(cli, [*args, "printer", "emergency-stop"])
            assert result.exit_code == 2
            assert "config.toml" in result.output

    def test_failure_with_a_broken_config_file(
        self, server: FakeMoonraker, tmp_path: Path
    ) -> None:
        self.write_config(tmp_path, "not toml")
        server.stop()
        result = run(server, "printer", "emergency-stop")
        assert result.exit_code == 2
        assert "Cannot connect" in result.stderr

    def test_no_answer_does_not_read_as_stopped(self, server: FakeMoonraker) -> None:
        """The usual message says to check first, which costs time here."""

        def hang() -> str:
            time.sleep(0.6)
            return "ok"

        server.results["POST /printer/emergency_stop"] = hang
        result = run(server, "--timeout", "0.2", "printer", "emergency-stop")
        text = " ".join(result.stderr.split())
        assert result.exit_code == 2
        assert "may not have stopped" in text
        assert "before sending it again" not in text
