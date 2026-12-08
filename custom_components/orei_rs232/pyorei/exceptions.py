"""Exceptions raised by pyorei."""

from __future__ import annotations


class OreiError(Exception):
    """Base class for all pyorei errors."""


class OreiConnectionError(OreiError, ConnectionError):
    """The serial port could not be opened or the link was lost."""


class OreiTimeoutError(OreiError, TimeoutError):
    """The device did not answer a command in time."""


class OreiUnsupportedError(OreiError):
    """The configured model does not support the requested feature."""


class OreiCommandRejected(OreiError):
    """The device answered that the command is not valid (e.g. wrong mode)."""
