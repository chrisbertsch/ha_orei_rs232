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
  __init__.py          # Entry setup/teardown, actions (send_command, set_pip_window, set_layout), repair issue
  coordinator.py       # DataUpdateCoordinator: polling, push of echoed values, input names
  config_flow.py       # User step (model, SerialPortSelector, baud), reconfigure, options (poll interval, input names)
  entity.py            # OreiEntity base (availability by power + display mode), orei_command decorator
  media_player.py      # Power, source, volume, mute, sound mode = audio source, media_title, attributes
  select.py            # Generated from ENUM settings + indexed input settings
  switch.py            # Generated from BOOL settings (incl. indexed window borders)
  number.py            # Volume slider
  button.py            # Restart
  diagnostics.py
  services.yaml / strings.json / translations/en.json / icons.json
  brand/icon.png, logo.svg  # Original artwork (generic multiviewer) — never use OREI's logo
tests/
  sim.py               # UHD-401MV simulator on a pty (mimics firmware 1.10.03 replies)
  test_integration.py  # Real HA instance via pytest-homeassistant-custom-component
  test_model_contract.py  # Every model has translations, KNOWN entries and set_layout fields
docker/                # Dev HA instance with the integration mounted
.github/workflows/
  validate.yml         # HACS validation, hassfest, ruff, tests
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

### Repair issue
If setup fails (`ConfigEntryNotReady`), the time of the first failure is recorded in `hass.data[DOMAIN][entry_id]`. Once the device has been unreachable for longer than `OFFLINE_GRACE_SECONDS` (120 s), a non-fixable `device_offline` issue is created. Successful setup and entry removal clear it.

### Requirements
`manifest.json` has `"requirements": []`. `serialx` ships with Home Assistant through the `usb` integration (`dependencies: ["usb"]`). Do not pin it: a pin that conflicts with the version HA ships breaks loading. `probatio` (the voluptuous replacement in HA 2026.11) is also provided by HA.

## Tooling

- Python 3.14 (HA 2026.11+).
- Tests: `pip install pytest-homeassistant-custom-component==0.13.375 serialx==1.15.1`, then `python -m pytest tests/ -v`. That plugin version runs HA 2026.10.4, which already has everything the integration uses (probatio, SerialPortSelector).
- Lint: `ruff check custom_components/ tests/` and `ruff format` (config in `pyproject.toml`).
- hassfest rejects the `connectivity` manifest key for custom integrations. Leave it out.

## Strings / translations

`strings.json` is the source of truth. `translations/en.json` must mirror it exactly. Use literal text, not `[%key:…%]` references, because those are only resolved for core integrations. Selector option labels for `services.yaml` go under `selector.<translation_key>.options`.

## Testing in HA

Copy `custom_components/orei_rs232/` to `<ha-config>/custom_components/orei_rs232/` and restart. Enable debug logging to see `>>` (sent) and `<<` (received) lines.

## Releasing

Run the **Release** workflow (workflow_dispatch) with a semver version. The Marketplace picks up new GitHub releases.
