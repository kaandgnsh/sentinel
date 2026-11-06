"""Firefox cookie clearing.

Cookies live in ``cookies.sqlite`` with a ``moz_cookies`` table whose host
column is ``host``. We only remove rows matching the private domains.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from . import BrowserProfile, host_matches


def clear_cookies(db_path: Path, domains: list[str]) -> int:
    if not domains or not Path(db_path).exists():
        return 0
    con = sqlite3.connect(str(db_path))
    try:
        cur = con.cursor()
        try:
            cur.execute("SELECT id, host FROM moz_cookies")
        except sqlite3.OperationalError:
            return 0
        to_delete = [
            cid for cid, host in cur.fetchall()
            if any(host_matches(host, d) for d in domains)
        ]
        cur.executemany("DELETE FROM moz_cookies WHERE id = ?",
                        [(c,) for c in to_delete])
        con.commit()
        return len(to_delete)
    finally:
        con.close()


def _profile_roots(home: Path | None = None) -> list[Path]:
    home = home or Path.home()
    if sys.platform == "win32":
        import os
        roaming = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        return [roaming / "Mozilla" / "Firefox" / "Profiles"]
    if sys.platform == "darwin":
        return [home / "Library" / "Application Support" / "Firefox" / "Profiles"]
    return [home / ".mozilla" / "firefox"]


def discover_profiles(home: Path | None = None) -> list[BrowserProfile]:
    profiles: list[BrowserProfile] = []
    for root in _profile_roots(home):
        if not root.exists():
            continue
        for profile_dir in root.iterdir():
            db = profile_dir / "cookies.sqlite"
            if db.exists():
                profiles.append(BrowserProfile(
                    browser="firefox",
                    name=profile_dir.name,
                    cookie_db=db,
                ))
    return profiles
