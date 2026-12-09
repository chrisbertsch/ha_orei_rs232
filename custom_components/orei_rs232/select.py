"""Select entities for the OREI integration.

Selects are generated from the model's command set: every enum setting
becomes a select, and indexed input settings (multiview windows) become one
select per window. A new model therefore gets its selects for free.
"""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import OreiConfigEntry
from .coordinator import OreiCoordinator
from .entity import OreiEntity, orei_command
from .pyorei import Kind, Setting

PARALLEL_UPDATES = 1


@dataclass(frozen=True, slots=True)
class SelectMeta:
    """Presentation hints for a setting."""

    category: EntityCategory | None = None
    enabled: bool = True


# Settings with a translation in strings.json. Anything else is still
# exposed, named after its key.
KNOWN: dict[str, SelectMeta] = {
    "multiview": SelectMeta(),
    "audio_source": SelectMeta(),
    "window_input": SelectMeta(),
    "window_border_color": SelectMeta(),
    "pip_position": SelectMeta(),
    "pip_size": SelectMeta(),
    "pbp_mode": SelectMeta(),
    "pbp_aspect": SelectMeta(),
    "triple_mode": SelectMeta(),
    "triple_aspect": SelectMeta(),
    "quad_mode": SelectMeta(),
    "quad_aspect": SelectMeta(),
    "output_resolution": SelectMeta(EntityCategory.CONFIG),
    "output_hdcp": SelectMeta(EntityCategory.CONFIG),
    "input_edid": SelectMeta(EntityCategory.CONFIG),
    "output_vka": SelectMeta(EntityCategory.CONFIG, enabled=False),
    "output_itc": SelectMeta(EntityCategory.CONFIG, enabled=False),
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OreiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up selects from the model's command set."""
    coordinator = entry.runtime_data
    model = coordinator.device.model
    entities: list[SelectEntity] = []
    for setting in model.command_set.settings.values():
        if setting.set_template is None:
            continue
        if setting.kind is Kind.ENUM and setting.indexed:
            entities.extend(
                OreiSelect(coordinator, setting, index)
                for index in range(1, model.windows + 1)
            )
        elif setting.kind is Kind.ENUM:
            entities.append(OreiSelect(coordinator, setting))
        elif (
            setting.kind is Kind.INT
            and setting.indexed
            and setting.key.endswith("_input")
        ):
            entities.extend(
                OreiSelect(coordinator, setting, index)
                for index in range(1, model.windows + 1)
            )
    entities.append(OreiPresetSelect(coordinator))
    async_add_entities(entities)


class OreiPresetSelect(OreiEntity, SelectEntity):
    """Recall a saved layout; shows the one currently on screen, if any."""

    _attr_translation_key = "layout_preset"

    def __init__(self, coordinator: OreiCoordinator) -> None:
        """Initialize the select."""
        super().__init__(coordinator, "layout_preset")

    @property
    def options(self) -> list[str]:
        """Return the names of the saved layouts."""
        return list(self.coordinator.presets)

    @property
    def current_option(self) -> str | None:
        """Return the saved layout that matches the screen."""
        return self.coordinator.active_preset

    @orei_command
    async def async_select_option(self, option: str) -> None:
        """Restore a saved layout."""
        await self.coordinator.apply_preset(option)


class OreiSelect(OreiEntity, SelectEntity):
    """A setting with a fixed set of choices."""

    def __init__(
        self, coordinator: OreiCoordinator, setting: Setting, index: int | None = None
    ) -> None:
        """Initialize the select."""
        key = setting.key if index is None else f"{setting.key}_{index}"
        super().__init__(coordinator, key)
        self._setting = setting
        self._index = index
        self._setting_key = setting.key
        self._setting_index = index
        self._input_select = setting.kind is Kind.INT
        if self._input_select:
            self._attr_options = [
                f"hdmi_{n}" for n in range(1, coordinator.device.model.inputs + 1)
            ]
        else:
            self._attr_options = setting.option_keys
        self._requires_power = setting.requires_power

        meta = KNOWN.get(setting.key)
        if meta is None:
            self._attr_name = key.replace("_", " ").capitalize()
        else:
            self._attr_translation_key = setting.key
            self._attr_entity_category = meta.category
            self._attr_entity_registry_enabled_default = meta.enabled
        if index is not None:
            self._attr_translation_placeholders = {"index": str(index)}

    @property
    def current_option(self) -> str | None:
        """Return the selected option."""
        value = self.device.get(self._setting.key, self._index)
        if value is None:
            return None
        return f"hdmi_{value}" if self._input_select else value

    @orei_command
    async def async_select_option(self, option: str) -> None:
        """Change the setting."""
        value: str | int = option
        if self._input_select:
            value = int(option.removeprefix("hdmi_"))
        await self.device.set(self._setting.key, value, index=self._index)
