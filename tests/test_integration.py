import asyncio
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.const import CONF_DEVICE, CONF_MODEL
from homeassistant.core import Context
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant.common import MockModule, mock_integration

from custom_components.orei_rs232.const import DOMAIN


@pytest.fixture(autouse=True)
def mock_usb(hass):
    mock_integration(hass, MockModule("usb"))
    mock_integration(hass, MockModule("esphome"))


SIMS = []


@pytest.fixture(autouse=True)
def close_sims():
    yield
    while SIMS:
        SIMS.pop().close()


def Sim():  # noqa: N802
    from .sim import Sim as _Sim

    sim = _Sim()
    SIMS.append(sim)
    return sim


async def _settle(hass):
    for _ in range(5):
        await asyncio.sleep(0.05)
        await hass.async_block_till_done()


async def test_flow_and_entities(hass, hass_read_only_user):
    sim = Sim()
    if True:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_MODEL: "uhd_401mv", CONF_DEVICE: sim.path, "baudrate": "115200"},
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY, result
        assert result["title"] == "OREI UHD-401MV"
        await _settle(hass)

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is config_entries.ConfigEntryState.LOADED

    states = {s.entity_id: s for s in hass.states.async_all()}
    for eid, st in sorted(states.items()):
        print(
            eid,
            st.state,
            {
                k: v
                for k, v in st.attributes.items()
                if k in ("source", "volume_level", "options")
            },
        )

    mp = hass.states.get("media_player.orei_uhd_401mv")
    assert mp.state == "on"
    assert mp.attributes["source"] == "HDMI 1"
    assert mp.attributes["volume_level"] == 0.5
    assert hass.states.get("select.orei_uhd_401mv_display_mode").state == "single"
    # single screen: only window 1 and no PIP/PBP/quad settings
    assert hass.states.get("select.orei_uhd_401mv_window_1_source").state == "hdmi_1"
    assert (
        hass.states.get("select.orei_uhd_401mv_window_2_source").state == "unavailable"
    )
    assert hass.states.get("select.orei_uhd_401mv_pip_position").state == "unavailable"
    assert hass.states.get("select.orei_uhd_401mv_input_edid").state == "auto"
    assert hass.states.get("select.orei_uhd_401mv_output_resolution").state == "auto"
    rejected = [c for c in sim.rx if c.startswith(("r window 2", "r PIP", "r quad"))]
    assert rejected == [], rejected

    await hass.services.async_call(
        "select",
        "select_option",
        {
            "entity_id": "select.orei_uhd_401mv_output_resolution",
            "option": "1920x1080p60",
        },
        blocking=True,
    )
    assert sim.s["res"] == 8
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.orei_uhd_401mv_output_resolution", "option": "auto"},
        blocking=True,
    )
    assert sim.s["res"] == 15
    assert hass.states.get("select.orei_uhd_401mv_output_resolution").state == "auto"
    assert hass.states.get("switch.orei_uhd_401mv_auto_switch").state == "off"
    assert hass.states.get("switch.orei_uhd_401mv_window_source_labels").state == "off"
    assert hass.states.get("switch.orei_uhd_401mv_window_1_border").state == "off"
    assert (
        hass.states.get("switch.orei_uhd_401mv_window_2_border").state == "unavailable"
    )
    ent_reg = er.async_get(hass)
    assert (
        ent_reg.async_get("select.orei_uhd_401mv_no_signal_screen").disabled_by
        is not None
    )

    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": "switch.orei_uhd_401mv_auto_switch"},
        blocking=True,
    )
    await hass.services.async_call(
        "media_player",
        "select_source",
        {"entity_id": "media_player.orei_uhd_401mv", "source": "HDMI 4"},
        blocking=True,
    )
    assert sim.s["src"] == 4
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.orei_uhd_401mv_display_mode", "option": "quad"},
        blocking=True,
    )
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.orei_uhd_401mv_window_3_source", "option": "hdmi_1"},
        blocking=True,
    )
    await hass.services.async_call(
        "media_player",
        "volume_set",
        {"entity_id": "media_player.orei_uhd_401mv", "volume_level": 0.2},
        blocking=True,
    )
    await _settle(hass)
    await asyncio.sleep(0.8)
    await hass.async_block_till_done()
    assert sim.s["mv"] == 5 and sim.s["win"][3] == 1 and sim.s["src"] == 4
    assert sim.s["vol"] == 20 and sim.s["auto"] == 1
    assert hass.states.get("select.orei_uhd_401mv_display_mode").state == "quad"
    assert hass.states.get("select.orei_uhd_401mv_window_3_source").state == "hdmi_1"
    # mode change triggered a read of the quad settings (not "unknown")
    assert hass.states.get("select.orei_uhd_401mv_quad_view_layout").state == "mode_1"
    assert hass.states.get("select.orei_uhd_401mv_quad_view_layout").attributes[
        "options"
    ] == ["mode_1", "mode_2", "mode_3"]
    assert (
        hass.states.get("select.orei_uhd_401mv_quad_view_aspect_ratio").state
        == "full_screen"
    )
    assert hass.states.get("select.orei_uhd_401mv_window_4_source").state == "hdmi_4"
    assert hass.states.get("select.orei_uhd_401mv_pip_size").state == "unavailable"
    # a full poll in quad mode reads all 4 windows quickly
    coordinator = entry.runtime_data
    import time

    t = time.monotonic()
    await coordinator.device.refresh(full=True)
    assert time.monotonic() - t < 3, time.monotonic() - t
    assert coordinator.device.get("window_input", 4) == 4
    # windows are read with one bulk command, not four
    assert "r window 0 in" in sim.rx
    # borders: one switch per window, all available in quad
    assert hass.states.get("switch.orei_uhd_401mv_window_4_border").state == "off"
    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": "switch.orei_uhd_401mv_window_2_border"},
        blocking=True,
    )
    assert sim.s["border"][2] == 1
    assert hass.states.get("switch.orei_uhd_401mv_window_2_border").state == "on"
    # colour: only while the border is on; read right after turning it on
    assert (
        hass.states.get("select.orei_uhd_401mv_window_3_border_color").state
        == "unavailable"
    )
    assert (
        hass.states.get("select.orei_uhd_401mv_window_2_border_color").state == "yellow"
    )
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.orei_uhd_401mv_window_2_border_color", "option": "cyan"},
        blocking=True,
    )
    assert sim.s["color"][2] == 7
    assert (
        hass.states.get("select.orei_uhd_401mv_window_2_border_color").state == "cyan"
    )
    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": "switch.orei_uhd_401mv_window_source_labels"},
        blocking=True,
    )
    assert sim.s["osd"] == 1
    # multiview: media player source follows window 1; auto switch hidden
    assert (
        hass.states.get("media_player.orei_uhd_401mv").attributes["source"] == "HDMI 1"
    )
    assert hass.states.get("switch.orei_uhd_401mv_auto_switch").state == "unavailable"
    await hass.services.async_call(
        "media_player",
        "select_source",
        {"entity_id": "media_player.orei_uhd_401mv", "source": "HDMI 3"},
        blocking=True,
    )
    assert sim.s["win"][1] == 3 and sim.s["src"] == 4
    assert hass.states.get("select.orei_uhd_401mv_window_1_source").state == "hdmi_3"

    resp = await hass.services.async_call(
        DOMAIN,
        "send_command",
        {"config_entry_id": entry.entry_id, "command": "r type", "listen": 0.3},
        blocking=True,
        return_response=True,
    )
    assert resp == {"response": ["4x1 HDMI Multiviewer"]}
    # raw commands (factory reset included) are for admins only
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "send_command",
            {"config_entry_id": entry.entry_id, "command": "reset"},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )

    await hass.services.async_call(
        "media_player",
        "turn_off",
        {"entity_id": "media_player.orei_uhd_401mv"},
        blocking=True,
    )
    await _settle(hass)
    assert hass.states.get("media_player.orei_uhd_401mv").state == "off"
    assert hass.states.get("select.orei_uhd_401mv_display_mode").state == "unavailable"

    from homeassistant.components.diagnostics import REDACTED  # noqa: F401

    from custom_components.orei_rs232.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    diag = await async_get_config_entry_diagnostics(hass, entry)
    assert diag["state"]["multiview"] == "quad"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_no_response(hass):
    sim = Sim()
    sim.handle = lambda c: None  # silent device
    if True:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_MODEL: "uhd_401mv", CONF_DEVICE: sim.path, "baudrate": "115200"},
        )
    assert result["errors"] == {"base": "no_response"}


