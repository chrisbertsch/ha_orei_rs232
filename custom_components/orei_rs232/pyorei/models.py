"""Known OREI models and the command sets they speak.

To add a model:

1. If it speaks a command set that already exists below, add an
   :class:`OreiModel` to :data:`MODELS` with its input/window counts and the
   command set built for that many inputs, e.g. ``mv_command_set(inputs=8)``.
   :class:`OreiModel` refuses counts that don't match its command set.
2. Otherwise write a new :class:`~pyorei.commands.CommandSet` (copying the
   closest existing one is a good start) and point the model at it.

Every setting the command set does not define is simply not exposed, so a
plain switcher without multiview support just leaves those settings out.
"""

from __future__ import annotations

from dataclasses import dataclass

from .commands import CommandSet, Kind, Notice, Setting, options, rx

ON_OFF = r"(?P<value>on|off)"


def _hdmi_options(count: int) -> list[tuple[int, str, str]]:
    return [(n, f"hdmi_{n}", f"HDMI {n}") for n in range(1, count + 1)]


# ---------------------------------------------------------------------------
# Command set: 4x1 multiviewer family (UHD-401MV and OEM twins)
# Source: OREI UHD-401MV user manual, "RS-232 Command" section.
# ---------------------------------------------------------------------------


def _mv_settings(inputs: int) -> dict[str, Setting]:
    """Settings of the multiviewer family, for a device with ``inputs`` inputs."""
    return {
        s.key: s
        for s in (
            Setting(
                key="power",
                kind=Kind.BOOL,
                pattern=rx(rf"power {ON_OFF}"),
                set_template="power {value}!",
                get_template="r power!",
                requires_power=False,
            ),
            # -- single screen routing ------------------------------------------
            Setting(
                key="input",
                kind=Kind.INT,
                pattern=rx(r"HDMI\s*(?P<value>\d+)"),
                set_template="s in source {value}!",
                get_template="r in source!",
                min_value=1,
                max_value=inputs,
                # Rejected by the device in PIP/PBP/triple/quad (firmware 1.10.03).
                modes=("single",),
            ),
            Setting(
                key="auto_switch",
                kind=Kind.BOOL,
                pattern=rx(rf"auto switch {ON_OFF}"),
                set_template="s auto switch {value}!",
                get_template="r auto switch!",
                modes=("single",),
            ),
            # -- multiview --------------------------------------------------------
            Setting(
                key="multiview",
                kind=Kind.ENUM,
                pattern=rx(
                    r"(?:multi-?view(?: mode)?:?\s*)?"
                    r"(?P<value>single(?: screen)?|PIP|PBP|triple(?: screen)?|quad(?: screen)?)"
                ),
                set_template="s multiview {value}!",
                get_template="r multiview!",
                options=options(
                    (1, "single", "single screen"),
                    (2, "pip", "PIP"),
                    (3, "pbp", "PBP"),
                    (4, "triple", "triple"),
                    (5, "quad", "quad"),
                ),
            ),
            Setting(
                key="window_input",
                kind=Kind.INT,
                pattern=rx(r"window\s*(?P<index>\d+)\s*select\s*HDMI\s*(?P<value>\d+)"),
                set_template="s window {index} in {value}!",
                get_template="r window {index} in!",
                # Answers one line per window of the current display mode.
                get_all_template="r window 0 in!",
                min_value=1,
                max_value=inputs,
                indexed=True,
            ),
            Setting(
                key="window_border",
                kind=Kind.BOOL,
                pattern=rx(rf"window\s*(?P<index>\d+)\s*border:?\s*{ON_OFF}"),
                set_template="s window {index} border {value}!",
                get_template="r window {index} border!",
                get_all_template="r window 0 border!",
                indexed=True,
            ),
            Setting(
                key="window_border_color",
                kind=Kind.ENUM,
                # Blank while the window's border is off ("window 1 border color:").
                pattern=rx(
                    r"window\s*(?P<index>\d+)\s*border colou?r:?\s*(?P<value>\S*)"
                ),
                set_template="s window {index} border color {value}!",
                get_template="r window {index} border color!",
                get_all_template="r window 0 border color!",
                indexed=True,
                requires=("window_border", True),
                options=options(
                    (1, "black", "BLACK"),
                    (2, "red", "RED"),
                    (3, "green", "GREEN"),
                    (4, "blue", "BLUE"),
                    (5, "yellow", "YELLOW"),
                    (6, "magenta", "MAGENTA"),
                    (7, "cyan", "CYAN"),
                    (8, "white", "WHITE"),
                    (9, "gray", "GRAY"),
                ),
            ),
            Setting(
                key="window_source_osd",
                kind=Kind.BOOL,
                pattern=rx(rf"window source osd:?\s*{ON_OFF}"),
                set_template="s window source osd {value}!",
                get_template="r window source osd!",
            ),
            Setting(
                key="pip_position",
                kind=Kind.ENUM,
                pattern=rx(r"PIP on (?P<value>.+)"),
                set_template="s PIP position {value}!",
                modes=("pip",),
                get_template="r PIP position!",
                options=options(
                    (1, "left_top", "left top"),
                    (2, "left_bottom", "left bottom"),
                    (3, "right_top", "right top"),
                    (4, "right_bottom", "right bottom"),
                    # Listed by `help!`: the window set with the set_pip_window
                    # action (rejected until one has been set).
                    (5, "custom", "user"),
                ),
            ),
            Setting(
                key="pip_size",
                kind=Kind.ENUM,
                pattern=rx(r"PIP size:?\s*(?P<value>.+)"),
                set_template="s PIP size {value}!",
                modes=("pip",),
                get_template="r PIP size!",
                options=options(
                    (1, "small", "small"),
                    (2, "middle", "middle"),
                    (3, "large", "large"),
                    (4, "custom", "user"),
                ),
            ),
            *(
                Setting(
                    key=f"{layout}_mode",
                    kind=Kind.ENUM,
                    pattern=rx(rf"{layout} mode:?\s*(?P<value>\d+)"),
                    set_template=f"s {cmd} mode {{value}}!",
                    modes=(layout,),
                    get_template=f"r {cmd} mode!",
                    options=options(
                        *((n, f"mode_{n}", str(n)) for n in range(1, count + 1))
                    ),
                )
                # `help!` on firmware 1.10.03: quad has 3 layouts, the others 2.
                for layout, cmd, count in (
                    ("pbp", "PBP", 2),
                    ("triple", "triple", 2),
                    ("quad", "quad", 3),
                )
            ),
            *(
                Setting(
                    key=f"{layout}_aspect",
                    kind=Kind.ENUM,
                    pattern=rx(rf"{layout} aspect:?\s*(?P<value>.+)"),
                    set_template=f"s {cmd} aspect {{value}}!",
                    modes=(layout,),
                    get_template=f"r {cmd} aspect!",
                    options=options(
                        (1, "full_screen", "full screen"), (2, "16_9", "16:9")
                    ),
                )
                for layout, cmd in (
                    ("pbp", "PBP"),
                    ("triple", "triple"),
                    ("quad", "quad"),
                )
            ),
            # -- audio --------------------------------------------------------------
            Setting(
                key="audio_source",
                kind=Kind.ENUM,
                pattern=rx(r"output audio:\s*(?P<value>.+)"),
                set_template="s output audio {value}!",
                get_template="r output audio!",
                options=options(
                    (0, "follow_window_1", "follow window 1"), *_hdmi_options(inputs)
                ),
            ),
            Setting(
                key="volume",
                kind=Kind.INT,
                pattern=rx(r"output audio volume:?\s*(?P<value>\d+)"),
                set_template="s output audio vol {value}!",
                get_template="r output audio vol!",
                min_value=0,
                max_value=100,
            ),
            Setting(
                key="mute",
                kind=Kind.BOOL,
                pattern=rx(rf"output audio mute:?\s*{ON_OFF}"),
                set_template="s output audio mute {value}!",
                get_template="r output audio mute!",
            ),
            # -- output / configuration (not polled, rarely change) ---------------
            Setting(
                key="output_resolution",
                kind=Kind.ENUM,
                pattern=rx(r"out(?:put)? resolution:?\s*(?P<value>.+)"),
                set_template="s output res {value}!",
                get_template="r output res!",
                options=options(
                    # Code 15 is listed by `help!` (x=1~15) but not in the manual.
                    (15, "auto", "AUTO"),
                    (1, "4096x2160p60", "4096x2160p60"),
                    (2, "4096x2160p50", "4096x2160p50"),
                    (3, "3840x2160p60", "3840x2160p60"),
                    (4, "3840x2160p50", "3840x2160p50"),
                    (5, "3840x2160p30", "3840x2160p30"),
                    (6, "3840x2160p25", "3840x2160p25"),
                    (7, "1920x1200p60_rb", "1920x1200p60 RB"),
                    (8, "1920x1080p60", "1920x1080p60"),
                    (9, "1920x1080p50", "1920x1080p50"),
                    (10, "1360x768p60", "1360x768p60"),
                    (11, "1280x800p60", "1280x800p60"),
                    (12, "1280x720p60", "1280x720p60"),
                    (13, "1280x720p50", "1280x720p50"),
                    (14, "1024x768p60", "1024x768p60"),
                ),
                poll=False,
            ),
            Setting(
                key="output_hdcp",
                kind=Kind.ENUM,
                pattern=rx(r"output HDCP:?\s*(?P<value>.+)"),
                set_template="s output hdcp {value}!",
                get_template="r output hdcp!",
                options=options(
                    (1, "hdcp_1_4", "HDCP 1.4"),
                    (2, "hdcp_2_2", "HDCP 2.2"),
                    (3, "off", "off"),
                ),
                poll=False,
            ),
            Setting(
                key="output_vka",
                kind=Kind.ENUM,
                pattern=rx(r"output VKA pattern:?\s*(?P<value>.+)"),
                set_template="s output vka {value}!",
                get_template="r output vka!",
                options=options(
                    (1, "black", "black screen"), (2, "blue", "blue screen")
                ),
                poll=False,
            ),
            Setting(
                key="output_itc",
                kind=Kind.ENUM,
                pattern=rx(r"output ITC:?\s*(?P<value>.+)"),
                set_template="s output itc {value}!",
                get_template="r output itc!",
                options=options((1, "video", "video mode"), (2, "pc", "PC mode")),
                poll=False,
            ),
            Setting(
                key="input_edid",
                kind=Kind.ENUM,
                pattern=rx(r"input EDID:?\s*(?P<value>.+)"),
                set_template="s input EDID {value}!",
                get_template="r input EDID!",
                options=options(
                    # Code 19 is listed by `help!` (x=1~19) but not in the manual.
                    (19, "auto", "AUTO"),
                    (1, "4k60_stereo", "4K2K60_444,Stereo Audio 2.0"),
                    (2, "4k60_5_1", "4K2K60_444,Dolby/DTS 5.1"),
                    (3, "4k60_7_1", "4K2K60_444,HD Audio 7.1"),
                    (4, "4k30_stereo", "4K2K30_444,Stereo Audio 2.0"),
                    (5, "4k30_5_1", "4K2K30_444,Dolby/DTS 5.1"),
                    (6, "4k30_7_1", "4K2K30_444,HD Audio 7.1"),
                    (7, "1080p_stereo", "1080P,Stereo Audio 2.0"),
                    (8, "1080p_5_1", "1080P,Dolby/DTS 5.1"),
                    (9, "1080p_7_1", "1080P,HD Audio 7.1"),
                    (10, "1920x1200_stereo", "1920x1200,Stereo Audio 2.0"),
                    (11, "1680x1050_stereo", "1680x1050,Stereo Audio 2.0"),
                    (12, "1600x1200_stereo", "1600x1200,Stereo Audio 2.0"),
                    (13, "1440x900_stereo", "1440x900,Stereo Audio 2.0"),
                    (14, "1360x768_stereo", "1360x768,Stereo Audio 2.0"),
                    (15, "1280x1024_stereo", "1280x1024,Stereo Audio 2.0"),
                    (16, "1024x768_stereo", "1024x768,Stereo Audio 2.0"),
                    (17, "720p_stereo", "720P,Stereo Audio 2.0"),
                    (18, "copy_output", "copy from HDMI out"),
                ),
                poll=False,
            ),
        )
    }


