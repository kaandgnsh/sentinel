"""Encrypted, append-only, tamper-evident evidence store.

A *session* is one armed period. Its directory contains:

* ``manifest.json`` — metadata (id, start/stop, platform, KDF parameters) and a
  sealed ``seal`` record holding the final record count and chain head.
* ``events.enc``   — one sealed record per line (keyboard/mouse/system/…).
* ``cam-*.enc`` / ``scr-*.enc`` — sealed webcam snapshots / screenshots.

Every record carries ``seq`` and ``prev`` (hash of the previous sealed line), and
blob events carry the hash of their file, so a deleted, reordered or swapped
record is detected by :meth:`EvidenceReader.verify`. Root can still delete a
whole session — local storage can't prevent that — but it can't silently edit one.

Everything that could reveal what was typed or seen is sealed with AES-GCM, so
the on-disk files are useless without the passphrase — even to root.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .crypto import Sealer

SCHEMA = 2
_BLOB_PREFIX = {"webcam": "cam", "screen": "scr"}
_GENESIS = "0" * 32


def new_session_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.localtime())


def _h(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()[:32]


@dataclass
class Event:
    """A single recorded event. ``kind`` is e.g. key/move/system/webcam."""

    ts: float
    kind: str
    data: dict = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps({"ts": self.ts, "kind": self.kind, "data": self.data},
                          separators=(",", ":"))


class EvidenceWriter:
    """Writes sealed events and blobs for one session. Thread-safe."""

    def __init__(self, session_path: Path, sealer: Sealer, *, platform: str = "",
                 kdf: dict | None = None, extra: dict | None = None):
        self.path = session_path
        self._sealer = sealer
        self._lock = threading.Lock()
        self.path.mkdir(parents=True, exist_ok=True)
        self._events = open(self.path / "events.enc", "a", encoding="utf-8")
        self._seq = 0
        self._prev = _GENESIS
        self._blob_seq: dict[str, int] = {}
        self.counts: dict[str, int] = {}
        manifest = {
            "id": self.path.name,
            "started_at": time.time(),
            "platform": platform or sys.platform,
            "schema": SCHEMA,
        }
        if kdf:
            manifest["kdf"] = kdf
        if extra:
            manifest.update(extra)
        self._write_manifest(manifest)

    def _write_manifest(self, extra: dict) -> None:
        mpath = self.path / "manifest.json"
        base = {}
        if mpath.exists():
            try:
                base = json.loads(mpath.read_text())
            except (OSError, ValueError):
                base = {}
        base.update(extra)
        tmp = mpath.with_suffix(".tmp")
        tmp.write_text(json.dumps(base, indent=2))
        tmp.replace(mpath)

    def write_event(self, event: Event) -> None:
        with self._lock:
            if self._events.closed:
                return
            rec = {"seq": self._seq, "prev": self._prev, "ts": event.ts,
                   "kind": event.kind, "data": event.data}
            token = self._sealer.seal(json.dumps(rec, separators=(",", ":"))
                                      .encode("utf-8"))
            self._events.write(token + "\n")
            self._events.flush()
            self._seq += 1
            self._prev = _h(token)
            self.counts[event.kind] = self.counts.get(event.kind, 0) + 1

    def write_blob(self, kind: str, data: bytes, *, ts: float | None = None,
                   meta: dict | None = None) -> Path:
        prefix = _BLOB_PREFIX.get(kind, kind[:3])
        with self._lock:
            n = self._blob_seq.get(prefix, 0) + 1
            self._blob_seq[prefix] = n
        name = f"{prefix}-{n:04d}.enc"
        token = self._sealer.seal(data)
        dest = self.path / name
        dest.write_text(token)
        self.write_event(Event(ts=ts or time.time(), kind=kind,
                               data={"file": name, "sha": _h(token), **(meta or {})}))
        return dest

    def write_snapshot(self, image_bytes: bytes, *, ts: float | None = None) -> Path:
        """Webcam snapshot (kept for API compatibility)."""
        return self.write_blob("webcam", image_bytes, ts=ts)

    def close(self) -> None:
        with self._lock:
            if self._events.closed:
                return
            try:
                self._events.flush()
                self._events.close()
            except OSError:
                pass
            seal = self._sealer.seal(json.dumps(
                {"count": self._seq, "head": self._prev}).encode("utf-8"))
        self._write_manifest({"stopped_at": time.time(), "counts": self.counts,
                              "seal": seal})


@dataclass
class Integrity:
    ok: bool
    records: int
    complete: bool          # closed cleanly (not killed / crashed / truncated)
    problems: list[str]


class EvidenceReader:
    """Decrypts a session's evidence with a key derived from the passphrase."""

    def __init__(self, session_path: Path, sealer: Sealer):
        self.path = session_path
        self._sealer = sealer

    def manifest(self) -> dict:
        mpath = self.path / "manifest.json"
        try:
            return json.loads(mpath.read_text()) if mpath.exists() else {}
        except (OSError, ValueError):
            return {}

    def _lines(self):
        epath = self.path / "events.enc"
        if not epath.exists():
            return
        with open(epath, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    yield line

    def events(self):
        """Yield decrypted events as dicts (``ts``, ``kind``, ``data``)."""
        for line in self._lines():
            rec = json.loads(self._sealer.open(line).decode("utf-8"))
            rec.pop("seq", None)
            rec.pop("prev", None)
            yield rec

    def verify(self) -> Integrity:
        """Check the hash chain, blob hashes and the closing seal."""
        problems: list[str] = []
        prev, expected, n = _GENESIS, 0, 0
        blobs: dict[str, str] = {}
        for line in self._lines():
            try:
                rec = json.loads(self._sealer.open(line).decode("utf-8"))
            except Exception:
                problems.append(f"record {n}: cannot be decrypted (altered)")
                n += 1
                prev = _h(line)
                continue
            if "seq" in rec:
                if rec["seq"] != expected:
                    problems.append(f"record {n}: sequence {rec['seq']}, expected "
                                    f"{expected} (records missing or reordered)")
                if rec.get("prev") != prev:
                    problems.append(f"record {n}: chain broken (a record before it "
                                    "was removed or changed)")
                expected = rec["seq"] + 1
            if rec.get("kind") in _BLOB_PREFIX and isinstance(rec.get("data"), dict):
                f, sha = rec["data"].get("file"), rec["data"].get("sha")
                if f and sha:
                    blobs[f] = sha
            prev = _h(line)
            n += 1
        for f, sha in blobs.items():
            p = self.path / f
            if not p.exists():
                problems.append(f"{f}: missing")
            elif _h(p.read_text().strip()) != sha:
                problems.append(f"{f}: replaced or modified")
        man = self.manifest()
        complete = False
        if man.get("seal"):
            try:
                seal = json.loads(self._sealer.open(man["seal"]).decode("utf-8"))
                complete = True
                if seal.get("count") != n or seal.get("head") != prev:
                    problems.append(f"log has {n} records but was closed with "
                                    f"{seal.get('count')} (truncated or extended)")
            except Exception:
                problems.append("closing seal invalid")
        elif man.get("schema", 1) >= 2:
            problems.append("session was not closed cleanly (daemon killed, "
                            "machine powered off or log truncated)")
        return Integrity(ok=not problems, records=n, complete=complete,
                         problems=problems)

    def blob(self, name: str) -> bytes:
        return self._sealer.open((self.path / name).read_text())

    def extract_blobs(self, out_dir: Path) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        written = []
        for f in sorted(self.path.glob("*.enc")):
            if f.name == "events.enc":
                continue
            data = self._sealer.open(f.read_text())
            ext = ".png" if data[:4] == b"\x89PNG" else ".bmp" if data[:2] == b"BM" \
                else ".jpg"
            dest = out_dir / (f.stem + ext)
            dest.write_bytes(data)
            written.append(dest)
        return written

    def extract_snapshots(self, out_dir: Path) -> list[Path]:
        """Webcam snapshots only (kept for API compatibility)."""
        return [p for p in self.extract_blobs(out_dir) if p.name.startswith("cam-")]


def list_sessions(evidence_root: Path) -> list[Path]:
    if not evidence_root.exists():
        return []
    return sorted((p for p in evidence_root.iterdir() if p.is_dir()),
                  key=lambda p: p.name)


def latest_session(evidence_root: Path) -> Path | None:
    sessions = list_sessions(evidence_root)
    return sessions[-1] if sessions else None


def purge_sessions(evidence_root: Path, older_than_days: int,
                   now: float | None = None) -> list[str]:
    """Delete sessions whose start is older than N days. Returns removed ids."""
    if older_than_days <= 0:
        return []
    cutoff = (now or time.time()) - older_than_days * 86400
    removed = []
    for s in list_sessions(evidence_root):
        try:
            started = json.loads((s / "manifest.json").read_text()).get("started_at", 0)
        except (OSError, ValueError):
            started = s.stat().st_mtime
        if started and started < cutoff:
            shutil.rmtree(s, ignore_errors=True)
            removed.append(s.name)
    return removed
