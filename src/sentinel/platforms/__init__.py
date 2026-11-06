"""Platform backend selection."""

from __future__ import annotations

import sys

from .base import Platform


def get_platform() -> Platform:
    """Return the backend for the running OS."""
    if sys.platform == "win32":
        from .windows import WindowsPlatform
        return WindowsPlatform()
    if sys.platform == "darwin":
        from .macos import MacOSPlatform
        return MacOSPlatform()
    from .linux import LinuxPlatform
    return LinuxPlatform()


def platform_class_for(plat: str) -> type[Platform]:
    """Return the backend *class* for a ``sys.platform`` string (for tests)."""
    if plat == "win32":
        from .windows import WindowsPlatform
        return WindowsPlatform
    if plat == "darwin":
        from .macos import MacOSPlatform
        return MacOSPlatform
    from .linux import LinuxPlatform
    return LinuxPlatform


__all__ = ["Platform", "get_platform", "platform_class_for"]
