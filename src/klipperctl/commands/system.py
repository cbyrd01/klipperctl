"""System command group - host machine management."""

from __future__ import annotations

import click
from moonraker_client import MoonrakerClient
from moonraker_client.exceptions import MoonrakerAPIError, MoonrakerAuthError, MoonrakerError
from moonraker_client.helpers import get_system_health

from klipperctl.cli import _handle_error
from klipperctl.client import get_client
from klipperctl.output import (
    confirm,
    console,
    format_bytes,
    format_duration,
    is_json_mode,
    make_table,
    output,
    output_json,
    plain,
    print_table,
    unwrap_result,
    watch_loop,
)


@click.group()
def system() -> None:
    """Host machine management."""


@system.command()
@click.pass_context
def info(ctx: click.Context) -> None:
    """Show system info (OS, CPU, memory)."""
    try:
        client = get_client(ctx)
        data = client.machine_systeminfo()
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    sys_info = unwrap_result(data, "system_info")

    def _human(si: dict) -> None:
        console.print("[bold]System Information[/bold]")
        cpu = si.get("cpu_info", {})
        if cpu:
            console.print(f"  CPU:        {plain(cpu.get('model', '?'))}")
            console.print(f"  Cores:      {plain(cpu.get('cpu_count', '?'))}")
        dist = si.get("distribution", {})
        if dist:
            console.print(
                f"  OS:         {plain(dist.get('name', '?'))} {plain(dist.get('version', ''))}"
            )
        mem = si.get("memory", {})
        if mem:
            console.print(f"  Memory:     {format_bytes(mem.get('total', 0) * 1024)}")
        net = si.get("network", {})
        if net:
            for iface, details in net.items():
                if details.get("ip_addresses"):
                    ips = ", ".join(a.get("address", "") for a in details["ip_addresses"])
                    console.print(f"  Net ({plain(iface)}): {plain(ips)}")

    output(sys_info, _human)


@system.command()
@click.option("--watch", is_flag=True, help="Continuously poll.")
@click.option("--interval", type=float, default=5.0, show_default=True, help="Poll interval.")
@click.pass_context
def health(ctx: click.Context, watch: bool, interval: float) -> None:
    """Show system health summary."""
    try:
        client = get_client(ctx)
        _show_health(client)
        if watch:
            watch_loop(lambda: _show_health(client), interval)
    except KeyboardInterrupt:
        pass
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)


def _show_health(client: MoonrakerClient) -> None:
    """Fetch and display system health."""
    data = get_system_health(client)

    def _human(data: dict) -> None:
        console.print("[bold]System Health[/bold]")
        if data.get("cpu_temp") is not None:
            console.print(f"  CPU Temp:   {data['cpu_temp']:.1f}\u00b0C")
        if data.get("system_uptime") is not None:
            console.print(f"  Uptime:     {format_duration(data['system_uptime'])}")
        mem = data.get("system_memory")
        if mem:
            total = mem.get("total", 0)
            used = mem.get("used", 0)
            console.print(
                f"  Memory:     {format_bytes(used * 1024)} / {format_bytes(total * 1024)}"
            )
        cpu = data.get("system_cpu_usage")
        if cpu:
            total_pct = sum(cpu.values()) / len(cpu) if cpu else 0
            console.print(f"  CPU Usage:  {total_pct:.1f}%")
        if data.get("websocket_connections") is not None:
            console.print(f"  WS Conns:   {plain(data['websocket_connections'])}")

    output(data, _human)


@system.command()
@click.option("--yes", is_flag=True, help="Skip confirmation.")
@click.pass_context
def shutdown(ctx: click.Context, yes: bool) -> None:
    """Shutdown the host operating system."""
    if not yes:
        click.confirm(
            "This will shut down the printer's operating system. Continue?",
            abort=True,
        )
    try:
        client = get_client(ctx)
        client.machine_shutdown()
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    if is_json_mode():
        output_json({"result": "ok"})
    else:
        console.print("Shutdown initiated.")


@system.command()
@click.option("--yes", is_flag=True, help="Skip confirmation.")
@click.pass_context
def reboot(ctx: click.Context, yes: bool) -> None:
    """Reboot the host operating system."""
    if not yes:
        click.confirm("This will reboot the printer's operating system. Continue?", abort=True)
    try:
        client = get_client(ctx)
        client.machine_reboot()
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    if is_json_mode():
        output_json({"result": "ok"})
    else:
        console.print("Reboot initiated.")


