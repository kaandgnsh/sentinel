"""Chromium-family cookie clearing (Chrome, Chromium, Brave, Edge, …).

Cookies live in a SQLite file named ``Cookies`` with a ``cookies`` table whose
host column is ``host_key``. We only remove rows matching the private domains.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from . import BrowserProfile, host_matches


def clear_cookies(db_path: Path, domains: list[str]) -> int:
    """Delete cookie rows matching any private domain. Returns rows removed.

    Operates in place on the given SQLite file (browser must be closed).
    """
    if not domains or not Path(db_path).exists():
        return 0
    con = sqlite3.connect(str(db_path))
    try:
        cur = con.cursor()
        try:
            cur.execute("SELECT rowid, host_key FROM cookies")
        except sqlite3.OperationalError:
            return 0  # not a Chromium cookie DB / locked
        to_delete = [
            rowid for rowid, host in cur.fetchall()
            if any(host_matches(host, d) for d in domains)
        ]
        cur.executemany("DELETE FROM cookies WHERE rowid = ?",
                        [(r,) for r in to_delete])
        con.commit()
        return len(to_delete)
    finally:
        con.close()


def _user_data_roots(home: Path | None = None) -> list[Path]:
    home = home or Path.home()
    if sys.platform == "win32":
        import os
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        roaming = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        return [
            local / "Google" / "Chrome" / "User Data",
            local / "Chromium" / "User Data",
            local / "Microsoft" / "Edge" / "User Data",
            roaming / "BraveSoftware" / "Brave-Browser" / "User Data",
            local / "BraveSoftware" / "Brave-Browser" / "User Data",
        ]
    if sys.platform == "darwin":
        base = home / "Library" / "Application Support"
        return [
            base / "Google" / "Chrome",
            base / "Chromium",
            base / "Microsoft Edge",
            base / "BraveSoftware" / "Brave-Browser",
        ]
    # Linux
    cfg = home / ".config"
    return [
        cfg / "google-chrome",
        cfg / "chromium",
        cfg / "microsoft-edge",
        cfg / "BraveSoftware" / "Brave-Browser",
    ]


def discover_profiles(home: Path | None = None) -> list[BrowserProfile]:
    """Find Chromium-family cookie DBs across installed browsers/profiles."""
    profiles: list[BrowserProfile] = []
    for root in _user_data_roots(home):
        if not root.exists():
            continue
        for profile_dir in root.iterdir():
            if not profile_dir.is_dir():
                continue
            # Cookies may be at <profile>/Cookies or <profile>/Network/Cookies
            for candidate in (profile_dir / "Cookies",
                              profile_dir / "Network" / "Cookies"):
                if candidate.exists():
                    profiles.append(BrowserProfile(
                        browser="chromium",
                        name=f"{root.name}/{profile_dir.name}",
                        cookie_db=candidate,
                    ))
    return profiles
