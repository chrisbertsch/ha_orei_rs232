"""Number entities for the OREI integration (volume)."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE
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
    """Set up number entities."""
    coordinator = entry.runtime_data
    if coordinator.device.model.supports("volume"):
        async_add_entities([OreiVolume(coordinator)])


class OreiVolume(OreiEntity, NumberEntity):
    """Output volume as a slider."""

    _attr_translation_key = "volume"
    _attr_mode = NumberMode.SLIDER
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(self, coordinator: OreiCoordinator) -> None:
        """Initialize the volume slider."""
        super().__init__(coordinator, "volume")
        setting = coordinator.device.model.setting("volume")
        self._setting_key = "volume"
        self._attr_native_min_value = setting.min_value or 0
        self._attr_native_max_value = (
            setting.max_value if setting.max_value is not None else 100
        )

    @property
    def native_value(self) -> int | None:
        """Return the volume."""
        return self.device.get("volume")

    @orei_command
    async def async_set_native_value(self, value: float) -> None:
        """Set the volume."""
        await self.device.set_volume(round(value))
