"""Switch entities for the OREI integration (on/off settings)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import OreiConfigEntry
from .coordinator import OreiCoordinator
from .entity import OreiEntity, orei_command
from .pyorei import Kind, Setting

PARALLEL_UPDATES = 1

# Power and mute are handled by the media player.
EXCLUDED = {"power", "mute"}
KNOWN = {"auto_switch", "window_border", "window_source_osd"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OreiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up switches from the model's command set."""
    coordinator = entry.runtime_data
    model = coordinator.device.model
    entities: list[OreiSwitch] = []
    for setting in model.command_set.settings.values():
        if (
            setting.kind is not Kind.BOOL
            or setting.set_template is None
            or setting.key in EXCLUDED
        ):
            continue
        if setting.indexed:
            entities.extend(
                OreiSwitch(coordinator, setting, index)
                for index in range(1, model.windows + 1)
            )
        else:
            entities.append(OreiSwitch(coordinator, setting))
    async_add_entities(entities)


class OreiSwitch(OreiEntity, SwitchEntity):
    """An on/off setting."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: OreiCoordinator, setting: Setting, index: int | None = None
    ) -> None:
        """Initialize the switch."""
        key = setting.key if index is None else f"{setting.key}_{index}"
        super().__init__(coordinator, key)
        self._setting = setting
        self._index = index
        self._setting_key = setting.key
        self._setting_index = index
        self._requires_power = setting.requires_power
        if setting.key in KNOWN:
            self._attr_translation_key = setting.key
        else:
            self._attr_name = key.replace("_", " ").capitalize()
        if index is not None:
            self._attr_translation_placeholders = {"index": str(index)}

    @property
    def is_on(self) -> bool | None:
        """Return the current value."""
        return self.device.get(self._setting.key, self._index)

    @orei_command
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable."""
        await self.device.set(self._setting.key, True, index=self._index)

    @orei_command
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable."""
        await self.device.set(self._setting.key, False, index=self._index)
