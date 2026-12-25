"""Output formatting for klipperctl.

Handles JSON mode, Rich tables, and unit conversions. All command output
should go through these helpers to ensure consistent behavior.
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import click
from moonraker_client.exceptions import MoonrakerAuthError, MoonrakerError
from rich.console import Console
from rich.markup import escape
from rich.table import Table

# Shared consoles for human-readable output
console = Console(highlight=False, emoji=False)
error_console = Console(highlight=False, emoji=False, stderr=True)

# C0 and C1 control characters except tab and newline, which includes ESC.
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def printable(value: object) -> str:
    """Drop control characters, which could move the cursor or change the terminal's state."""
    return _CONTROL_CHARACTERS.sub("", str(value))


def plain(value: object) -> str:
    """Prepare text from the printer or the user for ``console.print()`` and tables.

    Rich reads ``[...]`` as markup, and raises on a closing tag such as ``[/home/pi]``.
    """
    return escape(printable(value))


_SECRET_OPTION = re.compile(r"(password|token|secret|api_?key)$", re.IGNORECASE)
_MASK = "********"


def hide_secrets(data: Any, section: str = "") -> Any:
    """Copy a config with its keys, tokens and passwords masked.

    A reference such as ``{secrets.mqtt.password}`` is not a secret and stays.

    Args:
        data: The config, or a part of it.
        section: Name of the section that ``data`` is in.
    """
    if isinstance(data, dict):
        return {
            key: _MASK if _is_secret(section, str(key), value) else hide_secrets(value, str(key))
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [hide_secrets(value, section) for value in data]
    return data


def _is_secret(section: str, option: str, value: Any) -> bool:
    if not isinstance(value, str) or not value or "{secrets." in value:
        return False
    # The URL of a notifier contains the credentials of the service.
    in_notifier_url = option == "url" and section.startswith("notifier ")
    return in_notifier_url or bool(_SECRET_OPTION.search(option))


def format_duration(seconds: float) -> str:
    """Convert seconds to human-readable duration.

    Examples:
        0 -> "0s"
        65 -> "1m 5s"
        3661 -> "1h 1m 1s"
        86461 -> "1d 0h 1m"
    """
    if seconds < 0:
        return "0s"
    total = int(seconds)
    days, remainder = divmod(total, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    if days > 0:
        return f"{days}d {hours}h {minutes}m"
    if hours > 0:
        return f"{hours}h {minutes}m {secs}s"
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def format_bytes(num_bytes: float) -> str:
    """Convert bytes to human-readable size.

    Examples:
        1024 -> "1.0 KB"
        1048576 -> "1.0 MB"
    """
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num_bytes) < 1024.0:
            if unit == "B":
                return f"{int(num_bytes)} {unit}"
            return f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024.0
    return f"{num_bytes:.1f} PB"


def format_temp(temp: float) -> str:
    """Format temperature with one decimal place."""
    return f"{temp:.1f}\u00b0C"


def format_timestamp(ts: float) -> str:
    """Convert unix timestamp to local time string."""
    dt = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone()
    return dt.strftime("%Y-%m-%d %H:%M:%S")


#: States of Klipper's print_stats. It keeps the file name and duration after a print ends.
CURRENT_PRINT = ("printing", "paused")
ENDED_PRINT = ("complete", "cancelled", "error")

#: The printer can't be used in any other state. After a shutdown, print_stats still says
#: "printing" or "paused" and the heaters keep their targets, although their power is off.
KLIPPER_READY = "ready"


def print_label(print_state: str | None, klipper_state: str | None) -> str:
    """What to call the file that print_stats names."""
    if print_state in ENDED_PRINT:
        return "Last print"
    if print_state in CURRENT_PRINT:
        return print_state.capitalize() if klipper_state == KLIPPER_READY else "Interrupted"
    return "File"  # selected, not started


def describe_klipper_state(state: str, message: str = "") -> str:
    """One line for a state other than ready."""
    text = {
        "shutdown": "Klipper is shut down",
        "error": "Klipper reports an error",
        "startup": "Klipper is starting",
        "disconnected": "Klipper is not connected to Moonraker",
    }.get(state, f"Klipper is not ready ({state})")
    message = " ".join(message.split())
    return printable(f"{text}: {message}" if message else text)


def format_percent(value: float) -> str:
    """Format a 0-1 float as a percentage."""
    return f"{value * 100:.1f}%"


def _json_default(obj: object) -> str:
    """Safely serialize non-standard types to JSON.

    Handles known types explicitly and rejects unknown objects to prevent
    accidental leakage of internal state.
    """
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, (set, frozenset)):
        return list(obj)  # type: ignore[return-value]
    if hasattr(obj, "__fspath__"):
        return str(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def output_json(data: Any) -> None:
    """Print data as JSON to stdout."""
    click.echo(json.dumps(data, default=_json_default))


def output_error(message: str, code: int = 1) -> None:
    """Print error to stderr. In JSON mode, outputs JSON error object."""
    ctx = click.get_current_context(silent=True)
    json_mode = ctx and ctx.find_root().params.get("json_output")
    if json_mode:
        click.echo(json.dumps({"error": message, "code": code}), err=True)
    else:
        error_console.print(f"[red]Error:[/red] {plain(message)}")


def has_terminal() -> bool:
    """Check if there is someone to answer a question."""
    return sys.stdin is not None and sys.stdin.isatty()


def confirm(question: str, yes: bool, *, piped_answer: bool = False) -> None:
    """Ask before a command that deletes, stops or changes something.

    The question goes to stderr, so stdout stays valid JSON. Without an answer the command
    is refused.

    Args:
        question: What the command is about to do.
        yes: The command's ``--yes`` option.
        piped_answer: Without a terminal, read the answer from stdin. Only for the commands
            that did so before 0.3.0. The others refuse, and don't wait for a pipe.
    """
    if yes:
        return
    terminal = has_terminal()
    answer = ""
    if terminal or (piped_answer and sys.stdin is not None):
        if terminal or not is_json_mode():
            click.echo(f"{question} [y/N]: ", nl=False, err=True)
        answer = sys.stdin.readline()
        if not terminal and not is_json_mode():
            click.echo(err=True)  # nobody pressed Enter
    if not terminal and not answer:
        output_error(f"{question} Add --yes to confirm this without a terminal.", code=2)
        sys.exit(2)
    if answer.strip().lower() not in ("y", "yes"):
        raise click.Abort


def make_table(*columns: str, title: str | None = None) -> Table:
    """Create a Rich table with standard styling."""
    table = Table(title=title, show_header=True, header_style="bold")
    for col in columns:
        table.add_column(col)
    return table


def print_table(table: Table) -> None:
    """Print a Rich table to the console."""
    console.print(table)


def is_json_mode() -> bool:
    """Check if JSON output mode is active."""
    ctx = click.get_current_context(silent=True)
    return bool(ctx and ctx.find_root().params.get("json_output"))


def unwrap_result(result: Any, key: str) -> Any:
    """Extract a key from an API response dict, or return as-is.

    Moonraker responses are sometimes wrapped in a dict with a single key.
    This helper safely unwraps them.
    """
    if isinstance(result, dict):
        return result.get(key, result)
    return result


def output(data: Any, human_fn: Callable[[Any], None] | None = None) -> None:
    """Output data in JSON or human-readable format.

    Args:
        data: The data to output.
        human_fn: Callable that produces human-readable output.
            If None, prints repr of data.
    """
    if is_json_mode():
        output_json(data)
    elif human_fn:
        human_fn(data)
    else:
        click.echo(data)


def watch_loop(fn: Callable[[], None], interval: float) -> None:
    """Run fn repeatedly, clearing the screen between iterations.

    A failed iteration prints the error and the loop goes on, since printers restart.
    Refused credentials end it.

    Args:
        fn: Function to call on each iteration.
        interval: Seconds between iterations.
    """
    while True:
        time.sleep(interval)
        if not is_json_mode():
            click.clear()
        try:
            fn()
        except MoonrakerAuthError:
            raise
        except MoonrakerError as exc:
            output_error(str(exc))