def mv_command_set(inputs: int = 4) -> CommandSet:
    """Return the multiviewer command set for a device with ``inputs`` inputs.

    The commands are the same across the family; only the input range of
    ``input``/``window_input`` and the audio source options depend on it.
    """
    return CommandSet(
        name=f"mv{inputs}1",
        settings=_mv_settings(inputs),
        actions={
            "reboot": "reboot!",
            "factory_reset": "reset!",
            "volume_up": "s output audio vol+!",
            "volume_down": "s output audio vol-!",
            # Custom PIP window, in percent of the screen (1-100).
            "set_pip_window": "s PIP {left} {top} {width} {height}!",
        },
        notices=(
            Notice("booting", rx(r"System Initializing.*")),
            Notice("ready", rx(r"Initialization Finished.*")),
        ),
        # Firmware 1.10.03 answers this to queries for settings the current
        # display mode does not have (e.g. window 2 in single screen).
        # Firmware 1.10.03 rejections seen so far: wrong display mode, custom PIP
        # selected before it was defined, border colour while borders are off.
        error_pattern=rx(
            r"(?:please check your .*command is right\??"
            r"|No PIP user parameters set.*"
            r"|The border mode of window \d+ is not turned on.*)"
        ),
        mode_key="multiview",
        mode_windows={"single": 1, "pip": 2, "pbp": 2, "triple": 3, "quad": 4},
        info={
            "model": (
                "r type!",
                rx(r"(?P<value>\d+x\d+ .*(?:Multiviewer|Switch|Matrix).*)"),
            ),
            "mcu_firmware": ("r fw version!", rx(r"MCU FW version:?\s*(?P<value>\S+)")),
            "scaler_firmware": (
                "r fw version!",
                rx(r"SCALER FW version:?\s*(?P<value>\S+)"),
            ),
        },
    )


