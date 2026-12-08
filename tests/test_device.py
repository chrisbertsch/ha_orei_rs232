"""OreiDevice against the pty simulator, without Home Assistant."""

import asyncio
import time

import pytest

from custom_components.orei_rs232.pyorei import (
    MODELS,
    OreiCommandRejected,
    OreiConnectionError,
    OreiDevice,
    OreiError,
    OreiUnsupportedError,
    device as device_module,
    redact_port,
)

from .sim import Sim

MODEL = MODELS["uhd_401mv"]


@pytest.fixture(autouse=True)
def fast_timing(monkeypatch):
    """The simulator needs no pacing between commands."""
    monkeypatch.setattr(device_module, "COMMAND_GAP", 0.005)
    monkeypatch.setattr(device_module, "MODE_SETTLE", 0.05)


@pytest.fixture
def sim():
    sim = Sim()
    yield sim
    sim.close()


@pytest.fixture
async def device(sim):
    # Short timeout so tests of "no answer" paths stay fast.
    device = OreiDevice(sim.path, MODEL, timeout=0.3)
    await device.connect()
    yield device
    await device.disconnect()


async def wait_until(condition, timeout=2.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.02)


def silence(sim, *prefixes):
    """Make the simulator apply but not answer commands with these prefixes."""
    original = sim.handle

    def handle(command):
        if command.startswith(prefixes):
            sim.rx.append(f"(silent) {command}")
            return None
        return original(command)

    sim.handle = handle


# -- connection -----------------------------------------------------------------


def test_redact_port():
    assert redact_port("esphome://host/?port_name=x&key=secret") == "esphome://host/"
    assert redact_port("/dev/ttyUSB0") == "/dev/ttyUSB0"


async def test_connect_errors(device):
    with pytest.raises(OreiError, match="Already connected"):
        await device.connect()
    with pytest.raises(OreiConnectionError):
        await OreiDevice("/dev/does-not-exist", MODEL).connect()
    with pytest.raises(OreiConnectionError, match="Not connected"):
        await OreiDevice("/dev/null", MODEL).query("power")


async def test_disconnect_notifies_subscribers(sim, device):
    states = []
    device.subscribe(states.append)
    # The port reports end-of-file, as when a proxy drops the connection.
    device._reader.feed_eof()
    await wait_until(lambda: not device.connected)
    await wait_until(lambda: None in states)
    with pytest.raises(OreiConnectionError):
        await device.query("power")


async def test_unsubscribe(sim, device):
    states = []
    unsubscribe = device.subscribe(states.append)
    unsubscribe()
    unsubscribe()  # idempotent
    await device.set("volume", 10)
    assert states == []


# -- polling --------------------------------------------------------------------


async def test_full_refresh(sim, device):
    state = await device.refresh(full=True)
    assert state["power"] is True
    assert state["multiview"] == "single"
    assert state["input"] == 1
    assert state["window_input"] == {1: 1}
    assert state["output_resolution"] == "auto"
    assert device.info == {
        "model": "4x1 HDMI Multiviewer",
        "mcu_firmware": "1.00.02",
        "scaler_firmware": "2.01.00",
    }
    # nothing that single screen lacks was asked for
    assert not [c for c in sim.rx if c.startswith(("r PIP", "r quad", "r window 2"))]
    # firmware is read once even though two info keys use the command
    assert sim.rx.count("r fw version") == 1


async def test_routine_poll_skips_unpolled(sim, device):
    await device.refresh(full=True)
    sim.rx.clear()
    await device.refresh()
    assert "r output res" not in sim.rx
    assert "r fw version" not in sim.rx
    assert "r output audio vol" in sim.rx


async def test_refresh_while_off_reads_only_power(sim, device):
    sim.s["power"] = 0
    state = await device.refresh(full=True)
    assert state == {"power": False}
    assert sim.rx == ["r power"]


async def test_bulk_query_falls_back_to_per_window(sim, device):
    sim.s["mv"] = 5
    silence(sim, "r window 0 in")
    await device.refresh()
    assert device.get("window_input") == {1: 1, 2: 2, 3: 3, 4: 4}
    assert "r window 4 in" in sim.rx


async def test_booting_skips_polling(sim, device):
    notices = []
    device.subscribe_notices(notices.append)
    sim.out("System Initializing...")
    await wait_until(lambda: device.booting)
    assert await device.refresh() == {"power": True}
    sim.out("Initialization Finished!")
    await wait_until(lambda: not device.booting)
    assert notices == ["booting", "ready"]


