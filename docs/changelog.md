# Changelog

## 0.3.0 (unreleased)

- Python 3.9 is the oldest supported version, for the TUI too. 3.8 is dropped.
- `docs/CLI.md` covers every command and option, and a test keeps it that way.
- The `dev` extra is gone. Development uses `uv sync --extra tui`; see the README.

## 0.2.1 (unreleased)

- A saved API key is only sent to the URL it was saved with. `--url` and `MOONRAKER_URL` used to send the default profile's key to whatever address they named.
- New global `--printer` option. The README described it, but only `tui` had it. `MOONRAKER_API_KEY` is not sent to a profile without a key of its own, unless `MOONRAKER_URL` is the same server.
- `tui --printer` with an unknown profile is an error. It used to connect to `localhost`.
- `tui --url` wins over `tui --printer`, as in the other commands.
- When Moonraker refuses a request, the message gives its reason and the ways to supply an API key. It used to suggest `auth login`, which doesn't store anything.
- Connection errors name the URL in use when it comes from the config file.
- The TUI no longer exits when a command times out on Python 3.9 or 3.10, or when a command fails with click 8.1, or when an error text contains something like `[/home/pi/printer.cfg]`.

## 0.2.0 (2026-04-17)

- Support Python 3.8 and 3.9.
