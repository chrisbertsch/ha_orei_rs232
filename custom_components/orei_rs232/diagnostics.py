"""Diagnostics for the OREI integration."""

from __future__ import annotations

from typing import Any

from homeassistant.const import CONF_DEVICE
from homeassistant.core import HomeAssistant

from .const import OreiConfigEntry
from .pyorei import redact_port


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: OreiConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    device = entry.runtime_data.device
    data = dict(entry.data)
    data[CONF_DEVICE] = redact_port(data[CONF_DEVICE])
    return {
        "entry": data,
        "options": dict(entry.options),
        "model": device.model.key,
        "command_set": device.model.command_set.name,
        "connected": device.connected,
        "info": device.info,
        "state": device.state,
        # Last lines sent (>>) and received (<<), for comparing with the
        # firmware's actual replies.
        "history": device.history,
    }
