"""The emergency stop of the TUI: its key, and the message about its result."""

from __future__ import annotations

from rich.text import Text
from textual.binding import Binding
from textual.widgets import Static

# Neither Textual nor its text fields use it, and terminals and tmux pass it on.
STOP_KEY = "ctrl+o"
STOP_KEY_NAME = "Ctrl+O"

# The app has this binding with priority, which makes it work on every screen. Screens
# list it first, so that their footer shows it first and a narrow terminal doesn't cut it off.
STOP_BINDING = Binding(
    STOP_KEY,
    "app.emergency_stop",
    "EMERGENCY STOP",
    priority=True,
    tooltip="Stop the printer at once, without asking. Turns off all heaters.",
)


class PressFilter:
    """Tells presses of a key from the repeats that a terminal sends while it is held.

    Terminals don't report the release. A held key repeats after a delay of up to a second
    (once), then every few hundredths of a second. Someone who hammers on the key
    leaves several gaps in a row that are too long for that.
    """

    NEW_PRESS = 1.1  # seconds since the last event
    REPEAT = 0.2

    def __init__(self) -> None:
        self._last: float | None = None
        self._pauses = 0

    def accept(self, now: float) -> bool:
        """Whether the event at this time (in seconds) is a press of its own."""
        gap = None if self._last is None else now - self._last
        self._last = now
        if gap is not None and gap < self.NEW_PRESS:
            self._pauses = self._pauses + 1 if gap >= self.REPEAT else 0
            if self._pauses < 2:
                return False
        self._pauses = 0
        return True


class StopMessage(Static):
    """The result of the emergency stop, over whatever the screen shows. A click removes it."""

    DEFAULT_CSS = """
    StopMessage {
        layer: stop;
        dock: top;
        width: 100%;
        height: auto;
        padding: 0 1;
        text-style: bold;
        text-align: center;
        color: white;
        background: darkred;
    }
    StopMessage.-stopped {
        background: darkgreen;
    }
    """

    def __init__(self) -> None:
        super().__init__()
        self._shown: tuple[str, bool] | None = None

    def show(self, text: str, stopped: bool) -> None:
        if (text, stopped) == self._shown:
            return
        self._shown = (text, stopped)
        self.set_class(stopped, "-stopped")
        self.update(Text(text))

    def on_click(self) -> None:
        from klipperctl.tui.app import KlipperApp

        if isinstance(self.app, KlipperApp):
            self.app.clear_stop_message()
