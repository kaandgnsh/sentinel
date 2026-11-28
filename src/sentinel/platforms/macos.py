"""macOS backend.

* Input: pynput (requires Input Monitoring permission for the running terminal).
* Lock: suspend the session via CGSession, then sleep the display.
* Secrets: ``security lock-keychain`` on the login keychain.
* Unlock watch: follow the unified log for authentication-failure messages.
* Screen: ``screencapture -x`` (needs Screen Recording permission).
* Active window: frontmost app via System Events (Automation permission).
* Devices: new volumes under /Volumes. Guard: HIDIdleTime from ``ioreg``.
"""

from __future__ import annotations

import re
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from .. import desktop, paths
from .base import EmitFn, Handle, Platform, run_cmd, to_jpeg

_CGSESSION = ("/System/Library/CoreServices/Menu Extras/User.menu/"
              "Contents/Resources/CGSession")


class _LogStreamWatch(Handle):
    _PATTERNS = ("authentication failed", "incorrect password",
                 "failed to authenticate", "screensaver did fail unlock")

    def __init__(self, on_failed_unlock: Callable[[], None]):
        import subprocess
        self._cb = on_failed_unlock
        self._stop = threading.Event()
        try:
            self._proc = subprocess.Popen(
                ["log", "stream", "--style", "compact", "--predicate",
                 'eventMessage CONTAINS[c] "authentic"'],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError:
            self._proc = None
            return
        threading.Thread(target=self._run, name="sentinel-logstream",
                         daemon=True).start()

    def _run(self) -> None:
        assert self._proc and self._proc.stdout
        for line in self._proc.stdout:
            if self._stop.is_set():
                break
            low = line.lower()
            if any(p in low for p in self._PATTERNS):
                try:
                    self._cb()
                except Exception:
                    pass

    def stop(self) -> None:
        self._stop.set()
        if self._proc:
            self._proc.terminate()


class MacOSPlatform(Platform):
    name = "darwin"

    def lock_screen(self) -> bool:
        ok = run_cmd([_CGSESSION, "-suspend"])
        run_cmd(["pmset", "displaysleepnow"])
        return ok

    def lock_secrets(self) -> bool:
        login_kc = str(paths.real_user_home() / "Library" / "Keychains" / "login.keychain-db")
        if run_cmd(["security", "lock-keychain", login_kc]):
            return True
        return run_cmd(["security", "lock-keychain"])

    def start_input_capture(self, emit: EmitFn) -> Handle:
        from ._pynput_capture import PynputCapture
        return PynputCapture(emit)

    def start_unlock_watch(self, on_failed_unlock: Callable[[], None]) -> Handle:
        return _LogStreamWatch(on_failed_unlock)

    def capture_screen(self, dest: Path) -> bool:
        tmp = dest.with_suffix(".png")
        if not run_cmd(["screencapture", "-x", "-t", "png", str(tmp)], timeout=20):
            return False
        try:
            dest.write_bytes(to_jpeg(tmp.read_bytes()))
            tmp.unlink()
            return True
        except OSError:
            return False

    def active_window(self) -> str | None:
        r = desktop.run_as_user(["osascript", "-e",
                                 'tell application "System Events" to get name of '
                                 'first application process whose frontmost is true'],
                                timeout=5)
        return r.stdout.strip() or None if r and r.returncode == 0 else None

    def idle_seconds(self) -> float | None:
        try:
            out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"],
                                 capture_output=True, text=True, timeout=5,
                                 check=False).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.search(r'"HIDIdleTime" = (\d+)', out)
        return int(m.group(1)) / 1e9 if m else None

    def idle_inhibited(self) -> bool:
        try:
            out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True,
                                 text=True, timeout=5, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        m = re.search(r"PreventUserIdleDisplaySleep\s+(\d+)", out)
        return bool(m and int(m.group(1)) > 0)
