"""Unit tests for the declarative command descriptions (no I/O)."""

import pytest

from custom_components.orei_rs232.pyorei.commands import (
    CommandSet,
    Kind,
    Setting,
    options,
    rx,
)
from custom_components.orei_rs232.pyorei.models import MODELS, MV41_COMMAND_SET

S = MV41_COMMAND_SET.settings


# -- encode / normalize -------------------------------------------------------


@pytest.mark.parametrize(("value", "code"), [(True, 1), (False, 0), (1, 1), (0, 0)])
def test_bool_encode(value, code):
    assert S["power"].encode(value) == code
    assert S["power"].normalize(value) is bool(code)


def test_int_encode_range():
    vol = S["volume"]
    assert vol.encode("35") == 35
    assert vol.encode(0) == 0 and vol.encode(100) == 100
    with pytest.raises(ValueError, match=">= 0"):
        vol.encode(-1)
    with pytest.raises(ValueError, match="<= 100"):
        vol.encode(101)


def test_enum_encode_by_key_and_code():
    res = S["output_resolution"]
    assert res.encode("auto") == 15
    assert res.encode("1920x1080p60") == 8
    assert res.encode(8) == 8
    assert res.normalize(8) == "1920x1080p60"
    with pytest.raises(ValueError, match="not a valid option"):
        res.encode("8k")
    with pytest.raises(ValueError, match="not a valid option"):
        res.encode(99)
    with pytest.raises(ValueError, match="not a valid option"):
        res.encode(None)


def test_enum_code_none_is_read_only():
    setting = Setting(
        key="thing",
        kind=Kind.ENUM,
        pattern=rx(r"(?P<value>.+)"),
        set_template="s thing {value}!",
        options=options((None, "auto", "AUTO"), (1, "one", "ONE")),
    )
    assert setting.decode("AUTO") == "auto"
    with pytest.raises(ValueError, match="on the device itself"):
        setting.encode("auto")


def test_commands():
    assert S["window_input"].set_command(3, index=2) == "s window 2 in 3!"
    assert S["window_input"].get_command(4) == "r window 4 in!"
    assert S["mute"].set_command(True) == "s output audio mute 1!"
    assert S["multiview"].set_command("quad") == "s multiview 5!"
    read_only = Setting(key="ro", kind=Kind.INT, pattern=rx(r"(?P<value>\d+)"))
    with pytest.raises(ValueError, match="read-only"):
        read_only.set_command(1)
    with pytest.raises(ValueError, match="cannot be queried"):
        read_only.get_command()


# -- decoding of real firmware replies --------------------------------------

REPLIES = [
    ("power on", "power", None, True),
    ("power off", "power", None, False),
    ("HDMI 3", "input", None, 3),
    ("auto switch on", "auto_switch", None, True),
    ("single screen", "multiview", None, "single"),
    ("PIP", "multiview", None, "pip"),
    ("PBP", "multiview", None, "pbp"),
    ("triple screen", "multiview", None, "triple"),
    ("quad screen", "multiview", None, "quad"),
    ("multiview mode: quad screen", "multiview", None, "quad"),
    ("window 2 select HDMI 4", "window_input", 2, 4),
    ("window 3 border on", "window_border", 3, True),
    ("window 1 border off", "window_border", 1, False),
    ("window 2 border color:CYAN", "window_border_color", 2, "cyan"),
    ("window source osd: on", "window_source_osd", None, True),
    ("output audio volume: 42", "volume", None, 42),
    ("output audio mute: off", "mute", None, False),
    ("output audio: HDMI 2 input audio", "audio_source", None, "hdmi_2"),
    (
        "output audio: follow window 1 video source",
        "audio_source",
        None,
        "follow_window_1",
    ),
    ("out resolution: AUTO", "output_resolution", None, "auto"),
    ("out resolution: 1920x1200p60 RB", "output_resolution", None, "1920x1200p60_rb"),
    ("out resolution: 1920x1080p60", "output_resolution", None, "1920x1080p60"),
    ("output HDCP: HDCP 2.2", "output_hdcp", None, "hdcp_2_2"),
    ("output VKA pattern: blue screen", "output_vka", None, "blue"),
    ("output ITC: PC mode", "output_itc", None, "pc"),
    ("input EDID:AUTO", "input_edid", None, "auto"),
    ("input EDID:1080P,Dolby/DTS 5.1", "input_edid", None, "1080p_5_1"),
    ("PIP on right top", "pip_position", None, "right_top"),
    ("PIP size: large", "pip_size", None, "large"),
    ("quad mode 2", "quad_mode", None, "mode_2"),
    ("PBP aspect: full screen", "pbp_aspect", None, "full_screen"),
]


