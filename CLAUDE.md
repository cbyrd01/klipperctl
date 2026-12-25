# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

`klipperctl` is a Python CLI for controlling 3D printers running Klipper via the Moonraker API. It wraps the `moonraker-client` library (at `../moonraker-client/`) into user-friendly commands with Rich output and JSON pipeline support.

## Build & Run Commands

```bash
# Setup
mise install && uv sync --extra tui && scripts/install-hooks.sh
uv pip install -e ../moonraker-client  # optional: a local client. Use `uv run --no-sync` after it

# Run
klipperctl --help
klipperctl --url http://your-printer:7125 status

# Unit tests (no server needed)
uv run pytest tests/unit/

# Single test file
uv run pytest tests/unit/test_commands.py -v

# Single test
uv run pytest tests/unit/test_commands.py::TestPrinterStatus::test_json_output -v

# Functional tests (requires a live Moonraker server)
MOONRAKER_URL=http://your-printer:7125 uv run pytest tests/functional/ --functional

# Lint and format
uv run ruff check src tests
uv run ruff format src tests

# Type check
uv run mypy
```

## Architecture

### Package Layout

- `src/klipperctl/cli.py` — Root click.Group with global options (--url, --json, --timeout), alias expansion, lazy command loading, and error handling
- `src/klipperctl/client.py` — MoonrakerClient construction from flags/env/config (priority: flags > env > config > defaults). Also provides `build_async_client()` for WebSocket commands.
- `src/klipperctl/filtering.py` — Reusable message filtering: regex include/exclude patterns and temperature report hiding for console/log commands
- `src/klipperctl/output.py` — Output formatting: JSON mode, Rich tables/console, unit conversions (duration, bytes, temp, percent, timestamp)
- `src/klipperctl/config.py` — Config file management with TOML read/write. Platform-aware paths: Linux `~/.config/klipperctl/`, macOS `~/Library/Application Support/klipperctl/`, Windows `%APPDATA%/klipperctl/`
- `src/klipperctl/commands/` — One module per command group (11 total):
  - `printer.py` — Printer state, temps, GCode, restart, emergency stop
  - `print_cmd.py` — Print start/pause/resume/cancel/progress
  - `files.py` — File list/upload/download/delete/move/copy/mkdir/rmdir/thumbnails/scan
  - `history.py` — Print history list/show/totals
  - `queue.py` — Job queue status/add/start/pause/jump/remove
  - `server.py` — Server info/config/restart/logs (with --watch/--filter/--exclude/--exclude-temps)/console (WebSocket streaming)/announcements
  - `system.py` — System info/health/services/peripherals/shutdown/reboot
  - `update.py` — Update status/upgrade/rollback/recover
  - `power.py` — Power device list/status/on/off
  - `auth.py` — Login/logout/whoami/api-key
  - `config_cmd.py` — Multi-printer profile management
  - `tui_cmd.py` — TUI launch command (`klipperctl tui`)