async def test_cannot_connect(hass):
    if True:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_MODEL: "uhd_401mv",
                CONF_DEVICE: "/dev/does-not-exist",
                "baudrate": "115200",
            },
        )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_options_poll_interval(hass):
    sim = Sim()
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_MODEL: "uhd_401mv", CONF_DEVICE: sim.path, "baudrate": "115200"},
    )
    await _settle(hass)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    coordinator = entry.runtime_data
    assert coordinator.update_interval.total_seconds() == 30
    assert coordinator._full_every == 10

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": "10"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options == {"scan_interval": 10}
    assert entry.runtime_data is coordinator  # no reload / reconnect
    assert coordinator.update_interval.total_seconds() == 10
    assert coordinator._full_every == 30
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_custom_pip(hass):
    from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

    sim = Sim()
    sim.s["mv"] = 2
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_MODEL: "uhd_401mv", CONF_DEVICE: sim.path, "baudrate": "115200"},
    )
    await _settle(hass)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert hass.states.get("select.orei_uhd_401mv_pip_position").state == "right_top"
    # custom before it is defined -> rejected with the device's message
    with pytest.raises(HomeAssistantError, match="No PIP user parameters"):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": "select.orei_uhd_401mv_pip_position", "option": "custom"},
            blocking=True,
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "set_pip_window",
            {
                "config_entry_id": entry.entry_id,
                "left": 80,
                "top": 5,
                "width": 30,
                "height": 30,
            },
            blocking=True,
        )
    await hass.services.async_call(
        DOMAIN,
        "set_pip_window",
        {
            "config_entry_id": entry.entry_id,
            "left": 65,
            "top": 5,
            "width": 30,
            "height": 30,
        },
        blocking=True,
    )
    assert sim.s["pip_user"] == (65, 5, 30, 30)
    assert hass.states.get("select.orei_uhd_401mv_pip_position").state == "custom"
    assert hass.states.get("select.orei_uhd_401mv_pip_size").state == "custom"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def _setup(hass, sim):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_MODEL: "uhd_401mv", CONF_DEVICE: sim.path, "baudrate": "115200"},
    )
    await _settle(hass)
    return hass.config_entries.async_entries(DOMAIN)[0]