@pytest.mark.parametrize(("line", "key", "index", "value"), REPLIES)
def test_decode_reply(line, key, index, value):
    found = {(s.key, i): v for s, i, v in MV41_COMMAND_SET.match(line) if v is not None}
    assert found.get((key, index)) == value, found


def test_blank_border_color_decodes_to_none():
    """The device reports an empty colour while the border is off."""
    [(setting, index, value)] = [
        m
        for m in MV41_COMMAND_SET.match("window 4 border color:")
        if m[0].key == "window_border_color"
    ]
    assert (index, value) == (4, None)


def test_unrelated_lines_match_nothing():
    for line in ("System Initializing...", "4x1 HDMI Multiviewer", "garbage"):
        assert [v for _, _, v in MV41_COMMAND_SET.match(line) if v is not None] == []


def test_decode_bool_and_int_fallbacks():
    assert S["power"].decode("enabled") is True
    assert S["power"].decode("Disable") is False
    assert S["power"].decode("maybe") is None
    assert S["volume"].decode("vol -3") == -3
    assert S["volume"].decode("none") is None


def test_enum_prefers_longest_contained_label():
    setting = Setting(
        key="x",
        kind=Kind.ENUM,
        pattern=rx(r"(?P<value>.+)"),
        options=options((1, "hdmi_1", "HDMI 1"), (2, "hdmi_12", "HDMI 12")),
    )
    assert setting.decode("now HDMI 12 selected") == "hdmi_12"
    assert setting.decode("now HDMI 1 selected") == "hdmi_1"
    assert setting.decode("DisplayPort") is None


def test_error_pattern():
    pattern = MV41_COMMAND_SET.error_pattern
    for line in (
        "please check your Multiview Mode and command is right?",
        "No PIP user parameters set",
        "The border mode of window 3 is not turned on",
    ):
        assert pattern.match(line), line
    assert not pattern.match("power on")


# -- applicability --------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "windows"),
    [("single", 1), ("pip", 2), ("pbp", 2), ("triple", 3), ("quad", 4)],
)
def test_window_count_per_mode(mode, windows):
    state = {"multiview": mode}
    available = [
        i
        for i in range(1, 5)
        if MV41_COMMAND_SET.applicable(S["window_input"], i, state)
    ]
    assert available == list(range(1, windows + 1))


def test_mode_restricted_settings():
    cs = MV41_COMMAND_SET
    assert cs.applicable(S["input"], None, {"multiview": "single"})
    assert not cs.applicable(S["input"], None, {"multiview": "quad"})
    assert cs.applicable(S["pip_size"], None, {"multiview": "pip"})
    assert not cs.applicable(S["pip_size"], None, {"multiview": "pbp"})
    assert cs.applicable(S["quad_mode"], None, {"multiview": "quad"})
    assert not cs.applicable(S["quad_mode"], None, {"multiview": "triple"})
    # unknown mode (not read yet) counts as applicable
    assert cs.applicable(S["pip_size"], None, {})
    # mode-independent settings always apply
    assert cs.applicable(S["volume"], None, {"multiview": "quad"})


def test_requires_dependency():
    cs = MV41_COMMAND_SET
    color = S["window_border_color"]
    state = {"multiview": "quad", "window_border": {1: True, 2: False}}
    assert cs.applicable(color, 1, state)
    assert not cs.applicable(color, 2, state)
    assert cs.applicable(color, 3, state)  # unknown border state
    # border on, but window 2 does not exist in single screen
    single = {"multiview": "single", "window_border": {2: True}}
    assert not cs.applicable(color, 2, single)


def test_command_set_without_modes():
    setting = Setting(key="a", kind=Kind.INT, pattern=rx(r"(?P<value>\d+)"))
    cs = CommandSet(name="plain", settings={"a": setting})
    assert cs.applicable(setting, None, {"multiview": "quad"})


def test_every_setting_is_consistent():
    """Catch typos when a new command set or setting is added."""
    for model in MODELS.values():
        cs = model.command_set
        assert cs.mode_key is None or cs.mode_key in cs.settings
        for setting in cs.settings.values():
            assert "value" in setting.pattern.groupindex, setting.key
            assert setting.indexed == ("index" in setting.pattern.groupindex), (
                setting.key
            )
            for template in (setting.set_template, setting.get_template):
                assert template is None or template.endswith("!"), setting.key
            if setting.kind is Kind.ENUM:
                keys = setting.option_keys
                assert keys and len(keys) == len(set(keys)), setting.key
            if setting.modes is not None:
                assert set(setting.modes) <= set(cs.mode_windows), setting.key
            if setting.requires is not None:
                assert setting.requires[0] in cs.settings, setting.key
