# OREI RS-232 for Home Assistant

Control OREI HDMI switchers and multiviewers from Home Assistant over their **RS-232 serial port**. The port can be wired to an **ESPHome serial proxy**, a local USB-to-RS-232 adapter, or a serial-over-TCP server.

**This integration does not use IR.** It talks to the device's RS-232 control port, so it can read the device's state (input, display mode, volume and so on) as well as change it.

The integration is built so other OREI models can be added later without changing the Home Assistant code. The first supported model is the **UHD-401MV** (4×1 4K60 multiviewer).

> This is an unofficial community integration. It is not affiliated with or endorsed by OREI.

## Supported models

| Model | Status | Tested firmware |
|---|---|---|
| UHD-401MV | Supported | MCU 1.10.03, scaler 20250303-18 |

Want another model? Open a [model request](https://github.com/chrisbertsch/ha_orei_rs232/issues/new?template=model_request.yml) with the device's `help!` output, or add it yourself: see [Adding a model](#adding-a-model).

## Requirements

- Home Assistant 2026.11 or later
- A serial connection to the device's RS-232 port, one of:
  - an ESP32 running ESPHome with the `serial_proxy` component and an RS-232 line driver (MAX3232 or similar),
  - a USB-to-RS-232 adapter on the Home Assistant host,
  - a serial-over-TCP server (`socket://host:port`)

<!-- ha-marketplace:exclude-start -->
## Installation

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=chrisbertsch&repository=ha_orei_rs232&category=integration)

The button opens this repository in your own Home Assistant and offers to add it to the Marketplace.

### Marketplace (custom repository)

1. Go to **Settings → Marketplace**.
2. In the upper-right corner, select **Add from link**.
3. Enter `chrisbertsch/ha_orei_rs232` (or the full GitHub URL) and select **Add**. If asked for a type, choose **Integration**.
4. Open **OREI RS-232** in the list and install it. If the Marketplace says a restart is needed, use the repair under **Settings → System → Repairs**.

Adding a repository from a link needs the Marketplace to be connected to GitHub; it asks you to connect if it isn't yet.

### Manual

Copy the `custom_components/orei_rs232` folder into the `custom_components/` folder of your Home Assistant configuration, then restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Wiring

The UHD-401MV has a 3-pin, 3.81 mm Phoenix connector with TX, RX and GND. Connect it to a **true RS-232** port, not 3.3 V TTL. Cross the data lines (device TX to proxy RX, device RX to proxy TX) and connect GND to GND.

Serial settings: 115200 baud, 8N1. If you changed the baud rate in the device's OSD menu, pick the matching rate during setup.

### Example ESPHome serial proxy

```yaml
uart:
  - id: orei_uart
    tx_pin: GPIO17   # to the RS-232 line driver's TTL input
    rx_pin: GPIO16   # from the line driver's TTL output
    baud_rate: 115200

api:

serial_proxy:
  - id: orei_proxy
    uart_id: orei_uart
    name: OREI RS-232
    port_type: RS232
```

Once the ESPHome device has been adopted, its port appears in the **Serial port** list during setup.

## Setup

Go to **Settings → Devices & services → Add integration** and search for **OREI RS-232**.

| Field | Description |
|---|---|
| Model | Which OREI model is connected. Decides which commands and entities are available |
| Serial port | The ESPHome serial proxy, USB adapter or serial URL |
| Baud rate | Must match the device (default 115200) |

To change the port or baud rate later, use **Reconfigure** from the integration's ⋮ menu.

## Options

Open the integration and click **Configure**.

| Option | Description |
|---|---|
| Poll interval | 10, 15, 20, 30 (default), 45 or 60 seconds. The device does not report changes made with its IR remote or front panel, so the integration reads its state on this schedule. Changes made from Home Assistant always show up immediately |
| Name of HDMI 1–4 | Names for your sources, such as *Apple TV*. The media player and the `orei_rs232.set_layout` action use them. Leave a field empty to keep *HDMI n* |
| Layout presets | Shown once you have saved a preset. Uncheck one to delete it |

Configuration settings that rarely change (resolution, EDID, HDCP and so on) are re-read about every 5 minutes, whatever the poll interval.

## Entities (UHD-401MV)

