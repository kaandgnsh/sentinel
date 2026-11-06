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
import shutil
import sqlite3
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

def _stash_cookies(db: Path, table: str, host_col: str, domains: list[str]) -> dict | None:
    if not db.exists():
        return None
    con = sqlite3.connect(str(db))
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
    cols = entry["columns"]
    table = entry["table"]
    placeholders = ", ".join("?" for _ in cols)
    collist = ", ".join(cols)
    con = sqlite3.connect(str(db))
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


def _stash_dirs(origin_dirs: list[Path], vault_dir: Path) -> list[dict]:
    moved = []
    for src in origin_dirs:
        if not src.exists():
            continue
        token = uuid.uuid4().hex
        dest = vault_dir / token
        shutil.move(str(src), str(dest))
        moved.append({"original": str(src), "stashed": token})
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

def stash(domains: list[str], home: Path | None = None,
          vault_dir: Path | None = None) -> dict:
    """Move private-site sessions into the stash. Returns the manifest."""
    vault_dir = vault_dir or (paths.state_dir() / "vault")
    vault_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict = {"cookies": [], "dirs": []}
    if not domains:
        return manifest

    for prof in chromium.discover_profiles(home):
        entry = _stash_cookies(prof.cookie_db, "cookies", "host_key", domains)
        if entry:
            manifest["cookies"].append(entry)
        idb = _chromium_idb_dirs(_chromium_profile_dir(prof.cookie_db), domains)
        manifest["dirs"] += _stash_dirs(idb, vault_dir)

    for prof in firefox.discover_profiles(home):
        entry = _stash_cookies(prof.cookie_db, "moz_cookies", "host", domains)
        if entry:
            manifest["cookies"].append(entry)
        idb = _firefox_idb_dirs(prof.cookie_db.parent, domains)
        manifest["dirs"] += _stash_dirs(idb, vault_dir)

    (vault_dir / MANIFEST).write_text(json.dumps(manifest))
    return manifest


def restore(vault_dir: Path | None = None) -> dict:
    """Put stashed sessions back. Returns counts of what was restored."""
    vault_dir = vault_dir or (paths.state_dir() / "vault")
    mpath = vault_dir / MANIFEST
    if not mpath.exists():
        return {"cookies": 0, "dirs": 0}
    manifest = json.loads(mpath.read_text())

    cookies = sum(_restore_cookies(e) for e in manifest.get("cookies", []))

    dirs = 0
    for d in manifest.get("dirs", []):
        stashed = vault_dir / d["stashed"]
        original = Path(d["original"])
        if stashed.exists():
            original.parent.mkdir(parents=True, exist_ok=True)
            if original.exists():
                shutil.rmtree(original, ignore_errors=True)
            shutil.move(str(stashed), str(original))
            dirs += 1

    mpath.unlink(missing_ok=True)
    return {"cookies": cookies, "dirs": dirs}
