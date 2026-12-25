"""Power command group - power device control."""

from __future__ import annotations

import click
from moonraker_client.exceptions import MoonrakerError

from klipperctl.cli import _handle_error
from klipperctl.client import get_client
from klipperctl.output import (
    confirm,
    console,
    is_json_mode,
    make_table,
    output,
    output_json,
    plain,
    print_table,
    unwrap_result,
)


@click.group()
def power() -> None:
    """Power device control."""


def _print_state(device: str, result: dict, requested: str) -> None:
    """Print the state that Moonraker reports, which can be "error"."""
    state = result.get(device, requested)
    color = {"on": "green", "off": "red"}.get(state, "yellow")
    console.print(f"[{color}]{plain(device)}: {plain(state)}[/{color}]")


@power.command("list")
@click.pass_context
def list_devices(ctx: click.Context) -> None:
    """List configured power devices."""
    try:
        client = get_client(ctx)
        data = client.power_devices_list()
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e, component="power")

    devices = unwrap_result(data, "devices")

    def _human(devices: list) -> None:
        if not devices:
            console.print("No power devices configured.")
            return
        table = make_table("Device", "Type", "State", "Locked While Printing")
        for dev in devices:
            state = dev.get("status", "?")
            color = "green" if state == "on" else "red" if state == "off" else "yellow"
            table.add_row(
                plain(dev.get("device", "?")),
                plain(dev.get("type", "?")),
                f"[{color}]{plain(state)}[/{color}]",
                str(dev.get("locked_while_printing", "?")),
            )
        print_table(table)

    output(devices, _human)


@power.command()
@click.argument("device", required=False)
@click.option("--all", "show_all", is_flag=True, help="Show all devices.")
@click.pass_context
def status(ctx: click.Context, device: str | None, show_all: bool) -> None:
    """Show power device status."""
    if not device and not show_all:
        raise click.UsageError("Specify a DEVICE name or use --all.")
    try:
        client = get_client(ctx)
        devices: list = []
        if show_all:
            raw = client.power_devices_list()
            devices = unwrap_result(raw, "devices")
        else:
            data = client.power_device_status(device)  # type: ignore[arg-type]
            devices = [data] if isinstance(data, dict) else []
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e, component="power")

    def _human(devices: list) -> None:
        # One device is answered as {name: state}, a list has {"device": name, "status": state}.
        states = (
            [(dev.get("device", "?"), dev.get("status", "?")) for dev in devices]
            if show_all
            else [item for dev in devices for item in dev.items()]
        )
        for name, state in states:
            color = "green" if state == "on" else "red" if state == "off" else "yellow"
            console.print(f"  {plain(name)}: [{color}]{plain(state)}[/{color}]")

    output(devices, _human)


@power.command()
@click.argument("device")
@click.option("--yes", is_flag=True, help="Skip confirmation.")
@click.pass_context
def on(ctx: click.Context, device: str, yes: bool) -> None:
    """Turn on a power device."""
    confirm(f"Turn on device '{device}'?", yes, piped_answer=True)
    try:
        client = get_client(ctx)
        result = client.power_device_set(device, "on")
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e, component="power")

    if is_json_mode():
        output_json(result)
    else:
        _print_state(device, result, "on")


@power.command()
@click.argument("device")
@click.option("--yes", is_flag=True, help="Skip confirmation.")
@click.pass_context
def off(ctx: click.Context, device: str, yes: bool) -> None:
    """Turn off a power device."""
    confirm(f"Turn off device '{device}'?", yes, piped_answer=True)
    try:
        client = get_client(ctx)
        result = client.power_device_set(device, "off")
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e, component="power")

    if is_json_mode():
        output_json(result)
    else:
        _print_state(device, result, "off")
