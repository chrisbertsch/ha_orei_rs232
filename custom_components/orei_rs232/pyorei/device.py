"""Async driver for OREI devices with an ASCII RS-232 protocol.

The transport is `serialx`, so the port can be anything serialx understands:
``/dev/ttyUSB0``, ``socket://host:port``, ``esphome://host/?port_name=...``
or, inside Home Assistant, an ``esphome-hass://`` serial proxy URL.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
import contextlib
from datetime import UTC, datetime
import logging
import re
import time
from typing import Any

import serialx

from .commands import Setting
from .exceptions import (
    OreiCommandRejected,
    OreiConnectionError,
    OreiError,
    OreiTimeoutError,
    OreiUnsupportedError,
)
from .models import OreiModel

_LOGGER = logging.getLogger(__name__)

StateCallback = Callable[[dict[str, Any] | None], None]
NoticeCallback = Callable[[str], None]
LineCallback = Callable[[str], None]

DEFAULT_TIMEOUT = 2.0
# Pause between two commands; the MCU drops bytes when flooded.
COMMAND_GAP = 0.05
# Pause after a display-mode change before reading the new mode's settings.
MODE_SETTLE = 0.3
_LINE_SPLIT = re.compile(r"[\r\n]+")
# Lines kept for diagnostics (sent and received).
HISTORY_SIZE = 50


def redact_port(port: str) -> str:
    """Strip the query string (an ESPHome URL may carry an API key)."""
    return port.split("?", 1)[0]


class OreiDevice:
    """One OREI device on one serial port."""

    def __init__(
        self,
        port: str,
        model: OreiModel,
        *,
        baudrate: int | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self._port = port
        self._model = model
        self._commands = model.command_set
        self._baudrate = baudrate or model.baudrate
        self._timeout = timeout

        self._reader: asyncio.StreamReader | None = None
        self._writer: serialx.SerialStreamWriter | None = None
        self._read_task: asyncio.Task[None] | None = None
        self._connected = False
        self._lock = asyncio.Lock()
        self._last_write = 0.0
        self._waiter: tuple[Callable[[str], bool], asyncio.Future[str]] | None = None
        self._booting_until = 0.0
        self._polling = False
        self._mode_task: asyncio.Task[None] | None = None
        self._history: deque[tuple[str, str, str]] = deque(maxlen=HISTORY_SIZE)

        self._state: dict[str, Any] = {}
        self._info: dict[str, str] = {}
        self._state_subscribers: list[StateCallback] = []
        self._notice_subscribers: list[NoticeCallback] = []
        self._line_subscribers: list[LineCallback] = []

    # -- properties ---------------------------------------------------------

    @property
    def port(self) -> str:
        """Return the port URL."""
        return self._port

    @property
    def model(self) -> OreiModel:
        """Return the model definition."""
        return self._model

    @property
    def connected(self) -> bool:
        """Return True while the serial link is open."""
        return self._connected

    @property
    def state(self) -> dict[str, Any]:
        """Return a copy of the last known state."""
        return {
            key: dict(value) if isinstance(value, dict) else value
            for key, value in self._state.items()
        }

    @property
    def info(self) -> dict[str, str]:
        """Return identification info (model string, firmware versions)."""
        return dict(self._info)

    @property
    def history(self) -> list[dict[str, str]]:
        """Return the last lines sent (``>>``) and received (``<<``), oldest first."""
        return [
            {"time": when, "direction": direction, "line": line}
            for when, direction, line in self._history
        ]

    def _record(self, direction: str, line: str) -> None:
        when = datetime.now(UTC).isoformat(timespec="milliseconds")
        self._history.append((when, direction, line))

    @property
    def power(self) -> bool | None:
        """Return the last known power state."""
        return self._state.get("power")

    @property
    def booting(self) -> bool:
        """Return True while the device is (probably) still starting up."""
        return time.monotonic() < self._booting_until

    def applicable(self, key: str, index: int | None = None) -> bool:
        """Return True if the setting exists in the current display mode."""
        setting = self._commands.settings.get(key)
        if setting is None:
            return False
        return self._commands.applicable(setting, index, self._state)

    def get(self, key: str, index: int | None = None) -> Any:
        """Return one value from the state."""
        value = self._state.get(key)
        if index is not None:
            return value.get(index) if isinstance(value, dict) else None
        return value

    # -- subscriptions ------------------------------------------------------

    def subscribe(self, callback: StateCallback) -> Callable[[], None]:
        """Call ``callback(state)`` on changes and ``callback(None)`` on disconnect."""
        return self._add(self._state_subscribers, callback)

    def subscribe_notices(self, callback: NoticeCallback) -> Callable[[], None]:
        """Call ``callback(key)`` for unsolicited notices (``booting``, ``ready``)."""
        return self._add(self._notice_subscribers, callback)

    def subscribe_lines(self, callback: LineCallback) -> Callable[[], None]:
        """Call ``callback(line)`` for every raw line received."""
        return self._add(self._line_subscribers, callback)

    @staticmethod
    def _add(target: list[Any], callback: Any) -> Callable[[], None]:
        target.append(callback)

        def remove() -> None:
            if callback in target:
                target.remove(callback)

        return remove

    # -- connection ---------------------------------------------------------

    async def connect(self) -> None:
        """Open the serial port."""
        if self._connected:
            raise OreiError("Already connected")
        try:
            self._reader, self._writer = await serialx.open_serial_connection(
                self._port, baudrate=self._baudrate
            )
        except (serialx.SerialException, OSError, ValueError) as err:
            # serialx errors (e.g. an ESPHome proxy that is still rebooting)
            # do not all subclass OSError.
            raise OreiConnectionError(str(err) or type(err).__name__) from err
        self._connected = True
        self._read_task = asyncio.create_task(self._read_loop(), name="orei-reader")
        _LOGGER.debug(
            "Connected to %s on %s", self._model.name, redact_port(self._port)
        )

    async def disconnect(self) -> None:
        """Close the serial port."""
        await self._teardown(notify=False)

    async def _teardown(self, *, notify: bool) -> None:
        was_connected = self._connected
        self._connected = False
        mode_task, self._mode_task = self._mode_task, None
        if mode_task is not None and mode_task is not asyncio.current_task():
            mode_task.cancel()
        task, self._read_task = self._read_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        writer, self._writer = self._writer, None
        self._reader = None
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
        if self._waiter is not None and not self._waiter[1].done():
            self._waiter[1].set_exception(OreiConnectionError("Disconnected"))
        if was_connected and notify:
            for callback in list(self._state_subscribers):
                callback(None)

    async def _read_loop(self) -> None:
        assert self._reader is not None
        buffer = ""
        try:
            while True:
                chunk = await self._reader.read(256)
                if not chunk:
                    raise OreiConnectionError("Serial port closed")
                buffer += chunk.decode("ascii", errors="replace")
                *lines, buffer = _LINE_SPLIT.split(buffer)
                for line in lines:
                    self._handle_line(line)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Lost connection to %s: %s", self._model.name, err)
            self._read_task = None
            asyncio.get_running_loop().create_task(self._teardown(notify=True))

    def _handle_line(self, line: str) -> None:
        line = line.strip().replace("\x00", "")
        if not line:
            return
        _LOGGER.debug("<< %s", line)
        self._record("<<", line)
        for callback in list(self._line_subscribers):
            callback(line)

        changed = False
        mode_key = self._commands.mode_key
        old_mode = self._state.get(mode_key) if mode_key else None
        for setting, index, value in self._commands.match(line):
            changed |= self._store(setting, index, value)
        if mode_key and self._state.get(mode_key) != old_mode and not self._polling:
            self._schedule_mode_refresh()

        for key, (_, pattern) in self._commands.info.items():
            if found := pattern.match(line):
                self._info[key] = found.group("value").strip()

        for notice in self._commands.notices:
            if notice.pattern.match(line):
                if notice.key == "booting":
                    self._booting_until = time.monotonic() + self._commands.boot_time
                elif notice.key == "ready":
                    self._booting_until = 0.0
                for callback in list(self._notice_subscribers):
                    callback(notice.key)

        if self._waiter is not None:
            predicate, future = self._waiter
            if not future.done():
                if predicate(line):
                    future.set_result(line)
                elif (
                    self._commands.error_pattern is not None
                    and self._commands.error_pattern.match(line)
                ):
                    future.set_exception(OreiCommandRejected(line))

        if changed:
            self._notify()

    def _store(self, setting: Setting, index: int | None, value: Any) -> bool:
        if value is None:
            return False
        if setting.indexed:
            if index is None:
                return False
            bucket = self._state.setdefault(setting.key, {})
            if bucket.get(index) == value:
                return False
            bucket[index] = value
            return True
        if self._state.get(setting.key) == value:
            return False
        self._state[setting.key] = value
        return True

    def _notify(self) -> None:
        snapshot = self.state
        for callback in list(self._state_subscribers):
            callback(snapshot)

    # -- low level I/O ------------------------------------------------------

    async def _write(self, command: str) -> None:
        if not self._connected or self._writer is None:
            raise OreiConnectionError("Not connected")
        gap = COMMAND_GAP - (time.monotonic() - self._last_write)
        if gap > 0:
            await asyncio.sleep(gap)
        _LOGGER.debug(">> %s", command)
        self._record(">>", command)
        self._writer.write((command + self._commands.terminator).encode("ascii"))
        await self._writer.drain()
        self._last_write = time.monotonic()

    async def _request(
        self,
        command: str,
        predicate: Callable[[str], bool],
        timeout: float | None = None,
    ) -> str:
        """Send ``command`` and wait for the first line matching ``predicate``."""
        async with self._lock:
            future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
            self._waiter = (predicate, future)
            try:
                await self._write(command)
                return await asyncio.wait_for(future, timeout or self._timeout)
            except TimeoutError as err:
                raise OreiTimeoutError(f"No response to {command!r}") from err
            finally:
                self._waiter = None

    def _setting(self, key: str) -> Setting:
        try:
            return self._commands.settings[key]
        except KeyError as err:
            raise OreiUnsupportedError(f"{self._model.name} has no {key!r}") from err

    @staticmethod
    def _matcher(setting: Setting, index: int | None) -> Callable[[str], bool]:
        def predicate(line: str) -> bool:
            found = setting.pattern.match(line)
            if not found:
                return False
            if setting.indexed and index is not None:
                return found.groupdict().get("index") == str(index)
            return True

        return predicate

    # -- public API ---------------------------------------------------------

    async def query(self, key: str, index: int | None = None) -> Any:
        """Ask the device for one value and return it."""
        setting = self._setting(key)
        await self._request(setting.get_command(index), self._matcher(setting, index))
        return self.get(key, index)

    async def set(self, key: str, value: Any, index: int | None = None) -> None:
        """Write one value.

        The device echoes the new value; if the echo does not arrive (some
        firmware words it differently than documented) the value is stored
        optimistically.
        """
        setting = self._setting(key)
        command = setting.set_command(value, index)
        if key == "power" and value:
            # Set before sending: the "ready" notice may arrive with the echo.
            self._booting_until = time.monotonic() + self._commands.boot_time
        try:
            await self._request(command, self._matcher(setting, index))
        except OreiTimeoutError:
            _LOGGER.debug("No echo for %r, assuming it was applied", command)
            if self._store(setting, index, setting.normalize(value)):
                self._notify()
        # Settings that depend on this one (e.g. border colour after turning
        # the border on) may have appeared: read them.
        for other in self._commands.settings.values():
            if other.requires is None or other.requires[0] != key:
                continue
            if not self._commands.applicable(other, index, self._state):
                continue
            try:
                await self.query(other.key, index if other.indexed else None)
            except OreiCommandRejected, OreiTimeoutError:
                _LOGGER.debug("No value for %s[%s]", other.key, index)

    async def action(self, name: str) -> None:
        """Run a one-shot action such as ``reboot`` or ``volume_up``."""
        try:
            command = self._commands.actions[name]
        except KeyError as err:
            raise OreiUnsupportedError(
                f"{self._model.name} has no action {name!r}"
            ) from err
        if name in ("volume_up", "volume_down") and "volume" in self._commands.settings:
            await self._request(command, self._matcher(self._setting("volume"), None))
            return
        if name in ("reboot", "factory_reset"):
            self._booting_until = time.monotonic() + self._commands.boot_time
        async with self._lock:
            await self._write(command)

    async def set_layout(
        self,
        *,
        mode: str | None = None,
        windows: dict[int, int] | None = None,
        audio: str | None = None,
        layout: str | None = None,
        aspect: str | None = None,
        borders: bool | dict[int, bool] | None = None,
        border_color: str | dict[int, str] | None = None,
        pip_position: str | None = None,
        pip_size: str | None = None,
    ) -> None:
        """Apply a whole multiview layout, sending only what changes.

        ``layout`` and ``aspect`` apply to the PBP, triple or quad mode the
        device ends up in. ``borders`` and ``border_color`` apply to every
        window of that mode, or per window when given as ``{window: value}``.
        Raises ``ValueError`` for values the mode does not have; nothing is
        sent in that case.
        """
        mode_key = self._commands.mode_key
        self._polling = True  # we read the new mode's settings ourselves
        try:
            if mode is not None:
                if mode_key is None:
                    raise OreiUnsupportedError(
                        f"{self._model.name} has no display modes"
                    )
                self._setting(mode_key).encode(mode)  # validate before sending
            target_mode = mode or (self._state.get(mode_key) if mode_key else None)
            plan = self._plan_layout(
                target_mode,
                windows=windows or {},
                audio=audio,
                layout=layout,
                aspect=aspect,
                borders=borders,
                border_color=border_color,
                pip_position=pip_position,
                pip_size=pip_size,
            )
            if mode is not None and self._state.get(mode_key) != mode:
                await self.set(mode_key, mode)
                await self.refresh_mode_settings(settle=True)
            for key, value, index in plan:
                if self.get(key, index) != self._setting(key).normalize(value):
                    await self.set(key, value, index=index)
        finally:
            self._polling = False
        self._notify()

    def _plan_layout(
        self,
        mode: str | None,
        *,
        windows: dict[int, int],
        audio: str | None,
        layout: str | None,
        aspect: str | None,
        borders: bool | dict[int, bool] | None,
        border_color: str | dict[int, str] | None,
        pip_position: str | None,
        pip_size: str | None,
    ) -> list[tuple[str, Any, int | None]]:
        """Validate a layout against the target mode and list the writes."""
        settings = self._commands.settings
        mode_key = self._commands.mode_key
        # State as it will be once the mode is set (for applicability checks).
        future = dict(self._state)
        if mode_key and mode is not None:
            future[mode_key] = mode
        count = self._commands.mode_windows.get(mode or "", self._model.windows)

        def check(key: str, index: int | None = None) -> Setting:
            if key not in settings:
                raise OreiUnsupportedError(f"{self._model.name} has no {key!r}")
            setting = settings[key]
            if not self._commands.applicable(setting, index, future):
                where = f"window {index}" if index else key.replace("_", " ")
                raise ValueError(f"{where} is not available in {mode} mode")
            return setting

        def per_window[T](value: T | dict[int, T]) -> list[tuple[int, T]]:
            if not isinstance(value, dict):
                return [(index, value) for index in range(1, count + 1)]
            for index in value:
                if not 1 <= index <= count:
                    raise ValueError(f"{mode} mode has {count} window(s), not {index}")
            return sorted(value.items())

        plan: list[tuple[str, Any, int | None]] = []
        for index, number in per_window(windows):
            check("window_input", index).encode(number)
            plan.append(("window_input", number, index))
        if audio is not None:
            check("audio_source").encode(audio)
            plan.append(("audio_source", audio, None))
        for value, suffix in ((layout, "mode"), (aspect, "aspect")):
            if value is None:
                continue
            key = f"{mode}_{suffix}"
            if mode is None or key not in settings:
                with_it = sorted(
                    m
                    for m in self._commands.mode_windows
                    if f"{m}_{suffix}" in settings
                )
                raise ValueError(
                    f"{suffix} only applies to these modes: {', '.join(with_it)}"
                )
            check(key).encode(value)
            plan.append((key, value, None))
        for key, value in (("pip_position", pip_position), ("pip_size", pip_size)):
            if value is not None:
                check(key).encode(value)
                plan.append((key, value, None))
        if borders is not None:
            for index, on in per_window(borders):
                check("window_border", index)
                plan.append(("window_border", on, index))
                future["window_border"] = {**future.get("window_border", {}), index: on}
        if border_color is not None:
            for index, color in per_window(border_color):
                check("window_border_color", index).encode(color)
                plan.append(("window_border_color", color, index))
        return plan

    def layout_snapshot(self) -> dict[str, Any]:
        """Return the current layout as keyword arguments for ``set_layout``.

        Only values that are known and exist in the current display mode are
        included. Border colours are included only for windows whose border
        is on (the device reports none otherwise).
        """
        settings = self._commands.settings
        mode_key = self._commands.mode_key
        mode = self._state.get(mode_key) if mode_key else None
        snapshot: dict[str, Any] = {}
        if mode is not None:
            snapshot["mode"] = mode

        def known(key: str, index: int | None = None) -> Any:
            if key not in settings or not self.applicable(key, index):
                return None
            return self.get(key, index)

        def per_window(key: str) -> dict[int, Any]:
            values = {
                index: known(key, index) for index in range(1, self._model.windows + 1)
            }
            return {
                index: value for index, value in values.items() if value is not None
            }

        if windows := per_window("window_input"):
            snapshot["windows"] = windows
        for name, key in (
            ("audio", "audio_source"),
            ("layout", f"{mode}_mode"),
            ("aspect", f"{mode}_aspect"),
            ("pip_position", "pip_position"),
            ("pip_size", "pip_size"),
        ):
            if (value := known(key)) is not None:
                snapshot[name] = value
        if borders := per_window("window_border"):
            snapshot["borders"] = borders
        colors = {
            index: color
            for index, color in per_window("window_border_color").items()
            if borders.get(index)
        }
        if colors:
            snapshot["border_color"] = colors
        return snapshot

    async def swap_windows(self, first: int = 1, second: int = 2) -> None:
        """Exchange the inputs shown in two multiview windows.

        Both windows are read first, so a change made with the remote since
        the last poll is not undone. Raises ``ValueError`` if either window
        does not exist in the current display mode.
        """
        if first == second:
            raise ValueError("Choose two different windows")
        for index in (first, second):
            if not self.applicable("window_input", index):
                mode = self._state.get(self._commands.mode_key or "")
                raise ValueError(f"window {index} is not available in {mode} mode")
        a = await self.query("window_input", first)
        b = await self.query("window_input", second)
        if a is None or b is None:
            raise OreiError("The device did not report the window inputs")
        if a == b:
            return
        await self.set("window_input", b, index=first)
        await self.set("window_input", a, index=second)

    async def set_pip_window(
        self, left: int, top: int, width: int, height: int
    ) -> None:
        """Define the custom PIP window (percent of the screen) and select it."""
        template = self._commands.actions.get("set_pip_window")
        if template is None:
            raise OreiUnsupportedError(f"{self._model.name} has no custom PIP window")
        for name, value in (
            ("left", left),
            ("top", top),
            ("width", width),
            ("height", height),
        ):
            if not 1 <= value <= 100:
                raise ValueError(f"{name} must be between 1 and 100")
        if left + width > 101 or top + height > 101:
            raise ValueError("The PIP window must fit on the screen")
        lines = await self.send_raw(
            template.format(left=left, top=top, width=width, height=height), listen=0.5
        )
        self._raise_if_rejected(lines)
        for key in ("pip_position", "pip_size"):
            if key in self._commands.settings:
                await self._query_setting(self._commands.settings[key])
        self._notify()

    def _raise_if_rejected(self, lines: list[str]) -> None:
        pattern = self._commands.error_pattern
        for line in lines:
            if pattern is not None and pattern.match(line):
                raise OreiCommandRejected(line)

    async def send_raw(self, command: str, listen: float = 1.0) -> list[str]:
        """Send an arbitrary command and return the lines received for ``listen`` s."""
        lines: list[str] = []
        unsubscribe = self.subscribe_lines(lines.append)
        try:
            async with self._lock:
                await self._write(command)
                await asyncio.sleep(listen)
        finally:
            unsubscribe()
        return lines

    def _schedule_mode_refresh(self) -> None:
        """Read the settings of a newly selected display mode."""
        if self._mode_task is not None and not self._mode_task.done():
            self._mode_task.cancel()
        self._mode_task = asyncio.get_running_loop().create_task(
            self.refresh_mode_settings(), name="orei-mode-refresh"
        )

    async def refresh_mode_settings(self, *, settle: bool = True) -> None:
        """Query every mode-dependent setting that exists in the current mode.

        Runs automatically when the display mode changes, whether the change
        came from Home Assistant, a poll, or a line the device sent itself.
        """
        if settle:
            await asyncio.sleep(MODE_SETTLE)
        for setting in self._commands.settings.values():
            if setting.get_template is None:
                continue
            if setting.modes is None and not setting.indexed:
                continue
            if not self._connected:
                return
            await self._query_setting(setting)

    async def refresh(self, *, full: bool = False) -> dict[str, Any]:
        """Poll the device.

        The power query must succeed (it raises otherwise); other queries are
        best-effort. While the device is off or booting only power is read.
        ``full`` also reads settings that are not polled routinely.
        """
        self._polling = True
        try:
            return await self._refresh(full)
        finally:
            self._polling = False

    async def _refresh(self, full: bool) -> dict[str, Any]:
        await self.query("power")
        if not self.power or self.booting:
            return self.state

        if full or not self._info:
            await self._refresh_info()

        settings = list(self._commands.settings.values())
        # Read the display mode first: it decides which settings exist.
        mode_key = self._commands.mode_key
        settings.sort(key=lambda setting: setting.key != mode_key)

        for setting in settings:
            if setting.key == "power" or setting.get_template is None:
                continue
            if not (full or setting.poll):
                continue
            await self._query_setting(setting)
        return self.state

    async def _query_setting(self, setting: Setting) -> None:
        """Read a setting (all applicable indexes), best effort."""
        if setting.indexed:
            indexes: list[int | None] = [
                index
                for index in range(1, self._model.windows + 1)
                if self._commands.applicable(setting, index, self._state)
            ]
        else:
            indexes = (
                [None] if self._commands.applicable(setting, None, self._state) else []
            )
        if not indexes:
            return
        if setting.get_all_template and len(indexes) > 1:
            # One command; wait until the line for the last window arrives.
            try:
                await self._request(
                    setting.get_all_template, self._matcher(setting, indexes[-1])
                )
                return
            except OreiCommandRejected, OreiTimeoutError:
                _LOGGER.debug("Bulk query for %s failed, asking per index", setting.key)
        for index in indexes:
            try:
                await self.query(setting.key, index)
            except OreiCommandRejected:
                _LOGGER.debug("%s[%s] rejected in this mode", setting.key, index)
            except OreiTimeoutError:
                _LOGGER.debug("No answer for %s[%s]", setting.key, index)

    async def _refresh_info(self) -> None:
        sent: set[str] = set()
        for command, pattern in self._commands.info.values():
            if command in sent:
                continue
            sent.add(command)
            try:
                await self._request(command, pattern.match)
                # Multi-line answers (firmware) arrive right after the first.
                await asyncio.sleep(0.2)
            except OreiTimeoutError, OreiCommandRejected:
                _LOGGER.debug("No answer for %r", command)

    # -- convenience wrappers -----------------------------------------------

    async def turn_on(self) -> None:
        """Power the device on."""
        await self.set("power", True)

    async def turn_off(self) -> None:
        """Power the device off."""
        await self.set("power", False)

    async def select_input(self, number: int) -> None:
        """Route an input to the output (single screen mode)."""
        await self.set("input", number)

    async def set_window_input(self, window: int, number: int) -> None:
        """Assign an input to a multiview window."""
        await self.set("window_input", number, index=window)

    async def set_volume(self, level: int) -> None:
        """Set the output volume (0-100)."""
        await self.set("volume", level)

    async def set_mute(self, muted: bool) -> None:
        """Mute or unmute the output."""
        await self.set("mute", muted)
