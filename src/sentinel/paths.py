"""Filesystem locations used by sentinel.

Everything security-relevant lives in one **admin/root-owned state dir**:

* ``config.json``   — settings + passphrase verifier (admin-only, 0600). It is
  *not* in the user's home: anything the user account can write, an intruder
  sitting at the unlocked session can write too.
* ``state.json``    — armed flag the daemon polls (admin-only).
* ``secret``        — hands-free passphrase (admin-only).
* ``evidence/``     — encrypted sessions (admin-only, 0700).
* ``vault/``        — hidden private-site sessions while armed (admin-only).
* ``status.json`` / ``settings.json`` — world-readable mirrors without secrets,
  so the tray app and ``sentinel status`` work without elevation.

The dir itself is 0755 (names listable, contents protected per file); on
Windows the ProgramData default ACL (Users may read and create) is replaced by
Administrators/SYSTEM full control + Users read on the public files only.

``SENTINEL_STATE_DIR`` overrides the location (tests, sandboxes).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

APP = "sentinel"

# Well-known SIDs, locale-independent (group names differ per Windows language).
_SID_ADMINS = "*S-1-5-32-544"
_SID_SYSTEM = "*S-1-5-18"
_SID_USERS = "*S-1-5-32-545"


def _operator_pw():
    """pwd entry of the human operator when running under sudo/pkexec, else None."""
    if sys.platform == "win32":
        return None
    try:
        import pwd
        sudo_user = os.environ.get("SUDO_USER")
        if sudo_user and sudo_user != "root":
            return pwd.getpwnam(sudo_user)
        # pkexec does not set SUDO_USER but does set PKEXEC_UID.
        pkexec_uid = os.environ.get("PKEXEC_UID")
        if pkexec_uid and pkexec_uid.isdigit():
            return pwd.getpwuid(int(pkexec_uid))
        # The daemon / guard service get the operator from their own state.
        op = os.environ.get("SENTINEL_OPERATOR_UID")
        if op and op.isdigit():
            return pwd.getpwuid(int(op))
    except (KeyError, ImportError):
        return None
    return None


def real_user_home() -> Path:
    """Home of the human operator, even when running under ``sudo``/``pkexec``."""
    pw = _operator_pw()
    return Path(pw.pw_dir) if pw else Path.home()


def operator_ids() -> tuple[int, int] | None:
    """(uid, gid) of the human operator when running elevated, else None."""
    pw = _operator_pw()
    return (pw.pw_uid, pw.pw_gid) if pw else None


def operator_uid() -> int | None:
    """UID of the person at the keyboard (the invoking user, not root)."""
    if sys.platform == "win32":
        return None
    ids = operator_ids()
    if ids:
        return ids[0]
    getuid = getattr(os, "getuid", None)
    if getuid is None:
        return None
    uid = getuid()
    return uid if uid != 0 else None


def chown_to_operator(path: Path) -> None:
    """Give a path back to the human operator when running elevated."""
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


def legacy_config_file() -> Path:
    """Where sentinel <= 0.2 kept its config (user-writable, migrated on use)."""
    home = real_user_home()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(home / "AppData" / "Roaming")
        return Path(base) / APP / "config.json"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / APP / "config.json"
    return home / ".config" / APP / "config.json"


def state_dir() -> Path:
    """Admin/root-owned directory for config, evidence and the armed flag."""
    override = os.environ.get("SENTINEL_STATE_DIR")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
        return Path(base) / APP
    if sys.platform == "darwin":
        return Path("/Library/Application Support") / APP
    return Path("/var/lib") / APP


def config_file() -> Path:
    return state_dir() / "config.json"


def public_settings_file() -> Path:
    return state_dir() / "settings.json"


def state_file() -> Path:
    return state_dir() / "state.json"


def public_status_file() -> Path:
    return state_dir() / "status.json"


def secret_file() -> Path:
    """Admin-only file holding the auto-generated passphrase for hands-free use."""
    return state_dir() / "secret"


def evidence_dir() -> Path:
    return state_dir() / "evidence"


def vault_dir() -> Path:
    return state_dir() / "vault"


def session_dir(session_id: str) -> Path:
    return evidence_dir() / session_id


def user_reports_dir() -> Path:
    """Where decrypted HTML reports land: the operator's own, private data dir."""
    home = real_user_home()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
        return Path(base) / APP / "reports"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / APP / "reports"
    return home / ".local" / "share" / APP / "reports"


def _icacls(path: Path, *args: str) -> None:
    try:
        subprocess.run(["icacls", str(path), *args], capture_output=True,
                       check=False, timeout=15)
    except (OSError, subprocess.SubprocessError):
        pass


def harden_windows_dir(d: Path) -> None:
    """Admins + SYSTEM full control, Users may only list the dir itself."""
    _icacls(d, "/inheritance:r", "/grant:r",
            f"{_SID_ADMINS}:(OI)(CI)F", f"{_SID_SYSTEM}:(OI)(CI)F",
            f"{_SID_USERS}:(RX)")


def make_public(path: Path) -> None:
    """Let ordinary users read one file (status/settings mirrors)."""
    if sys.platform == "win32":
        _icacls(path, "/grant", f"{_SID_USERS}:R")
    else:
        try:
            os.chmod(path, 0o644)
        except OSError:
            pass


def make_private(path: Path) -> None:
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def ensure_state_dir() -> Path:
    """Create the state dir tree with restrictive permissions (best effort)."""
    d = state_dir()
    fresh = not d.exists()
    d.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        if fresh or not (d / ".hardened").exists():
            harden_windows_dir(d)
            try:
                (d / ".hardened").write_text("1")
            except OSError:
                pass
    else:
        try:
            os.chmod(d, 0o755)
        except OSError:
            pass
    for sub in (evidence_dir(), vault_dir()):
        sub.mkdir(parents=True, exist_ok=True)
        if sys.platform != "win32":
            try:
                os.chmod(sub, 0o700)
            except OSError:
                pass
    return d


def atomic_write(path: Path, text: str, *, public: bool = False) -> None:
    """Write via a temp file + rename so readers never see a torn file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    if public:
        make_public(tmp)
    else:
        make_private(tmp)
    os.replace(tmp, path)
    if public and sys.platform == "win32":
        make_public(path)
