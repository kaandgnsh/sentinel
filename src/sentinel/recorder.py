"""The recording loop that runs inside the armed daemon.

It wires the platform's capture sources to the encrypted evidence writer:

* keyboard / mouse (movement aggregated into periodic ``move`` events),
* webcam snapshots — on first activity, on a failed password, on an interval,
* screenshots — on first activity and then every N seconds *while there is
  input* (an idle screen is not photographed over and over),
* programs started, USB devices plugged in, active window titles,
* failed authentication attempts (sudo, lock screen, Windows logon).

A secret key combo can trigger disarm without a terminal.
"""

from __future__ import annotations

import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import keymap, paths
from .config import Config
from .evidence import Event, EvidenceWriter
from .platforms.base import Handle, Platform


class Recorder:
    def __init__(self, platform: Platform, writer: EvidenceWriter, cfg: Config,
                 on_hotkey: Callable[[], None] | None = None,
                 on_activity: Callable[[], None] | None = None):
        self._platform = platform
        self._writer = writer
        self._cfg = cfg
        self._on_hotkey = on_hotkey
        self._on_activity_cb = on_activity
        self._lock = threading.Lock()
        self._move_dx = 0
        self._move_dy = 0
        self._move_count = 0
        self._handles: list[Handle] = []
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._cam_lock = threading.Lock()
        self._scr_lock = threading.Lock()
        # hotkey state
        self._combo = ({keymap.canonical(k) for k in cfg.hotkey.combo}
                       if cfg.hotkey.enabled else set())
        self._pressed: set[str] = set()
        self._hotkey_fired = False
        self._activity_seen = False
        self._last_input = 0.0

    # ---- lifecycle ---------------------------------------------------
    def start(self) -> None:
        self._writer.write_event(Event(ts=time.time(), kind="system",
                                       data={"event": "recording_started"}))
        rec = self._cfg.record
        if rec.keyboard or rec.mouse or self._combo:
            self._guard(lambda: self._platform.start_input_capture(self._emit), "input")
        self._guard(lambda: self._platform.start_unlock_watch(self._failed_unlock),
                    "unlock-watch")
        if rec.devices:
            self._guard(lambda: self._platform.start_device_watch(self._emit_watch),
                        "device-watch")
        if rec.processes:
            self._guard(lambda: self._platform.start_process_watch(
                self._emit_watch, paths.operator_uid()), "process-watch")
        self._spawn(self._flush_loop, "flusher")
        if self._cfg.webcam.enabled and self._cfg.webcam.interval_s > 0:
            self._spawn(self._cam_loop, "cam")
        if self._cfg.screen.enabled and self._cfg.screen.interval_s > 0:
            self._spawn(self._screen_loop, "screen")
        if rec.windows:
            self._spawn(self._window_loop, "windows")

    def _guard(self, start: Callable[[], Handle], what: str) -> None:
        """Start one source; a broken source is logged, never fatal."""
        try:
            self._handles.append(start())
        except Exception as e:  # missing pynput, no permission, …
            self._writer.write_event(Event(ts=time.time(), kind="system", data={
                "event": "source_failed", "source": what, "error": str(e)[:200]}))

    def _spawn(self, fn, name: str) -> None:
        t = threading.Thread(target=fn, name=f"sentinel-{name}", daemon=True)
        t.start()
        self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        for handle in self._handles:
            try:
                handle.stop()
            except Exception:
                pass
        for t in list(self._threads):
            t.join(timeout=5.0)
        self._flush_moves()
        self._writer.write_event(Event(ts=time.time(), kind="system",
                                       data={"event": "recording_stopped"}))
        self._writer.close()

    def run_forever(self, external_stop: threading.Event) -> None:
        self.start()
        try:
            external_stop.wait()
        finally:
            self.stop()

    # ---- event handling ----------------------------------------------
    def _emit(self, kind: str, data: dict) -> None:
        self._last_input = time.time()
        self._note_activity()
        if kind in ("key", "button"):
            self._track_hotkey(kind, data)
        if kind == "move":
            if not self._cfg.record.mouse:
                return
            with self._lock:
                self._move_dx += data.get("dx", 0)
                self._move_dy += data.get("dy", 0)
                self._move_count += 1
            return
        if kind == "key" and not self._cfg.record.keyboard:
            return
        if kind in ("button", "wheel") and not self._cfg.record.mouse:
            return
        self._flush_moves()
        self._writer.write_event(Event(ts=time.time(), kind=kind, data=data))

    def _emit_watch(self, kind: str, data: dict) -> None:
        self._writer.write_event(Event(ts=time.time(), kind=kind, data=data))
        if kind == "device" and data.get("action") == "add":
            self._async(self._screenshot, "device")

    def _failed_unlock(self) -> None:
        self._writer.write_event(Event(ts=time.time(), kind="auth",
                                       data={"event": "failed_password"}))
        if self._cfg.webcam.enabled and self._cfg.webcam.on_failed_unlock:
            self._async(self._snapshot, "failed_password")
        self._async(self._screenshot, "failed_password")

    def _track_hotkey(self, kind: str, data: dict) -> None:
        if not self._combo:
            return
        name = keymap.canonical(data.get("name", ""))
        action = data.get("action")
        if action == "down":
            self._pressed.add(name)
            if not self._hotkey_fired and self._combo.issubset(self._pressed):
                self._hotkey_fired = True
                self._writer.write_event(Event(ts=time.time(), kind="system",
                                               data={"event": "disarm_hotkey"}))
                if self._on_hotkey:
                    # off the input thread: a password prompt may block for a while
                    threading.Thread(target=self._safe_hotkey, daemon=True).start()
        elif action == "up":
            self._pressed.discard(name)
            self._hotkey_fired = False

    def _safe_hotkey(self) -> None:
        try:
            assert self._on_hotkey
            self._on_hotkey()
        except Exception:
            pass

    def _note_activity(self) -> None:
        if self._activity_seen:
            return
        self._activity_seen = True
        self._writer.write_event(Event(ts=time.time(), kind="system",
                                       data={"event": "activity_detected"}))
        if self._on_activity_cb:
            try:
                self._on_activity_cb()
            except Exception:
                pass
        if self._cfg.webcam.enabled and self._cfg.webcam.on_activity:
            self._async(self._snapshot, "activity")
        if self._cfg.screen.enabled and self._cfg.screen.on_activity:
            self._async(self._screenshot, "activity")

    def _async(self, fn, reason: str) -> None:
        # tracked so stop() waits for an in-flight photo before sealing the log
        t = threading.Thread(target=fn, args=(reason,), daemon=True)
        t.start()
        self._threads = [x for x in self._threads if x.is_alive()] + [t]

    def _flush_moves(self) -> None:
        with self._lock:
            if self._move_count == 0:
                return
            data = {"dx": self._move_dx, "dy": self._move_dy,
                    "samples": self._move_count}
            self._move_dx = self._move_dy = self._move_count = 0
        self._writer.write_event(Event(ts=time.time(), kind="move", data=data))

    def _flush_loop(self) -> None:
        interval = max(self._cfg.record.mouse_sample_ms, 20) / 1000.0
        while not self._stop.wait(interval):
            self._flush_moves()

    def _cam_loop(self) -> None:
        interval = max(self._cfg.webcam.interval_s, 5)
        while not self._stop.wait(interval):
            self._snapshot("interval")

    def _screen_loop(self) -> None:
        interval = max(self._cfg.screen.interval_s, 5)
        while not self._stop.wait(interval):
            # only while someone is actually using the machine
            if self._activity_seen and time.time() - self._last_input < interval:
                self._screenshot("interval")

    def _window_loop(self) -> None:
        last = None
        while not self._stop.wait(3.0):
            if not self._activity_seen or time.time() - self._last_input > 30:
                continue
            try:
                title = self._platform.active_window()
            except Exception:
                title = None
            if title and title != last:
                last = title
                self._writer.write_event(Event(ts=time.time(), kind="window",
                                               data={"title": title[:300]}))

    # ---- blobs ---------------------------------------------------------
    def _grab(self, kind: str, grab, reason: str) -> None:
        if self._stop.is_set():
            return
        fd, name = tempfile.mkstemp(prefix=f"sentinel-{kind}-", suffix=".img",
                                    dir=str(self._writer.path))
        tmp = Path(name)
        try:
            import os
            os.close(fd)
            if grab(tmp) and tmp.exists() and tmp.stat().st_size > 0:
                self._writer.write_blob(kind, tmp.read_bytes(), meta={"reason": reason})
        except Exception:
            pass
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass

    def _snapshot(self, reason: str = "") -> None:
        if not self._cfg.webcam.enabled:
            return
        with self._cam_lock:  # the camera can only be opened once at a time
            self._grab("webcam", lambda p: self._platform.capture_webcam(
                p, self._cfg.webcam.device_index), reason)

    def _screenshot(self, reason: str = "") -> None:
        if not self._cfg.screen.enabled:
            return
        if not self._scr_lock.acquire(blocking=False):
            return  # one already in flight
        try:
            self._grab("screen", self._platform.capture_screen, reason)
        finally:
            self._scr_lock.release()
