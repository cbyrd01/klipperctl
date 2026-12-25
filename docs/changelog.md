# Changelog

## 0.4.0 (2026-12-24)

**Breaking change**

- `--json` leaves out a heater for which Klipper sends no values, for example `heater_bed` on a printer without a bed. In 0.3.0, `printer status --json` printed it with `null` values, and `printer temps --json` with 0.0. What to change: a script that reads `heater_bed` on such a printer checks first whether it is there.

**Other changes**

- New temperature charts in the TUI, with a scale, a time axis and the target. They show the last 10 minutes, from the start, because Moonraker keeps the values. The old ones had no scale beside them, and a bed at 60.2 °C with target 60 was drawn as if it were 2 °C too warm.
- The charts need braille characters in the terminal font. New: `tui --no-charts` or `KLIPPERCTL_NO_CHARTS=1` shows numbers only. The Linux console always gets numbers only.
- The dashboard shows every heater and sensor of the printer, with the difference to the target and the trend. It used to show only the first hotend and the bed, and in an 80x24 terminal not even the bed. In terminals with fewer than 30 rows, its console is 8 rows high instead of 14.
- When Klipper isn't ready, the dashboard says so on its first line until it is, with Klipper's message. After an emergency stop during a print, it used to say "paused" with the old targets, and nothing about the shutdown.
- In that state, the dashboard and `printer status` call the print "Interrupted", and show targets as "off (was 210)". `printer temps` does that for targets too, and says first why Klipper isn't ready; after a config error it used to print an empty table. `--json` still has Klipper's own values.
- `printer status` and the TUI work when Klipper sends no values for a heater, for example on a printer without a heated bed or after a config error. `printer status` stopped with a `TypeError` in 0.2.0 and 0.3.0. `printer temps` did in 0.2.0, and showed 0.0°C in 0.3.0; now it leaves the heater out.
- TUI: the full console and the forms open with the cursor in the text field. Letters used to act as shortcuts in the console, so "m117 q" quit the TUI, and to get lost in a form.
- The TUI notices within about 5 seconds that the printer is back. After an outage of some minutes, that took up to 30 seconds. While the printer is away, each error message pops up once, also when several take turns.

## 0.3.0 (2026-12-24)

**Breaking changes**

- `files upload --print` exits with 1 when the print didn't start. A queued print still exits with 0. What to change: a script that only cares about the upload can upload without `--print`, or read `print_started` and `print_queued` from `--json`.
- `config show --json` and `config printers --json` mask API keys, and so does the table of `config show`, which had the first four characters. What to change: a script that needs a saved key can read `config.toml`. `auth api-key` still shows the key of the server.
- `server config` masks passwords, tokens and the URLs of notifiers, with `--json` too. What to change: read `moonraker.conf` for them, for example with `files download --root config moonraker.conf`.
- `auth login` shows no part of the token, and `--json` has `username`, `action`, `source` and `stored` (always `false`) in place of the tokens. The help and the output say that nothing is stored. What to change: a script that used the token can get one from `POST /access/login`, or `access_login()` in moonraker-client.
- A saved API key is only sent to the URL it was saved with. `--url` and `MOONRAKER_URL` used to send the default profile's key to whatever address they named. What to change: a script that names another address for a saved printer, for example its IP address, passes `--printer` or `--api-key`.
- These commands ask first: `printer restart`, `printer firmware-restart`, `server restart`, `system service restart`, `system service stop`, `update upgrade`, `update rollback` and `update recover`. Without a terminal and without `--yes` they do nothing and exit with 2. What to change: add `--yes` in scripts, cron jobs and services.
- `files delete`, `files rmdir`, `history reset-totals`, `power on`, `power off`, `print cancel`, `system shutdown` and `system reboot` name `--yes` and exit with 2 when nobody can answer, for example in cron. They exited with 1. A piped `y` still works. The question goes to stderr, so `--json` leaves only JSON on stdout. What to change: a script that checks for 1 in this case, or reads the question from stdout.
- `printer emergency-stop` stops at once and never asks. `--yes` is still accepted. What to change: nothing in scripts, but the command no longer waits for a "y".

**Other changes**

