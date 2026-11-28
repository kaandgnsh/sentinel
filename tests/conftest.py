"""Every test runs against a private state dir and home — never the real ones —
and can never touch the real desktop (no browser killing, wallet locking,
input capture or daemon spawning)."""

import pytest

from sentinel import engine
from sentinel.platforms.base import NullHandle, Platform


class InertPlatform(Platform):
    name = "inert"

    def lock_screen(self):
        return False

    def lock_secrets(self):
        return False

    def start_input_capture(self, emit):
        return NullHandle()

    def start_unlock_watch(self, cb):
        return NullHandle()

    def start_device_watch(self, emit):
        return NullHandle()

    def start_process_watch(self, emit, uid):
        return NullHandle()

    def capture_webcam(self, dest, device_index=0):
        return False


@pytest.fixture(autouse=True)
def _isolated(tmp_path_factory, monkeypatch):
    root = tmp_path_factory.mktemp("iso")
    monkeypatch.setenv("SENTINEL_STATE_DIR", str(root / "state"))
    monkeypatch.setenv("HOME", str(root / "home"))
    monkeypatch.setenv("APPDATA", str(root / "home" / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(root / "home" / "AppData" / "Local"))
    for var in ("SUDO_USER", "PKEXEC_UID", "SENTINEL_OPERATOR_UID", "SENTINEL_LANG"):
        monkeypatch.delenv(var, raising=False)
    (root / "home").mkdir()
    monkeypatch.setattr(engine, "get_platform", lambda: InertPlatform())
    monkeypatch.setattr(engine, "quit_browsers", lambda *a, **k: [])
    spawned = []

    def fake_spawn(session_id, reason, recovered):
        spawned.append(session_id)
        return 999999  # no such process

    monkeypatch.setattr(engine, "_spawn_daemon", fake_spawn)
    return spawned
