"""pyorei - async control of OREI HDMI switchers and multiviewers over RS-232.

This package is vendored inside the Home Assistant custom integration for
now. It has no Home Assistant imports so it can be published to PyPI as a
standalone library (a requirement for a core integration) without changes.
"""

from .commands import CommandSet, Kind, Option, Setting
from .device import OreiDevice, redact_port
from .exceptions import (
    OreiCommandRejected,
    OreiConnectionError,
    OreiError,
    OreiTimeoutError,
    OreiUnsupportedError,
)
from .models import MODELS, OreiModel, mv_command_set

__all__ = [
    "MODELS",
    "CommandSet",
    "Kind",
    "Option",
    "OreiCommandRejected",
    "OreiConnectionError",
    "OreiDevice",
    "OreiError",
    "OreiModel",
    "OreiTimeoutError",
    "OreiUnsupportedError",
    "Setting",
    "mv_command_set",
    "redact_port",
]

__version__ = "0.1.0"
