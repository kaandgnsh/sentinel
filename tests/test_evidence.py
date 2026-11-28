import os

import pytest
from cryptography.exceptions import InvalidTag

from sentinel import crypto
from sentinel.evidence import (
    Event,
    EvidenceReader,
    EvidenceWriter,
    latest_session,
    list_sessions,
)


def _sealer(passphrase="pw"):
    return crypto.Sealer(crypto.derive_key(passphrase, b"0123456789abcdef"))


def test_write_and_read_events(tmp_path):
    session = tmp_path / "20260101-120000"
    writer = EvidenceWriter(session, _sealer(), platform="test")
    writer.write_event(Event(ts=1.0, kind="key", data={"name": "A", "action": "down"}))
    writer.write_event(Event(ts=2.0, kind="move", data={"dx": 5, "dy": 3}))
    writer.close()

    reader = EvidenceReader(session, _sealer())
    events = list(reader.events())
    assert [e["kind"] for e in events] == ["key", "move"]
    assert events[0]["data"]["name"] == "A"
    assert reader.manifest()["platform"] == "test"
    assert reader.manifest()["stopped_at"] >= reader.manifest()["started_at"]


def test_snapshot_roundtrip(tmp_path):
    session = tmp_path / "s"
    writer = EvidenceWriter(session, _sealer())
    writer.write_snapshot(b"\xff\xd8\xff-fake-jpeg")
    writer.close()

    reader = EvidenceReader(session, _sealer())
    out = tmp_path / "out"
    files = reader.extract_snapshots(out)
    assert len(files) == 1
    assert files[0].read_bytes() == b"\xff\xd8\xff-fake-jpeg"
    # The snapshot also produced a 'webcam' event.
    assert any(e["kind"] == "webcam" for e in reader.events())


def test_wrong_passphrase_cannot_read(tmp_path):
    session = tmp_path / "s"
    writer = EvidenceWriter(session, _sealer("right"))
    writer.write_event(Event(ts=1.0, kind="key", data={"name": "X"}))
    writer.close()

    reader = EvidenceReader(session, _sealer("wrong"))
    with pytest.raises(InvalidTag):
        list(reader.events())


def test_on_disk_is_not_plaintext(tmp_path):
    session = tmp_path / "s"
    writer = EvidenceWriter(session, _sealer())
    writer.write_event(Event(ts=1.0, kind="key", data={"name": "PASSWORD"}))
    writer.close()
    raw = (session / "events.enc").read_bytes()
    assert b"PASSWORD" not in raw


def test_list_and_latest_session(tmp_path):
    tmp_path = tmp_path / "ev"
    tmp_path.mkdir()
    (tmp_path / "20260101-000000").mkdir()
    (tmp_path / "20260102-000000").mkdir()
    (tmp_path / "not-a-session.txt").write_text("x")
    sessions = list_sessions(tmp_path)
    assert [s.name for s in sessions] == ["20260101-000000", "20260102-000000"]
    assert latest_session(tmp_path).name == "20260102-000000"


def test_latest_session_empty(tmp_path):
    assert latest_session(tmp_path / "nope") is None
    assert os.path.exists(tmp_path)


def test_chain_detects_removed_record(tmp_path):
    session = tmp_path / "s"
    w = EvidenceWriter(session, _sealer())
    for i in range(5):
        w.write_event(Event(ts=float(i), kind="key", data={"name": str(i)}))
    w.close()
    r = EvidenceReader(session, _sealer())
    assert r.verify().ok
    lines = (session / "events.enc").read_text().splitlines()
    del lines[2]
    (session / "events.enc").write_text("\n".join(lines) + "\n")
    v = r.verify()
    assert not v.ok and any("chain" in p or "sequence" in p for p in v.problems)


def test_chain_detects_truncation_and_swapped_blob(tmp_path):
    session = tmp_path / "s"
    w = EvidenceWriter(session, _sealer())
    w.write_blob("screen", b"\x89PNG-one")
    w.write_event(Event(ts=1.0, kind="key", data={"name": "A"}))
    w.close()
    lines = (session / "events.enc").read_text().splitlines()
    (session / "events.enc").write_text(lines[0] + "\n")
    (session / "scr-0001.enc").write_text(_sealer().seal(b"\x89PNG-fake"))
    v = EvidenceReader(session, _sealer()).verify()
    assert not v.ok
    assert any("scr-0001" in p for p in v.problems)
    assert any("truncated" in p for p in v.problems)


def test_unclosed_session_is_flagged(tmp_path):
    session = tmp_path / "s"
    w = EvidenceWriter(session, _sealer())
    w.write_event(Event(ts=1.0, kind="key", data={"name": "A"}))
    v = EvidenceReader(session, _sealer()).verify()  # never closed: daemon killed
    assert not v.complete and not v.ok


def test_purge_sessions(tmp_path):
    import json

    from sentinel.evidence import purge_sessions
    for sid, age in (("old", 40), ("new", 1)):
        d = tmp_path / sid
        d.mkdir()
        (d / "manifest.json").write_text(json.dumps({"started_at": 1000.0 - age * 86400}))
    assert purge_sessions(tmp_path, 30, now=1000.0) == ["old"]
    assert [p.name for p in list_sessions(tmp_path)] == ["new"]
