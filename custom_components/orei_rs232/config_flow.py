"""Config flow for the OREI integration."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_DEVICE, CONF_MODEL
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    SerialPortSelector,
    TextSelector,
)
import probatio

from .const import (
    CONF_BAUDRATE,
    CONF_INPUT_PREFIX,
    CONF_PRESETS,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LOGGER,
    MANUFACTURER,
    SCAN_INTERVAL_CHOICES,
)
from .pyorei import (
    MODELS,
    OreiConnectionError,
    OreiDevice,
    OreiModel,
    OreiTimeoutError,
)

DEFAULT_MODEL = "uhd_401mv"


async def _async_attempt_connect(
    port: str, model: OreiModel, baudrate: int
) -> str | None:
    """Open the port and ask for the power state. Return an error key or None."""
    device = OreiDevice(port, model, baudrate=baudrate)
    try:
        await device.connect()
        await device.query("power")
    except OreiTimeoutError:
        return "no_response"
    except OreiConnectionError, ValueError, OSError:
        return "cannot_connect"
    except Exception:  # noqa: BLE001
        LOGGER.exception("Unexpected exception")
        return "unknown"
    finally:
        if device.connected:
            await device.disconnect()
    return None


def _baud_selector(model: OreiModel | None = None) -> SelectSelector:
    rates = (
        model.baudrates
        if model
        else sorted(
            {rate for m in MODELS.values() for rate in m.baudrates}, reverse=True
        )
    )
    return SelectSelector(
        SelectSelectorConfig(
            options=[str(rate) for rate in rates], mode=SelectSelectorMode.DROPDOWN
        )
    )


def _user_schema() -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(CONF_MODEL, default=DEFAULT_MODEL): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=key, label=model.name)
                        for key, model in sorted(
                            MODELS.items(), key=lambda item: item[1].name
                        )
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            probatio.Required(CONF_DEVICE): SerialPortSelector(),
            probatio.Required(CONF_BAUDRATE, default="115200"): _baud_selector(),
        }
    )


class OreiConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for OREI."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OreiOptionsFlow:
        """Return the options flow."""
        return OreiOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the model and the serial port."""
        errors: dict[str, str] = {}
        if user_input is not None:
            port: str = user_input[CONF_DEVICE]
            model = MODELS[user_input[CONF_MODEL]]
            baudrate = int(user_input[CONF_BAUDRATE])
            self._async_abort_entries_match({CONF_DEVICE: port})
            error = await _async_attempt_connect(port, model, baudrate)
            if error is None:
                return self.async_create_entry(
                    title=f"{MANUFACTURER} {model.name}",
                    data={
                        CONF_DEVICE: port,
                        CONF_MODEL: model.key,
                        CONF_BAUDRATE: baudrate,
                    },
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                _user_schema(), user_input or {}
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the serial port or baud rate."""
        entry = self._get_reconfigure_entry()
        model = MODELS[entry.data[CONF_MODEL]]
        errors: dict[str, str] = {}
        if user_input is not None:
            port: str = user_input[CONF_DEVICE]
            baudrate = int(user_input[CONF_BAUDRATE])
            if port != entry.data[CONF_DEVICE]:
                self._async_abort_entries_match({CONF_DEVICE: port})
            # The running entry holds the port open; release it for the test.
            was_loaded = entry.state is ConfigEntryState.LOADED
            if was_loaded:
                await self.hass.config_entries.async_unload(entry.entry_id)
            error = await _async_attempt_connect(port, model, baudrate)
            if error is not None and was_loaded:
                await self.hass.config_entries.async_setup(entry.entry_id)
            if error is None:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={CONF_DEVICE: port, CONF_BAUDRATE: baudrate},
                )
            errors["base"] = error

        schema = probatio.Schema(
            {
                probatio.Required(CONF_DEVICE): SerialPortSelector(),
                probatio.Required(CONF_BAUDRATE): _baud_selector(model),
            }
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                schema,
                user_input
                or {
                    CONF_DEVICE: entry.data[CONF_DEVICE],
                    CONF_BAUDRATE: str(entry.data.get(CONF_BAUDRATE, model.baudrate)),
                },
            ),
            errors=errors,
            description_placeholders={"model": model.name},
        )


class OreiOptionsFlow(OptionsFlow):
    """Options: poll interval, input names and saved layouts."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the options."""
        model = MODELS[self.config_entry.data[CONF_MODEL]]
        presets: dict[str, Any] = self.config_entry.options.get(CONF_PRESETS, {})
        input_keys = [f"{CONF_INPUT_PREFIX}{n}" for n in range(1, model.inputs + 1)]
        if user_input is not None:
            data: dict[str, Any] = {
                CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL])
            }
            for key in input_keys:
                if name := (user_input.get(key) or "").strip():
                    data[key] = name
            # Layouts are saved with an action; here they can only be removed.
            keep = set(user_input.get(CONF_PRESETS, []))
            if kept := {
                name: layout for name, layout in presets.items() if name in keep
            }:
                data[CONF_PRESETS] = kept
            return self.async_create_entry(data=data)

        options = self.config_entry.options
        fields: dict[Any, Any] = {
            probatio.Required(
                CONF_SCAN_INTERVAL,
                default=str(options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[str(seconds) for seconds in SCAN_INTERVAL_CHOICES],
                    mode=SelectSelectorMode.DROPDOWN,
                    translation_key="scan_interval",
                )
            )
        }
        for key in input_keys:
            fields[
                probatio.Optional(
                    key, description={"suggested_value": options.get(key, "")}
                )
            ] = TextSelector()
        if presets:
            fields[probatio.Optional(CONF_PRESETS, default=list(presets))] = (
                SelectSelector(
                    SelectSelectorConfig(
                        options=list(presets),
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                    )
                )
            )
        return self.async_show_form(step_id="init", data_schema=probatio.Schema(fields))
