"""Exit codes, as the table in the README lists them."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.unit.fake_moonraker import FakeMoonraker, RefusedError
from tests.unit.test_command_results import needs_client_0_3, run

QUERY = "POST /printer/objects/query"


@pytest.fixture(autouse=True)
def no_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("MOONRAKER_URL", raising=False)
    monkeypatch.delenv("MOONRAKER_API_KEY", raising=False)


@pytest.fixture
def server() -> Iterator[FakeMoonraker]:
    fake = FakeMoonraker()
    yield fake
    fake.stop()


class TestUploadAndPrint:
    @pytest.fixture
    def gcode(self, tmp_path: Path) -> str:
        path = tmp_path / "a.gcode"
        path.write_text("G28\n")
        return str(path)

    @pytest.mark.parametrize(
        ("started", "queued", "code"), [(True, False, 0), (False, True, 0), (False, False, 1)]
    )
    @pytest.mark.parametrize("json_flag", [[], ["--json"]])
    def test_code(
        self,
        server: FakeMoonraker,
        gcode: str,
        started: bool,
        queued: bool,
        code: int,
        json_flag: list[str],
    ) -> None:
        answer = {"print_started": started, "print_queued": queued}
        server.results["POST /server/files/upload"] = {"item": {"path": "a.gcode"}, **answer}
        result = run(server, *json_flag, "files", "upload", gcode, "--print")
        assert result.exit_code == code
        if json_flag:
            shown = json.loads(result.stdout)
            assert {key: shown[key] for key in answer} == answer
        if queued:
            assert json_flag or "Print queued." in result.stdout
        assert ("not started" in result.stderr) is (code == 1)

    def test_upload_alone_does_not_start_a_print(self, server: FakeMoonraker, gcode: str) -> None:
        answer = {"item": {"path": "a.gcode"}, "print_started": False, "print_queued": False}
        server.results["POST /server/files/upload"] = answer
        assert run(server, "files", "upload", gcode).exit_code == 0


def test_success(server: FakeMoonraker) -> None:
    server.results["GET /printer/info"] = {"state": "ready"}
    assert run(server, "printer", "info").exit_code == 0


@pytest.mark.parametrize(("status", "code"), [(400, 1), (404, 1), (500, 1), (401, 2), (403, 2)])
def test_error_from_moonraker(server: FakeMoonraker, status: int, code: int) -> None:
    server.results["GET /printer/info"] = RefusedError(status, "no")
    assert run(server, "printer", "info").exit_code == code


def test_unreachable(server: FakeMoonraker) -> None:
    server.stop()
    assert run(server, "printer", "info").exit_code == 2


@pytest.mark.parametrize("args", [["nope"], ["print", "start"], ["files", "upload", "/nope"]])
def test_usage_error(server: FakeMoonraker, args: list[str]) -> None:
    assert run(server, *args).exit_code == 2


def test_file_is_not_on_the_printer(server: FakeMoonraker) -> None:
    assert run(server, "print", "start", "nope.gcode").exit_code == 3


@needs_client_0_3
def test_progress_asks_the_printer_once(server: FakeMoonraker) -> None:
    """A second request only checked for the errors that the helper hid."""
    server.results[QUERY] = {"status": {}}
    assert run(server, "print", "progress").exit_code == 0
    assert len(server.requests) == 1


class TestCancel:
    def test_asks_when_the_progress_is_unknown(self, server: FakeMoonraker) -> None:
        """Klipper can refuse the query. That must not keep anyone from cancelling."""
        server.results[QUERY] = RefusedError(400, "Klipper is confused")
        result = run(server, "print", "cancel")
        assert "Cancel the current print?" in result.output

    @needs_client_0_3
    def test_reports_an_unreachable_printer_before_asking(self, server: FakeMoonraker) -> None:
        server.stop()
        result = run(server, "print", "cancel")
        assert result.exit_code == 2
        assert "Cancel" not in result.output


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize(
    ("args", "code"), [(["printer", "info"], 1), (["print", "progress", "--watch"], 0)]
)
def test_ctrl_c(server: FakeMoonraker, args: list[str], code: int) -> None:
    server.results["GET /printer/info"] = lambda: time.sleep(2)
    server.results[QUERY] = {"status": {}}
    process = subprocess.Popen(
        [sys.executable, "-m", "klipperctl", "--url", server.url, *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=dict(os.environ),
    )
    end = time.monotonic() + 10
    while not server.requests and time.monotonic() < end:
        time.sleep(0.02)
    time.sleep(0.3)
    process.send_signal(signal.SIGINT)
    assert process.wait(10) == code
