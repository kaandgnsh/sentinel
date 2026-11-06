"""Windows backend.

* Input: pynput (SetWindowsHookEx under the hood).
* Lock: ``rundll32 user32.dll,LockWorkStation``.
* Secrets: Windows has no single user keychain to lock; browser cookie clearing
  (handled by the engine) is the effective protection here, so this is a no-op.
* Unlock watch: poll the Security event log for event 4625 (failed logon).
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from .base import EmitFn, Handle, Platform, run_cmd


class _FailedLogonWatch(Handle):
    """Poll the Security log for new 4625 (failed logon) events."""

    _PS = (
        "$e = Get-WinEvent -FilterHashtable @{LogName='Security';Id=4625} "
        "-MaxEvents 1 -ErrorAction SilentlyContinue; "
        "if ($e) { $e.TimeCreated.ToFileTimeUtc() }"
    )

    def __init__(self, on_failed_unlock: Callable[[], None], interval: float = 3.0):
        self._cb = on_failed_unlock
        self._interval = interval
        self._stop = threading.Event()
        self._last = self._query_latest()
        self._thread = threading.Thread(target=self._run, name="sentinel-winlog",
                                        daemon=True)
        self._thread.start()

    def _query_latest(self) -> int | None:
        import subprocess
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", self._PS],
                capture_output=True, text=True, timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        out = r.stdout.strip()
        return int(out) if out.isdigit() else None

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            latest = self._query_latest()
            if latest is not None and (self._last is None or latest > self._last):
                self._last = latest
                try:
                    self._cb()
                except Exception:
                    pass

    def stop(self) -> None:
        self._stop.set()


class WindowsPlatform(Platform):
    name = "win32"

    def lock_screen(self) -> bool:
        return run_cmd(["rundll32.exe", "user32.dll,LockWorkStation"])

    def lock_secrets(self) -> bool:
        return False  # no single keychain; cookie clearing covers this on Windows

    def start_input_capture(self, emit: EmitFn) -> Handle:
        from ._pynput_capture import PynputCapture
        return PynputCapture(emit)

    def start_unlock_watch(self, on_failed_unlock: Callable[[], None]) -> Handle:
        return _FailedLogonWatch(on_failed_unlock)
