import sqlite3

import pytest

from sentinel import config as config_mod
from sentinel import engine, paths, privilege, vault
from sentinel.browsers import BrowserProfile, chromium, firefox


def test_state_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "state_dir", lambda: tmp_path / "state")
    s = engine.State(armed=True, session_id="abc", pid=123, platform="linux")
    engine.write_state(s)
    loaded = engine.read_state()
    assert loaded.armed is True
    assert loaded.session_id == "abc"
    assert loaded.pid == 123


def test_read_state_missing_is_unarmed(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "state_dir", lambda: tmp_path / "nope")
    assert engine.read_state().armed is False


def test_stash_private_sites_is_reversible(tmp_path, monkeypatch):
    chromium_db = tmp_path / "Cookies"
    con = sqlite3.connect(str(chromium_db))
    con.execute("CREATE TABLE cookies (host_key TEXT, name TEXT)")
    con.executemany("INSERT INTO cookies VALUES (?, 'x')",
                    [(".bank.com",), ("news.com",)])
    con.commit()
    con.close()

    monkeypatch.setattr(chromium, "discover_profiles",
                        lambda home=None: [BrowserProfile("chromium", "p", chromium_db)])
    monkeypatch.setattr(firefox, "discover_profiles", lambda home=None: [])
    monkeypatch.setattr(paths, "state_dir", lambda: tmp_path / "state")

    cfg = config_mod.Config()
    cfg.private_domains = ["bank.com"]
    cfg.quit_browsers = False

    cookies, _dirs = engine.stash_private_sites(cfg)
    assert cookies == 1

    def hosts():
        c = sqlite3.connect(str(chromium_db))
        rows = [r[0] for r in c.execute("SELECT host_key FROM cookies")]
        c.close()
        return rows

    assert hosts() == ["news.com"]  # bank hidden, others untouched
    vault.restore()
    assert sorted(hosts()) == [".bank.com", "news.com"]  # logged back in


def test_stash_no_domains_is_noop():
    cfg = config_mod.Config()
    cfg.private_domains = []
    assert engine.stash_private_sites(cfg) == (0, 0)


def test_arm_requires_elevation(monkeypatch):
    monkeypatch.setattr(privilege, "is_elevated", lambda: False)
    cfg = config_mod.Config()
    cfg.set_passphrase("pw")
    with pytest.raises(privilege.NotElevatedError):
        engine.arm(cfg, "pw")


def test_arm_manual_mode_needs_setup(monkeypatch):
    monkeypatch.setattr(privilege, "is_elevated", lambda: True)
    cfg = config_mod.Config()
    cfg.auto_unlock = False
    with pytest.raises(engine.EngineError):
        engine.arm(cfg)


def test_arm_needs_no_passphrase_and_disarm_checks_it(monkeypatch):
    monkeypatch.setattr(privilege, "is_elevated", lambda: True)
    monkeypatch.setattr(engine, "_pid_alive", lambda pid: True)
    cfg = config_mod.Config()
    cfg.set_passphrase("right")
    cfg.auto_unlock = False
    res = engine.arm(cfg, reason="idle")
    st = engine.read_state()
    assert st.armed and st.session_id == res.session_id and st.reason == "idle"
    with pytest.raises(engine.EngineError):
        engine.arm(cfg)  # already armed and alive
    with pytest.raises(engine.EngineError):
        engine.disarm(cfg, "wrong")
    monkeypatch.setattr(engine, "_wait_for_daemon_exit", lambda pid, timeout: None)
    out = engine.disarm(cfg, "right")
    assert out.session_id == res.session_id
    assert engine.read_state().armed is False
    assert engine.read_state().disarm_source == "cli"


def test_arm_recovers_from_dead_daemon(monkeypatch):
    monkeypatch.setattr(privilege, "is_elevated", lambda: True)
    monkeypatch.setattr(engine, "_pid_alive", lambda pid: False)
    cfg = config_mod.Config()
    engine.write_state(engine.State(armed=True, session_id="old", pid=4242))
    res = engine.arm(cfg)  # hands-free: provisions itself
    assert res.recovered is True
    assert engine.read_state().session_id == res.session_id != "old"


def test_public_status_mirror_has_no_secrets(monkeypatch):
    import json
    engine.write_state(engine.State(armed=True, session_id="s", pid=1, reason="idle"))
    pub = json.loads(paths.public_status_file().read_text())
    assert pub["armed"] is True and pub["reason"] == "idle"
    assert "disarm_source" not in pub


def test_state_tolerates_unknown_keys():
    import json
    paths.ensure_state_dir()
    paths.state_file().write_text(json.dumps({"armed": True, "future_field": 1}))
    assert engine.read_state().armed is True


def test_disarm_requires_elevation(monkeypatch):
    monkeypatch.setattr(privilege, "is_elevated", lambda: False)
    cfg = config_mod.Config()
    cfg.set_passphrase("pw")
    with pytest.raises(privilege.NotElevatedError):
        engine.disarm(cfg, "pw")


def test_redaction_windows():
    evs = [{"ts": 100.0, "kind": "system", "data": {"event": "disarm_requested",
                                                     "source": "cli"}},
           {"ts": 200.0, "kind": "system", "data": {"event": "disarm_hotkey"}},
           {"ts": 210.0, "kind": "system", "data": {"event": "disarm_requested",
                                                     "source": "hotkey"}}]
    spans = engine.redaction_windows(evs)
    assert spans[0] == (70.0, 101.0)
    assert spans[1] == (200.0, 211.0)
