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
            local / "BraveSoftware" / "Brave-Browser" / "User Data",
            roaming / "BraveSoftware" / "Brave-Browser" / "User Data",
            local / "Vivaldi" / "User Data",
            roaming / "Opera Software" / "Opera Stable",
            roaming / "Opera Software" / "Opera GX Stable",
        ]
    if sys.platform == "darwin":
        base = home / "Library" / "Application Support"
        return [
            base / "Google" / "Chrome",
            base / "Chromium",
            base / "Microsoft Edge",
            base / "BraveSoftware" / "Brave-Browser",
            base / "Vivaldi",
            base / "com.operasoftware.Opera",
        ]
    # Linux: native, then Flatpak sandboxes
    cfg = home / ".config"
    flat = home / ".var" / "app"
    return [
        cfg / "google-chrome",
        cfg / "chromium",
        cfg / "microsoft-edge",
        cfg / "BraveSoftware" / "Brave-Browser",
        cfg / "vivaldi",
        cfg / "opera",
        cfg / "thorium",
        flat / "com.google.Chrome" / "config" / "google-chrome",
        flat / "org.chromium.Chromium" / "config" / "chromium",
        flat / "com.brave.Browser" / "config" / "BraveSoftware" / "Brave-Browser",
        flat / "com.microsoft.Edge" / "config" / "microsoft-edge",
        flat / "com.vivaldi.Vivaldi" / "config" / "vivaldi",
    ]


def discover_profiles(home: Path | None = None) -> list[BrowserProfile]:
    """Find Chromium-family cookie DBs across installed browsers/profiles."""
    profiles: list[BrowserProfile] = []
    for root in _user_data_roots(home):
        if not root.exists():
            continue
        # Opera keeps its single profile directly in the root dir.
        for profile_dir in [root, *sorted(p for p in root.iterdir() if p.is_dir())]:
            # Cookies may be at <profile>/Cookies or <profile>/Network/Cookies
            for candidate in (profile_dir / "Network" / "Cookies",
                              profile_dir / "Cookies"):
                if candidate.is_file():
                    profiles.append(BrowserProfile(
                        browser="chromium",
                        name=f"{root.name}/{profile_dir.name}",
                        cookie_db=candidate,
                    ))
                    break
    return profiles