- `src/klipperctl/tui/` — Interactive TUI (optional, requires `textual`):
  - `app.py` — Main `KlipperApp` (Textual App), polling workers, CLI command execution
  - `history.py` — `TemperatureHistory`: 10 minutes of samples per heater and sensor, from polls and once per connection from Moonraker's temperature store
  - `screens/dashboard.py` — Real-time status + temperature dashboard
  - `screens/console.py` — Full-screen GCode console; embeds a `DashboardConsoleWidget` (constructed with `release_focus_on_escape=False` so a single Escape press pops the screen, and an optional `MessageFilter`) and stretches it via screen-level CSS to fill the area below the header. All backfill, live-tail polling, dedupe, and history-recall behavior comes from the embedded widget — no inline RichLog/Input.
  - `screens/commands.py` — Nested command menus for all 11 command groups, confirmation/input/result modals
  - `widgets/status.py` — `PrinterStatusWidget` (state, progress bar, elapsed, ETA)
  - `widgets/temperatures.py` — `TemperatureWidget`: a line with the numbers of every heater and sensor, and charts in the rows that are left (`plan_charts`)
  - `widgets/heater_chart.py` — Functions that draw a chart as a braille line with a scale, a time axis and the target (`draw_line`, `render_chart`), the line with the numbers (`reading`), and `Scale`, which picks the range
  - `widgets/dashboard_console.py` — `DashboardConsoleWidget` used by both the dashboard embed and the full `ConsoleScreen`. Composes a `RichLog` + `Input`, maintains a 50-command history deque cycled via Up/Down, posts a `DashboardConsoleWidget.Submitted` message on Enter, and receives replies via a callback path from `KlipperApp.send_gcode(on_result=...)`. On mount, the widget backfills the log with the last 25 entries from `KlipperApp.fetch_gcode_store` so the user sees recent printer activity on launch (command entries render in dim cyan, responses in plain dim, each prefixed with a timestamp from `klipperctl.output.format_timestamp`), then starts a **live-tail poll loop** via `set_interval(tail_interval, ...)` that calls `fetch_gcode_store` every ~2s and renders any entries newer than a `_last_time` watermark (seeded from the backfill). The live path dedupes the user's own just-submitted commands against a bounded `_local_echo_history` deque — command entries matching a recent submission are skipped, and response entries within 3s of a submission are assumed to be that submission's reply (already rendered by the `on_result` callback). Live entries render in normal colors (bold cyan for commands, green for responses) to stay visually distinct from historical backfill. Two configuration knobs let it serve both use cases: `release_focus_on_escape=True` (the dashboard embed default) makes Escape release focus from the input via `on_key`+`event.stop()` so the dashboard's single-key bindings work again without the screen's quit binding firing; `release_focus_on_escape=False` (the full ConsoleScreen) lets Escape bubble so a single press pops the screen. An optional `msg_filter: MessageFilter` is applied to both backfill and live-tail entries — entries whose messages don't match are skipped — so the full ConsoleScreen can honor its `MessageFilter` constructor arg.

### Key Patterns

- **Global --json flag**: When set, all commands output JSON to stdout. Errors go to stderr as JSON. Without it, Rich tables and colored output are used.
- **Exit codes**: 0=success, 1=API error, declined or interrupted, 2=usage, connection, auth or timeout error, 3=`print start` with a missing file
- **Client lifecycle**: `get_client(ctx)` in client.py lazily creates and caches a MoonrakerClient on the Click context, with automatic cleanup via `ctx.call_on_close`.
- **Error handling**: `_handle_error()` in cli.py maps moonraker-client exceptions to exit codes and user-friendly messages. All commands catch specific exceptions `(MoonrakerError, click.Abort, OSError)` and delegate to this function.
- **Alias expansion**: `AliasGroup.resolve_command()` rewrites top-level shortcuts (e.g., `status` -> `printer status`) before Click resolves the command.
- **Lazy loading**: Command groups are loaded on demand via `COMMAND_GROUPS` dict in cli.py using `importlib.import_module()` for fast startup.
- **Commands use helpers**: Prefer `moonraker_client.helpers` functions (get_printer_status, get_temperatures, start_print, etc.) over raw API calls where available.
- **Output pattern**: Each command calls `output(data, human_fn)` — in JSON mode it serializes `data`, otherwise it calls `human_fn` for Rich-formatted output.
- **Response unwrapping**: Use `unwrap_result(result, key)` from output.py to extract nested API responses instead of inline isinstance/get patterns.
- **Watch loops**: Use `watch_loop(fn, interval)` from output.py for `--watch` polling commands (temps, health, progress). For tail-follow patterns (e.g. `server logs --watch`), use custom append loops instead of `watch_loop` (which clears the screen).
- **Async/WebSocket commands**: Use `build_async_client(ctx)` from client.py for commands needing WebSocket (e.g. `server console`). Bridge async into Click commands with `asyncio.run()`. Manage client lifecycle with `async with`.
- **Message filtering**: Use `build_filter()` / `MessageFilter` from filtering.py for `--filter`, `--exclude`, `--exclude-temps` options on log/console commands.
- **Destructive commands**: Require `--yes` or a confirmation. All use `confirm()` from output.py, which asks on stderr and, without an answer, refuses with exit code 2. The older ones (cancel, delete, rmdir, shutdown, reboot, reset-totals, power on/off) pass `piped_answer=True`, so `echo y |` keeps working. New commands don't. `emergency-stop` never asks, and gets its client from `get_emergency_client()`, which a broken config file can't hold up.
- **Secrets**: Pass config data through `hide_secrets()` from output.py before showing it.
- **Config security**: Config files are written with 0o600 permissions (directory 0o700) since they may contain API keys.
- **Path validation**: File download operations validate remote filenames and output paths against path traversal.
- **TUI architecture**: The TUI is an optional Textual app (`pip install klipperctl[tui]`). It polls printer data via sync `MoonrakerClient` in background workers (`run_worker` with `asyncio.to_thread`). Command execution uses Click's `CliRunner` internally to reuse all existing command logic. Screens use Textual's reactive attributes for auto-refresh.
- **TUI command menus**: All 11 CLI command groups are mirrored as `_BaseCommandScreen` subclasses in `screens/commands.py`. Each screen maps list item selections to CLI args. Destructive commands use `ConfirmModal`, commands with args use `InputFormScreen`.
- **TUI selection lists**: Commands that accept filenames, device names, services, etc. use `_select_and_execute()` to fetch options from the API via `app.fetch_api_list()` and present a `SelectionScreen` modal. Fetch functions (`_fetch_file_list`, `_fetch_power_devices`, etc.) are defined at module level. For destructive selection commands, use `_select_then_confirm()` which chains selection → confirmation → execution.

