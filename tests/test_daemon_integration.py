"""End-to-end daemon cycle with a fake platform (no real devices/locks).

Exercises the real recorder + evidence + daemon stop-on-disarm loop without
touching the screen, secret store, or input devices.
"""

import io
import threading
import time

from sentinel import config as config_mod
from sentinel import crypto, engine, paths
from sentinel.evidence import EvidenceReader
from sentinel.platforms.base import Handle, Platform


class _FakeCapture(Handle):
    def __init__(self, emit):
        self._emit = emit
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        # Simulate an intruder typing and moving the mouse.
        for ch in "HELLO":
            if self._stop.is_set():
                return
            self._emit("key", {"name": ch, "action": "down"})
            self._emit("key", {"name": ch, "action": "up"})
        for _ in range(10):
            self._emit("move", {"dx": 2, "dy": 1})
        self._emit("button", {"name": "BTN_LEFT", "action": "down"})

    def stop(self):
        self._stop.set()


class _NoWatch(Handle):
    def stop(self):
        pass


class FakePlatform(Platform):
    name = "fake"

    def lock_screen(self):
        return True

    def lock_secrets(self):
        return True

    def start_input_capture(self, emit):
        return _FakeCapture(emit)

    def start_unlock_watch(self, on_failed_unlock):
        return _NoWatch()


def test_full_daemon_cycle(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "state_dir", lambda: tmp_path / "state")

    cfg = config_mod.Config()
    cfg.set_passphrase("pass")
    cfg.webcam.enabled = False
    cfg.record.mouse_sample_ms = 50
    monkeypatch.setattr(config_mod, "load", lambda path=None: cfg)
    monkeypatch.setattr(engine, "get_platform", lambda: FakePlatform())

    session_id = "20260101-000000"
    engine.write_state(engine.State(armed=True, session_id=session_id,
                                    pid=0, platform="fake"))

    # Feed the passphrase on stdin, as the real spawn does.
    monkeypatch.setattr("sys.stdin", io.StringIO("pass\n"))

    # Disarm shortly after arming by flipping the admin-only state flag.
    def disarm_soon():
        time.sleep(0.6)
        engine.write_state(engine.State(armed=False, session_id=session_id,
                                        pid=0, platform="fake"))
    threading.Thread(target=disarm_soon, daemon=True).start()

    rc = engine.run_daemon(session_id)
    assert rc == 0

    # Decrypt and verify evidence was recorded.
    key = crypto.key_from_passphrase("pass", crypto.Verifier.from_dict(cfg.verifier))
    reader = EvidenceReader(paths.session_dir(session_id), crypto.Sealer(key))
    events = list(reader.events())
    kinds = [e["kind"] for e in events]

    assert "system" in kinds  # recording_started / stopped markers
    key_events = [e for e in events if e["kind"] == "key"]
    assert any(e["data"]["name"] == "H" for e in key_events)
    assert any(e["kind"] == "move" for e in events)
    assert any(e["kind"] == "button" for e in events)
    # First and last system events frame the session.
    assert events[0]["data"]["event"] == "recording_started"
    assert events[-1]["data"]["event"] == "recording_stopped"


def test_daemon_rejects_wrong_passphrase(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "state_dir", lambda: tmp_path / "state")
    cfg = config_mod.Config()
    cfg.set_passphrase("right")
    monkeypatch.setattr(config_mod, "load", lambda path=None: cfg)
    monkeypatch.setattr(engine, "get_platform", lambda: FakePlatform())
    monkeypatch.setattr("sys.stdin", io.StringIO("wrong\n"))
    assert engine.run_daemon("sess") == 2
