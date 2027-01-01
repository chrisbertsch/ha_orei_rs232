# CLAUDE.md — OREI RS-232 Home Assistant Integration

Context for AI-assisted development on this project.

## What this project is

A custom integration for Home Assistant (domain `orei_rs232`, display name *OREI RS-232*, in `custom_components/orei_rs232`), distributed through the Home Assistant Marketplace (HACS catalog). It controls OREI HDMI switchers and multiviewers over RS-232. The serial port is opened with **serialx**, the serial library Home Assistant uses, so it works with ESPHome serial proxies (`esphome-hass://…`), local ports (`/dev/ttyUSB0`) and `socket://host:port`.

The first supported model is the UHD-401MV (4×1 multiviewer). The design goal is that more OREI models can be added by describing their commands, not by writing new Home Assistant code.

## Repository layout

```
custom_components/orei_rs232/
  pyorei/              # Protocol library — NO Home Assistant imports (publishable to PyPI as-is)
    commands.py        # Setting / Option / CommandSet: declarative command descriptions
    models.py          # mv_command_set(inputs) (UHD-401MV family) + MODELS registry
    device.py          # OreiDevice: serialx connection, read loop, request/response, state
    exceptions.py
  __init__.py          # Entry setup/teardown, actions (send_command, set_pip_window, set_layout, swap_windows, save/delete_preset), repair issue
  coordinator.py       # DataUpdateCoordinator: polling, push of echoed values, input names, layout presets
  config_flow.py       # User step (model, SerialPortSelector, baud), reconfigure, options (poll interval, input names, preset removal)
  entity.py            # OreiEntity base (availability by power + display mode), orei_command decorator
  media_player.py      # Power, source, volume, mute, sound mode = audio source, media_title, attributes
  select.py            # Generated from ENUM settings + indexed input settings; layout preset select
  switch.py            # Generated from BOOL settings (incl. indexed window borders)
  number.py            # Volume slider
  button.py            # Restart, swap windows 1 and 2
  diagnostics.py       # Includes options and the last 50 lines sent/received (OreiDevice.history)
  services.yaml / strings.json / translations/{en,de,fr,es,nl}.json / icons.json
  brand/icon.png, logo.svg  # Original artwork (generic multiviewer) — never use OREI's logo
tests/
  sim.py               # UHD-401MV simulator on a pty (mimics firmware 1.10.03 replies)
  conftest.py          # Autouse: fail on HA "Detected that custom integration…" reports
  test_integration.py  # Real HA instance via pytest-homeassistant
  test_model_contract.py  # Every model has translations, KNOWN entries and set_layout fields; every language matches strings.json
docker/                # Dev HA instance with the integration mounted
.github/workflows/
  validate.yml         # HACS validation, hassfest, ruff, tests (push, PR, nightly, manual)
  release.yml          # workflow_dispatch: bump manifest version, tag, GitHub release
```

## Protocol facts (UHD-401MV, firmware MCU 1.10.03 / scaler 20250303-18)

- ASCII, each command ends with `!`. No CR/LF needed. Replies end with CR/LF. 115200 8N1.
- `help!` lists all commands. It shows codes the manual doesn't: output res 15 and EDID 19 (= AUTO), PIP position 5 / size 4 (= custom), and quad mode 3. It also shows window border, border colour and window source OSD commands, and `s PIP Hstart Vstart Hsize Vsize!`.
- **No push/event support.** The only unsolicited output is the boot banner (`#####…`, `System Initializing...`, `Initialization Finished!`) on power-on. Power-off from the remote is NOT reported. Hence polling.
- Rejections (`CommandSet.error_pattern`): `please check your Multiview Mode and command is right?` (setting not in the current mode), `No PIP user parameters set` (custom PIP selected before it was defined), `The border mode of window N is not turned on` (colour while the border is off).
- Mode-dependent: `r in source` and `r auto switch` only work in single screen. Window N exists only if N ≤ the mode's window count (single 1, pip 2, pbp 2, triple 3, quad 4). PIP settings only in PIP, `<layout> mode/aspect` only in that layout.
- Bulk reads: `r window 0 in!`, `r window 0 border!` and `r window 0 border color!` answer one line per window (`window 0 in` only for the windows of the current mode).
- Border colours 1–9: BLACK, RED, GREEN, BLUE, YELLOW, MAGENTA, CYAN, WHITE, GRAY. Reported blank when the border is off.
- Audio source reply: `output audio: HDMI 2 input audio` / `follow window 1 …`.

## Naming

Follows the core serial integrations (`denon_rs232` / "Denon RS-232", `lg_tv_rs232`): domain `orei_rs232`, display name "OREI RS-232", repo `ha_orei_rs232`. The RS-232 suffix tells users this is wired serial control, not IR. The domain must never change once released, because config entries and automations are tied to it. The display name is cosmetic.

## Key architectural decisions