### Dependencies

- **Python 3.9+**, the system Python on Debian 11. 3.9 locks to click 8.1.8 and httpx 0.28.1, the last releases that support it.
- `click>=8.1` — CLI framework (zero transitive deps)
- `rich>=13.0` — Tables, colored output
- `moonraker-client>=0.3.0` — Moonraker API client library (httpx + websockets)
- Optional TUI: `textual>=1.0` — Terminal UI framework (install with `pip install klipperctl[tui]`)
- Dev: dependency groups in `pyproject.toml`, locked in `uv.lock` with a 3-day cooldown
- Tools: `uv`, `gitleaks` and `zizmor`, pinned in `mise.toml` and `mise.lock`

### Test Structure

- `tests/unit/` — Click CliRunner tests with mocked MoonrakerClient and Textual app tests
  - `test_filtering.py` — Message filtering (regex, temp reports)
  - `test_output.py` — Unit conversion formatting
  - `test_config.py` — Config file read/write/roundtrip
  - `test_cli.py` — Help output, alias expansion
  - `test_commands.py` — Phase 1 commands (printer, print, files)
  - `test_commands_phase2.py` — Files extended, history, queue
  - `test_commands_phase3.py` — Server, system, update, power
  - `test_commands_phase4.py` — Auth, config
  - `test_tui_widgets.py` — TUI widget unit tests
  - `test_tui_chart.py` — History, scale and drawing of the temperature chart
  - `test_tui_temperatures.py` — The temperature panel in a running app against `fake_moonraker.py`: sizes, history, restarts, outages
  - `test_tui_app.py` — TUI app lifecycle, navigation, dashboard updates
  - `test_tui_screens.py` — TUI screen rendering, modals, forms
  - `test_tui_command_screens.py` — All 11 command group screens, navigation, set-temp args
  - `test_connection.py` — Which URL and API key a command uses
  - `test_cli_docs.py` — `docs/CLI.md` names every command and option
  - `test_tui_cmd.py` — `klipperctl tui` CLI entry point, connection resolution
