"""Reconfigure flow, connection loss, boot notices and action errors."""

from homeassistant import config_entries
from homeassistant.const import CONF_DEVICE
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
import pytest

from custom_components.orei_rs232.const import CONF_BAUDRATE, DOMAIN

from .test_integration import (  # noqa: F401 (autouse fixtures)
    Sim,
    _settle,
    _setup,
    close_sims,
    mock_usb,
)

LOADED = config_entries.ConfigEntryState.LOADED


async def _reconfigure(hass, entry):
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )


async def test_reconfigure_to_new_port(hass):
    old, new = Sim(), Sim()
    entry = await _setup(hass, old)
    result = await _reconfigure(hass, entry)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEVICE: new.path, CONF_BAUDRATE: "57600"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await _settle(hass)
    assert entry.data[CONF_DEVICE] == new.path
    assert entry.data[CONF_BAUDRATE] == 57600
    assert entry.state is LOADED
    assert entry.runtime_data.device.port == new.path
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_reconfigure_failure_restores_entry(hass):
    sim = Sim()
    entry = await _setup(hass, sim)
    result = await _reconfigure(hass, entry)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_DEVICE: "/dev/does-not-exist", CONF_BAUDRATE: "115200"},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    await _settle(hass)
    # the entry was unloaded to free the port and must be running again
    assert entry.state is LOADED
    assert entry.data[CONF_DEVICE] == sim.path
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_reconfigure_rejects_port_of_other_entry(hass):
    first, second = Sim(), Sim()
    entry = await _setup(hass, first)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"model": "uhd_401mv", CONF_DEVICE: second.path, "baudrate": "115200"},
    )
    await _settle(hass)
    result = await _reconfigure(hass, entry)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEVICE: second.path, CONF_BAUDRATE: "115200"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    for other in hass.config_entries.async_entries(DOMAIN):
        assert await hass.config_entries.async_unload(other.entry_id)
    await hass.async_block_till_done()


async def test_connection_lost_reloads_entry(hass):
    sim = Sim()
    entry = await _setup(hass, sim)
    old = entry.runtime_data
    old.device._reader.feed_eof()  # the link drops
    await _settle(hass)
    await _settle(hass)
    assert entry.state is LOADED
    assert entry.runtime_data is not old
    assert entry.runtime_data.device.connected
    assert hass.states.get("media_player.orei_uhd_401mv").state == "on"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_ready_notice_triggers_full_refresh(hass):
    sim = Sim()
    entry = await _setup(hass, sim)
    await _settle(hass)
    sim.s["res"] = 8  # changed in the OSD while HA was not looking
    sim.rx.clear()
    sim.out("System Initializing...", "Initialization Finished!")
    await _settle(hass)
    assert "r output res" in sim.rx  # only read on full refreshes
    assert (
        hass.states.get("select.orei_uhd_401mv_output_resolution").state
        == "1920x1080p60"
    )
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_pushed_value_updates_entity(hass):
    sim = Sim()
    entry = await _setup(hass, sim)
    sim.out("output audio mute: on")
    await _settle(hass)
    assert hass.states.get("media_player.orei_uhd_401mv").attributes["is_volume_muted"]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("send_command", {"command": "r type"}),
        ("set_pip_window", {"left": 1, "top": 1, "width": 10, "height": 10}),
        ("set_layout", {"mode": "quad"}),
    ],
)
async def test_actions_need_loaded_entry(hass, service, data):
    sim = Sim()
    entry = await _setup(hass, sim)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    for entry_id in (entry.entry_id, "not-an-entry"):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                service,
                {"config_entry_id": entry_id, **data},
                blocking=True,
                return_response=service == "send_command",
            )
