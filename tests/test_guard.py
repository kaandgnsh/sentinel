"""Guard decisions with a fake clock-free platform (tick() only)."""

import time

from sentinel import config as config_mod
from sentinel import engine, guard
from sentinel.platforms.base import NullHandle, Platform


class P(Platform):
    name = "fake"

    def __init__(self):
        self.idle = 0.0
        self.inhibited = False
        self.bt = None

    def lock_screen(self):
        return False

    def lock_secrets(self):
        return False

    def start_input_capture(self, emit):
        return NullHandle()

    def start_unlock_watch(self, cb):
        return NullHandle()

    def idle_seconds(self):
        return self.idle

    def idle_inhibited(self):
        return self.inhibited

    def bluetooth_present(self, mac):
        return self.bt


def _guard(monkeypatch, **auto):
    cfg = config_mod.Config()
    for k, v in auto.items():
        setattr(cfg.auto, k, v)
    config_mod.save(cfg)
    g = guard.Guard(platform=P())
    g._last_disarm = 0  # long ago
    armed = []
    monkeypatch.setattr(g, "arm", lambda reason: armed.append(reason) or True)
    return g, armed


def test_idle_arms_after_limit(monkeypatch):
    g, armed = _guard(monkeypatch, idle_enabled=True, idle_minutes=5)
    g.platform.idle = 200
    g.tick()
    assert armed == []
    g.platform.idle = 301
    g.tick()
    assert armed == ["idle"]


def test_idle_respects_inhibitor(monkeypatch):
    g, armed = _guard(monkeypatch, idle_enabled=True, idle_minutes=1)
    g.platform.idle = 999
    g.platform.inhibited = True
    g.tick()
    assert armed == []


def test_idle_waits_a_full_period_after_disarm(monkeypatch):
    g, armed = _guard(monkeypatch, idle_enabled=True, idle_minutes=1)
    g._last_disarm = time.time()
    g.platform.idle = 999
    g.tick()
    assert armed == []


def test_wall_clock_jump_means_wake(monkeypatch):
    g, armed = _guard(monkeypatch, on_sleep=True)
    g._last_wall -= 600  # 10 minutes passed that the monotonic clock didn't see
    g.tick()
    assert armed == ["sleep"]


def test_bluetooth_away_arms_only_after_seen(monkeypatch):
    g, armed = _guard(monkeypatch, bluetooth_enabled=True,
                      bluetooth_mac="AA:BB:CC:DD:EE:FF", bluetooth_away_s=30)
    g.platform.bt = False
    g.tick()
    assert g._bt_away_since is None  # never seen: phone may just be off
    g.platform.bt = True
    g._bt_at = 0
    g.tick()
    g.platform.bt = False
    g._bt_at = 0
    g.tick()
    assert armed == []
    g._bt_away_since -= 31
    g._bt_at = time.time()  # no new probe needed
    g.tick()
    assert armed == ["bluetooth"]


def test_dead_daemon_resumes(monkeypatch):
    g, armed = _guard(monkeypatch, resume_after_reboot=True)
    engine.write_state(engine.State(armed=True, session_id="x", pid=999999))
    g._was_armed = True
    g.tick()
    assert armed == []  # one look is not enough (a disarm may be in progress)
    g.tick()
    assert armed == ["reboot"]


def test_disarm_in_progress_is_not_resumed(monkeypatch):
    g, armed = _guard(monkeypatch, resume_after_reboot=True)
    engine.write_state(engine.State(armed=True, session_id="x", pid=999999))
    g._was_armed = True
    g.tick()  # recorder just exited...
    engine.write_state(engine.State(armed=False, session_id="x"))  # ...because of a disarm
    g.tick()
    g.tick()
    assert armed == []


def test_nothing_enabled_does_nothing(monkeypatch):
    g, armed = _guard(monkeypatch)
    g.platform.idle = 10**6
    g._last_wall -= 600
    g.tick()
    assert armed == []


def test_disarm_while_phone_away_does_not_rearm(monkeypatch):
    g, armed = _guard(monkeypatch, bluetooth_enabled=True,
                      bluetooth_mac="AA:BB:CC:DD:EE:FF", bluetooth_away_s=30)
    # phone seen, then it leaves and the guard arms
    g.platform.bt = True
    g._bt_at = 0
    g.tick()
    engine.write_state(engine.State(armed=True, session_id="s", pid=999999))
    monkeypatch.setattr(engine, "_pid_alive", lambda pid: True)
    g._was_armed = True
    g.platform.bt = False
    for _ in range(3):  # long armed period with the phone away
        g._bt_at = 0
        g.tick()
    # owner disarms while the phone is still away
    engine.write_state(engine.State(armed=False, session_id="s"))
    for _ in range(3):
        g._bt_at = 0
        if g._bt_away_since:
            g._bt_away_since -= 999
        g.tick()
    assert armed == []
    # phone comes back, then leaves again: now it may arm after the delay
    g.platform.bt = True
    g._bt_at = 0
    g.tick()
    g.platform.bt = False
    g._bt_at = 0
    g.tick()
    g._bt_away_since -= 31
    g._bt_at = time.time()
    g.tick()
    assert armed == ["bluetooth"]
