"""The OREI integration.

Controls OREI HDMI switchers / multiviewers over RS-232. The serial port can
be local (USB adapter) or remote through an ESPHome serial proxy.
"""

from __future__ import annotations

import time

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_DEVICE, CONF_MODEL, Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import (
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType
import probatio

from .const import (
    ATTR_COMMAND,
    ATTR_LISTEN,
    CONF_BAUDRATE,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    OFFLINE_GRACE_SECONDS,
    SERVICE_DELETE_PRESET,
    SERVICE_SAVE_PRESET,
    SERVICE_SEND_COMMAND,
    SERVICE_SET_LAYOUT,
    SERVICE_SET_PIP_WINDOW,
    SERVICE_SWAP_WINDOWS,
    OreiConfigEntry,
)
from .coordinator import OreiCoordinator
from .pyorei import MODELS, OreiDevice, OreiError, redact_port

PLATFORMS = [
    Platform.BUTTON,
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

ATTR_CONFIG_ENTRY_ID = "config_entry_id"
SEND_COMMAND_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): str,
        probatio.Required(ATTR_COMMAND): str,
        probatio.Optional(ATTR_LISTEN, default=1.0): probatio.All(
            probatio.Coerce(float), probatio.Range(min=0, max=10)
        ),
    }
)


_PERCENT = probatio.All(probatio.Coerce(int), probatio.Range(min=1, max=100))
SET_PIP_WINDOW_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): str,
        probatio.Required("left"): _PERCENT,
        probatio.Required("top"): _PERCENT,
        probatio.Required("width"): _PERCENT,
        probatio.Required("height"): _PERCENT,
    }
)


_OPTIONAL_TEXT = probatio.All(probatio.Coerce(str), probatio.Length(min=1))
# One window_N field per window of the largest supported model. Each call is
# then checked against the connected model and the target display mode.
MAX_WINDOWS = max((model.windows for model in MODELS.values()), default=0)
WINDOW_FIELDS = tuple(f"window_{n}" for n in range(1, MAX_WINDOWS + 1))
SET_LAYOUT_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): str,
        probatio.Optional("mode"): str,
        **{probatio.Optional(field): _OPTIONAL_TEXT for field in WINDOW_FIELDS},
        probatio.Optional("audio"): _OPTIONAL_TEXT,
        probatio.Optional("layout"): _OPTIONAL_TEXT,
        probatio.Optional("aspect"): str,
        probatio.Optional("borders"): bool,
        probatio.Optional("border_color"): str,
        probatio.Optional("pip_position"): str,
        probatio.Optional("pip_size"): str,
    }
)


PRESET_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): str,
        probatio.Required("name"): probatio.All(
            str, probatio.Strip, probatio.Length(min=1, max=50)
        ),
    }
)

_WINDOW = probatio.All(
    probatio.Coerce(int), probatio.Range(min=1, max=max(MAX_WINDOWS, 1))
)
SWAP_WINDOWS_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_CONFIG_ENTRY_ID): str,
        probatio.Optional("first", default=1): _WINDOW,
        probatio.Optional("second", default=2): _WINDOW,
    }
)


