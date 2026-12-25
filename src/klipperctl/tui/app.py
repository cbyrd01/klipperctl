"""Main Textual application for klipperctl TUI."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import os
import threading
import time
from collections.abc import Callable
from typing import Any, ClassVar, TypeVar

from rich.markup import escape
from textual.app import App
from textual.binding import BindingType
from textual.worker import Worker, WorkerState

from klipperctl.output import KLIPPER_READY
from klipperctl.tui.history import UNMEASURED, Reading, TemperatureHistory
from klipperctl.tui.stop import STOP_BINDING, STOP_KEY_NAME, PressFilter, StopMessage

# Textual 1.0, the oldest supported version, always reads notifications as markup.
_NOTIFY_HAS_MARKUP = "markup" in inspect.signature(App.notify).parameters


_T = TypeVar("_T")


async def _run_in_own_thread(function: Callable[[], _T]) -> _T:
    """Run a command without waiting for a place in the thread pool.

    ``asyncio.to_thread()`` shares a few threads. When the printer hangs, requests can
    occupy all of them, and an emergency stop would wait for one to time out.
    """
    loop = asyncio.get_running_loop()
    future: asyncio.Future[_T] = loop.create_future()

    def finish(set_outcome: Callable[[Any], None], outcome: Any) -> None:
        if not future.done():
            set_outcome(outcome)

    def run() -> None:
        try:
            arguments = (future.set_result, function())
        except Exception as exc:
            arguments = (future.set_exception, exc)  # type: ignore[assignment]
        with contextlib.suppress(RuntimeError):  # the app has quit
            loop.call_soon_threadsafe(finish, *arguments)

    # Not a daemon: quitting the app must not cut off a command that is being sent.
    threading.Thread(target=run, name="klipperctl-command").start()
    return await future


def _klipper_problem(client: Any) -> dict[str, str] | None:
    """Klipper's state if that can be why it refused a query. None if it can't."""
    from moonraker_client import MoonrakerAPIError

    try:
        try:
            info = client.printer_info()
            state, message = info.get("state"), info.get("state_message")
        except MoonrakerAPIError:  # Klipper isn't connected
            state, message = client.server_info().get("klippy_state"), ""
    except MoonrakerAPIError:
        return None
    if not state or state == KLIPPER_READY:
        return None
    return {"state": str(state), "state_message": str(message or "")}


def _readings(data: dict[str, Any]) -> dict[str, Reading]:
    """The values of every heater and sensor."""
    readings = {}
    for name, values in data.items():
        # Klipper answers null for a heater that it doesn't have.
        if isinstance(values, dict) and values.get("temperature") is not None:
            temperature = float(values["temperature"])
            readings[name] = (
                None if temperature == UNMEASURED else temperature,
                values.get("target"),
            )
    return readings


def _query(client: Any, sensors: list[str]) -> dict[str, Any]:
    """The state of Klipper, the print and the sensors."""
    objects: dict[str, list[str] | None] = {name: ["temperature", "target"] for name in sensors}
    objects["heaters"] = ["available_sensors"]
    objects["print_stats"] = None
    objects["virtual_sdcard"] = ["progress"]
    objects["webhooks"] = ["state", "state_message"]
    status: dict[str, Any] = client.printer_objects_query(objects=objects).get("status", {})
    return status


class KlipperApp(App):
    """The klipperctl TUI application."""

    TITLE = "klipperctl"
    SUB_TITLE = "3D Printer Control"

    SCREENS: ClassVar[dict[str, object]] = {}

    BINDINGS: ClassVar[list[BindingType]] = [
        STOP_BINDING,
        ("d", "switch_screen('dashboard')", "Dashboard"),
        ("c", "switch_screen('console')", "Console"),
        ("m", "switch_screen('commands')", "Commands"),
        ("q", "quit", "Quit"),
    ]

    DEFAULT_CSS = """
    Screen {
        background: $surface;
        layers: default stop;
    }
    """

    # Polling backoff: on consecutive errors the interval grows 2→4→5s
    # and resets to the base interval on the next successful poll.
    _POLL_BACKOFF_MAX: ClassVar[float] = 5.0

    # Seconds without an answer to an emergency stop before the advice to press again.
    _STOP_PATIENCE: ClassVar[float] = 5.0
    _STOPPED_SHOWN_FOR: ClassVar[float] = 30.0

    def __init__(
        self,
        printer_url: str = "http://localhost:7125",
        api_key: str | None = None,
        timeout: float = 30.0,
        poll_interval: float = 2.0,
        charts: bool = True,
        **kwargs: object,
    ) -> None:
        super().__init__(**kwargs)
        self._printer_url = printer_url
        self._api_key = api_key
        self._timeout = timeout
        self._poll_interval = poll_interval
        self._poll_timer: Any = None
        self._poll_in_flight = False
        self._shown_poll_errors: set[str] = set()  # since the last answer
        self._consecutive_poll_errors = 0
        # The fonts of the Linux console have no braille characters.
        self._charts = charts and os.environ.get("TERM") != "linux"
        self._sensors = ["extruder", "heater_bed"]
        self._history = TemperatureHistory()
        self._history_gap = max(6.0, 3 * poll_interval)  # seconds without an answer
        self._history_loaded = False
        self._first_answer = 0.0
        self._last_answer = 0.0
        self._klipper_state = ""
        self._stop_key = PressFilter()
        self._stop_entry = PressFilter()
        self._stops_sent = 0
        self._stops_confirmed = 0  # the newest one that was confirmed
        self._stop_message: tuple[str, bool] | None = None
        self._stop_message_until: float | None = None

    def notify(self, message: str, **kwargs: Any) -> None:
        """Show a message as it is.

        Error texts and paths can contain brackets, which Textual reads as markup. An
        unmatched closing tag stops the app.
        """
        if _NOTIFY_HAS_MARKUP:
            kwargs["markup"] = False
        else:
            message = escape(message)
        super().notify(message, **kwargs)

    def on_mount(self) -> None:
        """Set up the dashboard and start polling."""
        from klipperctl.tui.screens.commands import CommandMenuScreen
        from klipperctl.tui.screens.console import ConsoleScreen
        from klipperctl.tui.screens.dashboard import DashboardScreen

        self.install_screen(
            DashboardScreen(printer_url=self._printer_url, charts=self._charts), "dashboard"
        )
        self.install_screen(ConsoleScreen(), "console")
        self.install_screen(CommandMenuScreen(), "commands")
        self.push_screen("dashboard")
        self._poll_timer = self.set_interval(self._poll_interval, self.poll_printer)
        self.poll_printer()
        self.set_interval(0.2, self._keep_stop_message_on_top)

    def _schedule_poll_backoff(self) -> None:
        """Reschedule the poll timer with exponential backoff after errors."""
        if self._poll_timer is None:
            return
        # 2s → 4 → 5s (capped)
        delay = min(
            self._poll_interval * (2 ** max(0, self._consecutive_poll_errors - 1)),
            max(self._POLL_BACKOFF_MAX, self._poll_interval),
        )
        self._poll_timer.stop()
        self._poll_timer = self.set_interval(delay, self.poll_printer)

    def _reset_poll_backoff(self) -> None:
        """Reset the poll interval back to the base after a successful poll."""
        if self._consecutive_poll_errors == 0 or self._poll_timer is None:
            self._consecutive_poll_errors = 0
            return
        self._consecutive_poll_errors = 0
        self._shown_poll_errors.clear()
        self._poll_timer.stop()
        self._poll_timer = self.set_interval(self._poll_interval, self.poll_printer)

    def action_switch_screen(self, screen_name: str) -> None:
        """Switch to a named screen."""
        current = self.screen.__class__.__name__.lower()
        if current.startswith(screen_name):
            return
        self.push_screen(screen_name)

    def action_emergency_stop(self) -> None:
        """Stop the printer, from the key."""
        if self._stop_key.accept(time.monotonic()):
            self._emergency_stop()

    def emergency_stop_from_menu(self) -> None:
        """Stop the printer, from the menu. Enter can be held too."""
        if self._stop_entry.accept(time.monotonic()):
            self._emergency_stop()

    def _emergency_stop(self) -> None:
        """Send one request, even while others or an earlier stop have no answer."""
        self._stops_sent += 1
        number = self._stops_sent
        self._show_stop_message("Sent. Waiting for the printer to confirm.")

        async def _worker() -> None:
            await self._emergency_stop_worker(number)

        self.run_worker(_worker, group="emergency_stop")

    async def _emergency_stop_worker(self, number: int) -> None:
        from moonraker_client import MoonrakerAPIError

        def _send() -> Exception | None:
            try:
                client = self._build_sync_client()
                try:
                    client.emergency_stop()
                finally:
                    client.close()
            except Exception as exc:
                return exc
            return None

        advice = f"The printer may not have stopped: press {STOP_KEY_NAME} again or cut the power."
        request = asyncio.ensure_future(_run_in_own_thread(_send))
        done, _ = await asyncio.wait({request}, timeout=self._STOP_PATIENCE)
        if not done:
            self._report_failed_stop(number, f"No answer yet. {advice}")
        error = await request
        if error is None:
            self._stops_confirmed = max(self._stops_confirmed, number)
            self._show_stop_message(
                "Stopped. Moonraker confirmed it.", stopped=True, seconds=self._STOPPED_SHOWN_FOR
            )
        elif isinstance(error, MoonrakerAPIError):
            self._report_failed_stop(number, f"Failed. {advice} ({error})")
        else:
            self._report_failed_stop(number, f"No answer. {advice} ({error})")

    def _report_failed_stop(self, number: int, text: str) -> None:
        """Say so, unless a newer stop has been sent or confirmed."""
        if number == self._stops_sent and self._stops_confirmed < number:
            self._show_stop_message(text)

    def _show_stop_message(
        self, text: str, stopped: bool = False, seconds: float | None = None
    ) -> None:
        """Show the state of the emergency stop on every screen, for good or for some seconds."""
        self._stop_message = (f"EMERGENCY STOP: {text}", stopped)
        self._stop_message_until = None if seconds is None else time.monotonic() + seconds
        self._keep_stop_message_on_top()

    def clear_stop_message(self) -> None:
        self._stop_message = None
        self._keep_stop_message_on_top()

    def _keep_stop_message_on_top(self) -> None:
        """Bring the message to the current screen, which changes when a dialog opens."""
        if self._stop_message_until is not None and time.monotonic() > self._stop_message_until:
            self._stop_message = self._stop_message_until = None
        if not self.screen_stack:  # quitting
            return
        screen = self.screen
        widgets = screen.query(StopMessage)
        if self._stop_message is None:
            if widgets:
                widgets.remove()
            return
        if not screen.is_running:
            return
        if widgets:
            widget = widgets.first()
        else:
            widget = StopMessage()
            screen.mount(widget)
        widget.show(*self._stop_message)

    def _build_sync_client(self) -> Any:
        """Build a synchronous MoonrakerClient."""
        from moonraker_client import MoonrakerClient

        return MoonrakerClient(
            base_url=self._printer_url,
            api_key=self._api_key,
            timeout=self._timeout,
        )

    def poll_printer(self) -> None:
        """Poll printer status and temperatures in a worker thread.

        Skipped while the last poll is running. Cancelling it would leave its thread
        behind, and a printer that hangs would never be reported.
        """
        if self._poll_in_flight:
            return
        self._poll_in_flight = True
        self.run_worker(self._poll_worker, group="poll")

    async def _poll_worker(self) -> dict[str, Any]:
        """Fetch printer data in a thread worker."""
        from moonraker_client import MoonrakerAPIError

        def _fetch() -> dict[str, Any]:
            try:
                client = self._build_sync_client()
                try:
                    status = _query(client, self._sensors)
                    available = status.get("heaters", {}).get("available_sensors") or []
                    if not set(available) <= set(self._sensors):
                        self._sensors = list(dict.fromkeys([*self._sensors, *available]))
                        status = _query(client, self._sensors)
                    return status
                except MoonrakerAPIError:
                    klipper = _klipper_problem(client)
                    if klipper is None:
                        raise
                    return {"webhooks": klipper}
                finally:
                    client.close()
            except Exception as exc:
                return {"_error": str(exc)}

        try:
            return await asyncio.to_thread(_fetch)
        finally:
            self._poll_in_flight = False

    def on_worker_state_changed(self, event: Worker.StateChanged) -> None:
        """Handle worker completion."""
        if event.state != WorkerState.SUCCESS:
            return
        if event.worker.group == "poll":
            if event.worker.result is not None:
                self._on_poll_data(event.worker.result)
        elif event.worker.group == "cli_command":
            self._on_cli_result(event)
        elif event.worker.group == "fetch_list":
            self._on_fetch_list_result(event)

    def _on_poll_data(self, data: dict[str, Any]) -> None:
        """Show an answer of the printer, or the error in its place."""
        if not self.screen_stack:  # quitting
            return
        if "_error" in data:
            self._on_poll_error(str(data["_error"]))
            return
        self._reset_poll_backoff()
        self._show_connection(None)
        now = time.time()
        state = data.get("webhooks", {}).get("state") or KLIPPER_READY
        heaters = _readings(data)
        self._record_temperatures(now, heaters, state)
        self._update_dashboard(data, heaters, state != KLIPPER_READY, now)

    def _record_temperatures(self, now: float, heaters: dict[str, Reading], state: str) -> None:
        """Keep the values for the charts, also while another screen is open."""
        since, self._last_answer = self._last_answer, now
        self._first_answer = self._first_answer or now
        became_ready = state == KLIPPER_READY != self._klipper_state
        self._klipper_state = state
        if not heaters:
            return
        if state != KLIPPER_READY:  # Klipper keeps the targets, but the heaters are off
            self._history.add(now, {name: (value, 0.0) for name, (value, _) in heaters.items()})
        else:
            self._history.add(now, heaters)
        # Moonraker sets up its store when Klipper is ready.
        if now - since > self._history_gap or (became_ready and not self._history_loaded):
            self._load_history(since)

    def _load_history(self, since: float) -> None:
        """Fill the charts from Moonraker's store. Without it, they start empty."""

        def _fetch() -> Any:
            try:
                client = self._build_sync_client()
                try:
                    return client.server_temperaturestore(include_monitors=False)
                finally:
                    client.close()
            except Exception:
                return None

        async def _worker() -> None:
            store = await asyncio.to_thread(_fetch)
            if store:
                before = 0.0 if self._history_loaded else self._first_answer
                self._history_loaded = True
                stopped = self._klipper_state == "shutdown"
                self._history.load(time.time(), store, since, stopped, before)

        self.run_worker(_worker, group="temperature_store")

    def _on_poll_error(self, message: str) -> None:
        """Surface a poll worker error to the user and apply backoff.

        Notifies once per message until the printer answers again, so a persistently
        down printer does not spam the notification stack.
        """
        self._consecutive_poll_errors += 1
        if message not in self._shown_poll_errors:
            self._shown_poll_errors.add(message)
            self.notify(message, title="Polling error", severity="error", timeout=6)
        self._schedule_poll_backoff()
        self._show_connection(message)

    def _show_connection(self, error: str | None) -> None:
        """Say on the dashboard whether its values are current."""
        from klipperctl.tui.screens.dashboard import DashboardScreen

        if isinstance(self.screen, DashboardScreen):
            self.screen.update_connection(error)

    def _on_fetch_list_result(self, event: Worker.StateChanged) -> None:
        result = event.worker.result
        if result is None:
            return
        callback, items = result
        if items and items[0][0] == "_error":
            self.notify(f"Error: {items[0][1]}", severity="error")
            return
        if not items:
            self.notify("No items found", severity="warning")
            return
        callback(items)

    def _update_dashboard(
        self,
        data: dict[str, Any],
        heaters: dict[str, Reading],
        heaters_off: bool,
        now: float,
    ) -> None:
        """Push data to the dashboard screen."""
        from klipperctl.tui.screens.dashboard import DashboardScreen

        # Only update when the dashboard is the currently active screen.
        # Updating widgets on a screen that's been covered by a modal
        # causes Textual's incremental renderer to paint widget updates
        # over the modal in real terminals, leaving visible artifacts on
        # the right side of the modal (where the dashboard's
        # PrinterStatusWidget / temperature charts sit).
        screen = self.screen
        if not isinstance(screen, DashboardScreen):
            return

        screen.update_status(data)

        if heaters:
            screen.update_temperatures(
                heaters, heaters_off, self._history, now=now, gap=self._history_gap
            )

    def fetch_gcode_store(
        self,
        count: int = 25,
        on_result: Any = None,
    ) -> None:
        """Fetch the most recent gcode store entries in a background worker.

        Args:
            count: Maximum number of entries to request from Moonraker.
            on_result: Callback ``(entries: list[dict]) -> None`` invoked
                on completion. On failure the callback receives an empty
                list so the caller can render a clean "no history" state
                without needing a separate error path.

        Mirrors the :meth:`send_gcode` worker pattern: run sync I/O in a
        thread via ``asyncio.to_thread`` so the event loop stays free.
        """

        def _fetch() -> list[dict[str, Any]]:
            try:
                client = self._build_sync_client()
                try:
                    result = client.server_gcodestore(count=count)
                finally:
                    client.close()
            except Exception:
                return []
            # Moonraker's gcode store is delivered under "gcode_store" on
            # the unwrapped result; fall back gracefully if the shape is
            # unexpected.
            if isinstance(result, dict):
                entries = result.get("gcode_store")
                if isinstance(entries, list):
                    return [e for e in entries if isinstance(e, dict)]
            return []

        async def _worker() -> list[dict[str, Any]]:
            entries = await asyncio.to_thread(_fetch)
            if on_result is not None:
                with contextlib.suppress(Exception):
                    on_result(entries)
            return entries

        self.run_worker(_worker, group="gcode_store")

    def send_gcode(
        self,
        command: str,
        on_result: Any = None,
    ) -> None:
        """Send a GCode command via the sync client.

        Args:
            command: The gcode script to send (e.g. ``"G28"``).
            on_result: Optional callback ``(text: str, is_error: bool) -> None``
                invoked on the Textual main thread when the worker
                completes. If omitted, the result is discarded
                (preserving the old fire-and-forget behavior).
        """

        def _send() -> tuple[str, bool]:
            try:
                client = self._build_sync_client()
                try:
                    result = client.gcode_script(command)
                    text = str(result) if result else "ok"
                    return text, False
                finally:
                    client.close()
            except Exception as exc:
                return f"{exc}", True

        async def _worker() -> tuple[str, bool]:
            text, is_error = await _run_in_own_thread(_send)
            if on_result is not None:
                # The await resumes us on the event loop thread,
                # so a direct call is safe. A broken callback must not
                # poison the worker, hence the suppression.
                with contextlib.suppress(Exception):
                    on_result(text, is_error)
            return text, is_error

        self.run_worker(_worker, group="gcode")

    def run_cli_command(self, args: list[str], title: str = "Result") -> None:
        """Execute a CLI command and display the result in a modal."""

        def _run() -> tuple[str, int]:
            from click.testing import CliRunner

            from klipperctl.cli import cli

            runner = CliRunner()
            cli_args = ["--url", self._printer_url, "--timeout", str(self._timeout)]
            if self._api_key:
                cli_args.extend(["--api-key", self._api_key])
            cli_args.extend(args)
            # Without a key here, the one in the environment belongs to another printer.
            result = runner.invoke(cli, cli_args, env={"MOONRAKER_API_KEY": None})
            if result.exit_code != 0:
                # Prefer stderr. click 8.1 mixes it into the output and raises when asked for it.
                try:
                    stderr = result.stderr
                except ValueError:
                    stderr = ""
                error_text = (stderr or result.output or "").strip()
                if not error_text:
                    error_text = f"Command failed (exit code {result.exit_code})"
                return error_text, result.exit_code
            return result.output or "(no output)", 0

        # Give the CLI command a generous upper bound relative to the HTTP
        # timeout so a stuck Moonraker call (or runaway worker) cannot hang
        # the entire TUI. Exit code 124 matches coreutils `timeout`.
        cli_command_timeout = self._timeout + 5.0

        async def _worker() -> tuple[str, str, int]:
            try:
                output, exit_code = await asyncio.wait_for(
                    _run_in_own_thread(_run), timeout=cli_command_timeout
                )
            except asyncio.TimeoutError:  # the builtin TimeoutError only from Python 3.11
                return (
                    title,
                    f"Command timed out after {cli_command_timeout:.0f}s. The printer may still "
                    "be running it: check its state before you send it again.",
                    124,
                )
            return title, output, exit_code

        self.run_worker(_worker, group="cli_command")

    def fetch_api_list(
        self,
        fetch_fn: Any,
        callback: Any,
    ) -> None:
        """Fetch a list from the API in a worker, then call callback with results."""

        def _fetch() -> list[tuple[str, str]]:
            try:
                client = self._build_sync_client()
                try:
                    return fetch_fn(client)
                finally:
                    client.close()
            except Exception as exc:
                return [("_error", str(exc))]

        async def _worker() -> tuple[Any, list[tuple[str, str]]]:
            items = await asyncio.to_thread(_fetch)
            return callback, items

        self.run_worker(_worker, group="fetch_list")

    def _on_cli_result(self, event: Worker.StateChanged) -> None:
        if event.state != WorkerState.SUCCESS:
            return
        result = event.worker.result
        if result is None:
            return
        title, output, exit_code = result
        if exit_code != 0:
            self.notify(output, title=title, severity="error", timeout=8)
        else:
            from klipperctl.tui.screens.commands import ResultModal

            self.push_screen(ResultModal(title=title, content=output))
