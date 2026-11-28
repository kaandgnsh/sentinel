"""End-to-end daemon cycle with a fake platform (no real devices/locks).

Exercises the real recorder + evidence + daemon stop-on-disarm loop and the
public-key envelope: the daemon records without the passphrase, and only the
passphrase opens the session again.
"""

import threading
import time

from sentinel import config as config_mod
from sentinel import engine, paths, privilege
from sentinel.platforms.base import Handle, NullHandle, Platform


class _FakeCapture(Handle):
    def __init__(self, emit):
        self._emit = emit
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        # Simulate an intruder typing "Hi" (evdev style) and moving the mouse.
        for name in ("LEFTSHIFT", "H"):
            self._emit("key", {"name": name, "code": 1, "action": "down"})
        self._emit("key", {"name": "LEFTSHIFT", "code": 1, "action": "up"})
        self._emit("key", {"name": "I", "code": 1, "action": "down"})
        for _ in range(10):
            self._emit("move", {"dx": 2, "dy": 1})
        self._emit("button", {"name": "BTN_LEFT", "action": "down"})
        self._emit("device", {"action": "add", "type": "usb", "name": "Stick"})

    def stop(self):
        self._stop.set()


class FakePlatform(Platform):
    name = "fake"

    def lock_screen(self):
        return True

    def lock_secrets(self):
        return True

    def start_input_capture(self, emit):
        return _FakeCapture(emit)

    def start_unlock_watch(self, on_failed_unlock):
        threading.Timer(0.2, on_failed_unlock).start()
        return NullHandle()

    def start_device_watch(self, emit):
        return NullHandle()

    def start_process_watch(self, emit, uid):
        emit("process", {"pid": 7, "name": "firefox", "cmd": "firefox"})
        return NullHandle()

    def capture_screen(self, dest):
        dest.write_bytes(b"\xff\xd8screen")
        return True


def _run_cycle(monkeypatch, cfg, session_id="20260101-000000"):
    config_mod.save(cfg)
    monkeypatch.setattr(engine, "get_platform", lambda: FakePlatform())
    engine.write_state(engine.State(armed=True, session_id=session_id, pid=0,
                                    platform="fake"))

    def disarm_soon():
        time.sleep(0.8)
        engine.write_state(engine.State(armed=False, session_id=session_id, pid=0,
                                        platform="fake", disarm_source="cli",
                                        disarm_at=time.time()))
    threading.Thread(target=disarm_soon, daemon=True).start()
    assert engine.run_daemon(session_id) == 0
    return session_id


def test_full_daemon_cycle_and_report(monkeypatch, tmp_path):
    monkeypatch.setattr(privilege, "is_elevated", lambda: True)
    cfg = config_mod.Config()
    cfg.set_passphrase("pass")
    cfg.auto_unlock = False
    cfg.webcam.enabled = False
    cfg.keyboard_layout = "us"
    cfg.record.mouse_sample_ms = 50
    sid = _run_cycle(monkeypatch, cfg)

    s = engine.report(cfg, "pass", session_id=sid, out_dir=tmp_path / "out", html=True)
    kinds = set(s.counts)
    assert {"system", "key", "move", "button", "auth", "process", "screen"} <= kinds
    assert s.integrity.ok, s.integrity.problems
    assert s.html and s.html.exists()
    text = s.html.read_text()
    assert "firefox" in text and "scr-0001" in text
    # no keys fall in the 30 s redaction window before a cli disarm here? they do:
    # everything was typed < 1 s before disarm, so the transcript is redacted.
    assert all("Hi" not in ln.text for ln in s.lines)


def test_report_wrong_passphrase(monkeypatch, tmp_path):
    import pytest
    monkeypatch.setattr(privilege, "is_elevated", lambda: True)
    cfg = config_mod.Config()
    cfg.set_passphrase("pass")
    cfg.webcam.enabled = False
    sid = _run_cycle(monkeypatch, cfg)
    with pytest.raises(engine.EngineError):
        engine.report(cfg, "nope", session_id=sid, out_dir=tmp_path / "o")


def test_passphrase_change_keeps_sessions_readable(monkeypatch, tmp_path):
    monkeypatch.setattr(privilege, "is_elevated", lambda: True)
    cfg = config_mod.Config()
    cfg.set_passphrase("old")
    cfg.webcam.enabled = False
    sid = _run_cycle(monkeypatch, cfg)
    assert cfg.set_passphrase("new", old="old") is True
    config_mod.save(cfg)
    s = engine.report(cfg, "new", session_id=sid, out_dir=tmp_path / "o")
    assert s.counts.get("key")


def test_daemon_refuses_without_keys(monkeypatch):
    monkeypatch.setattr(config_mod, "load", lambda path=None: config_mod.Config())
    assert engine.run_daemon("sess") == 2


def test_session_dir_is_not_plaintext(monkeypatch):
    cfg = config_mod.Config()
    cfg.set_passphrase("pass")
    cfg.webcam.enabled = False
    sid = _run_cycle(monkeypatch, cfg)
    raw = b"".join(p.read_bytes() for p in paths.session_dir(sid).iterdir())
    assert b"firefox" not in raw and b"BTN_LEFT" not in raw
