"""Platform abstraction.

Each OS backend implements :class:`Platform`. The rest of sentinel talks only to
this interface, so adding or fixing OS-specific behaviour never touches the core.

An input backend delivers raw events to an ``emit(kind, data)`` callback:

* ``key``    -> {"name": str, "code": int, "action": "down"|"up"|"repeat"}
* ``button`` -> {"name": str, "code": int, "action": "down"|"up"}
* ``move``   -> {"dx": int, "dy": int}          (aggregated by the recorder)
* ``wheel``  -> {"delta": int}

Watchers deliver:

* ``process`` -> {"pid": int, "name": str, "cmd": str}
* ``device``  -> {"action": "add"|"remove", "type": str, "name": str, ...}
"""

from __future__ import annotations

import abc
import io
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .. import paths

EmitFn = Callable[[str, dict], None]


class Handle(abc.ABC):
    """A stoppable background activity (input capture or a watcher)."""

    @abc.abstractmethod
    def stop(self) -> None: ...


class NullHandle(Handle):
    def stop(self) -> None:
        pass


class Platform(abc.ABC):
    name: str = "unknown"

    def state_dir(self) -> Path:
        return paths.state_dir()

    # ---- locking -----------------------------------------------------
    @abc.abstractmethod
    def lock_screen(self) -> bool:
        """Engage the native screen lock. Returns True on apparent success."""

    @abc.abstractmethod
    def lock_secrets(self) -> bool:
        """Lock the OS secret store (keychain/keyring/wallet). Best effort."""

    # ---- capture -----------------------------------------------------
    @abc.abstractmethod
    def start_input_capture(self, emit: EmitFn) -> Handle:
        """Begin global keyboard/mouse capture, delivering to ``emit``."""

    @abc.abstractmethod
    def start_unlock_watch(self, on_failed_unlock: Callable[[], None]) -> Handle:
        """Watch for failed authentication attempts and call the callback on each."""

    def capture_webcam(self, dest: Path, device_index: int = 0) -> bool:
        """Default webcam capture via OpenCV; OSes may override."""
        return capture_webcam_opencv(dest, device_index)

    def capture_screen(self, dest: Path) -> bool:
        """Screenshot of the operator's desktop as JPEG/PNG. Best effort."""
        return False

    def active_window(self) -> str | None:
        """Title (and app) of the focused window, if the OS lets us see it."""
        return None

    def start_device_watch(self, emit: EmitFn) -> Handle:
        """Report USB / removable devices being plugged in or removed."""
        return VolumePoller(emit, removable_volumes)

    def start_process_watch(self, emit: EmitFn, uid: int | None) -> Handle:
        """Report programs started by the operator's account."""
        return ProcessWatch(emit, uid)

    def idle_seconds(self) -> float | None:
        """Seconds since the last keyboard/mouse input (guard service)."""
        return None

    def bluetooth_present(self, mac: str) -> bool | None:
        """Is this Bluetooth device in range? None = not supported here."""
        return None

    def idle_inhibited(self) -> bool:
        """Is something (a playing video…) asking the system not to go idle?"""
        return False


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------

