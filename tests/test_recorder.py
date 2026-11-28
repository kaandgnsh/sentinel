"""Recorder: secret-hotkey detection and activity-triggered webcam."""

from sentinel import crypto
from sentinel.config import Config
from sentinel.evidence import EvidenceReader, EvidenceWriter
from sentinel.platforms.base import Handle, Platform
from sentinel.recorder import Recorder


class _CapHandle(Handle):
    def stop(self):
        pass


class FakePlatform(Platform):
    name = "fake"

    def __init__(self):
        self.emit = None
        self.cam_calls = 0

    def lock_screen(self):
        return False

    def lock_secrets(self):
        return False

    def start_input_capture(self, emit):
        self.emit = emit
        return _CapHandle()

    def start_unlock_watch(self, on_failed_unlock):
        return _CapHandle()

    def capture_webcam(self, dest, device_index=0):
        self.cam_calls += 1
        dest.write_bytes(b"\xff\xd8fake")
        return True


def _wait(cond, timeout=3.0):
    """Hotkey and photo handlers run on their own threads."""
    import time
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def _sealer():
    return crypto.Sealer(crypto.derive_key("pw", b"0123456789abcdef"))


def _writer(tmp_path):
    return EvidenceWriter(tmp_path / "s", _sealer(), platform="fake")


def test_hotkey_fires_on_combo(tmp_path):
    cfg = Config()
    cfg.hotkey.enabled = True
    cfg.hotkey.combo = ["LEFTCTRL", "K"]
    cfg.webcam.enabled = False
    fired = []
    plat = FakePlatform()
    rec = Recorder(plat, _writer(tmp_path), cfg, on_hotkey=lambda: fired.append(1))
    rec.start()
    try:
        plat.emit("key", {"name": "LEFTCTRL", "action": "down"})
        assert not fired  # partial combo
        plat.emit("key", {"name": "K", "action": "down"})
        assert _wait(lambda: fired == [1])  # full combo -> fired once
        # does not re-fire until released
        plat.emit("key", {"name": "K", "action": "down"})
        assert fired == [1]
        plat.emit("key", {"name": "K", "action": "up"})
        plat.emit("key", {"name": "K", "action": "down"})
        assert _wait(lambda: fired == [1, 1])
    finally:
        rec.stop()


def test_hotkey_disabled_never_fires(tmp_path):
    cfg = Config()
    cfg.hotkey.enabled = False
    cfg.webcam.enabled = False
    fired = []
    plat = FakePlatform()
    rec = Recorder(plat, _writer(tmp_path), cfg, on_hotkey=lambda: fired.append(1))
    rec.start()
    try:
        plat.emit("key", {"name": "LEFTCTRL", "action": "down"})
        plat.emit("key", {"name": "K", "action": "down"})
        assert fired == []
    finally:
        rec.stop()


def test_webcam_snapshot_on_first_activity(tmp_path):
    cfg = Config()
    cfg.webcam.enabled = True
    cfg.webcam.on_activity = True
    cfg.hotkey.enabled = False
    plat = FakePlatform()
    session = tmp_path / "s"
    rec = Recorder(plat, EvidenceWriter(session, _sealer(), platform="fake"), cfg)
    rec.start()
    try:
        plat.emit("key", {"name": "A", "action": "down"})
        plat.emit("key", {"name": "B", "action": "down"})
        assert _wait(lambda: plat.cam_calls == 1)  # only once, on first activity
    finally:
        rec.stop()
    snaps = EvidenceReader(session, _sealer()).extract_snapshots(tmp_path / "o")
    assert len(snaps) == 1


def test_hotkey_matches_pynput_names(tmp_path):
    # Combo stored canonically; events arrive with pynput-style names (mac/win).
    cfg = Config()
    cfg.hotkey.enabled = True
    cfg.hotkey.combo = ["CTRL", "ALT", "SHIFT", "K"]
    cfg.webcam.enabled = False
    fired = []
    plat = FakePlatform()
    rec = Recorder(plat, _writer(tmp_path), cfg, on_hotkey=lambda: fired.append(1))
    rec.start()
    try:
        for name in ("ctrl_l", "alt_l", "shift"):
            plat.emit("key", {"name": name, "action": "down"})
        assert not fired
        plat.emit("key", {"name": "k", "action": "down"})
        assert _wait(lambda: fired == [1])
    finally:
        rec.stop()
