"""Elevation checks.

Arming and disarming must run with administrator/root rights so that the
recording daemon is owned by an account an ordinary user cannot kill. These
helpers only *check* privilege; they never attempt to escalate silently.
"""

from __future__ import annotations

import ctypes
import os
import sys


class NotElevatedError(RuntimeError):
    """Raised when an operation needs admin/root and the process lacks it."""


def is_elevated() -> bool:
    """True if the current process has admin (Windows) / root (POSIX) rights."""
    if sys.platform == "win32":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except Exception:
            return False
    try:
        return os.geteuid() == 0
    except AttributeError:  # pragma: no cover - non-POSIX without win32
        return False


def elevation_hint() -> str:
    """Human-readable instruction for re-running elevated on this OS."""
    if sys.platform == "win32":
        return "Run this command from an Administrator PowerShell/Command Prompt."
    return "Re-run with elevated rights, e.g. `sudo sentinel ...`."


def require_elevated() -> None:
    if not is_elevated():
        raise NotElevatedError(elevation_hint())