- `tests/functional/` — Tests against a live Moonraker server
  - Skipped without `MOONRAKER_URL` env var + `--functional` flag. `MOONRAKER_API_KEY` is used if set. The README lists which ones heat, print, restart or delete
  - `conftest.py` + `_harness.py` — preflight fixtures (`printer_ready` with firmware-restart recovery) and tri-modality runners (`LibraryRunner`, `CliModalityRunner`, `TuiRunner`)
  - `test_printer.py` — Core commands against live printer
  - `test_all_commands.py` — History, queue, server, system, files
  - `test_tui.py` — TUI dashboard, navigation, command execution against live server
  - `test_harness.py` — smoke tests that exercise the tri-modality `workflow_runner` fixture
  - `test_workflows.py` — multi-step workflows (heat-and-verify, start-and-cancel, gcode-log roundtrip) parametrized across all three modalities
  - `test_file_transfers.py` — upload/download with progress callback, CLI round-trip
  - `test_tui_heater_chart.py` — The temperature chart against live poll data
  - `test_tui_dashboard_console.py` — embedded dashboard gcode console round-trip against live Moonraker (safe M115 query, M118 marker verified via gcode store, error-path via `G1 X1000000` unhomed motion, backfill prefill, live streaming from a separate client, no-double-echo dedupe under live race)
  - `test_tui_full_console.py` — full ConsoleScreen against live Moonraker: backfill prefill (also pins the `[dim]` literal-markup regression fix), live streaming from a separate client, submit-renders-reply, single-press Escape pops the screen back to the dashboard
- Test pattern: mock `build_client` to inject a MagicMock for unit tests; use CliRunner for both unit and functional tests. TUI tests use Textual's `app.run_test()` with `pilot` for headless interaction.

## CI / Release

### Workflows

- `.github/workflows/ci.yml` — runs on every PR and push to `main`. Unit tests on Python 3.9 to 3.15, on 3.9 with the oldest supported dependencies, on Debian 11 arm64, and against the `moonraker-client` branch in `CLIENT_REF`, normally `main`, to notice early when the next client breaks something. Lint and mypy run once, on the Python in `.python-version`. A gitleaks scan of the full history and a zizmor audit of the workflows. Functional tests are not run in CI.
- `.github/workflows/release.yml` — triggered on `v*.*.*` tag push (and `workflow_dispatch` for TestPyPI-only dry-runs). Three jobs: `build` (sdist + wheel via `uv build`) → `publish-testpypi` → `publish-pypi`. The PyPI job is gated on a tag ref, so manual dispatch can never reach prod PyPI.

### PyPI Trusted Publishing (OIDC — no API tokens)

Publishing is configured via [PyPI Trusted Publishing](https://docs.pypi.org/trusted-publishers/) — short-lived OIDC credentials minted by GitHub per job. No long-lived API tokens live in the repo or anywhere else.

Configured on both `pypi.org` and `test.pypi.org` (separate accounts) under *Your projects → Publishing*:

| Field | Value |
|---|---|
| Owner | `cbyrd01` |
| Repository | `klipperctl` |
| Workflow | `release.yml` |
| Environment | `pypi` (prod) / `testpypi` (test) |

GitHub environments (*Settings → Environments*):

- `testpypi` — no restrictions.
- `pypi` — required reviewer (cbyrd01); deployment refs restricted to `v*.*.*` tags on branch `main`.

Attestations (PEP 740) are emitted automatically by `pypa/gh-action-pypi-publish`; no separate Sigstore step.

### Cutting a release

1. Bump the version in **both** places (they must match; the build job verifies this):
   - `pyproject.toml` → `[project] version = "X.Y.Z"`
   - `src/klipperctl/__init__.py` → `__version__ = "X.Y.Z"`
2. Run `uv lock` and date the entry in `docs/changelog.md`. Commit: `release: vX.Y.Z`.
3. Tag and push:
   ```bash
   git tag vX.Y.Z
   git push origin main
   git push origin vX.Y.Z
   ```
4. GitHub Actions runs `build` → `publish-testpypi` automatically.
5. Approve the `pypi` environment deployment in the Actions UI. The `publish-pypi` job will then upload to PyPI.
6. Verify at <https://pypi.org/project/klipperctl/>.

To smoke-test the release pipeline without cutting a real release, run `release.yml` via *Actions → Release → Run workflow*. This publishes to TestPyPI only; the PyPI job is skipped because there's no tag ref.
