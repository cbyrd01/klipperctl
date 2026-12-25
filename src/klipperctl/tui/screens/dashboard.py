"""Dashboard screen — the main TUI view with printer status and temperatures."""

from __future__ import annotations

from typing import Any, ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import BindingType
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Footer, Header, Static

from klipperctl.output import (
    CURRENT_PRINT,
    KLIPPER_READY,
    describe_klipper_state,
    format_duration,
    print_label,
    printable,
)
from klipperctl.tui.history import TemperatureHistory
from klipperctl.tui.stop import STOP_BINDING
from klipperctl.tui.widgets.dashboard_console import DashboardConsoleWidget
from klipperctl.tui.widgets.status import PrinterStatusWidget
from klipperctl.tui.widgets.temperatures import Readings, TemperatureWidget


class DashboardScreen(Screen):
    """Main dashboard showing printer status, temperatures, and quick actions."""

    BINDINGS: ClassVar[list[BindingType]] = [
        STOP_BINDING,
        ("c", "app.push_screen('console')", "Full console"),
        ("m", "app.push_screen('commands')", "Commands"),
        ("r", "refresh_data", "Refresh"),
        ("g", "focus_gcode", "GCode"),
        ("escape", "app.quit", "Quit"),
        ("q", "app.quit", "Quit"),
    ]

    DEFAULT_CSS = """
    DashboardScreen {
        layout: vertical;
    }
    #dashboard-panels {
        height: 1fr;
    }
    #left-panel {
        width: 1fr;
        height: 100%;
    }
    #right-panel {
        width: 1fr;
        height: 100%;
    }
    #connection-bar {
        height: 1;
        background: $primary-background;
        color: $text;
        padding: 0 1;
    }
    #connection-bar.-problem {
        background: darkred;
        color: white;
        text-style: bold;
    }
    #dash-console {
        height: 14;
    }
    DashboardScreen.-short #dash-console {
        height: 8;
    }
    """

    # Below this many rows, the console leaves room for the temperatures.
    _SHORT: ClassVar[int] = 30

    def __init__(self, printer_url: str = "", charts: bool = True, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self._charts = charts
        self._printer_url = printer_url

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(Text(f"Connected: {self._printer_url}"), id="connection-bar")
        with Horizontal(id="dashboard-panels"):
            with Vertical(id="left-panel"):
                yield PrinterStatusWidget(id="printer-status")
            with Vertical(id="right-panel"):
                yield TemperatureWidget(charts=self._charts, id="temperatures")
        yield DashboardConsoleWidget(id="dash-console")
        yield Footer()

    def on_resize(self) -> None:
        self.set_class(self.app.size.height < self._SHORT, "-short")

    def action_focus_gcode(self) -> None:
        """Jump focus into the embedded gcode input (bound to ``g``)."""
        try:
            widget = self.query_one("#dash-console", DashboardConsoleWidget)
        except Exception:
            return
        widget.focus_input()

    def on_dashboard_console_widget_submitted(
        self, message: DashboardConsoleWidget.Submitted
    ) -> None:
        """Forward a console submission to the app and wire the reply back.

        The widget is deliberately ignorant of the transport; the screen
        is the bridge between widget events and ``KlipperApp.send_gcode``.
        """
        from klipperctl.tui.app import KlipperApp

        app = self.app
        if not isinstance(app, KlipperApp):
            return

        try:
            widget = self.query_one("#dash-console", DashboardConsoleWidget)
        except Exception:
            return

        def _on_result(text: str, is_error: bool) -> None:
            widget.append_result(text, is_error=is_error)

        app.send_gcode(message.command, on_result=_on_result)

    def update_connection(self, error: str | None) -> None:
        """Say whether the values shown are current. Same mount-race guard as below."""
        try:
            bar = self.query_one("#connection-bar", Static)
        except Exception:
            return
        bar.remove_class("-problem")
        if error is None:
            bar.update(Text(f"Connected: {self._printer_url}"))
        else:
            text = f"No status from {self._printer_url}, values are old: {printable(error)}"
            bar.update(Text(text))

    def update_status(self, data: dict[str, Any]) -> None:
        """Update the status widget from printer data.

        The dashboard screen can briefly exist without the status widget
        mounted yet during the window between ``compose()`` starting and
        the first children being attached. Polling happens on a separate
        worker thread and can race ahead of compose; swallow the
        ``NoMatches`` so the TUI doesn't crash on its first poll.
        """
        try:
            status_widget = self.query_one("#printer-status", PrinterStatusWidget)
        except Exception:
            return

        print_stats = data.get("print_stats", {})
        virtual_sdcard = data.get("virtual_sdcard", {})

        print_state = print_stats.get("state", data.get("state", "unknown"))
        state_message = print_stats.get("message", data.get("state_message", ""))
        webhooks = data.get("webhooks", {})
        klipper = webhooks.get("state") or KLIPPER_READY
        ready = klipper == KLIPPER_READY
        label = print_label(print_state, klipper)
        if ready:
            state = print_state
        else:  # Klipper's own state comes first, on the bar with its message
            state, state_message = klipper, ""
            self._show_klipper_problem(klipper, webhooks.get("state_message") or "")
        filename = print_stats.get("filename", "")
        progress = virtual_sdcard.get("progress") or 0.0
        duration = print_stats.get("print_duration", 0.0)

        elapsed_str = format_duration(duration) if duration > 0 else "--"
        if state in CURRENT_PRINT and progress > 0 and duration > 0:
            total_est = duration / progress
            remaining = total_est - duration
            eta_str = format_duration(remaining)
        else:
            eta_str = "--"

        status_widget.update_from_data(
            state=state,
            state_message=state_message,
            filename=filename,
            progress=progress,
            elapsed=elapsed_str,
            eta=eta_str,
            file_label="File" if print_state in CURRENT_PRINT and ready else label,
        )

    def _show_klipper_problem(self, state: str, message: str) -> None:
        """Say on the first line that Klipper isn't ready, until it is."""
        try:
            bar = self.query_one("#connection-bar", Static)
        except Exception:
            return
        bar.add_class("-problem")
        bar.update(Text(describe_klipper_state(state, message)))

    def update_temperatures(
        self,
        heaters: Readings,
        heaters_off: bool = False,
        history: TemperatureHistory | None = None,
        now: float = 0.0,
        gap: float = 6.0,
    ) -> None:
        """Update the temperature widget.

        Same mount-race guard as :meth:`update_status`.
        """
        try:
            temp_widget = self.query_one("#temperatures", TemperatureWidget)
        except Exception:
            return
        temp_widget.update_temperatures(heaters, heaters_off, history, now, gap)

    def action_refresh_data(self) -> None:
        """Trigger a manual data refresh."""
        from klipperctl.tui.app import KlipperApp

        app = self.app
        if isinstance(app, KlipperApp):
            app.poll_printer()
