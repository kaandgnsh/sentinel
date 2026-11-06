"""Filesystem locations used by sentinel.

Two kinds of directory:

* **config dir** — per-user, world-readable is fine (it only holds the
  passphrase *verifier*, never the key). Lives in the usual per-OS config home.
* **state dir** — admin/root-owned, holds the encrypted evidence and the armed
  state file. Must not be writable by an ordinary user, so that a snoop cannot
  tamper with evidence or the armed flag.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP = "sentinel"


def real_user_home() -> Path:
    """Home of the human operator, even when running under ``sudo``.

    Under sudo, ``Path.home()`` points at root's home, but the operator's
    browser profiles and config live in the invoking user's home. Resolve it
    from ``SUDO_USER`` when present.
    """
    if sys.platform != "win32":
        try:
            import pwd
            sudo_user = os.environ.get("SUDO_USER")
            if sudo_user:
                return Path(pwd.getpwnam(sudo_user).pw_dir)
            # pkexec does not set SUDO_USER but does set PKEXEC_UID.
            pkexec_uid = os.environ.get("PKEXEC_UID")
            if pkexec_uid and pkexec_uid.isdigit():
                return Path(pwd.getpwuid(int(pkexec_uid)).pw_dir)
        except (KeyError, ImportError):
            pass
    return Path.home()


def operator_ids() -> tuple[int, int] | None:
    """(uid, gid) of the human operator when running under sudo/pkexec, else None."""
    if sys.platform == "win32":
        return None
    try:
        import pwd
        sudo_user = os.environ.get("SUDO_USER")
        if sudo_user:
            pw = pwd.getpwnam(sudo_user)
            return (pw.pw_uid, pw.pw_gid)
        pkexec_uid = os.environ.get("PKEXEC_UID")
        if pkexec_uid and pkexec_uid.isdigit():
            pw = pwd.getpwuid(int(pkexec_uid))
            return (pw.pw_uid, pw.pw_gid)
    except (KeyError, ImportError):
        return None
    return None


def chown_to_operator(path: Path) -> None:
    """Give a path back to the human operator when running elevated.

    Config lives in the user's home; if we create it while root (during
    `sudo sentinel`), it must end up owned by the user — otherwise the user
    can no longer run `sentinel setup` themselves.
    """
    if sys.platform == "win32":
        return
    try:
        if os.geteuid() != 0:
            return
    except AttributeError:
        return
    ids = operator_ids()
    if ids is None:
        return
    try:
        os.chown(path, ids[0], ids[1])
    except OSError:
        pass


def config_dir() -> Path:
    """Per-user configuration directory.

    Resolved against the operator's real home so that ``sentinel setup`` (run as
    the user) and ``sudo sentinel on`` (run elevated) agree on one location.
    """
    home = real_user_home()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(home / "AppData" / "Roaming")
        return Path(base) / APP
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / APP
    # Linux / other POSIX. Honour XDG only when it clearly belongs to this home.
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and Path(xdg).is_relative_to(home):
        return Path(xdg) / APP
    return home / ".config" / APP


def state_dir() -> Path:
    """Admin/root-owned directory for evidence and the armed-state file."""
    if sys.platform == "win32":
        base = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
        return Path(base) / APP
    if sys.platform == "darwin":
        return Path("/Library/Application Support") / APP
    return Path("/var/lib") / APP


def config_file() -> Path:
    return config_dir() / "config.json"


def state_file() -> Path:
    return state_dir() / "state.json"


def secret_file() -> Path:
    """Admin-only file holding the auto-generated passphrase for hands-free use."""
    return state_dir() / "secret"


def evidence_dir() -> Path:
    return state_dir() / "evidence"


def session_dir(session_id: str) -> Path:
    return evidence_dir() / session_id


def ensure_config_dir() -> Path:
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def ensure_state_dir() -> Path:
    """Create the state dir with restrictive permissions (best effort)."""
    d = state_dir()
    d.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    evd = evidence_dir()
    evd.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        try:
            os.chmod(evd, 0o700)
        except OSError:
            pass
    return d
