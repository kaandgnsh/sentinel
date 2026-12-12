"""Linux backend.

* Input: raw ``/dev/input/event*`` reads (needs root), decoded with the
  stdlib ``struct`` module — works under both X11 and Wayland, no pynput.
  Non-blocking, and devices plugged in later are picked up.
* Lock: ``loginctl lock-sessions`` (systemd-logind, works even as root).
* Secrets: close KWallet / lock the Secret Service, inside the user's session.
* Unlock watch: follow the journal for PAM / screen-locker / sudo auth failures.
* Screen: spectacle (KDE), grim (wlroots), gnome-screenshot, scrot / import (X11),
  run as the operator inside their session.
* Devices: ``udevadm monitor`` (USB devices + removable disks).
* Guard: idle time from evdev, idle inhibitors from logind / PowerManagement,
  Bluetooth presence via ``l2ping`` / ``bluetoothctl``.
"""

from __future__ import annotations

import errno
import glob
import os
import re
import selectors
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .. import desktop, keymap, paths
from .base import EmitFn, Handle, NullHandle, Platform, run_cmd, to_jpeg

# struct input_event { struct timeval time; __u16 type, code; __s32 value; }
_EVENT_FORMAT = "llHHi"
_EVENT_SIZE = struct.calcsize(_EVENT_FORMAT)

EV_KEY = 0x01
EV_REL = 0x02
REL_X, REL_Y = 0x00, 0x01
REL_HWHEEL, REL_WHEEL = 0x06, 0x08
_KEY_ACTION = {0: "up", 1: "down", 2: "repeat"}


class _EvdevCapture(Handle):
    def __init__(self, emit: EmitFn, rescan_s: float = 5.0):
        self._emit = emit
        self._rescan_s = rescan_s
        self._stop = threading.Event()
        self._open: dict[str, int] = {}
        self._sel = selectors.DefaultSelector()
        self._thread = threading.Thread(target=self._run, name="sentinel-evdev",
                                        daemon=True)
        self._thread.start()

    @property
    def device_count(self) -> int:
        return len(self._open)

    def _scan(self) -> None:
        for path in sorted(glob.glob("/dev/input/event*")):
            if path in self._open:
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError:
                continue  # no permission / busy — skip
            self._open[path] = fd
            self._sel.register(fd, selectors.EVENT_READ, path)

    def _drop(self, path: str) -> None:
        fd = self._open.pop(path, None)
        if fd is None:
            return
        try:
            self._sel.unregister(fd)
        except (KeyError, ValueError):
            pass
        try:
            os.close(fd)
        except OSError:
            pass

    def _run(self) -> None:
        self._scan()
        last_scan = time.monotonic()
        while not self._stop.is_set():
            if not self._open:
                if self._stop.wait(self._rescan_s):
                    break
                self._scan()
                continue
            for key, _ in self._sel.select(timeout=0.5):
                self._drain(key.fd, key.data)
            if time.monotonic() - last_scan > self._rescan_s:
                self._scan()
                last_scan = time.monotonic()

    def _drain(self, fd: int, path: str) -> None:
        while True:
            try:
                data = os.read(fd, _EVENT_SIZE * 64)
            except BlockingIOError:
                return
            except OSError as e:
                if e.errno in (errno.ENODEV, errno.EBADF, errno.EIO):
                    self._drop(path)  # device unplugged
                return
            if not data:
                return
            for off in range(0, len(data) - _EVENT_SIZE + 1, _EVENT_SIZE):
                _, _, etype, code, value = struct.unpack_from(_EVENT_FORMAT, data, off)
                self._handle(etype, code, value)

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
        for path in list(self._open):
            self._drop(path)


