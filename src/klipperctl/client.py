"""Client construction for klipperctl.

Builds a MoonrakerClient (sync) or AsyncMoonrakerClient (async/WebSocket)
from CLI flags, environment variables, and config file.
"""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlsplit

import click
from click.core import ParameterSource
from moonraker_client import AsyncMoonrakerClient, MoonrakerClient
from moonraker_client.exceptions import MoonrakerAPIError, MoonrakerError

from klipperctl.config import get_printer_url, load_config

DEFAULT_URL = "http://localhost:7125"


def _same_server(a: str, b: str) -> bool:
    """Compare two URLs, ignoring case, a trailing slash and an explicit default port."""

    def parts(url: str) -> tuple[object, ...]:
        split = urlsplit(url.strip())
        port = split.port or {"http": 80, "https": 443}.get(split.scheme)
        return split.scheme, split.hostname, port, split.path.rstrip("/")

    try:
        return parts(a) == parts(b)
    except ValueError:  # not a valid URL
        return a == b


def _get_profile(config: dict[str, Any], name: str) -> dict[str, Any]:
    """Get a printer profile, or fail with a usage error."""
    printers = config.get("printers", {})
    if name not in printers:
        raise click.UsageError(
            f"Printer '{name}' not found. Available: {', '.join(printers) or 'none'}"
        )
    profile: dict[str, Any] = printers[name]
    if not profile.get("url"):
        raise click.UsageError(f"Printer '{name}' has no url in the config file.")
    return profile


def _saved_api_key(config: dict[str, Any], url: str) -> str | None:
    """Get the API key of the profile with this URL. The default profile comes first."""
    printers = config.get("printers", {})
    default = printers.get(config.get("default_printer"), {})
    for profile in (default, *printers.values()):
        key: str | None = profile.get("api_key")
        if key and _same_server(profile.get("url", ""), url):
            return key
    return None


def resolve_connection(
    ctx: click.Context, printer: str | None = None
) -> tuple[str, str | None, float]:
    """Get the URL, API key and timeout for a command.

    URL, first match wins:
        1. --url flag
        2. --printer profile
        3. MOONRAKER_URL
        4. Default profile
        5. http://localhost:7125

    API key, first match wins:
        1. --api-key flag
        2. --printer profile's key, when its URL is the one in use
        3. MOONRAKER_API_KEY, unless --printer chose the server and MOONRAKER_URL is another
        4. Key of the profile whose URL is the one in use

    A saved key is only sent to the URL it was saved with.

    Args:
        ctx: The command's context.
        printer: Profile name from the command's own --printer option.
    """
    root = ctx.find_root()
    params = root.params
    config = load_config()

    def flag(name: str) -> str | None:
        """The option's value if it came from the command line, not the environment."""
        if root.get_parameter_source(name) is not ParameterSource.COMMANDLINE:
            return None
        value: str | None = params.get(name)
        return value

    printer = printer or params.get("printer")
    profile = _get_profile(config, printer) if printer else {}

    url: str = (
        flag("url")
        or profile.get("url")
        or os.environ.get("MOONRAKER_URL")
        or get_printer_url(config)
        or DEFAULT_URL
    )
    profile_url = profile.get("url", "")
    from_profile = bool(profile) and _same_server(profile_url, url)
    env_key = os.environ.get("MOONRAKER_API_KEY")
    if from_profile and not _same_server(os.environ.get("MOONRAKER_URL", ""), url):
        env_key = None  # it belongs to another printer
    api_key = (
        flag("api_key")
        or (profile.get("api_key") if from_profile else None)
        or env_key
        or _saved_api_key(config, url)
    )
    return url, api_key, params.get("timeout", 30.0)


def build_client(ctx: click.Context) -> MoonrakerClient:
    """Build a synchronous MoonrakerClient from the current Click context."""
    url, api_key, timeout = resolve_connection(ctx)
    ctx.ensure_object(dict)["url"] = url
    return MoonrakerClient(base_url=url, api_key=api_key, timeout=timeout)


def build_async_client(ctx: click.Context) -> AsyncMoonrakerClient:
    """Build an AsyncMoonrakerClient for WebSocket commands.

    The caller manages the client lifecycle via ``async with``.
    """
    url, api_key, timeout = resolve_connection(ctx)
    return AsyncMoonrakerClient(base_url=url, api_key=api_key, timeout=timeout)


def get_client(ctx: click.Context) -> MoonrakerClient:
    """Get or create the MoonrakerClient stored in the Click context.

    Creates the client on first call and caches it for reuse. Registers
    cleanup to close the client when the context tears down.
    """
    if "client" not in ctx.ensure_object(dict):
        client = build_client(ctx)
        ctx.obj["client"] = client
        ctx.call_on_close(client.close)
    result: MoonrakerClient = ctx.obj["client"]
    return result


# Optional components of Moonraker that commands need, and their sections in moonraker.conf.
_SECTIONS = {"power": "a [power NAME]", "update_manager": "an [update_manager]"}


def explain_missing_component(
    client: MoonrakerClient, error: Exception, component: str
) -> str | None:
    """Say so if a request got a 404 because Moonraker runs without an optional component.

    A 404 can have other causes, such as an unknown updater, an older Moonraker or a proxy.
    So this asks Moonraker which components it has, and returns None unless that settles it.
    """
    if not isinstance(error, MoonrakerAPIError) or error.status_code != 404:
        return None
    try:
        info = client.server_info()
        loaded, failed = info["components"], info.get("failed_components") or []
        if component in loaded:
            return None
        if component in failed:
            return f"Moonraker couldn't load its {component} component. See moonraker.log."
    except (MoonrakerError, OSError, LookupError, TypeError, AttributeError, ValueError):
        return None
    return (
        f"Moonraker's {component} component isn't configured. "
        f"It needs {_SECTIONS[component]} section in moonraker.conf."
    )


def get_emergency_client(ctx: click.Context) -> MoonrakerClient:
    """Get the client for an emergency stop.

    A config file that can't be read doesn't matter if --url or MOONRAKER_URL names the printer.
    """
    try:
        return get_client(ctx)
    except Exception:
        root = ctx.find_root()
        url = root.params.get("url")
        from_flag = root.get_parameter_source("url") is ParameterSource.COMMANDLINE
        if not url or (root.params.get("printer") and not from_flag):
            raise
        client = MoonrakerClient(
            base_url=url,
            api_key=root.params.get("api_key"),
            timeout=root.params.get("timeout", 30.0),
        )
        ctx.ensure_object(dict).update(client=client, url=url)
        ctx.call_on_close(client.close)
        return client