| Entity | Description |
|---|---|
| Media player | Power, source, volume, volume step and mute. The title line shows what is on screen (for example *Quad: Apple TV · Cameras · PC · Cable*). The sound mode selects the audio source. Its attributes include `display_mode` and `window_1`…`window_4` |
| Volume | Volume slider (0–100) |
| Display mode | Single screen, picture in picture, picture by picture, triple or quad view |
| Window 1–4 source | Input shown in each window |
| Window 1–4 border | Border around each window |
| Window 1–4 border color | Border colour (black, red, green, blue, yellow, magenta, cyan, white, gray) |
| Audio source | Follow window 1, or a fixed HDMI input |
| PIP position / PIP size | Including the *Custom* window set with `orei_rs232.set_pip_window` |
| PBP / triple / quad layout and aspect ratio | Window arrangement for each multiview mode |
| Window source labels | The device's on-screen input labels |
| Auto switch | Automatic switching to an active input (single-screen mode only) |
| Output resolution, Output HDCP, Input EDID | Configuration |
| No-signal screen, Output content type | Configuration, disabled by default |
| Layout preset | Recalls a saved layout (see [Layout presets](#layout-presets)). Shows the preset that matches the screen, or nothing if none does |
| Swap windows 1 and 2 | Exchanges the sources of the first two windows, for example to bring the PIP source to the main screen. Unavailable in single-screen mode |
| Restart | Restarts the device |

Entities that don't apply to the current display mode, such as window 3 in PIP mode, show as unavailable. A border colour is only available while that window's border is on.

## Layout presets

Arrange the screen the way you like it (display mode, window sources, audio source, layout, aspect ratio, borders, PIP position and size), then save it under a name:

```yaml
action: orei_rs232.save_preset
data:
  config_entry_id: <your OREI entry>
  name: Game night
```

The preset appears in the **Layout preset** select. Picking it restores the layout, sending only what differs. Saving under an existing name replaces that preset. Remove presets with `orei_rs232.delete_preset` or by unchecking them in the options. A custom PIP window is restored as *Custom*, which uses the window last set with `orei_rs232.set_pip_window`.

## Actions

### `orei_rs232.set_layout`

Sets a whole layout in one call. The integration reads the device first and sends only the values that differ. The call is checked against the target display mode before anything is sent. Inputs can be given as `3`, `HDMI 3` or one of your input names.

```yaml
action: orei_rs232.set_layout
data:
  config_entry_id: <your OREI entry>
  mode: quad
  window_1: Apple TV
  window_2: Cameras
  window_3: 3
  window_4: Cable
  audio: Apple TV
  layout: 1
  borders: true
  border_color: white
```

### `orei_rs232.swap_windows`

Exchanges the sources of two windows. Both must exist in the current display mode. The windows are read first, so a change made with the remote is not undone.

```yaml
action: orei_rs232.swap_windows
data:
  config_entry_id: <your OREI entry>
  first: 1
  second: 2
```

### `orei_rs232.save_preset` / `orei_rs232.delete_preset`

See [Layout presets](#layout-presets).

### `orei_rs232.set_pip_window`

Sets a custom picture-in-picture window, in percent of the screen, and selects it. Left + width and top + height may not exceed 101.

```yaml
action: orei_rs232.set_pip_window
data:
  config_entry_id: <your OREI entry>
  left: 65
  top: 5
  width: 30
  height: 30
```

### `orei_rs232.send_command`

Sends a raw RS-232 command and returns the lines the device answers with. `help!` lists every command the firmware knows. Factory reset (`reset!`) is only available this way. Only administrators can call this action (automations and scripts are not affected).

```yaml
action: orei_rs232.send_command
data:
  config_entry_id: <your OREI entry>
  command: "r fw version!"
  listen: 1
```

## Repairs

If the device can't be reached for more than two minutes, a warning appears under **Settings → Repairs**. This can happen when the ESPHome proxy is offline, the cable is disconnected or the device has no power. The warning clears itself once the device answers again.

## Troubleshooting

To see every command sent and every line received, enable debug logging from the integration's ⋮ menu, or add this to `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.orei_rs232: debug
```

Diagnostics are available from the device page. They include the last 50 lines sent and received, which helps when your firmware answers differently from the one this integration was written against. The serial port URL is redacted in them.

## Adding a model

All protocol knowledge lives in `custom_components/orei_rs232/pyorei/`, which has no Home Assistant imports.

1. With the device connected, run `orei_rs232.send_command` with `help!`, and query a few values to see how the replies are worded.
2. If the commands match an existing command set, add an `OreiModel` to `MODELS` in `pyorei/models.py` with the right number of `inputs` and `windows`, and build the command set for that many inputs (e.g. `mv_command_set(inputs=8)`). `OreiModel` refuses counts that don't match its command set.
3. Otherwise, write a new `CommandSet`. Each value is a `Setting` with a set template, a query template, a response regex and a type (bool, int or enum). Entities are generated from it.
4. Run the tests. `tests/test_model_contract.py` lists anything Home Assistant can't generate for the new model:
   - translations in `strings.json` (and the same in `translations/en.json`) for new setting keys and option keys, including `hdmi_N` states beyond 4 inputs;
   - new setting keys in `KNOWN` in `select.py` / `switch.py`;
   - `window_N` fields and select options of the `set_layout` action in `services.yaml`, for models with more windows or new modes.
5. Open a pull request. Include the `help!` output and some debug log lines from the device.

## Development

```bash
python3.14 -m venv .venv && source .venv/bin/activate
pip install pytest-homeassistant-custom-component==0.13.375 serialx==1.15.1 ruff
python -m pytest tests/ -v
ruff check custom_components/ tests/
```

The tests use a simulated UHD-401MV on a pseudo-terminal (`tests/sim.py`), so no hardware is needed.

`docker/` contains a Home Assistant dev instance with this integration mounted: `cd docker && docker compose up -d`.

Releases are created with the **Release** workflow in GitHub Actions. It bumps the version in `manifest.json`, tags the commit and publishes a GitHub release, which the Marketplace picks up.

## License

GPL-3.0. See [LICENSE](LICENSE).
