"""Media player for the OREI integration (power, input, volume, mute)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.media_player import (
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import OreiConfigEntry
from .coordinator import OreiCoordinator
from .entity import OreiEntity, orei_command

PARALLEL_UPDATES = 1

# Short display-mode names for the title line.
_MODE_LABELS = {"pip": "PIP", "pbp": "PBP", "triple": "Triple", "quad": "Quad"}
# Sound mode name for the "follow window 1" audio source.
FOLLOW_WINDOW_1 = "Follow window 1"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OreiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the media player."""
    async_add_entities([OreiMediaPlayer(entry.runtime_data)])


class OreiMediaPlayer(OreiEntity, MediaPlayerEntity):
    """The switcher as a media player."""

    _attr_name = None
    _attr_translation_key = "switcher"
    _requires_power = False

    def __init__(self, coordinator: OreiCoordinator) -> None:
        """Initialize the media player."""
        super().__init__(coordinator, "media_player")
        model = coordinator.device.model
        features = MediaPlayerEntityFeature(0)
        if model.supports("power"):
            features |= (
                MediaPlayerEntityFeature.TURN_ON | MediaPlayerEntityFeature.TURN_OFF
            )
        if model.supports("input"):
            features |= MediaPlayerEntityFeature.SELECT_SOURCE
        if model.supports("volume"):
            features |= MediaPlayerEntityFeature.VOLUME_SET
            if "volume_up" in model.command_set.actions:
                features |= MediaPlayerEntityFeature.VOLUME_STEP
        if model.supports("mute"):
            features |= MediaPlayerEntityFeature.VOLUME_MUTE
        if model.supports("audio_source"):
            features |= MediaPlayerEntityFeature.SELECT_SOUND_MODE
        self._attr_supported_features = features

    @property
    def source_list(self) -> list[str] | None:
        """Return the inputs, using the names set in the options."""
        if not self.device.model.supports("input"):
            return None
        return self.coordinator.input_names

    def _source_name(self, number: int) -> str | None:
        names = self.coordinator.input_names
        return names[number - 1] if 1 <= number <= len(names) else None

    @property
    def state(self) -> MediaPlayerState | None:
        """Return the power state."""
        power = self.device.power
        if power is None:
            return None
        return MediaPlayerState.ON if power else MediaPlayerState.OFF

    @property
    def _multiview(self) -> bool:
        """True when the device is in a mode without a single input."""
        return self.device.model.supports(
            "window_input"
        ) and not self.device.applicable("input")

    @property
    def source(self) -> str | None:
        """Return the input shown: the single input, or window 1 in multiview."""
        if self._multiview:
            number = self.device.get("window_input", 1)
        else:
            number = self.device.get("input")
        return self._source_name(number) if number else None

    @property
    def media_title(self) -> str | None:
        """Describe what is on screen, for the media player card's title line."""
        if not self.device.power:
            return None
        if not self._multiview:
            return self.source
        mode = self.device.get(self.device.model.command_set.mode_key or "")
        count = self.device.model.command_set.mode_windows.get(mode, 0)
        names = [
            self._source_name(number) or f"HDMI {number}"
            for index in range(1, count + 1)
            if (number := self.device.get("window_input", index))
        ]
        label = _MODE_LABELS.get(mode, str(mode).upper())
        return f"{label}: {' · '.join(names)}" if names else label

    @property
    def sound_mode_list(self) -> list[str] | None:
        """Audio sources: follow window 1, or a fixed input (by name)."""
        if not self.device.model.supports("audio_source"):
            return None
        return [FOLLOW_WINDOW_1, *self.coordinator.input_names]

    @property
    def sound_mode(self) -> str | None:
        """Return the audio source."""
        value = self.device.get("audio_source")
        if value is None:
            return None
        if value == "follow_window_1":
            return FOLLOW_WINDOW_1
        return self._source_name(int(value.removeprefix("hdmi_")))

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Display mode and the input of each window, for templates."""
        if not self.device.power:
            return None
        command_set = self.device.model.command_set
        mode = self.device.get(command_set.mode_key or "")
        attributes: dict[str, Any] = {"display_mode": mode}
        if not self._multiview:
            # Single screen: the one window shows the routed input.
            attributes["window_1"] = self.source
            return attributes
        for index in range(1, command_set.mode_windows.get(mode, 0) + 1):
            number = self.device.get("window_input", index)
            attributes[f"window_{index}"] = (
                self._source_name(number) if number else None
            )
        return attributes

    @property
    def volume_level(self) -> float | None:
        """Return the volume (0..1)."""
        volume = self.device.get("volume")
        return None if volume is None else volume / 100

    @property
    def is_volume_muted(self) -> bool | None:
        """Return True if muted."""
        return self.device.get("mute")

    @orei_command
    async def async_turn_on(self) -> None:
        """Power on."""
        await self.device.turn_on()

    @orei_command
    async def async_turn_off(self) -> None:
        """Power off."""
        await self.device.turn_off()

    @orei_command
    async def async_select_source(self, source: str) -> None:
        """Select an input."""
        number = self.coordinator.resolve_input(source)
        if self._multiview:
            # Multiview has no single input; change the main window instead.
            await self.device.set_window_input(1, number)
        else:
            await self.device.select_input(number)

    @orei_command
    async def async_select_sound_mode(self, sound_mode: str) -> None:
        """Select the audio source."""
        if sound_mode.strip().lower() == FOLLOW_WINDOW_1.lower():
            await self.device.set("audio_source", "follow_window_1")
            return
        number = self.coordinator.resolve_input(sound_mode)
        await self.device.set("audio_source", f"hdmi_{number}")

    @orei_command
    async def async_set_volume_level(self, volume: float) -> None:
        """Set the volume."""
        await self.device.set_volume(round(volume * 100))

    @orei_command
    async def async_volume_up(self) -> None:
        """Volume up one step."""
        await self.device.action("volume_up")

    @orei_command
    async def async_volume_down(self) -> None:
        """Volume down one step."""
        await self.device.action("volume_down")

    @orei_command
    async def async_mute_volume(self, mute: bool) -> None:
        """Mute or unmute."""
        await self.device.set_mute(mute)
