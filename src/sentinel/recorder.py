"""The recording loop that runs inside the armed daemon.

It wires the platform's input capture and unlock-watch to the encrypted
evidence writer. Mouse movement is aggregated into periodic ``move`` events so
the log stays compact; keys, clicks, wheel and webcam snapshots are recorded as
they happen.
"""

from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path

from .config import Config
from .evidence import Event, EvidenceWriter
from .platforms.base import Platform


class Recorder:
    def __init__(self, platform: Platform, writer: EvidenceWriter, cfg: Config):
        self._platform = platform
        self._writer = writer
        self._cfg = cfg
        self._lock = threading.Lock()
        self._move_dx = 0
        self._move_dy = 0
        self._move_count = 0
        self._captures: list = []
        self._flusher: threading.Thread | None = None
        self._stop = threading.Event()

    # ---- lifecycle ---------------------------------------------------
    def start(self) -> None:
        self._writer.write_event(Event(ts=time.time(), kind="system",
                                       data={"event": "recording_started"}))
        if self._cfg.record.keyboard or self._cfg.record.mouse:
            self._captures.append(self._platform.start_input_capture(self._emit))
        if self._cfg.webcam.enabled and self._cfg.webcam.on_failed_unlock:
            self._captures.append(
                self._platform.start_unlock_watch(self._on_failed_unlock))
        self._flusher = threading.Thread(target=self._flush_loop,
                                         name="sentinel-flusher", daemon=True)
        self._flusher.start()

    def stop(self) -> None:
        self._stop.set()
        for handle in self._captures:
            try:
                handle.stop()
            except Exception:
                pass
        if self._flusher:
            self._flusher.join(timeout=2.0)
        self._flush_moves()
        self._writer.write_event(Event(ts=time.time(), kind="system",
                                       data={"event": "recording_stopped"}))
        self._writer.close()

    def run_forever(self, external_stop: threading.Event) -> None:
        """Block until ``external_stop`` is set (e.g. by a SIGTERM handler)."""
        self.start()
        try:
            external_stop.wait()
        finally:
            self.stop()

    # ---- event handling ----------------------------------------------
    def _emit(self, kind: str, data: dict) -> None:
        if kind == "move":
            if not self._cfg.record.mouse:
                return
            with self._lock:
                self._move_dx += data.get("dx", 0)
                self._move_dy += data.get("dy", 0)
                self._move_count += 1
            return
        if kind in ("key",) and not self._cfg.record.keyboard:
            return
        if kind in ("button", "wheel") and not self._cfg.record.mouse:
            return
        self._flush_moves()
        self._writer.write_event(Event(ts=time.time(), kind=kind, data=data))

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

    def _on_failed_unlock(self) -> None:
        self._writer.write_event(Event(ts=time.time(), kind="system",
                                       data={"event": "failed_unlock"}))
        if not self._cfg.webcam.enabled:
            return
        tmp = Path(tempfile.mkstemp(prefix="sentinel-cam-", suffix=".jpg",
                                    dir=str(self._writer.path))[1])
        try:
            ok = self._platform.capture_webcam(tmp, self._cfg.webcam.device_index)
            if ok and tmp.exists():
                self._writer.write_snapshot(tmp.read_bytes())
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