class _JournalWatch(Handle):
    _PATTERNS = (
        "authentication failure", "auth could not", "failed password",
        "incorrect password", "unlock failed", "gkr-pam: couldn't unlock",
        "incorrect password attempt", "conversation failed",
    )

    def __init__(self, on_failed_unlock: Callable[[], None]):
        self._cb = on_failed_unlock
        self._stop = threading.Event()
        self._last = 0.0
        try:
            self._proc = subprocess.Popen(
                ["journalctl", "-f", "-n0", "-o", "cat"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError:
            self._proc = None
            return
        threading.Thread(target=self._run, name="sentinel-journal", daemon=True).start()

    def _run(self) -> None:
        assert self._proc and self._proc.stdout
        for line in self._proc.stdout:
            if self._stop.is_set():
                break
            low = line.lower()
            # one PAM failure logs several lines: debounce to one event
            if any(p in low for p in self._PATTERNS) and time.time() - self._last > 2:
                self._last = time.time()
                try:
                    self._cb()
                except Exception:
                    pass

    def stop(self) -> None:
        self._stop.set()
        if self._proc:
            self._proc.terminate()


class _UdevWatch(Handle):
    """USB devices and removable disks, from ``udevadm monitor``."""

    def __init__(self, emit: EmitFn):
        self._emit = emit
        try:
            self._proc = subprocess.Popen(
                ["udevadm", "monitor", "--udev", "--property",
                 "--subsystem-match=usb", "--subsystem-match=block"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError:
            self._proc = None
            return
        threading.Thread(target=self._run, name="sentinel-udev", daemon=True).start()

    def _run(self) -> None:
        assert self._proc and self._proc.stdout
        block: dict[str, str] = {}
        for line in self._proc.stdout:
            line = line.strip()
            if line:
                if "=" in line:
                    k, _, v = line.partition("=")
                    block[k] = v
                continue
            self._flush(block)
            block = {}

    def _flush(self, p: dict[str, str]) -> None:
        action = p.get("ACTION")
        if action not in ("add", "remove"):
            return
        sub, devtype = p.get("SUBSYSTEM"), p.get("DEVTYPE")
        if sub == "usb" and devtype == "usb_device":
            kind = "usb"
        elif sub == "block" and devtype in ("disk", "partition") and \
                (p.get("ID_BUS") == "usb" or p.get("ID_USB_DRIVER")):
            kind = "disk" if devtype == "disk" else "partition"
        else:
            return
        name = " ".join(x for x in (
            (p.get("ID_VENDOR_FROM_DATABASE") or p.get("ID_VENDOR") or "").replace("_", " "),
            (p.get("ID_MODEL_FROM_DATABASE") or p.get("ID_MODEL") or "").replace("_", " "),
        ) if x).strip() or p.get("PRODUCT", "?")
        data = {"action": action, "type": kind, "name": name}
        for src, dst in (("ID_SERIAL_SHORT", "serial"), ("ID_FS_LABEL", "label"),
                         ("ID_FS_TYPE", "fs"), ("DEVNAME", "dev")):
            if p.get(src):
                data[dst] = p[src]
        try:
            self._emit("device", data)
        except Exception:
            pass

    def stop(self) -> None:
        if self._proc:
            self._proc.terminate()


class _IdleTracker:
    """Last-input time from evdev (shared by idle_seconds calls)."""

    def __init__(self):
        self.last = time.monotonic()
        self._cap = _EvdevCapture(self._on)

    def _on(self, kind: str, data: dict) -> None:
        self.last = time.monotonic()

    def stop(self) -> None:
        self._cap.stop()


_MAC = re.compile(r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")


class LinuxPlatform(Platform):
    name = "linux"

    def __init__(self):
        self._idle: _IdleTracker | None = None

    def lock_screen(self) -> bool:
        # logind locks all sessions on this seat; the compositor shows the lock.
        if run_cmd(["loginctl", "lock-sessions"]):
            return True
        for q in ("qdbus6", "qdbus"):
            r = desktop.run_as_user([q, "org.freedesktop.ScreenSaver", "/ScreenSaver",
                                     "org.freedesktop.ScreenSaver.Lock"])
            if r and r.returncode == 0:
                return True
        r = desktop.run_as_user(["xdg-screensaver", "lock"])
        return bool(r and r.returncode == 0)

    def lock_secrets(self) -> bool:
        ok = False
        for q in ("qdbus6", "qdbus"):
            if not desktop.which(q):
                continue
            for mod in ("kwalletd6", "kwalletd5"):
                r = desktop.run_as_user([q, f"org.kde.{mod}", f"/modules/{mod}",
                                         "org.kde.KWallet.closeAllWallets"], timeout=5)
                if r and r.returncode == 0:
                    ok = True
            break
        # GNOME keyring & co: lock every collection via the Secret Service API.
        r = desktop.run_as_user(["busctl", "--user", "call", "org.freedesktop.secrets",
                                 "/org/freedesktop/secrets", "org.freedesktop.Secret.Service",
                                 "LockService"], timeout=5)
        return ok or bool(r and r.returncode == 0)

    def start_input_capture(self, emit: EmitFn) -> Handle:
        return _EvdevCapture(emit)

    def start_unlock_watch(self, on_failed_unlock: Callable[[], None]) -> Handle:
        return _JournalWatch(on_failed_unlock)

    def start_device_watch(self, emit: EmitFn) -> Handle:
        if not desktop.which("udevadm"):
            return NullHandle()
        return _UdevWatch(emit)

    def capture_screen(self, dest: Path) -> bool:
        env = desktop.session_env()
        if not desktop.has_display(env):
            return False
        wayland = bool(env.get("WAYLAND_DISPLAY"))
        tmpdir = tempfile.mkdtemp(prefix="sentinel-scr-")
        uid = paths.operator_uid()
        if os.geteuid() == 0 and uid is not None:
            try:
                os.chown(tmpdir, uid, -1)  # the screenshot tool runs as the operator
            except OSError:
                pass
        shot = Path(tmpdir) / "s.png"
        # -i: own instance, so a Spectacle window the operator has open is not taken over
        # and closed; XDG_CONFIG_HOME: keep the operator's spectaclerc (save folder) untouched.
        tools = [["env", f"XDG_CONFIG_HOME={tmpdir}",
                  "spectacle", "-i", "-b", "-n", "-f", "-o", str(shot)]]
        if wayland:
            tools += [["grim", str(shot)]]
        tools += [["gnome-screenshot", "-f", str(shot)]]
        if env.get("DISPLAY"):
            tools += [["scrot", "-o", str(shot)], ["import", "-window", "root", str(shot)]]
        try:
            for cmd in tools:
                if not desktop.which(cmd[2] if cmd[0] == "env" else cmd[0]):
                    continue
                desktop.run_as_user(cmd, timeout=20)
                if shot.exists() and shot.stat().st_size > 0:
                    dest.write_bytes(to_jpeg(shot.read_bytes()))
                    return True
            return False
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)  # shot + Spectacle's private config

    def active_window(self) -> str | None:
        env = desktop.session_env()
        if env.get("WAYLAND_DISPLAY") and desktop.which("kdotool"):
            r = desktop.run_as_user(["kdotool", "getactivewindow", "getwindowname"],
                                    timeout=5)
        elif env.get("DISPLAY") and desktop.which("xdotool"):
            r = desktop.run_as_user(["xdotool", "getactivewindow", "getwindowname"],
                                    timeout=5)
        else:
            return None
        if r and r.returncode == 0:
            return r.stdout.strip() or None
        return None

    # ---- guard -------------------------------------------------------
    def idle_seconds(self) -> float | None:
        if self._idle is None:
            self._idle = _IdleTracker()
            if not self._idle._cap.device_count:
                time.sleep(0.2)
        return time.monotonic() - self._idle.last

    def idle_inhibited(self) -> bool:
        try:
            r = subprocess.run(
                ["busctl", "get-property", "org.freedesktop.login1",
                 "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
                 "BlockInhibited"], capture_output=True, text=True, timeout=5, check=False)
            if "idle" in r.stdout:
                return True
        except (OSError, subprocess.SubprocessError):
            pass
        # KDE: list who inhibits. The battery applet's manual "block sleep and
        # screen locking" toggle (owned by plasmashell) is a standing setting, not
        # a video playing — counting it would disable idle-arming for good.
        r = desktop.run_as_user(["busctl", "--user", "--json=short", "call",
                                 "org.kde.Solid.PowerManagement",
                                 "/org/kde/Solid/PowerManagement/PolicyAgent",
                                 "org.kde.Solid.PowerManagement.PolicyAgent",
                                 "ListInhibitions"], timeout=5)
        if r and r.returncode == 0:
            try:
                import json
                rows = json.loads(r.stdout)["data"][0]
                return any(row and row[0] != "org.kde.plasmashell" for row in rows)
            except (ValueError, KeyError, IndexError, TypeError):
                pass
        # Others (GNOME & co): the session PowerManagement API.
        r = desktop.run_as_user(["busctl", "--user", "call", "org.freedesktop.PowerManagement",
                                 "/org/freedesktop/PowerManagement/Inhibit",
                                 "org.freedesktop.PowerManagement.Inhibit", "HasInhibit"],
                                timeout=5)
        return bool(r and r.returncode == 0 and "true" in r.stdout)

    def bluetooth_present(self, mac: str) -> bool | None:
        if not _MAC.match(mac or ""):
            return None
        if desktop.which("l2ping") and os.geteuid() == 0:
            r = subprocess.run(["l2ping", "-c", "1", "-t", "4", mac], capture_output=True,
                               timeout=10, check=False)
            if r.returncode == 0:
                return True
        if desktop.which("bluetoothctl"):
            try:
                r = subprocess.run(["bluetoothctl", "info", mac], capture_output=True,
                                   text=True, timeout=8, check=False)
                if "Connected: yes" in r.stdout:
                    return True
            except (OSError, subprocess.SubprocessError):
                return None
            return False
        return None