- New global `--printer` option. The README described it, but only `tui` had it. `MOONRAKER_API_KEY` is not sent to a profile without a key of its own, unless `MOONRAKER_URL` is the same server.
- `tui --printer` with an unknown profile is an error. It used to connect to `localhost`.
- `tui --url` wins over `tui --printer`, as in the other commands.
- When Moonraker refuses a request, the message gives its reason and the ways to supply an API key. It used to suggest `auth login`, which doesn't store anything.
- Connection errors name the URL in use when it comes from the config file.
- `printer emergency-stop` works with `--url` or `MOONRAKER_URL` when the config file can't be read, and says that the printer may not have stopped if no answer comes.
- TUI: `Ctrl+O` is an emergency stop on every screen, also while typing, over open dialogs and while other requests hang. It never asks, and neither does `emergency-stop` in the menu any more. A message at the top says whether the printer confirmed it, or to press again or cut the power.
- TUI: commands that need a confirmation ask once before they run.
- `config set` doesn't repeat the value of a key, token or password.
- The exit code tables in the README and `docs/CLI.md` match what the program does. They listed 3 for every user error and 130 for Ctrl+C.
- `print cancel` still asks when Klipper refuses the query for the progress, and reports an unreachable printer before it asks.
- Python 3.9 is the oldest supported version, for the TUI too. 3.8 is dropped.
- `docs/CLI.md` covers every command and option, and a test keeps it that way.
- The `dev` extra is gone. Development uses `uv sync --extra tui`; see the README.
- Needs moonraker-client 0.3.0 or newer; `pip install --upgrade klipperctl` brings it along. This fixes `power on`, `power off` and `auth login`, which failed on every call. `printer set-temp --tool 1 --wait` never saw the tool reach its temperature. `printer firmware-restart` could send up to three restarts after a timeout.
- `printer status` says "Printing" only during a print. It used to say so for the last print too, even if that was cancelled days ago. It shows a paused print as paused and an ended one as the last print, and `--json` has the new key `print_state`. The TUI dashboard and the question of `print cancel` had the same mistake.
- `power` and `update` commands say so when Moonraker's `power` or `update_manager` component isn't configured, in the TUI too. They used to say "HTTP 404 - code=404 - Not Found". The exit code is still 1.
- `history totals` shows the number of jobs as a whole number.
- `printer temps` and `print progress` fail when the printer can't be reached. They used to show an empty table or "No active print." and exit with 0.
- `--watch` prints errors and continues, so it survives a printer restart. Refused credentials end it.
- `printer temps --all` lists the other heaters and sensors, including `heater_generic`.
- `power status DEVICE` shows the state. It used to show `?`.
- `system peripherals` lists the devices. It used to find none, and to hide connection errors.
- `update status` shows the number of pending system packages. It used to say "up to date".
- `server logs-rollover` works without `--app`, and fails when a log couldn't be rolled over.
- `server logs --watch` works when the printer's clock differs from the computer's.
- Several `server console` sessions can run at once. A refused API key gives a message instead of a traceback.
- `files upload --print` says when the print was queued.
- `files download` without `--output` writes only the file to stdout. The progress bar and an extra newline used to end up in it.
- Text from the printer is shown as it is. Names and messages with brackets, such as `[/home/pi]`, used to vanish or stop the command, and control codes reached the terminal.
- Printer profiles can have any name. A space or a dot used to break the config file, and with it every later command.
- Saving the config replaces the file in one step, so a failed write leaves the old one. A config file that can't be read gives a message with its path.
- `config add-printer` reports the first printer as the default.
- The TUI no longer exits when a command times out on Python 3.9 or 3.10, or when a command fails with click 8.1, or when an error text contains something like `[/home/pi/printer.cfg]`.
- TUI: a printer that doesn't answer is reported, and the dashboard says when its values are old. Each poll used to cancel the one before, so no timeout was ever shown.
- TUI: commands no longer wait behind requests that hang. An emergency stop could be held up until one of them timed out.
- TUI: the forms for `history show`, `server dismiss` and `config add-printer` open. They used to stop the app.
- TUI: `files rmdir` asks for the path first and names it in the confirmation. `files download` asks where to save the file; it used to show the contents and save nothing.
- TUI: passwords and API keys are hidden while typing.
- TUI: commands use the `--timeout` of the session, and the menu entry for `config use` says that it applies from the next start.
- The message after a timeout says that the printer may still be running the command. It used to suggest trying again.

## 0.2.0 (2026-04-17)

- Support Python 3.8 and 3.9.
