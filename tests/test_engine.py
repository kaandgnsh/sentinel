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


def test_arm_rejects_wrong_passphrase(monkeypatch):
    monkeypatch.setattr(privilege, "is_elevated", lambda: True)
    cfg = config_mod.Config()
    cfg.set_passphrase("right")
    with pytest.raises(engine.EngineError):
        engine.arm(cfg, "wrong")


def test_disarm_requires_elevation(monkeypatch):
    monkeypatch.setattr(privilege, "is_elevated", lambda: False)
    cfg = config_mod.Config()
    cfg.set_passphrase("pw")
    with pytest.raises(privilege.NotElevatedError):
        engine.disarm(cfg, "pw")