MV41_COMMAND_SET = mv_command_set(4)


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OreiModel:
    """Static description of one OREI product."""

    key: str
    name: str
    command_set: CommandSet
    inputs: int
    windows: int = 0  # number of multiview windows (0 = no multiview)
    baudrate: int = 115200
    baudrates: tuple[int, ...] = (115200, 57600, 38400, 19200, 9600)

    def __post_init__(self) -> None:
        """Catch a model whose counts don't match its command set."""
        for key in ("input", "window_input"):
            setting = self.command_set.settings.get(key)
            if setting is not None and setting.max_value != self.inputs:
                msg = (
                    f"{self.key}: {key} allows {setting.max_value} inputs but the "
                    f"model has {self.inputs}; build the command set for "
                    f"{self.inputs} inputs"
                )
                raise ValueError(msg)
        most = max(self.command_set.mode_windows.values(), default=0)
        if self.windows > most:
            msg = (
                f"{self.key}: {self.windows} windows but no mode shows more than {most}"
            )
            raise ValueError(msg)

    def supports(self, key: str) -> bool:
        """Return True if the model exposes the given setting."""
        return key in self.command_set.settings

    def setting(self, key: str) -> Setting:
        """Return a setting definition."""
        return self.command_set.settings[key]


MODELS: dict[str, OreiModel] = {
    model.key: model
    for model in (
        OreiModel(
            key="uhd_401mv",
            name="UHD-401MV",
            command_set=MV41_COMMAND_SET,
            inputs=4,
            windows=4,
        ),
    )
}
