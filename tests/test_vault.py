"""Reversible vault: cookies (incl. BLOBs) and IndexedDB directories."""

import sqlite3

from sentinel import vault
from sentinel.browsers import BrowserProfile, chromium, firefox


def _chromium_cookie_db(path, rows):
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE cookies "
                "(host_key TEXT, name TEXT, encrypted_value BLOB)")
    con.executemany("INSERT INTO cookies VALUES (?, ?, ?)", rows)
    con.commit()
    con.close()


def _hosts(path):
    con = sqlite3.connect(str(path))
    rows = con.execute("SELECT host_key, encrypted_value FROM cookies").fetchall()
    con.close()
    return rows


def test_cookie_stash_and_restore_with_blob(tmp_path, monkeypatch):
    db = tmp_path / "Cookies"
    _chromium_cookie_db(db, [
        (".bank.com", "sid", b"\x00\x01secret\xff"),  # BLOB value
        ("news.com", "n", b"keep"),
    ])
    monkeypatch.setattr(chromium, "discover_profiles",
                        lambda home=None: [BrowserProfile("chromium", "p", db)])
    monkeypatch.setattr(firefox, "discover_profiles", lambda home=None: [])
    vault_dir = tmp_path / "vault"

    manifest = vault.stash(["bank.com"], vault_dir=vault_dir)
    assert sum(len(e["rows"]) for e in manifest["cookies"]) == 1
    assert [h[0] for h in _hosts(db)] == ["news.com"]

    counts = vault.restore(vault_dir=vault_dir)
    assert counts["cookies"] == 1
    restored = dict(_hosts(db))
    assert restored[".bank.com"] == b"\x00\x01secret\xff"  # BLOB intact
    assert restored["news.com"] == b"keep"


def test_indexeddb_dir_stash_and_restore(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    (profile).mkdir()
    (profile / "Cookies").write_text("")  # marks the profile for discovery
    idb = profile / "IndexedDB" / "https_web.whatsapp.com_0.indexeddb.leveldb"
    idb.mkdir(parents=True)
    (idb / "000001.log").write_text("whatsapp-session")
    # an unrelated origin must be left in place
    other = profile / "IndexedDB" / "https_news.com_0.indexeddb.leveldb"
    other.mkdir(parents=True)
    (other / "x").write_text("keep")

    monkeypatch.setattr(chromium, "discover_profiles",
                        lambda home=None: [BrowserProfile("chromium", "p",
                                                          profile / "Cookies")])
    monkeypatch.setattr(firefox, "discover_profiles", lambda home=None: [])
    vault_dir = tmp_path / "vault"

    manifest = vault.stash(["whatsapp.com"], vault_dir=vault_dir)
    assert len(manifest["dirs"]) == 1
    assert not idb.exists()         # whatsapp session hidden
    assert other.exists()           # unrelated origin untouched

    vault.restore(vault_dir=vault_dir)
    assert idb.exists()
    assert (idb / "000001.log").read_text() == "whatsapp-session"


def test_restore_without_manifest_is_safe(tmp_path):
    assert vault.restore(vault_dir=tmp_path / "empty") == {"cookies": 0, "dirs": 0}


def test_stash_no_domains(tmp_path):
    assert vault.stash([], vault_dir=tmp_path / "v") == {"cookies": [], "dirs": []}


def test_rearm_merges_and_original_session_wins(tmp_path, monkeypatch):
    db = tmp_path / "Cookies"
    _chromium_cookie_db(db, [(".bank.com", "sid", b"owner")])
    con = sqlite3.connect(str(db))
    con.execute("CREATE UNIQUE INDEX u ON cookies (host_key, name)")
    con.commit()
    con.close()
    monkeypatch.setattr(chromium, "discover_profiles",
                        lambda home=None: [BrowserProfile("chromium", "p", db)])
    monkeypatch.setattr(firefox, "discover_profiles", lambda home=None: [])
    v = tmp_path / "vault"
    vault.stash(["bank.com"], vault_dir=v)
    # intruder logs in meanwhile; then a crash/reboot re-arms and stashes again
    con = sqlite3.connect(str(db))
    con.execute("INSERT INTO cookies VALUES ('.bank.com', 'sid', ?)", (b"intruder",))
    con.commit()
    con.close()
    vault.stash(["bank.com"], vault_dir=v)
    assert vault.pending(v)
    vault.restore(vault_dir=v)
    assert dict(_hosts(db))[".bank.com"] == b"owner"
    assert not vault.pending(v)


def test_restore_keeps_entries_that_fail(tmp_path, monkeypatch):
    import json
    v = tmp_path / "vault"
    v.mkdir()
    (v / "vault.json").write_text(json.dumps({"cookies": [], "dirs": [
        {"original": str(tmp_path / "x" / "y"), "stashed": "gone"}]}))
    assert vault.restore(vault_dir=v) == {"cookies": 0, "dirs": 0}