def _loaded_entry(hass: HomeAssistant, call: ServiceCall) -> OreiConfigEntry:
    entry: OreiConfigEntry | None = hass.config_entries.async_get_entry(
        call.data[ATTR_CONFIG_ENTRY_ID]
    )
    # Only a loaded entry has a running device; a disabled, failed or
    # unloaded one must not be reached by an action.
    if (
        entry is None
        or entry.domain != DOMAIN
        or entry.state is not ConfigEntryState.LOADED
    ):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="entry_not_loaded"
        )
    return entry


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register integration-wide actions."""

    async def _set_pip_window(call: ServiceCall) -> None:
        entry = _loaded_entry(hass, call)
        coordinator = entry.runtime_data
        try:
            await coordinator.device.set_pip_window(
                call.data["left"],
                call.data["top"],
                call.data["width"],
                call.data["height"],
            )
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_pip_window",
                translation_placeholders={"error": str(err)},
            ) from err
        except OreiError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        coordinator.async_set_updated_data(coordinator.device.state)

    async def _set_layout(call: ServiceCall) -> None:
        entry = _loaded_entry(hass, call)
        coordinator = entry.runtime_data
        data = call.data
        try:
            windows = {
                n: coordinator.resolve_input(data[field])
                for n, field in enumerate(WINDOW_FIELDS, start=1)
                if field in data
            }
            audio = data.get("audio")
            if audio is not None and audio.strip().lower() not in (
                "follow_window_1",
                "follow window 1",
                "follow",
            ):
                audio = f"hdmi_{coordinator.resolve_input(audio)}"
            elif audio is not None:
                audio = "follow_window_1"
            layout = data.get("layout")
            if layout is not None and layout.isdigit():
                layout = f"mode_{layout}"
            await coordinator.device.set_layout(
                mode=data.get("mode"),
                windows=windows,
                audio=audio,
                layout=layout,
                aspect=data.get("aspect"),
                borders=data.get("borders"),
                border_color=data.get("border_color"),
                pip_position=data.get("pip_position"),
                pip_size=data.get("pip_size"),
            )
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_layout",
                translation_placeholders={"error": str(err)},
            ) from err
        except OreiError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        coordinator.async_set_updated_data(coordinator.device.state)

    async def _swap_windows(call: ServiceCall) -> None:
        entry = _loaded_entry(hass, call)
        coordinator = entry.runtime_data
        try:
            await coordinator.device.swap_windows(
                call.data["first"], call.data["second"]
            )
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_layout",
                translation_placeholders={"error": str(err)},
            ) from err
        except OreiError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        coordinator.async_set_updated_data(coordinator.device.state)

    async def _save_preset(call: ServiceCall) -> None:
        entry = _loaded_entry(hass, call)
        coordinator = entry.runtime_data
        if not coordinator.device.power:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="preset_device_off"
            )
        coordinator.save_preset(call.data["name"])

    async def _delete_preset(call: ServiceCall) -> None:
        entry = _loaded_entry(hass, call)
        try:
            entry.runtime_data.delete_preset(call.data["name"])
        except KeyError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_preset",
                translation_placeholders={"name": call.data["name"]},
            ) from err

    async def _send_command(call: ServiceCall) -> ServiceResponse:
        entry = _loaded_entry(hass, call)
        command: str = call.data[ATTR_COMMAND].strip()
        if not command.endswith("!"):
            command += "!"
        try:
            lines = await entry.runtime_data.device.send_raw(
                command, listen=call.data[ATTR_LISTEN]
            )
        except OreiError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        await entry.runtime_data.async_request_refresh()
        return {"response": lines}

    # Raw commands reach the device unfiltered (factory reset included): admins only
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_SEND_COMMAND,
        _send_command,
        schema=SEND_COMMAND_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SET_PIP_WINDOW, _set_pip_window, schema=SET_PIP_WINDOW_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SET_LAYOUT, _set_layout, schema=SET_LAYOUT_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SWAP_WINDOWS, _swap_windows, schema=SWAP_WINDOWS_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SAVE_PRESET, _save_preset, schema=PRESET_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_DELETE_PRESET, _delete_preset, schema=PRESET_SCHEMA
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: OreiConfigEntry) -> bool:
    """Set up an OREI device from a config entry."""
    port: str = entry.data[CONF_DEVICE]
    model = MODELS[entry.data[CONF_MODEL]]
    device = OreiDevice(port, model, baudrate=entry.data.get(CONF_BAUDRATE))

    try:
        await device.connect()
        await device.query("power")
    except (OreiError, OSError) as err:
        if device.connected:
            await device.disconnect()
        _async_track_offline(hass, entry)
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            # An ESPHome proxy URL can carry the API key in its query string.
            translation_placeholders={"port": redact_port(port), "error": str(err)},
        ) from err

    _async_clear_offline(hass, entry)
    coordinator = OreiCoordinator(hass, entry, device)
    try:
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryNotReady:
        await device.disconnect()
        raise
    coordinator.start()
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


def _offline_issue_id(entry: OreiConfigEntry) -> str:
    return f"device_offline_{entry.entry_id}"


def _async_track_offline(hass: HomeAssistant, entry: OreiConfigEntry) -> None:
    """Raise a repair issue once the device has been unreachable for a while."""
    since: dict[str, float] = hass.data.setdefault(DOMAIN, {})
    first = since.setdefault(entry.entry_id, time.monotonic())
    if time.monotonic() - first < OFFLINE_GRACE_SECONDS:
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        _offline_issue_id(entry),
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="device_offline",
        translation_placeholders={
            "title": entry.title,
            "port": redact_port(entry.data[CONF_DEVICE]),
        },
    )


def _async_clear_offline(hass: HomeAssistant, entry: OreiConfigEntry) -> None:
    hass.data.setdefault(DOMAIN, {}).pop(entry.entry_id, None)
    ir.async_delete_issue(hass, DOMAIN, _offline_issue_id(entry))


async def async_remove_entry(hass: HomeAssistant, entry: OreiConfigEntry) -> None:
    """Remove the offline issue of a deleted entry."""
    _async_clear_offline(hass, entry)


async def _async_options_updated(hass: HomeAssistant, entry: OreiConfigEntry) -> None:
    """Apply a new poll interval without reconnecting."""
    coordinator = entry.runtime_data
    coordinator.set_scan_interval(
        entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )
    # Input names may have changed: rewrite entity states.
    coordinator.async_update_listeners()


async def async_unload_entry(hass: HomeAssistant, entry: OreiConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.device.disconnect()
    return unloaded
