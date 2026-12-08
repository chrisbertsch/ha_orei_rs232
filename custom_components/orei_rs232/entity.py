"""Base entity for the OREI integration."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Coroutine
from functools import wraps
from typing import Any, Concatenate

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import OreiCoordinator
from .pyorei import OreiDevice, OreiError


class OreiEntity(CoordinatorEntity[OreiCoordinator]):
    """An entity belonging to one OREI device."""

    _attr_has_entity_name = True
    # Requires the device to be powered on to be meaningful.
    _requires_power = True
    # Setting (and window index) the entity represents; used to hide it in
    # display modes where the device does not have that setting.
    _setting_key: str | None = None
    _setting_index: int | None = None

    def __init__(self, coordinator: OreiCoordinator, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        device = coordinator.device
        info = device.info
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            manufacturer=MANUFACTURER,
            model=device.model.name,
            name=f"{MANUFACTURER} {device.model.name}",
            sw_version=info.get("mcu_firmware"),
            hw_version=info.get("scaler_firmware")
            and f"Scaler {info['scaler_firmware']}",
        )

    @property
    def device(self) -> OreiDevice:
        """Return the device driver."""
        return self.coordinator.device

    @property
    def available(self) -> bool:
        """Entities that need power are unavailable while the device is off."""
        if not (super().available and self.device.connected):
            return False
        if self._requires_power and not self.device.power:
            return False
        return self._setting_key is None or self.device.applicable(
            self._setting_key, self._setting_index
        )


def orei_command[E: OreiEntity, **P](
    func: Callable[Concatenate[E, P], Awaitable[Any]],
) -> Callable[Concatenate[E, P], Coroutine[Any, Any, None]]:
    """Turn driver errors into HomeAssistantError and push the new state."""

    @wraps(func)
    async def wrapper(self: E, *args: P.args, **kwargs: P.kwargs) -> None:
        try:
            await func(self, *args, **kwargs)
        except (OreiError, ValueError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        self.coordinator.async_set_updated_data(self.device.state)

    return wrapper
