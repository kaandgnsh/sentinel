"""Windows backend.

* Input: pynput (SetWindowsHookEx under the hood).
* Lock: ``LockWorkStation``.
* Secrets: Windows has no single user keychain to lock; the cookie/IndexedDB
  vault is the effective protection here, so this is a no-op.
* Unlock watch: poll the Security event log for event 4625 (failed logon).
* Screen: Pillow ``ImageGrab`` (all monitors); falls back to a GDI BitBlt.
* Active window: ``GetForegroundWindow`` title + owning process.
* Devices: removable drive letters appearing/disappearing.
* Guard: ``GetLastInputInfo`` for idle time.

UAC elevation keeps the same user and interactive session, so all of this
works from the elevated daemon.
"""

from __future__ import annotations

import ctypes
import threading
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

from .base import EmitFn, Handle, Platform, to_jpeg


class _FailedLogonWatch(Handle):
    """Poll the Security log for new 4625 (failed logon) events."""

    _PS = (
        "$e = Get-WinEvent -FilterHashtable @{LogName='Security';Id=4625} "
        "-MaxEvents 1 -ErrorAction SilentlyContinue; "
        "if ($e) { $e.TimeCreated.ToFileTimeUtc() }"
    )

    def __init__(self, on_failed_unlock: Callable[[], None], interval: float = 8.0):
        self._cb = on_failed_unlock
        self._interval = interval
        self._stop = threading.Event()
        self._last = self._query_latest()
        threading.Thread(target=self._run, name="sentinel-winlog", daemon=True).start()

    def _query_latest(self) -> int | None:
        import subprocess
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", self._PS],
                capture_output=True, text=True, timeout=15, check=False,
                creationflags=0x08000000)  # CREATE_NO_WINDOW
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


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def _gdi_screenshot(dest: Path) -> bool:
    """Virtual-screen BitBlt → BMP, no third-party deps."""
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    gdi32 = ctypes.windll.gdi32  # type: ignore[attr-defined]
    x, y = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    w, h = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
    if w <= 0 or h <= 0:
        return False
    hdc = user32.GetDC(0)
    mdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mdc, bmp)
    gdi32.BitBlt(mdc, 0, 0, w, h, hdc, x, y, 0x00CC0020)  # SRCCOPY

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                    ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    bih = BITMAPINFOHEADER()
    bih.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bih.biWidth, bih.biHeight, bih.biPlanes, bih.biBitCount = w, -h, 1, 24
    stride = ((w * 3 + 3) // 4) * 4
    buf = ctypes.create_string_buffer(stride * h)
    gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bih), 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mdc)
    user32.ReleaseDC(0, hdc)
    import struct
    size = 54 + len(buf.raw)
    header = struct.pack("<2sIHHI", b"BM", size, 0, 0, 54)
    dest.write_bytes(header + bytes(bih) + buf.raw)
    return True


class WindowsPlatform(Platform):
    name = "win32"

    def lock_screen(self) -> bool:
        try:
            return bool(ctypes.windll.user32.LockWorkStation())  # type: ignore[attr-defined]
        except Exception:
            return False

    def lock_secrets(self) -> bool:
        return False  # no single keychain; the vault covers browser sessions

    def start_input_capture(self, emit: EmitFn) -> Handle:
        from ._pynput_capture import PynputCapture
        return PynputCapture(emit)

    def start_unlock_watch(self, on_failed_unlock: Callable[[], None]) -> Handle:
        return _FailedLogonWatch(on_failed_unlock)

    def capture_screen(self, dest: Path) -> bool:
        try:
            import io

            from PIL import ImageGrab
            im = ImageGrab.grab(all_screens=True)
            out = io.BytesIO()
            im.convert("RGB").save(out, "PNG")
            dest.write_bytes(to_jpeg(out.getvalue()))
            return True
        except Exception:
            pass
        try:
            tmp = dest.with_suffix(".bmp")
            if not _gdi_screenshot(tmp):
                return False
            dest.write_bytes(to_jpeg(tmp.read_bytes()))
            tmp.unlink()
            return True
        except Exception:
            return False

    def active_window(self) -> str | None:
        try:
            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return None
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            app = ""
            try:
                import psutil  # type: ignore
                app = psutil.Process(pid.value).name()
            except Exception:
                pass
            title = buf.value.strip()
            if app and title:
                return f"{title} — {app}"
            return title or app or None
        except Exception:
            return None

    def idle_seconds(self) -> float | None:
        try:
            info = _LASTINPUTINFO()
            info.cbSize = ctypes.sizeof(info)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):  # type: ignore
                return None
            tick = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF  # type: ignore
            return ((tick - info.dwTime) & 0xFFFFFFFF) / 1000.0
        except Exception:
            return None

    def idle_inhibited(self) -> bool:
        """`powercfg /requests` lists DISPLAY/SYSTEM requests (video playback)."""
        import subprocess
        try:
            r = subprocess.run(["powercfg", "/requests"], capture_output=True, text=True,
                               timeout=10, check=False, creationflags=0x08000000)
        except (OSError, subprocess.SubprocessError):
            return False
        section, hits = "", 0
        for line in r.stdout.splitlines():
            s = line.strip()
            if s.endswith(":") and s[:-1].isupper():
                section = s[:-1]
                continue
            if section in ("DISPLAY", "EXECUTION") and s and s.lower() not in ("none.", "yok."):
                hits += 1
        return hits > 0
