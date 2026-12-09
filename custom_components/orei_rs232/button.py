"""Button entities for the OREI integration."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import OreiConfigEntry
from .coordinator import OreiCoordinator
from .entity import OreiEntity, orei_command

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OreiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up buttons."""
    coordinator = entry.runtime_data
    model = coordinator.device.model
    entities: list[OreiEntity] = []
    # Factory reset is deliberately not exposed; use the send_command action.
    if "reboot" in model.command_set.actions:
        entities.append(OreiRebootButton(coordinator))
    if "window_input" in model.command_set.settings and model.windows >= 2:
        entities.append(OreiSwapWindowsButton(coordinator))
    async_add_entities(entities)


class OreiRebootButton(OreiEntity, ButtonEntity):
    """Reboot the device."""

    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG
    _requires_power = False

    def __init__(self, coordinator: OreiCoordinator) -> None:
        """Initialize the button."""
        super().__init__(coordinator, "reboot")

    @orei_command
    async def async_press(self) -> None:
        """Reboot."""
        await self.device.action("reboot")


class OreiSwapWindowsButton(OreiEntity, ButtonEntity):
    """Exchange the sources of windows 1 and 2 (e.g. promote the PIP window)."""

    _attr_translation_key = "swap_windows"
    # Available only in display modes that have a second window.
    _setting_key = "window_input"
    _setting_index = 2

    def __init__(self, coordinator: OreiCoordinator) -> None:
        """Initialize the button."""
        super().__init__(coordinator, "swap_windows")

    @orei_command
    async def async_press(self) -> None:
        """Swap windows 1 and 2."""
        await self.device.swap_windows(1, 2)
