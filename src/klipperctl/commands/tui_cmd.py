"""TUI command — launch the interactive terminal dashboard."""

from __future__ import annotations

import click

from klipperctl.client import resolve_connection


@click.command("tui")
@click.option("--printer", help="Printer profile name to connect to.")
@click.option(
    "--no-charts",
    is_flag=True,
    envvar="KLIPPERCTL_NO_CHARTS",
    help="Show temperatures as numbers only, for a terminal font without braille characters.",
)
@click.pass_context
def tui_cmd(ctx: click.Context, printer: str | None, no_charts: bool) -> None:
    """Launch the interactive terminal dashboard.

    Ctrl+O stops the printer at once, from every screen and without asking.

    Requires the 'tui' extra: pip install klipperctl[tui]
    """
    try:
        from klipperctl.tui.app import KlipperApp
    except ImportError:
        click.echo(
            "Error: TUI dependencies not installed. Install with: pip install klipperctl[tui]",
            err=True,
        )
        raise SystemExit(1) from None

    url, api_key, timeout = resolve_connection(ctx, printer)
    app = KlipperApp(printer_url=url, api_key=api_key, timeout=timeout, charts=not no_charts)
    app.run()
