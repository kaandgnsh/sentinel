import sqlite3

from sentinel.browsers import chromium, firefox, host_matches


def test_host_matches_rules():
    assert host_matches("bank.com", "bank.com")
    assert host_matches(".bank.com", "bank.com")
    assert host_matches("mail.bank.com", "bank.com")
    assert host_matches("bank.com", ".bank.com")
    assert not host_matches("notbank.com", "bank.com")
    assert not host_matches("bank.com.evil.com", "bank.com")
    assert not host_matches("", "bank.com")
    assert not host_matches("bank.com", "")


def _make_chromium_db(path, hosts):
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE cookies (host_key TEXT, name TEXT)")
    con.executemany("INSERT INTO cookies (host_key, name) VALUES (?, 'c')",
                    [(h,) for h in hosts])
    con.commit()
    con.close()


def _make_firefox_db(path, hosts):
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE moz_cookies (id INTEGER PRIMARY KEY, host TEXT)")
    con.executemany("INSERT INTO moz_cookies (host) VALUES (?)",
                    [(h,) for h in hosts])
    con.commit()
    con.close()


def _hosts_chromium(path):
    con = sqlite3.connect(str(path))
    rows = [r[0] for r in con.execute("SELECT host_key FROM cookies")]
    con.close()
    return rows


def _hosts_firefox(path):
    con = sqlite3.connect(str(path))
    rows = [r[0] for r in con.execute("SELECT host FROM moz_cookies")]
    con.close()
    return rows


def test_chromium_clears_only_private_domains(tmp_path):
    db = tmp_path / "Cookies"
    _make_chromium_db(db, [".bank.com", "mail.bank.com", "news.com", "notbank.com"])
    removed = chromium.clear_cookies(db, ["bank.com"])
    assert removed == 2
    assert sorted(_hosts_chromium(db)) == ["news.com", "notbank.com"]


def test_firefox_clears_only_private_domains(tmp_path):
    db = tmp_path / "cookies.sqlite"
    _make_firefox_db(db, ["bank.com", "x.bank.com", "shop.com"])
    removed = firefox.clear_cookies(db, ["bank.com"])
    assert removed == 2
    assert _hosts_firefox(db) == ["shop.com"]


def test_clear_no_domains_is_noop(tmp_path):
    db = tmp_path / "Cookies"
    _make_chromium_db(db, ["bank.com"])
    assert chromium.clear_cookies(db, []) == 0
    assert _hosts_chromium(db) == ["bank.com"]


def test_clear_missing_db_is_safe(tmp_path):
    assert chromium.clear_cookies(tmp_path / "nope", ["bank.com"]) == 0
    assert firefox.clear_cookies(tmp_path / "nope", ["bank.com"]) == 0


def test_clear_wrong_schema_is_safe(tmp_path):
    db = tmp_path / "Cookies"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE other (x TEXT)")
    con.commit()
    con.close()
    assert chromium.clear_cookies(db, ["bank.com"]) == 0