### Declarative command sets
Every value is a `Setting`: `set_template`, `get_template`, optional `get_all_template` (bulk), and a full-line `pattern` with a `value` group (plus an `index` group for indexed settings). It also has a `Kind` (BOOL / INT / ENUM). Optional fields: `modes`, which says which display modes the setting exists in, and `requires`, which makes it depend on another setting, e.g. border colour requires the border to be on. `CommandSet.applicable()` evaluates these against the current state. Entities and polling both use it, so inapplicable settings are neither queried nor shown as available.

`Option(code, key, label)`: `key` is the stable snake_case identifier used for HA translations. `label` is the device's reply text. Decoding normalizes both sides (lower-case alphanumerics), tries an exact match, then falls back to the longest contained label.

### Adding models
A model is data: an `OreiModel` (inputs, windows) plus a command set built for it (`mv_command_set(inputs)`). `OreiModel.__post_init__` rejects mismatched counts. The `set_layout` schema has one `window_N` per window of the largest model (`WINDOW_FIELDS`). What HA can't generate (strings, `KNOWN`, static `services.yaml` fields/options) is enforced by `tests/test_model_contract.py`. Requests come in via `.github/ISSUE_TEMPLATE/model_request.yml`.

### Request/response matching
Replies carry no correlation ID. `_request()` holds a lock, sends one command, and waits for the first line matching the expected setting's pattern (and index). Every received line is parsed against all patterns and updates the state, whether or not it was requested. A line matching `error_pattern` fails the pending request with `OreiCommandRejected` straight away, instead of waiting for the 2 s timeout. If a `set` gets no echo, its value is stored optimistically.

### Display mode changes
When the mode value changes, `refresh_mode_settings()` runs 0.3 s later and reads the new mode's settings. The change can come from HA, a poll or a pushed line. This is skipped while `_polling` is set, which `refresh()` and `set_layout()` do because they read the settings themselves.

### Coordinator
A `DataUpdateCoordinator`. The poll interval comes from `entry.options[scan_interval]` (default 30 s) and can be changed live through the options update listener, without reloading. A full refresh, which includes the `poll=False` settings, runs on the first poll, after a boot `ready` notice, and about every 5 minutes (`FULL_REFRESH_INTERVAL`). Values pushed while no poll is running go to `async_set_updated_data`. A disconnect (read loop EOF/error) schedules an entry reload.

### Input names
These are stored in `entry.options` as `input_1`…`input_N`. `coordinator.input_names` and `coordinator.resolve_input()` accept a number, `HDMI n`, `hdmi_n` or a name. Only the media player (source list, sound mode, title, attributes) and `set_layout` use the names. **Selects deliberately keep the `hdmi_n` options**, so renaming an input never breaks automations.

### set_layout
`OreiDevice.set_layout()` first validates the whole request against the target mode (`_plan_layout`) and raises `ValueError` before sending anything. It then sets the mode (if it differs), reads the mode's settings, and writes only the values that differ.

### Layout presets and swapping
`OreiDevice.layout_snapshot()` returns the current layout as `set_layout` keyword arguments (only known values that exist in the current mode; border colours only for windows whose border is on). `set_layout` accepts `borders` / `border_color` as one value for every window or as `{window: value}`, so a snapshot is restored exactly. Presets live in `entry.options["presets"]` as `{name: snapshot}` with string window keys (JSON); `coordinator._to_json` / `_from_json` convert. The `layout_preset` select shows the first preset whose stored values all equal the current snapshot. The options flow must carry `presets` over (it rebuilds options from the form); it only lets the user remove them. `swap_windows()` queries both windows before writing, so it never undoes a remote change since the last poll.

### Actions
`send_command`, `set_pip_window`, `set_layout`, `swap_windows`, `save_preset` and `delete_preset` are registered once in `async_setup` (hence `CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)`) and never removed, per HA's guidance. `_loaded_entry()` resolves `config_entry_id` at call time and accepts only an entry in `ConfigEntryState.LOADED`. A call for a disabled, failed or unloaded entry raises `ServiceValidationError` (`entry_not_loaded`) instead of reaching a disconnected device.

`send_command` is registered with `async_register_admin_service`: it writes unfiltered text to the port (factory reset included), so non-admin users get `Unauthorized`. The HACS reviewer required this; keep any future raw or destructive action admin-only too.

### Reconfigure
The reconfigure flow unloads the entry to free the port for its connection test, so the update listener (options only: poll interval, input names) is gone by the time it calls `async_update_reload_and_abort`. That is why it can reload from the flow without HA's "has an update listener and should use it for scheduling a reload" report. If the flow ever stops unloading first, move the reload into the listener instead.

### Repair issue
If setup fails (`ConfigEntryNotReady`), the time of the first failure is recorded in `hass.data[DOMAIN][entry_id]`. Once the device has been unreachable for longer than `OFFLINE_GRACE_SECONDS` (120 s), a non-fixable `device_offline` issue is created. Successful setup and entry removal clear it.

### Requirements
`manifest.json` has `"requirements": []`. `serialx` ships with Home Assistant through the `usb` integration (`dependencies: ["usb"]`). Do not pin it: a pin that conflicts with the version HA ships breaks loading. `probatio` (the voluptuous replacement in HA 2026.11) is also provided by HA.