# -- request / response ---------------------------------------------------------


async def test_rejection_fails_fast(device):
    await device.query("multiview")
    start = time.monotonic()
    with pytest.raises(OreiCommandRejected, match="Multiview Mode"):
        await device.query("window_input", 2)
    assert time.monotonic() - start < 0.25  # did not wait for the timeout


async def test_set_without_echo_is_stored_optimistically(sim, device):
    states = []
    device.subscribe(states.append)
    silence(sim, "s output audio mute")
    await device.set("mute", True)
    assert sim.s["mute"] == 0  # silenced commands are not applied by the sim
    assert device.get("mute") is True
    assert states[-1]["mute"] is True


async def test_set_validates_before_sending(sim, device):
    with pytest.raises(ValueError):
        await device.set("volume", 101)
    with pytest.raises(OreiUnsupportedError):
        await device.set("brightness", 1)
    assert sim.rx == []


async def test_unsolicited_line_updates_state(sim, device):
    states = []
    device.subscribe(states.append)
    sim.out("output audio volume: 77")
    await wait_until(lambda: device.get("volume") == 77)
    assert states[-1]["volume"] == 77


async def test_mode_change_from_device_reads_new_settings(sim, device):
    await device.refresh()
    sim.s["mv"] = 5
    sim.rx.clear()
    sim.out("quad screen")  # e.g. changed with the remote, echoed by the MCU
    await wait_until(lambda: device.get("quad_mode") == "mode_1")
    await wait_until(lambda: device.get("window_input", 4) == 4)
    assert "r quad mode" in sim.rx
    assert not [c for c in sim.rx if c.startswith("r PIP")]


# -- actions --------------------------------------------------------------------


async def test_volume_step_action(sim, device):
    await device.action("volume_up")
    assert device.get("volume") == 51
    with pytest.raises(OreiUnsupportedError):
        await device.action("self_destruct")


async def test_reboot_action_sets_booting(sim, device):
    notices = []
    device.subscribe_notices(notices.append)
    await device.action("reboot")
    assert device.booting  # set before the device says anything
    await wait_until(lambda: "reboot" in sim.rx)
    # the simulator reboots instantly and sends "Initialization Finished!"
    await wait_until(lambda: not device.booting)
    assert notices == ["booting", "ready"]


async def test_send_raw(device):
    assert await device.send_raw("r type!", listen=0.2) == ["4x1 HDMI Multiviewer"]


async def test_set_pip_window_validation(sim, device):
    for args in ((0, 5, 30, 30), (5, 5, 101, 10), (80, 5, 30, 30), (5, 80, 10, 30)):
        with pytest.raises(ValueError):
            await device.set_pip_window(*args)
    assert sim.rx == []


# -- set_layout -----------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "cinema"},
        {"mode": "pip", "windows": {3: 1}},
        {"mode": "quad", "windows": {1: 9}},
        {"mode": "single", "layout": "mode_1"},
        {"mode": "quad", "pip_size": "small"},
        {"mode": "quad", "border_color": "pink"},
        {"mode": "quad", "audio": "hdmi_7"},
    ],
)
async def test_set_layout_rejects_without_sending(sim, device, kwargs):
    await device.refresh()
    sim.rx.clear()
    with pytest.raises(ValueError):
        await device.set_layout(**kwargs)
    assert not [c for c in sim.rx if c.startswith("s ")], sim.rx


async def test_set_layout_border_color_needs_borders(sim, device):
    sim.s["mv"] = 5
    await device.refresh()
    sim.rx.clear()
    # colours of windows whose border is off cannot be set...
    with pytest.raises(ValueError):
        await device.set_layout(border_color="red")
    # ...unless the same call turns the borders on
    await device.set_layout(borders=True, border_color="red")
    assert sim.s["border"] == {1: 1, 2: 1, 3: 1, 4: 1}
    assert sim.s["color"] == {1: 2, 2: 2, 3: 2, 4: 2}


async def test_set_layout_pip(sim, device):
    await device.refresh()
    await device.set_layout(mode="pip", windows={2: 4}, pip_size="small")
    assert sim.s["mv"] == 2 and sim.s["win"][2] == 4 and sim.s["pip_size"] == 1
    assert device.get("pip_size") == "small"
    assert device.get("multiview") == "pip"