def to_jpeg(data: bytes, quality: int = 70, max_side: int = 1920) -> bytes:
    """Shrink a screenshot for storage; returns the input if no imaging lib."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=quality, optimize=True)
        return out.getvalue()
    except Exception:
        pass
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return data
        h, w = img.shape[:2]
        scale = min(1.0, max_side / max(h, w))
        if scale < 1.0:
            img = cv2.resize(img, (int(w * scale), int(h * scale)))
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
        return buf.tobytes() if ok else data
    except Exception:
        return data


def capture_webcam_opencv(dest: Path, device_index: int = 0) -> bool:
    """Grab a single frame from the webcam and write it as JPEG.

    Returns False (without raising) if OpenCV is missing or no frame is read, so
    a headless CI or a machine without a camera degrades gracefully.
    """
    try:
        import cv2  # type: ignore
    except Exception:
        return False
    try:
        cv2.setLogLevel(0)  # silence noisy backend probing (best effort)
    except Exception:
        pass
    backends = []
    if sys.platform.startswith("linux") and hasattr(cv2, "CAP_V4L2"):
        backends.append(cv2.CAP_V4L2)  # avoids a slow/noisy GStreamer probe
    elif sys.platform == "win32" and hasattr(cv2, "CAP_DSHOW"):
        backends.append(cv2.CAP_DSHOW)  # MSMF opens slowly and sometimes black
    backends.append(None)
    for be in backends:
        cam = cv2.VideoCapture(device_index) if be is None \
            else cv2.VideoCapture(device_index, be)
        try:
            if not cam.isOpened():
                continue
            # Discard a few frames so exposure settles.
            for _ in range(4):
                cam.read()
            ok, frame = cam.read()
            if not ok or frame is None:
                continue
            ok, buf = cv2.imencode(".jpg", frame)
            if not ok:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(buf.tobytes())
            return True
        finally:
            cam.release()
    return False


# ---- processes -------------------------------------------------------------

def _list_processes(uid: int | None) -> dict[int, tuple[str, str]]:
    """pid -> (name, command line) for the operator's processes."""
    try:
        import psutil  # type: ignore
    except ImportError:
        psutil = None
    out: dict[int, tuple[str, str]] = {}
    if psutil is not None:
        me = None
        if sys.platform == "win32":
            try:
                me = psutil.Process().username()
            except Exception:
                me = None
        for p in psutil.process_iter(["pid", "name", "cmdline", "uids", "username"]):
            info = p.info
            if uid is not None and info.get("uids") is not None \
                    and info["uids"].real != uid:
                continue
            if me is not None and info.get("username") not in (None, me):
                continue
            cmd = " ".join(info.get("cmdline") or [])[:300]
            out[info["pid"]] = (info.get("name") or "?", cmd)
        return out
    if sys.platform.startswith("linux"):
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                if uid is not None and os.stat(f"/proc/{pid}").st_uid != uid:
                    continue
                name = Path(f"/proc/{pid}/comm").read_text().strip()
                cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ")
                out[int(pid)] = (name, cmd.decode(errors="replace").strip()[:300])
            except OSError:
                continue
    return out


# Background noise that every desktop spawns on its own — not intruder actions.
_PROC_NOISE = {"kworker", "sh", "bash", "zsh", "fish", "sleep", "cat", "grep", "sed",
               "awk", "dbus-daemon", "dbus-broker", "kdotool", "spectacle", "kdialog",
               "busctl", "qdbus", "qdbus6", "conhost.exe", "powershell.exe",
               "tasklist.exe", "WmiPrvSE.exe", "backgroundTaskHost.exe",
               "RuntimeBroker.exe", "SearchProtocolHost.exe", "SearchFilterHost.exe"}


class ProcessWatch(Handle):
    def __init__(self, emit: EmitFn, uid: int | None, interval: float = 2.0):
        self._emit = emit
        self._uid = uid
        self._interval = interval
        self._stop = threading.Event()
        self._known = set(_list_processes(uid))
        threading.Thread(target=self._run, name="sentinel-procs", daemon=True).start()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            now = _list_processes(self._uid)
            for pid in now.keys() - self._known:
                name, cmd = now[pid]
                if name in _PROC_NOISE:
                    continue
                try:
                    self._emit("process", {"pid": pid, "name": name, "cmd": cmd})
                except Exception:
                    pass
            self._known = set(now)

    def stop(self) -> None:
        self._stop.set()


# ---- removable volumes (Windows / macOS fallback device watch) ---------------

def removable_volumes() -> dict[str, str]:
    """mount point / drive -> label, for removable media."""
    vols: dict[str, str] = {}
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        mask = k32.GetLogicalDrives()
        for i in range(26):
            if not mask & (1 << i):
                continue
            root = f"{chr(65 + i)}:\\"
            if k32.GetDriveTypeW(root) != 2:  # DRIVE_REMOVABLE
                continue
            buf = ctypes.create_unicode_buffer(261)
            k32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0)
            vols[root] = buf.value or "USB"
    elif sys.platform == "darwin":
        try:
            for p in Path("/Volumes").iterdir():
                if p.name != "Macintosh HD" and not p.is_symlink():
                    vols[str(p)] = p.name
        except OSError:
            pass
    return vols