async def test_input_names_layout_volume(hass):
    from homeassistant.exceptions import ServiceValidationError

    sim = Sim()
    entry = await _setup(hass, sim)
    mp = "media_player.orei_uhd_401mv"

    # names via options, applied without reload
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "scan_interval": "30",
            "input_1": "Apple TV",
            "input_2": "Cameras",
            "input_3": " ",
            "input_4": "Cable",
        },
    )
    await hass.async_block_till_done()
    assert entry.options == {
        "scan_interval": 30,
        "input_1": "Apple TV",
        "input_2": "Cameras",
        "input_4": "Cable",
    }
    st = hass.states.get(mp)
    assert st.attributes["source_list"] == ["Apple TV", "Cameras", "HDMI 3", "Cable"]
    assert st.attributes["source"] == "Apple TV"
    await hass.services.async_call(
        "media_player",
        "select_source",
        {"entity_id": mp, "source": "Cable"},
        blocking=True,
    )
    assert sim.s["src"] == 4
    assert hass.states.get(mp).attributes["source"] == "Cable"
    assert hass.states.get(mp).attributes["media_title"] == "Cable"
    attrs = hass.states.get(mp).attributes
    assert attrs["sound_mode_list"] == [
        "Follow window 1",
        "Apple TV",
        "Cameras",
        "HDMI 3",
        "Cable",
    ]
    assert attrs["sound_mode"] == "Follow window 1"
    assert attrs["display_mode"] == "single" and attrs["window_1"] == "Cable"
    await hass.services.async_call(
        "media_player",
        "select_sound_mode",
        {"entity_id": mp, "sound_mode": "Cameras"},
        blocking=True,
    )
    assert sim.s["aud"] == 2
    assert hass.states.get(mp).attributes["sound_mode"] == "Cameras"
    await hass.services.async_call(
        "media_player",
        "select_sound_mode",
        {"entity_id": mp, "sound_mode": "Follow window 1"},
        blocking=True,
    )
    assert sim.s["aud"] == 0

    # volume slider
    num = "number.orei_uhd_401mv_volume"
    assert hass.states.get(num).state == "50"
    await hass.services.async_call(
        "number", "set_value", {"entity_id": num, "value": 35}, blocking=True
    )
    assert sim.s["vol"] == 35 and hass.states.get(num).state == "35"

    # one-call layout
    sim.rx.clear()
    await hass.services.async_call(
        DOMAIN,
        "set_layout",
        {
            "config_entry_id": entry.entry_id,
            "mode": "quad",
            "window_1": "Apple TV",
            "window_2": "cameras",
            "window_3": 3,
            "window_4": "HDMI 1",
            "audio": "Cable",
            "layout": "3",
            "borders": True,
            "border_color": "red",
        },
        blocking=True,
    )
    await hass.async_block_till_done()
    assert sim.s["mv"] == 5
    assert sim.s["win"] == {1: 1, 2: 2, 3: 3, 4: 1}
    assert sim.s["aud"] == 4
    assert sim.s["border"] == {1: 1, 2: 1, 3: 1, 4: 1}
    assert sim.s["color"] == {1: 2, 2: 2, 3: 2, 4: 2}
    # windows 1-3 already matched after the mode switch: not re-sent
    assert "s window 1 in 1" not in sim.rx and "s window 4 in 1" in sim.rx
    assert hass.states.get("select.orei_uhd_401mv_window_4_source").state == "hdmi_1"
    assert hass.states.get("select.orei_uhd_401mv_window_3_border_color").state == "red"
    assert hass.states.get(mp).attributes["media_title"] == (
        "Quad: Apple TV · Cameras · HDMI 3 · Apple TV"
    )
    attrs = hass.states.get(mp).attributes
    assert attrs["display_mode"] == "quad" and attrs["window_4"] == "Apple TV"
    assert attrs["sound_mode"] == "Cable"

    # same call again sends nothing but reads
    sim.rx.clear()
    await hass.services.async_call(
        DOMAIN,
        "set_layout",
        {
            "config_entry_id": entry.entry_id,
            "mode": "quad",
            "window_4": "HDMI 1",
            "borders": True,
        },
        blocking=True,
    )
    assert not [c for c in sim.rx if c.startswith("s ")], sim.rx

    # invalid: window 3 in PIP, pip settings in quad, unknown input
    for bad in (
        {"mode": "pip", "window_3": 1},
        {"pip_size": "small"},
        {"window_1": "Laptop"},
        {"layout": "1", "mode": "single"},
    ):
        sent = len(sim.rx)
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "set_layout",
                {"config_entry_id": entry.entry_id, **bad},
                blocking=True,
            )
        assert not [c for c in sim.rx[sent:] if c.startswith("s ")]
    assert sim.s["mv"] == 5

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_offline_repair_issue(hass):
    from homeassistant.helpers import issue_registry as ir
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.orei_rs232.const import CONF_BAUDRATE

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="OREI UHD-401MV",
        data={
            CONF_DEVICE: "/dev/does-not-exist",
            CONF_MODEL: "uhd_401mv",
            CONF_BAUDRATE: 115200,
        },
    )
    entry.add_to_hass(hass)
    with patch("custom_components.orei_rs232.OFFLINE_GRACE_SECONDS", 0):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is config_entries.ConfigEntryState.SETUP_RETRY
    reg = ir.async_get(hass)
    issue = reg.async_get_issue(DOMAIN, f"device_offline_{entry.entry_id}")
    assert issue is not None and issue.translation_key == "device_offline"

    # comes back -> issue removed
    sim = Sim()
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_DEVICE: sim.path}
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert reg.async_get_issue(DOMAIN, f"device_offline_{entry.entry_id}") is None
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_swap_windows_and_presets(hass):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.orei_rs232.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    sim = Sim()
    entry = await _setup(hass, sim)
    eid = entry.entry_id
    swap = "button.orei_uhd_401mv_swap_windows_1_and_2"
    preset = "select.orei_uhd_401mv_layout_preset"

    # single screen has no window 2
    assert hass.states.get(swap).state == "unavailable"
    assert hass.states.get(preset).attributes["options"] == []
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "swap_windows", {"config_entry_id": eid}, blocking=True
        )

    await hass.services.async_call(
        DOMAIN,
        "set_layout",
        {"config_entry_id": eid, "mode": "pip", "window_1": 1, "window_2": 3},
        blocking=True,
    )
    await _settle(hass)
    assert hass.states.get(swap).state != "unavailable"
    await hass.services.async_call(
        "button", "press", {"entity_id": swap}, blocking=True
    )
    assert sim.s["win"][1] == 3 and sim.s["win"][2] == 1
    assert hass.states.get("select.orei_uhd_401mv_window_1_source").state == "hdmi_3"
    # PIP has two windows
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "swap_windows",
            {"config_entry_id": eid, "first": 1, "second": 3},
            blocking=True,
        )

    # border on window 1 only, then save
    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": "switch.orei_uhd_401mv_window_1_border"},
        blocking=True,
    )
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": "select.orei_uhd_401mv_window_1_border_color", "option": "red"},
        blocking=True,
    )
    await hass.services.async_call(
        DOMAIN,
        "save_preset",
        {"config_entry_id": eid, "name": " Sports "},
        blocking=True,
    )
    await _settle(hass)
    saved = entry.options["presets"]["Sports"]
    assert saved["mode"] == "pip"
    assert saved["windows"] == {"1": 3, "2": 1}
    assert saved["borders"] == {"1": True, "2": False}
    assert saved["border_color"] == {"1": "red"}
    assert saved["pip_position"] and saved["pip_size"]
    assert hass.states.get(preset).state == "Sports"

    await hass.services.async_call(
        DOMAIN,
        "set_layout",
        {"config_entry_id": eid, "mode": "quad", "borders": False},
        blocking=True,
    )
    await _settle(hass)
    assert hass.states.get(preset).state == "unknown"
    await hass.services.async_call(
        DOMAIN, "save_preset", {"config_entry_id": eid, "name": "Quad"}, blocking=True
    )
    await _settle(hass)
    assert hass.states.get(preset).attributes["options"] == ["Sports", "Quad"]
    assert hass.states.get(preset).state == "Quad"

    # recall
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": preset, "option": "Sports"},
        blocking=True,
    )
    await _settle(hass)
    assert sim.s["mv"] == 2
    assert sim.s["win"][1] == 3 and sim.s["win"][2] == 1
    assert sim.s["border"][1] == 1 and sim.s["border"][2] == 0
    assert sim.s["color"][1] == 2
    assert hass.states.get(preset).state == "Sports"

    # delete
    await hass.services.async_call(
        DOMAIN, "delete_preset", {"config_entry_id": eid, "name": "Quad"}, blocking=True
    )
    await _settle(hass)
    assert list(entry.options["presets"]) == ["Sports"]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "delete_preset",
            {"config_entry_id": eid, "name": "Nope"},
            blocking=True,
        )

    # the options flow keeps presets, and removes the unchecked ones
    result = await hass.config_entries.options.async_init(eid)
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": "30", "presets": ["Sports"]}
    )
    await hass.async_block_till_done()
    assert list(entry.options["presets"]) == ["Sports"]
    result = await hass.config_entries.options.async_init(eid)
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": "30", "presets": []}
    )
    await _settle(hass)
    assert "presets" not in entry.options
    assert hass.states.get(preset).attributes["options"] == []

    diag = await async_get_config_entry_diagnostics(hass, entry)
    directions = {line["direction"] for line in diag["history"]}
    assert directions == {">>", "<<"}
    assert len(diag["history"]) == 50  # capped
    assert diag["options"]["scan_interval"] == 30

    # saving needs the device on
    await hass.services.async_call(
        "media_player",
        "turn_off",
        {"entity_id": "media_player.orei_uhd_401mv"},
        blocking=True,
    )
    await _settle(hass)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "save_preset",
            {"config_entry_id": eid, "name": "Off"},
            blocking=True,
        )

    assert await hass.config_entries.async_unload(eid)
    await hass.async_block_till_done()
