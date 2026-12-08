"""Model-agnostic description of an OREI ASCII command set.

OREI switchers, matrices and multiviewers are controlled with short ASCII
commands. The exact wording differs between product families, so instead of
hard-coding commands in the driver, every controllable value is described
declaratively by a :class:`Setting`:

* how to write it (``set_template``),
* how to query it (``get_template``),
* how to recognise and decode the device's answer (``pattern`` + ``kind``).

A :class:`CommandSet` is a collection of settings plus a few one-shot
actions (reboot, volume step, ...). Supporting a new OREI model is usually a
matter of writing a new ``CommandSet`` (or reusing one) and registering an
:class:`~pyorei.models.OreiModel` that points to it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
import re
from typing import Any


class Kind(StrEnum):
    """How a setting's value is encoded."""

    BOOL = "bool"  # on/off, encoded as 1/0
    INT = "int"  # plain integer (volume, input number, ...)
    ENUM = "enum"  # one of a fixed set of options


def _normalize(text: str) -> str:
    """Lower-case and strip everything but letters and digits."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


@dataclass(frozen=True, slots=True)
class Option:
    """One choice of an enum setting.

    ``code`` is the number sent to the device, ``key`` a stable snake_case
    identifier (used for translations in Home Assistant) and ``label`` the
    text the device uses for this choice in its responses. A ``code`` of
    ``None`` marks a value the device reports but cannot be set over RS-232
    (for example ``AUTO`` chosen in the OSD menu).
    """

    code: int | None
    key: str
    label: str


@dataclass(frozen=True, slots=True)
class Setting:
    """A readable and/or writable value on the device."""

    key: str
    kind: Kind
    pattern: re.Pattern[str]
    set_template: str | None = None
    get_template: str | None = None
    options: tuple[Option, ...] = ()
    min_value: int | None = None
    max_value: int | None = None
    # For indexed settings (e.g. one source per multiview window) the
    # templates contain ``{index}`` and the pattern an ``index`` group.
    indexed: bool = False
    # Optional query that returns every index at once (one line per index).
    get_all_template: str | None = None
    # True when the device only reports the value while it is powered on.
    requires_power: bool = True
    # Query the value on every poll (False: only on connect / after boot).
    poll: bool = True
    # Display modes (values of the command set's ``mode_key`` setting) in
    # which the setting exists. ``None``: always.
    modes: tuple[str, ...] | None = None
    # Only exists while another setting (same index) has a given value, e.g.
    # a border colour needs the border on: ("window_border", True).
    requires: tuple[str, Any] | None = None

    # -- encoding -----------------------------------------------------------

    def encode(self, value: Any) -> int:
        """Convert a Python value to the number the device expects."""
        if self.kind is Kind.BOOL:
            return 1 if value else 0
        if self.kind is Kind.ENUM:
            if isinstance(value, str):
                for option in self.options:
                    if option.key == value:
                        if option.code is None:
                            raise ValueError(
                                f"{value!r} can only be selected on the device itself"
                            )
                        return option.code
                raise ValueError(f"{value!r} is not a valid option for {self.key}")
            if value is not None and any(
                option.code == value for option in self.options
            ):
                return int(value)
            raise ValueError(f"{value!r} is not a valid option for {self.key}")
        number = int(value)
        if self.min_value is not None and number < self.min_value:
            raise ValueError(f"{self.key} must be >= {self.min_value}")
        if self.max_value is not None and number > self.max_value:
            raise ValueError(f"{self.key} must be <= {self.max_value}")
        return number

    def normalize(self, value: Any) -> Any:
        """Convert a value given to ``set`` into the form stored in the state."""
        code = self.encode(value)
        if self.kind is Kind.BOOL:
            return bool(code)
        if self.kind is Kind.ENUM:
            return next(o.key for o in self.options if o.code == code)
        return code

    def decode(self, raw: str) -> Any:
        """Convert the captured response text to a Python value.

        Returns ``None`` when the text cannot be interpreted.
        """
        raw = raw.strip()
        if self.kind is Kind.BOOL:
            norm = _normalize(raw)
            if norm in ("on", "1", "enable", "enabled"):
                return True
            if norm in ("off", "0", "disable", "disabled"):
                return False
            return None
        if self.kind is Kind.INT:
            match = re.search(r"-?\d+", raw)
            return int(match.group()) if match else None
        return self._decode_option(raw)

    def _decode_option(self, raw: str) -> str | None:
        norm = _normalize(raw)
        for option in self.options:
            if _normalize(option.label) == norm:
                return option.key
        # Firmware wording varies slightly; fall back to the longest label
        # that is contained in the response.
        best: Option | None = None
        for option in self.options:
            label = _normalize(option.label)
            if (
                label
                and label in norm
                and (best is None or len(label) > len(_normalize(best.label)))
            ):
                best = option
        return best.key if best else None

    @property
    def option_keys(self) -> list[str]:
        """Return the option keys of an enum setting."""
        return [option.key for option in self.options]

    def set_command(self, value: Any, index: int | None = None) -> str:
        """Build the command that writes ``value``."""
        if self.set_template is None:
            raise ValueError(f"{self.key} is read-only")
        return self.set_template.format(value=self.encode(value), index=index)

    def get_command(self, index: int | None = None) -> str:
        """Build the command that queries the value."""
        if self.get_template is None:
            raise ValueError(f"{self.key} cannot be queried")
        return self.get_template.format(index=index)


@dataclass(frozen=True, slots=True)
class Notice:
    """An unsolicited line with a special meaning (boot banner, ...)."""

    key: str
    pattern: re.Pattern[str]


@dataclass(frozen=True, slots=True)
class CommandSet:
    """All commands understood by one OREI product family."""

    name: str
    settings: Mapping[str, Setting]
    # One-shot actions: name -> raw command.
    actions: Mapping[str, str] = field(default_factory=dict)
    # Lines that are not values but tell us something (e.g. boot finished).
    notices: Sequence[Notice] = ()
    # Read-only identification queries: key -> (command, pattern).
    info: Mapping[str, tuple[str, re.Pattern[str]]] = field(default_factory=dict)
    # Bytes appended to every command (the ``!`` is part of the templates).
    terminator: str = ""
    # Seconds to wait after power-on before the scaler answers queries.
    boot_time: float = 8.0
    # A line meaning "command not valid right now" (answers the pending request).
    error_pattern: re.Pattern[str] | None = None
    # Setting that holds the display mode, and how many windows each mode
    # uses; indexed settings above that count are not applicable.
    mode_key: str | None = None
    mode_windows: Mapping[str, int] = field(default_factory=dict)

    def applicable(
        self, setting: Setting, index: int | None, state: Mapping[str, Any]
    ) -> bool:
        """Return True if the setting exists in the device's current mode.

        Unknown mode (not read yet) counts as applicable.
        """
        if setting.requires is not None:
            key, wanted = setting.requires
            current = state.get(key)
            if setting.indexed and isinstance(current, Mapping):
                current = current.get(index)
            if current is not None and current != wanted:
                return False
        if self.mode_key is None:
            return True
        mode = state.get(self.mode_key)
        if mode is None:
            return True
        if setting.modes is not None and mode not in setting.modes:
            return False
        if setting.indexed and index is not None and mode in self.mode_windows:
            return index <= self.mode_windows[mode]
        return True

    def match(self, line: str) -> list[tuple[Setting, int | None, Any]]:
        """Return every (setting, index, value) the line describes."""
        results: list[tuple[Setting, int | None, Any]] = []
        for setting in self.settings.values():
            found = setting.pattern.match(line)
            if not found:
                continue
            value = setting.decode(found.group("value"))
            index = (
                int(found.group("index"))
                if setting.indexed and found.groupdict().get("index")
                else None
            )
            results.append((setting, index, value))
        return results


def rx(pattern: str) -> re.Pattern[str]:
    """Compile a case-insensitive, full-line response pattern."""
    return re.compile(rf"^\s*{pattern}\s*$", re.IGNORECASE)


def options(*items: tuple[int | None, str, str]) -> tuple[Option, ...]:
    """Build an option tuple from ``(code, key, label)`` triples."""
    return tuple(Option(code, key, label) for code, key, label in items)
