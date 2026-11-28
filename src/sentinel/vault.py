"""Reversible session vault.

Decoy mode must make the private sites look logged out *without destroying*
their sessions, so that disarming logs you straight back in. The vault moves the
relevant browser session data aside into an admin-only stash while armed, and
puts it back on disarm:

* **Cookies** (Chromium ``cookies`` / Firefox ``moz_cookies``): matching rows are
  copied out and deleted, then re-inserted on restore (schema-agnostic).
* **IndexedDB** (per-origin directory, how WhatsApp Web keeps its login): the
  origin's directory is moved into the stash and moved back on restore.

Everything is keyed off the configured private domains; untouched sites keep
working, so your own session still looks normal.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import sqlite3
import sys
import uuid
from pathlib import Path

from . import paths
from .browsers import chromium, firefox, host_matches

MANIFEST = "vault.json"


# --------------------------------------------------------------------------
# value (de)serialization — cookie rows can contain BLOBs
# --------------------------------------------------------------------------

def _enc(value):
    if isinstance(value, bytes):
        return {"__b64__": base64.b64encode(value).decode()}
    return value


def _dec(value):
    if isinstance(value, dict) and "__b64__" in value:
        return base64.b64decode(value["__b64__"])
    return value


# --------------------------------------------------------------------------
# cookies
# --------------------------------------------------------------------------

def _restore_owner(db: Path, st: os.stat_result | None) -> None:
    """Editing as root may create -journal/-wal files owned by root next to the
    user's cookie DB; the browser then can't write it ("database is locked/
    readonly"). Hand every sibling back to the DB's owner."""
    if st is None or sys.platform == "win32" or not hasattr(os, "geteuid") \
            or os.geteuid() != 0:
        return
    for f in (db, *(db.with_name(db.name + s) for s in ("-journal", "-wal", "-shm"))):
        try:
            if f.exists():
                os.chown(f, st.st_uid, st.st_gid)
        except OSError:
            pass


def _connect(db: Path):
    con = sqlite3.connect(str(db), timeout=10)
    return con


def _stash_cookies(db: Path, table: str, host_col: str, domains: list[str]) -> dict | None:
    if not db.exists():
        return None
    st = db.stat()
    try:
        return _stash_cookies_inner(db, table, host_col, domains)
    except sqlite3.DatabaseError:
        return None  # locked by a still-running browser / not a cookie DB
    finally:
        _restore_owner(db, st)


def _stash_cookies_inner(db: Path, table: str, host_col: str,
                         domains: list[str]) -> dict | None:
    con = _connect(db)
    try:
        cur = con.cursor()
        try:
            cols = [r[1] for r in cur.execute(f"PRAGMA table_info({table})")]
        except sqlite3.OperationalError:
            return None
        if host_col not in cols:
            return None
        collist = ", ".join(cols)
        rows = []
        kill = []
        for row in cur.execute(f"SELECT rowid, {collist} FROM {table}"):
            rowid, values = row[0], row[1:]
            host = values[cols.index(host_col)]
            if any(host_matches(str(host), d) for d in domains):
                rows.append([_enc(v) for v in values])
                kill.append(rowid)
        if not kill:
            return None
        cur.executemany(f"DELETE FROM {table} WHERE rowid = ?", [(k,) for k in kill])
        con.commit()
        return {"db": str(db), "table": table, "columns": cols, "rows": rows}
    finally:
        con.close()


def _restore_cookies(entry: dict) -> int:
    db = Path(entry["db"])
    if not db.exists():
        return 0
    st = db.stat()
    try:
        return _restore_cookies_inner(db, entry)
    finally:
        _restore_owner(db, st)


def _restore_cookies_inner(db: Path, entry: dict) -> int:
    cols = entry["columns"]
    table = entry["table"]
    placeholders = ", ".join("?" for _ in cols)
    collist = ", ".join(cols)
    con = _connect(db)
    try:
        cur = con.cursor()
        data = [tuple(_dec(v) for v in row) for row in entry["rows"]]
        cur.executemany(
            f"INSERT OR REPLACE INTO {table} ({collist}) VALUES ({placeholders})", data)
        con.commit()
        return len(data)
    finally:
        con.close()


# --------------------------------------------------------------------------
# IndexedDB (per-origin directories)
# --------------------------------------------------------------------------

def _chromium_profile_dir(cookie_db: Path) -> Path:
    return cookie_db.parent.parent if cookie_db.parent.name == "Network" else cookie_db.parent


def _stash_dirs(origin_dirs: list[Path], vault_dir: Path, manifest: dict,
               save) -> int:
    moved = 0
    for src in origin_dirs:
        if not src.exists():
            continue
        token = uuid.uuid4().hex
        # Record first, then move: a crash mid-way never loses track of data.
        manifest["dirs"].append({"original": str(src), "stashed": token})
        save()
        shutil.move(str(src), str(vault_dir / token))
        moved += 1
    return moved


def _chromium_idb_dirs(profile_dir: Path, domains: list[str]) -> list[Path]:
    idb = profile_dir / "IndexedDB"
    if not idb.exists():
        return []
    out = []
    for entry in idb.iterdir():
        # names look like: https_web.whatsapp.com_0.indexeddb.leveldb (+ .blob)
        name = entry.name
        if not name.startswith(("https_", "http_")):
            continue
        host = name.split("_", 1)[1].rsplit("_", 1)[0]
        if any(host_matches(host, d) for d in domains):
            out.append(entry)
    return out


def _firefox_idb_dirs(profile_dir: Path, domains: list[str]) -> list[Path]:
    base = profile_dir / "storage" / "default"
    if not base.exists():
        return []
    out = []
    for entry in base.iterdir():
        # names look like: https+++web.whatsapp.com
        if "+++" not in entry.name:
            continue
        host = entry.name.split("+++", 1)[1].split("^", 1)[0]
        if any(host_matches(host, d) for d in domains):
            out.append(entry)
    return out


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------

def _load(vault_dir: Path) -> dict:
    mpath = vault_dir / MANIFEST
    if mpath.exists():
        try:
            m = json.loads(mpath.read_text())
            m.setdefault("cookies", [])
            m.setdefault("dirs", [])
            return m
        except (OSError, ValueError):
            pass
    return {"cookies": [], "dirs": []}


def _save(vault_dir: Path, manifest: dict) -> None:
    mpath = vault_dir / MANIFEST
    tmp = mpath.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest))
    if sys.platform != "win32":
        os.chmod(tmp, 0o600)
    os.replace(tmp, mpath)


