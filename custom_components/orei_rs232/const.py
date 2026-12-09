"""Constants for the OREI integration."""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry

if TYPE_CHECKING:
    from .coordinator import OreiCoordinator

LOGGER = logging.getLogger(__package__)
DOMAIN = "orei_rs232"
MANUFACTURER = "OREI"

CONF_BAUDRATE = "baudrate"

CONF_SCAN_INTERVAL = "scan_interval"
# Options keys for input names: "input_1" ... "input_N".
CONF_INPUT_PREFIX = "input_"
# Options key for saved layouts: {name: set_layout arguments (JSON form)}.
CONF_PRESETS = "presets"

# The devices do not report front-panel or IR remote changes, so poll.
SCAN_INTERVAL_CHOICES = (10, 15, 20, 30, 45, 60)
DEFAULT_SCAN_INTERVAL = 30
# Settings that rarely change (EDID, HDCP, resolution) are re-read this often.
FULL_REFRESH_INTERVAL = timedelta(minutes=5)

SERVICE_SEND_COMMAND = "send_command"
SERVICE_SET_PIP_WINDOW = "set_pip_window"
SERVICE_SET_LAYOUT = "set_layout"
SERVICE_SAVE_PRESET = "save_preset"
SERVICE_DELETE_PRESET = "delete_preset"
SERVICE_SWAP_WINDOWS = "swap_windows"

# Raise a repair issue once the device has been unreachable this long
# (short outages, such as Home Assistant starting before ESPHome, are normal).
OFFLINE_GRACE_SECONDS = 120
ATTR_COMMAND = "command"
ATTR_LISTEN = "listen"

type OreiConfigEntry = ConfigEntry[OreiCoordinator]
