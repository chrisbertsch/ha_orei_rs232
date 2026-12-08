"""Data update coordinator for the OREI integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_INPUT_PREFIX,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    FULL_REFRESH_INTERVAL,
    LOGGER,
    OreiConfigEntry,
)
from .pyorei import OreiDevice, OreiError


class OreiCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls the device and forwards values it pushes back after commands."""

    config_entry: OreiConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: OreiConfigEntry, device: OreiDevice
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {device.model.name}",
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
            always_update=False,
        )
        self.device = device
        self._polls = 0
        self._refreshing = False
        self._full_pending = True

    @property
    def input_names(self) -> list[str]:
        """Return the display name of each input (user names or "HDMI n")."""
        options = self.config_entry.options
        return [
            (options.get(f"{CONF_INPUT_PREFIX}{n}") or "").strip() or f"HDMI {n}"
            for n in range(1, self.device.model.inputs + 1)
        ]

    def resolve_input(self, value: str | int) -> int:
        """Turn 3, "3", "hdmi_3", "HDMI 3" or a user name into an input number."""
        count = self.device.model.inputs
        text = str(value).strip()
        lowered = text.lower()
        for number, name in enumerate(self.input_names, start=1):
            if lowered == name.lower():
                return number
        for prefix in ("hdmi_", "hdmi ", "hdmi"):
            if lowered.startswith(prefix):
                lowered = lowered.removeprefix(prefix).strip()
                break
        if lowered.isdigit() and 1 <= int(lowered) <= count:
            return int(lowered)
        raise ValueError(f"Unknown input {text!r}")

    def set_scan_interval(self, seconds: int) -> None:
        """Change the poll interval (takes effect from the next poll)."""
        self.update_interval = timedelta(seconds=seconds)

    @property
    def _full_every(self) -> int:
        """Number of polls between full refreshes."""
        interval = self.update_interval or FULL_REFRESH_INTERVAL
        return max(1, round(FULL_REFRESH_INTERVAL / interval))

    def start(self) -> None:
        """Subscribe to device callbacks."""
        entry = self.config_entry
        entry.async_on_unload(self.device.subscribe(self._on_state))
        entry.async_on_unload(self.device.subscribe_notices(self._on_notice))

    @callback
    def _on_state(self, state: dict[str, Any] | None) -> None:
        if state is None:
            # The read loop died (proxy offline, cable pulled). Reloading the
            # entry reconnects, retrying with backoff via ConfigEntryNotReady.
            if self.config_entry.state is ConfigEntryState.LOADED:
                LOGGER.warning(
                    "Lost connection to %s, reloading", self.device.model.name
                )
                self.hass.config_entries.async_schedule_reload(
                    self.config_entry.entry_id
                )
            return
        # Values echoed while polling are delivered once the poll completes.
        if not self._refreshing:
            self.async_set_updated_data(state)

    @callback
    def _on_notice(self, notice: str) -> None:
        if notice == "ready":
            # The device finished booting: read everything again.
            self._full_pending = True
            self.hass.async_create_task(self.async_request_refresh())

    async def _async_update_data(self) -> dict[str, Any]:
        full = self._full_pending or self._polls % self._full_every == 0
        self._polls += 1
        self._refreshing = True
        try:
            state = await self.device.refresh(full=full)
        except OreiError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        finally:
            self._refreshing = False
        if full and self.device.power and not self.device.booting:
            self._full_pending = False
        return state