def pending(vault_dir: Path | None = None) -> bool:
    """True if hidden sessions are waiting to be restored."""
    vault_dir = vault_dir or paths.vault_dir()
    m = _load(vault_dir)
    return bool(m["cookies"] or m["dirs"])


def stash(domains: list[str], home: Path | None = None,
          vault_dir: Path | None = None) -> dict:
    """Move private-site sessions into the stash. Returns what this call hid.

    Safe to call while an earlier stash is still pending (e.g. re-arm after a
    crash or reboot): new entries are added, nothing already hidden is lost.
    """
    vault_dir = vault_dir or paths.vault_dir()
    vault_dir.mkdir(parents=True, exist_ok=True)
    added: dict = {"cookies": [], "dirs": []}
    if not domains:
        return added
    manifest = _load(vault_dir)
    before_dirs = len(manifest["dirs"])

    def save():
        _save(vault_dir, manifest)

    for prof in chromium.discover_profiles(home):
        entry = _stash_cookies(prof.cookie_db, "cookies", "host_key", domains)
        if entry:
            manifest["cookies"].append(entry)
            added["cookies"].append(entry)
            save()
        idb = _chromium_idb_dirs(_chromium_profile_dir(prof.cookie_db), domains)
        _stash_dirs(idb, vault_dir, manifest, save)

    for prof in firefox.discover_profiles(home):
        entry = _stash_cookies(prof.cookie_db, "moz_cookies", "host", domains)
        if entry:
            manifest["cookies"].append(entry)
            added["cookies"].append(entry)
            save()
        idb = _firefox_idb_dirs(prof.cookie_db.parent, domains)
        _stash_dirs(idb, vault_dir, manifest, save)

    added["dirs"] = manifest["dirs"][before_dirs:]
    save()
    return added


def restore(vault_dir: Path | None = None) -> dict:
    """Put stashed sessions back. Returns counts of what was restored.

    Entries that fail (e.g. a DB still locked) stay in the manifest so a later
    call can retry; nothing is dropped silently.
    """
    vault_dir = vault_dir or paths.vault_dir()
    if not (vault_dir / MANIFEST).exists():
        return {"cookies": 0, "dirs": 0}
    manifest = _load(vault_dir)

    cookies = 0
    left_cookies = []
    # Oldest first: a re-arm stash must not win over the original session.
    for e in reversed(manifest["cookies"]):
        try:
            cookies += _restore_cookies(e)
        except sqlite3.DatabaseError:
            left_cookies.append(e)
    dirs = 0
    left_dirs = []
    for d in manifest["dirs"]:
        stashed = vault_dir / d["stashed"]
        original = Path(d["original"])
        if not stashed.exists():
            continue
        try:
            original.parent.mkdir(parents=True, exist_ok=True)
            if original.exists():
                # whatever the intruder created meanwhile; the owner's data wins
                shutil.rmtree(original, ignore_errors=True)
            shutil.move(str(stashed), str(original))
            dirs += 1
        except OSError:
            left_dirs.append(d)

    if left_cookies or left_dirs:
        _save(vault_dir, {"cookies": list(reversed(left_cookies)), "dirs": left_dirs})
    else:
        (vault_dir / MANIFEST).unlink(missing_ok=True)
    return {"cookies": cookies, "dirs": dirs}
