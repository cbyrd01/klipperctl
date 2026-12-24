"""Auth command group - authentication management."""

from __future__ import annotations

import click
from moonraker_client.exceptions import MoonrakerError

from klipperctl.cli import _handle_error
from klipperctl.client import get_client
from klipperctl.output import (
    console,
    format_timestamp,
    is_json_mode,
    output,
    output_json,
    plain,
)


@click.group()
def auth() -> None:
    """Authentication management."""


@auth.command()
@click.option("--username", prompt=True, help="Username.")
@click.option("--password", prompt=True, hide_input=True, help="Password.")
@click.pass_context
def login(ctx: click.Context, username: str, password: str) -> None:
    """Check a username and password against Moonraker.

    Nothing is stored, so later commands are not logged in. They use --api-key,
    MOONRAKER_API_KEY or the key saved with 'config add-printer'.
    """
    try:
        client = get_client(ctx)
        result = client.access_login(username, password)
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    if is_json_mode():
        shown = {key: result.get(key) for key in ("username", "action", "source")}
        output_json({**shown, "stored": False})
    else:
        console.print(f"Moonraker accepted the login of {plain(username)}.")
        console.print("The login is not stored. Later commands need an API key if Moonraker asks.")


@auth.command()
@click.pass_context
def logout(ctx: click.Context) -> None:
    """Logout from the Moonraker server."""
    try:
        client = get_client(ctx)
        client.access_logout()
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    if is_json_mode():
        output_json({"result": "ok"})
    else:
        console.print("Logged out.")


@auth.command()
@click.pass_context
def info(ctx: click.Context) -> None:
    """Show authorization module info."""
    try:
        client = get_client(ctx)
        data = client.access_info()
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    def _human(data: dict) -> None:
        for key, value in data.items():
            console.print(f"  {plain(key)}: {plain(value)}")

    output(data, _human)


@auth.command()
@click.pass_context
def whoami(ctx: click.Context) -> None:
    """Show current user."""
    try:
        client = get_client(ctx)
        data = client.access_user()
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    def _human(data: dict) -> None:
        console.print(f"  Username:  {plain(data.get('username', '?'))}")
        console.print(f"  Source:    {plain(data.get('source', '?'))}")
        created = data.get("created_on")
        if created:
            console.print(f"  Created:   {format_timestamp(created)}")

    output(data, _human)


@auth.command("api-key")
@click.pass_context
def api_key(ctx: click.Context) -> None:
    """Show the current API key."""
    try:
        client = get_client(ctx)
        result = client.access_apikey()
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    if is_json_mode():
        output_json({"api_key": result})
    else:
        console.print(result)