@system.command()
@click.pass_context
def services(ctx: click.Context) -> None:
    """List system services."""
    try:
        client = get_client(ctx)
        data = client.machine_systeminfo()
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    si = unwrap_result(data, "system_info")
    svc_state = si.get("service_state", {})

    def _human(svc_state: dict) -> None:
        if not svc_state:
            console.print("No service information available.")
            return
        table = make_table("Service", "State", "Sub-state")
        for name in sorted(svc_state.keys()):
            svc = svc_state[name]
            state = svc.get("active_state", "?")
            sub = svc.get("sub_state", "?")
            color = "green" if state == "active" else "red" if state == "failed" else "yellow"
            table.add_row(plain(name), f"[{color}]{plain(state)}[/{color}]", plain(sub))
        print_table(table)

    output(svc_state, _human)


@system.group("service")
def service_group() -> None:
    """Manage system services."""


@service_group.command()
@click.argument("service")
@click.option("--yes", is_flag=True, help="Skip confirmation prompt.")
@click.pass_context
def restart(ctx: click.Context, service: str, yes: bool) -> None:
    """Restart a system service."""
    confirm(f"Restart the service '{service}'?", yes)
    try:
        client = get_client(ctx)
        client.machine_services_restart(service)
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    if is_json_mode():
        output_json({"result": "ok", "service": service})
    else:
        console.print(f"Service '{plain(service)}' restart requested.")


@service_group.command()
@click.argument("service")
@click.option("--yes", is_flag=True, help="Skip confirmation prompt.")
@click.pass_context
def stop(ctx: click.Context, service: str, yes: bool) -> None:
    """Stop a system service."""
    confirm(f"Stop the service '{service}'?", yes)
    try:
        client = get_client(ctx)
        client.machine_services_stop(service)
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    if is_json_mode():
        output_json({"result": "ok", "service": service})
    else:
        console.print(f"Service '{plain(service)}' stop requested.")


@service_group.command()
@click.argument("service")
@click.pass_context
def start(ctx: click.Context, service: str) -> None:
    """Start a system service."""
    try:
        client = get_client(ctx)
        client.machine_services_start(service)
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    if is_json_mode():
        output_json({"result": "ok", "service": service})
    else:
        console.print(f"Service '{plain(service)}' start requested.")


@system.command()
@click.option(
    "--type",
    "device_type",
    type=click.Choice(["usb", "serial", "video", "canbus"]),
    help="Filter by device type.",
)
@click.pass_context
def peripherals(ctx: click.Context, device_type: str | None) -> None:
    """List USB, serial, video, and CAN devices."""
    result: dict = {}
    problems: dict[str, str] = {}
    try:
        client = get_client(ctx)
        queries = {
            "usb": client.machine_peripherals_usb,
            "serial": client.machine_peripherals_serial,
            "video": client.machine_peripherals_video,
            "canbus": client.machine_peripherals_canbus,
        }
        for dt in [device_type] if device_type else list(queries):
            try:
                result[dt] = queries[dt]()
            except MoonrakerAuthError:
                raise
            except MoonrakerAPIError as exc:
                # For example, the CAN query fails without a can0 interface.
                if device_type:
                    raise
                result[dt] = []
                problems[dt] = exc.message
    except (MoonrakerError, click.Abort, OSError) as e:
        _handle_error(ctx, e)

    def _human(result: dict) -> None:
        for dt, answer in result.items():
            devices = [
                dev
                for key in _PERIPHERAL_KEYS[dt]
                for dev in (answer.get(key, ()) if answer else ())
            ]
            console.print(f"[bold]{dt.upper()} Devices ({len(devices)})[/bold]")
            if dt in problems:
                console.print(f"  Not available: {plain(problems[dt])}")
            elif not devices:
                console.print("  None found.")
            for dev in devices:
                name, detail = _describe_peripheral(dt, dev)
                console.print(f"  {plain(name)} [dim]{plain(detail)}[/dim]")
            console.print()

    output(result, _human)


# The keys that Moonraker lists the devices under.
_PERIPHERAL_KEYS = {
    "usb": ("usb_devices",),
    "serial": ("serial_devices",),
    "video": ("v4l2_devices", "libcamera_devices"),
    "canbus": ("can_uuids",),
}


def _describe_peripheral(device_type: str, dev: dict) -> tuple[str, str]:
    """Get a name and a detail to show for one device."""
    if device_type == "usb":
        name = dev.get("description") or dev.get("product") or "?"
        ids = f"{dev.get('vendor_id', '')}:{dev.get('product_id', '')}"
        return f"{dev.get('device_num', '?')}: {name}", ids
    if device_type == "serial":
        return dev.get("device_path", "?"), dev.get("path_by_id") or dev.get("driver_name") or ""
    if device_type == "video":
        path = dev.get("device_path") or dev.get("libcamera_id") or "?"
        return path, dev.get("camera_name") or dev.get("model") or ""
    return dev.get("uuid", "?"), dev.get("application") or ""
