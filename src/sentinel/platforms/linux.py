"""Linux backend.

* Input: raw ``/dev/input/event*`` reads (needs root), decoded with the
  stdlib ``struct`` module — works under both X11 and Wayland, no pynput.
* Lock: ``loginctl lock-sessions`` (systemd-logind, works even as root).
* Secrets: close KWallet; best-effort GNOME keyring lock.
* Unlock watch: follow the journal for PAM / screen-locker auth failures.
"""

from __future__ import annotations

import glob
import selectors
import struct
import threading
from collections.abc import Callable

from .. import keymap
from .base import EmitFn, Handle, Platform, run_cmd

# struct input_event { struct timeval time; __u16 type, code; __s32 value; }
_EVENT_FORMAT = "llHHi"
_EVENT_SIZE = struct.calcsize(_EVENT_FORMAT)

EV_KEY = 0x01
EV_REL = 0x02
REL_X, REL_Y = 0x00, 0x01
REL_HWHEEL, REL_WHEEL = 0x06, 0x08
_KEY_ACTION = {0: "up", 1: "down", 2: "repeat"}


class _EvdevCapture(Handle):
    def __init__(self, emit: EmitFn):
        self._emit = emit
        self._stop = threading.Event()
        self._fds: list = []
        self._thread = threading.Thread(target=self._run, name="sentinel-evdev",
                                        daemon=True)
        self._thread.start()

    def _open_devices(self, selector: selectors.BaseSelector) -> None:
        for path in sorted(glob.glob("/dev/input/event*")):
            try:
                fd = open(path, "rb", buffering=0)
            except OSError:
                continue  # no permission / busy — skip
            self._fds.append(fd)
            selector.register(fd, selectors.EVENT_READ)

    def _run(self) -> None:
        selector = selectors.DefaultSelector()
        self._open_devices(selector)
        if not self._fds:
            return
        while not self._stop.is_set():
            for key, _ in selector.select(timeout=0.5):
                self._drain(key.fileobj)

    def _drain(self, fd) -> None:
        try:
            data = fd.read(_EVENT_SIZE)
        except OSError:
            return
        while data and len(data) == _EVENT_SIZE:
            _, _, etype, code, value = struct.unpack(_EVENT_FORMAT, data)
            self._handle(etype, code, value)
            try:
                data = fd.read(_EVENT_SIZE)
            except OSError:
                return

    def _handle(self, etype: int, code: int, value: int) -> None:
        if etype == EV_KEY:
            if keymap.is_button(code):
                if value in (0, 1):
                    self._emit("button", {"name": keymap.button_name(code),
                                          "code": code,
                                          "action": _KEY_ACTION[value]})
            else:
                action = _KEY_ACTION.get(value)
                if action:
                    self._emit("key", {"name": keymap.key_name(code),
                                       "code": code, "action": action})
        elif etype == EV_REL:
            if code == REL_X:
                self._emit("move", {"dx": value, "dy": 0})
            elif code == REL_Y:
                self._emit("move", {"dx": 0, "dy": value})
            elif code in (REL_WHEEL, REL_HWHEEL):
                self._emit("wheel", {"delta": value})

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2.0)
        for fd in self._fds:
            try:
                fd.close()
            except OSError:
                pass


class _JournalWatch(Handle):
    _PATTERNS = (
        "authentication failure", "auth could not", "failed password",
        "kcheckpass", "incorrect password", "unlock failed",
        "gkr-pam: couldn't unlock",
    )

    def __init__(self, on_failed_unlock: Callable[[], None]):
        import subprocess
        self._cb = on_failed_unlock
        self._stop = threading.Event()
        try:
            self._proc = subprocess.Popen(
                ["journalctl", "-f", "-n0", "-o", "cat"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError:
            self._proc = None
            return
        self._thread = threading.Thread(target=self._run, name="sentinel-journal",
                                        daemon=True)
        self._thread.start()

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


class LinuxPlatform(Platform):
    name = "linux"

    def lock_screen(self) -> bool:
        # logind locks all sessions on this seat; the compositor shows the lock.
        if run_cmd(["loginctl", "lock-sessions"]):
            return True
        for q in ("qdbus6", "qdbus"):
            if run_cmd([q, "org.freedesktop.ScreenSaver", "/ScreenSaver",
                        "org.freedesktop.ScreenSaver.Lock"]):
                return True
        return run_cmd(["xdg-screensaver", "lock"])

    def lock_secrets(self) -> bool:
        ok = False
        for q in ("qdbus6", "qdbus"):
            for mod in ("kwalletd6", "kwalletd5"):
                if run_cmd([q, f"org.kde.{mod}", f"/modules/{mod}",
                            "org.kde.KWallet.closeAllWallets"]):
                    ok = True
        # GNOME keyring: relock the login collection via the Secret Service API.
        if run_cmd(["busctl", "--user", "call", "org.freedesktop.secrets",
                    "/org/freedesktop/secrets", "org.freedesktop.Secret.Service",
                    "LockService"]):
            ok = True
        return ok

    def start_input_capture(self, emit: EmitFn) -> Handle:
        return _EvdevCapture(emit)

    def start_unlock_watch(self, on_failed_unlock: Callable[[], None]) -> Handle:
        return _JournalWatch(on_failed_unlock)
