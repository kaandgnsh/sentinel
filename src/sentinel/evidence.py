"""Encrypted, append-only evidence store.

A *session* is one armed period. Its directory contains:

* ``manifest.json`` — non-sensitive metadata (id, start/stop times, platform).
* ``events.enc``   — one sealed record per line (keyboard/mouse/system events).
* ``cam-*.enc``    — sealed webcam snapshots (raw image bytes).

Everything that could reveal what was typed or seen is sealed with AES-GCM, so
the on-disk files are useless without the passphrase — even to root.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .crypto import Sealer


def new_session_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.localtime())


@dataclass
class Event:
    """A single recorded event. ``kind`` is e.g. key/mouse/system."""

    ts: float
    kind: str
    data: dict

    def to_json(self) -> str:
        return json.dumps({"ts": self.ts, "kind": self.kind, "data": self.data},
                          separators=(",", ":"))


class EvidenceWriter:
    """Writes sealed events and snapshots for one session."""

    def __init__(self, session_path: Path, sealer: Sealer, *, platform: str = ""):
        self.path = session_path
        self._sealer = sealer
        self.path.mkdir(parents=True, exist_ok=True)
        self._events = open(self.path / "events.enc", "a", encoding="utf-8")
        self._cam_seq = 0
        self._write_manifest({
            "id": self.path.name,
            "started_at": time.time(),
            "platform": platform or sys.platform,
            "schema": 1,
        })

    def _write_manifest(self, extra: dict) -> None:
        mpath = self.path / "manifest.json"
        base = {}
        if mpath.exists():
            try:
                base = json.loads(mpath.read_text())
            except (OSError, ValueError):
                base = {}
        base.update(extra)
        mpath.write_text(json.dumps(base, indent=2))

    def write_event(self, event: Event) -> None:
        token = self._sealer.seal(event.to_json().encode("utf-8"))
        self._events.write(token + "\n")
        self._events.flush()

    def write_snapshot(self, image_bytes: bytes, *, ts: float | None = None) -> Path:
        self._cam_seq += 1
        name = f"cam-{self._cam_seq:04d}.enc"
        token = self._sealer.seal(image_bytes)
        dest = self.path / name
        dest.write_text(token)
        self.write_event(Event(ts=ts or time.time(), kind="webcam",
                               data={"file": name}))
        return dest

    def close(self) -> None:
        try:
            self._events.flush()
            self._events.close()
        except OSError:
            pass
        self._write_manifest({"stopped_at": time.time()})


class EvidenceReader:
    """Decrypts a session's evidence with a key derived from the passphrase."""

    def __init__(self, session_path: Path, sealer: Sealer):
        self.path = session_path
        self._sealer = sealer

    def manifest(self) -> dict:
        mpath = self.path / "manifest.json"
        return json.loads(mpath.read_text()) if mpath.exists() else {}

    def events(self):
        epath = self.path / "events.enc"
        if not epath.exists():
            return
        with open(epath, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                raw = self._sealer.open(line)
                yield json.loads(raw.decode("utf-8"))

    def extract_snapshots(self, out_dir: Path) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        written = []
        for cam in sorted(self.path.glob("cam-*.enc")):
            img = self._sealer.open(cam.read_text())
            dest = out_dir / (cam.stem + ".jpg")
            dest.write_bytes(img)
            written.append(dest)
        return written


def list_sessions(evidence_root: Path) -> list[Path]:
    if not evidence_root.exists():
        return []
    return sorted((p for p in evidence_root.iterdir() if p.is_dir()),
                  key=lambda p: p.name)


def latest_session(evidence_root: Path) -> Path | None:
    sessions = list_sessions(evidence_root)
    return sessions[-1] if sessions else None
