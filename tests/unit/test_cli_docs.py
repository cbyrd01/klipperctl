"""docs/CLI.md has a section for every command, naming every option."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import click

from klipperctl.cli import COMMAND_GROUPS, cli

DOC = Path(__file__).parents[2] / "docs" / "CLI.md"


def commands(command: click.Command, path: str) -> Iterator[tuple[str, click.Command]]:
    if isinstance(command, click.Group):
        for name, child in command.commands.items():
            yield from commands(child, f"{path} {name}")
    else:
        yield path, command


def options(command: click.Command) -> set[str]:
    return {
        flag
        for param in command.params
        for flag in (*param.opts, *param.secondary_opts)
        if flag.startswith("--")
    }


def test_every_command_and_option_is_documented() -> None:
    sections = dict(
        re.findall(r"^##+ ([^\n]+)\n(.*?)(?=^##+ |\Z)", DOC.read_text("utf-8"), re.S | re.M)
    )
    documented = {
        name: set(re.findall(r"--[a-z][a-z-]*", text)) for name, text in sections.items()
    }
    ctx = click.Context(cli)
    missing = []
    for group in COMMAND_GROUPS:
        command = cli.get_command(ctx, group)
        assert command is not None
        for path, leaf in commands(command, group):
            if path not in documented:
                missing.append(path)
            else:
                missing += [f"{path} {flag}" for flag in options(leaf) - documented[path]]
    missing += options(cli) - documented["Global Options"]
    assert missing == []
