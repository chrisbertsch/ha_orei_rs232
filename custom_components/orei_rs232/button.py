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
    # Factory reset is deliberately not exposed; use the send_command action.
    if "reboot" in coordinator.device.model.command_set.actions:
        async_add_entities([OreiRebootButton(coordinator)])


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
