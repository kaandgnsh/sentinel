"""Platform abstraction.

Each OS backend implements :class:`Platform`. The rest of sentinel talks only to
this interface, so adding or fixing OS-specific behaviour never touches the core.

An input backend delivers raw events to an ``emit(kind, data)`` callback:

* ``key``    -> {"name": str, "code": int, "action": "down"|"up"|"repeat"}
* ``button`` -> {"name": str, "code": int, "action": "down"|"up"}
* ``move``   -> {"dx": int, "dy": int}          (aggregated by the recorder)
* ``wheel``  -> {"delta": int}
"""

from __future__ import annotations

import abc
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from .. import paths

EmitFn = Callable[[str, dict], None]


class Handle(abc.ABC):
    """A stoppable background activity (input capture or unlock watch)."""

    @abc.abstractmethod
    def stop(self) -> None: ...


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
        """Watch for failed unlock attempts and call the callback on each."""

    def capture_webcam(self, dest: Path, device_index: int = 0) -> bool:
        """Default webcam capture via OpenCV; OSes may override."""
        return capture_webcam_opencv(dest, device_index)


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------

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
    # Prefer V4L2 on Linux to avoid a slow/noisy GStreamer probe.
    if sys.platform.startswith("linux") and hasattr(cv2, "CAP_V4L2"):
        cam = cv2.VideoCapture(device_index, cv2.CAP_V4L2)
        if not cam.isOpened():
            cam.release()
            cam = cv2.VideoCapture(device_index)
    else:
        cam = cv2.VideoCapture(device_index)
    try:
        if not cam.isOpened():
            return False
        # Discard a couple of frames so exposure settles.
        for _ in range(3):
            cam.read()
        ok, frame = cam.read()
        if not ok or frame is None:
            return False
        ok, buf = cv2.imencode(".jpg", frame)
        if not ok:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(buf.tobytes())
        return True
    finally:
        cam.release()


_BROWSER_PROCESS_NAMES = {
    "win32": ["chrome.exe", "chromium.exe", "msedge.exe", "brave.exe", "firefox.exe"],
    "darwin": ["Google Chrome", "Chromium", "Microsoft Edge", "Brave Browser", "firefox"],
    "linux": ["chrome", "chromium", "chromium-browser", "google-chrome",
              "microsoft-edge", "brave", "firefox"],
}


def quit_browsers(timeout: float = 5.0) -> list[str]:
    """Ask running browsers to quit so their cookie DBs can be edited.

    Returns the list of process names it tried to stop. Best effort.
    """
    plat = sys.platform if sys.platform in _BROWSER_PROCESS_NAMES else "linux"
    names = _BROWSER_PROCESS_NAMES[plat]
    tried = []
    if sys.platform == "win32":
        for n in names:
            tried.append(n)
            subprocess.run(["taskkill", "/IM", n, "/F"],
                           capture_output=True, check=False)
    else:
        killer = shutil.which("pkill")
        for n in names:
            tried.append(n)
            if killer:
                subprocess.run([killer, "-x", n], capture_output=True, check=False)
    return tried


def run_cmd(args: list[str], timeout: float = 10.0) -> bool:
    """Run a command, return True on exit code 0. Never raises."""
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout, check=False)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