class VolumePoller(Handle):
    def __init__(self, emit: EmitFn, lister: Callable[[], dict[str, str]],
                 interval: float = 3.0):
        self._emit = emit
        self._lister = lister
        self._interval = interval
        self._stop = threading.Event()
        self._known = self._safe()
        threading.Thread(target=self._run, name="sentinel-volumes", daemon=True).start()

    def _safe(self) -> dict[str, str]:
        try:
            return self._lister()
        except Exception:
            return {}

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            now = self._safe()
            for k in now.keys() - self._known.keys():
                self._emit("device", {"action": "add", "type": "volume",
                                      "name": now[k], "path": k})
            for k in self._known.keys() - now.keys():
                self._emit("device", {"action": "remove", "type": "volume",
                                      "name": self._known[k], "path": k})
            self._known = now

    def stop(self) -> None:
        self._stop.set()


# ---- browsers ---------------------------------------------------------------

_BROWSER_PROCESS_NAMES = {
    "win32": ["chrome.exe", "chromium.exe", "msedge.exe", "brave.exe", "vivaldi.exe",
              "opera.exe", "firefox.exe", "librewolf.exe", "floorp.exe", "zen.exe"],
    "darwin": ["Google Chrome", "Chromium", "Microsoft Edge", "Brave Browser", "Vivaldi",
               "Opera", "firefox", "librewolf", "floorp", "zen"],
    "linux": ["chrome", "chromium", "chromium-browser", "google-chrome", "msedge",
              "microsoft-edge", "brave", "vivaldi-bin", "opera", "firefox", "firefox-bin",
              "librewolf", "floorp", "zen", "zen-bin"],
}


def _browser_pids(names: list[str], uid: int | None) -> list[int]:
    try:
        import psutil  # type: ignore
    except ImportError:
        return []
    out = []
    for p in psutil.process_iter(["pid", "name", "uids"]):
        if p.info.get("name") not in names:
            continue
        if uid is not None and p.info.get("uids") is not None \
                and p.info["uids"].real != uid:
            continue
        out.append(p.info["pid"])
    return out


def quit_browsers(timeout: float = 8.0, uid: int | None = None) -> list[str]:
    """Ask the operator's browsers to quit so their profile files can be edited.

    Polite first (SIGTERM / WM_CLOSE, so they save state), forced after
    ``timeout``. Waits until they are really gone. Returns names it stopped.
    """
    plat = sys.platform if sys.platform in _BROWSER_PROCESS_NAMES else "linux"
    names = _BROWSER_PROCESS_NAMES[plat]
    if uid is None:
        uid = paths.operator_uid()
    stopped = []
    if sys.platform == "win32":
        for n in names:
            r = subprocess.run(["taskkill", "/IM", n], capture_output=True, check=False)
            if r.returncode == 0:
                stopped.append(n)
    else:
        killer = shutil.which("pkill")
        for n in names:
            if not killer:
                break
            args = [killer, "-TERM", "-x", n]
            if uid is not None:
                args[2:2] = ["-u", str(uid)]
            if subprocess.run(args, capture_output=True, check=False).returncode == 0:
                stopped.append(n)
    if not stopped:
        return stopped
    deadline = time.time() + timeout
    while time.time() < deadline and _still_running(names, uid):
        time.sleep(0.3)
    if _still_running(names, uid):
        if sys.platform == "win32":
            for n in stopped:
                subprocess.run(["taskkill", "/IM", n, "/F"], capture_output=True,
                               check=False)
        elif shutil.which("pkill"):
            for n in stopped:
                args = ["pkill", "-KILL", "-x", n]
                if uid is not None:
                    args[2:2] = ["-u", str(uid)]
                subprocess.run(args, capture_output=True, check=False)
        time.sleep(1.0)
    time.sleep(0.5)  # let them release file locks
    return stopped


def _still_running(names: list[str], uid: int | None) -> bool:
    try:
        import psutil  # type: ignore  # noqa: F401
    except ImportError:
        if sys.platform == "win32":
            r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True,
                               text=True, check=False)
            return any(f'"{n}"'.lower() in r.stdout.lower() for n in names)
        pgrep = shutil.which("pgrep")
        if not pgrep:
            return False
        for n in names:
            args = [pgrep, "-x", n]
            if uid is not None:
                args[1:1] = ["-u", str(uid)]
            if subprocess.run(args, capture_output=True, check=False).returncode == 0:
                return True
        return False
    return bool(_browser_pids(names, uid))


def run_cmd(args: list[str], timeout: float = 10.0) -> bool:
    """Run a command, return True on exit code 0. Never raises."""
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout, check=False)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