## Tooling

- Python 3.14 (HA 2026.11+).
- Tests: `pip install "pytest-homeassistant[bluetooth]==2026.12.1"` into `.venv`, then `python -m pytest tests/ -v`.
  - `pytest-homeassistant` is HA's official test package, versioned in lockstep with HA; it pins `homeassistant`, `pytest` and `pytest-asyncio`, so it is the only test pin to bump. Its `hass` fixture enables custom integrations by default. Import helpers from `pytest_homeassistant.common`.
  - Keep the `[bluetooth]` extra: it pins `serialx` and `habluetooth` to the versions that HA release ships. Without it pip installs the newest `habluetooth`, and 10.x removed a function the package's autouse fixture patches, so every test errored.
  - Do **not** install the discontinued `pytest-homeassistant-custom-component` alongside it (overlapping fixtures; its last release pins HA 2026.10.4).
  - Keep `addopts = "-p no:respx"` and `pythonpath = ["."]` in `pyproject.toml` (from the package README; without the first the plugin fails to start).
  - The tests mock HA's `usb` and `esphome` integrations, so `serialx` (a `usb` requirement) comes from the `[bluetooth]` extra rather than from HA itself.
  - `tests/conftest.py` fails any test during which HA logs a "Detected that custom integration 'orei_rs232' …" deprecation report. CI runs nightly, so new HA deprecations show up before they become breakages.
- serialx: users get the version their HA ships (HA 2026.11.0 and 2026.12.1 both ship 1.15.1). If the minimum HA version is lowered, check that every serialx API used (`open_serial_connection`, `SerialStreamWriter`, `SerialException`) exists in that release's serialx, or the integration fails to import.
- Lint: `ruff check custom_components/ tests/` and `ruff format` (config in `pyproject.toml`).
- hassfest locally (Docker isn't usable here): shallow-clone `home-assistant/core` at the tested tag, `pip install -c homeassistant/package_constraints.txt -r requirements.txt pipdeptree tqdm ruff` and `pip install --no-deps -e packages/hassfest` in a separate venv, then `python -m script.hassfest --action validate --integration-path <repo>/custom_components/orei_rs232`. Check for warnings too: an unknown `connectivity` value is only a warning in hassfest but an error in `hacs/action`.

## Strings / translations

`strings.json` is the source of truth. `translations/en.json` must mirror it exactly. The other languages (de, fr, es, nl) must have exactly the same keys and `{placeholders}` (checked by `test_translation_matches_strings`): when adding a string, add it to every language. Use literal text, not `[%key:…%]` references, because those are only resolved for core integrations. Selector option labels for `services.yaml` go under `selector.<translation_key>.options`.

## Testing in HA

Copy `custom_components/orei_rs232/` to `<ha-config>/custom_components/orei_rs232/` and restart. Enable debug logging to see `>>` (sent) and `<<` (received) lines.

## Releasing

Run the **Release** workflow (workflow_dispatch) with a semver version. `manifest.json` is the only version: `pyorei` deliberately has no `__version__` (nothing reads one, and a PyPI release would get its own in its `pyproject.toml`). Code that needs the integration version reads it with `async_get_integration(hass, DOMAIN)`. The Marketplace takes the version from the latest **published GitHub Release** (a tag alone is not enough), and it must match `manifest.json` `version`. `hacs.json` `homeassistant` is the minimum HA version; the Marketplace won't offer a release to older installs.

## Distribution (Marketplace)

Since HA 2026.11 the built-in **Marketplace** (Settings → Marketplace) replaces standalone HACS: same catalog (`hacs/default`), same `hacs.json`, same CI checks (`hacs/action` with `category: integration`, plus hassfest). The minimum is 2026.11, so the README has no HACS install steps. This repo has been in the default catalog since 2026-12-28 (hacs/default#16198): users find it by searching the Marketplace or with the README's `hacs_repository` My-link badge. Renaming or moving the repo means updating its entry in `hacs/default`.

- **README**: GitHub-only parts (badge, install steps) sit between `<!-- ha-marketplace:exclude-start -->` and `<!-- ha-marketplace:exclude-end -->`; the Marketplace omits them when it shows the README.
- **manifest `categories`** (1–3, for Marketplace filtering): `media_entertainment.tv_streaming`, the same as core's `lg_tv_rs232`. **`connectivity`**: `serial` (local port, ESPHome serial proxy or serial-over-TCP all reach the device's serial port), as in `denon_rs232` / `lg_tv_rs232`. Valid values are in `homeassistant/generated/integration_categories.json` and `integration_connectivity.json`; `hacs/action` fails on unknown ones.
- **`hacs/action`**: don't set `REPOSITORY_REF`. On pull requests `github.ref_name` is `<n>/merge`, which the action can't look up; it resolves the ref itself.
- **Serial port in use**: the port is stored under `entry.data["device"]` (`CONF_DEVICE`), one of the keys HA's serial port list (`homeassistant/components/usb/consumers.py`) reads to show the port as used by this integration. Don't rename it.
