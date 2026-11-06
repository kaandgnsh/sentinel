"""Arm / disarm orchestration and the armed daemon.

Arming (elevated + passphrase):
  1. verify passphrase, derive the evidence key
  2. quit browsers and clear cookies for the operator's private domains
  3. lock the OS secret store
  4. spawn the recording daemon (elevated, so a normal user cannot kill it)
  5. lock the screen

Disarming (elevated + passphrase) flips the admin-only state file; the daemon
polls it and stops. Because the state file is admin-owned and the passphrase is
required to flip it, an ordinary user can neither stop recording nor forge a
disarm.
"""

from __future__ import annotations

import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import config as config_mod
from . import paths, vault
from .config import Config
from .crypto import Sealer, Verifier, key_from_passphrase
from .evidence import EvidenceReader, EvidenceWriter, latest_session, new_session_id
from .platforms import get_platform
from .platforms.base import quit_browsers
from .privilege import require_elevated
from .recorder import Recorder


class EngineError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# State file (admin-only)
# --------------------------------------------------------------------------

@dataclass
class State:
    armed: bool = False
    session_id: str | None = None
    pid: int | None = None
    started_at: float | None = None
    platform: str | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def read_state() -> State:
    f = paths.state_file()
    if not f.exists():
        return State()
    try:
        return State(**json.loads(f.read_text()))
    except (OSError, ValueError, TypeError):
        return State()


def write_state(state: State) -> None:
    paths.ensure_state_dir()
    f = paths.state_file()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(state.to_dict(), indent=2))
    os.replace(tmp, f)
    if sys.platform != "win32":
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass


# --------------------------------------------------------------------------
# Hands-free secret (auto-generated passphrase, admin-only)
# --------------------------------------------------------------------------

def _chown_to_operator(path: Path) -> None:
    """Give a file back to the invoking user when running under sudo/pkexec."""
    if sys.platform == "win32" or os.geteuid() != 0:
        return
    uid = gid = None
    try:
        import pwd
        sudo_user = os.environ.get("SUDO_USER")
        pkexec_uid = os.environ.get("PKEXEC_UID")
        if sudo_user:
            pw = pwd.getpwnam(sudo_user)
            uid, gid = pw.pw_uid, pw.pw_gid
        elif pkexec_uid and pkexec_uid.isdigit():
            pw = pwd.getpwuid(int(pkexec_uid))
            uid, gid = pw.pw_uid, pw.pw_gid
    except (KeyError, ImportError):
        return
    if uid is not None:
        try:
            os.chown(path, uid, gid)
        except OSError:
            pass


def read_secret() -> str | None:
    f = paths.secret_file()
    if not f.exists():
        return None
    try:
        return f.read_text().strip() or None
    except OSError:
        return None


def write_secret(passphrase: str) -> None:
    paths.ensure_state_dir()
    f = paths.secret_file()
    f.write_text(passphrase)
    if sys.platform != "win32":
        try:
            os.chmod(f, 0o600)  # root-only; stays owned by root
        except OSError:
            pass


def ensure_configured(cfg: Config) -> str:
    """Return a usable passphrase, auto-provisioning one on first use.

    In hands-free (auto_unlock) mode the passphrase is generated once and kept
    in an admin-only file, so arming needs only admin rights. Must run elevated
    (it writes the admin-only state dir).
    """
    secret = read_secret()
    if cfg.is_configured and secret and cfg.check_passphrase(secret):
        return secret
    # First run (or missing/mismatched secret): generate and persist.
    passphrase = secrets.token_urlsafe(24)
    cfg.set_passphrase(passphrase)
    cfg.auto_unlock = True
    cfg_path = config_mod.save(cfg)
    _chown_to_operator(cfg_path)
    write_secret(passphrase)
    return passphrase


# --------------------------------------------------------------------------
# Reversible private-site logout (decoy mode)
# --------------------------------------------------------------------------

def stash_private_sites(cfg: Config, home: Path | None = None) -> tuple[int, int]:
    """Quit browsers and move private-site sessions into the vault (reversible).

    Returns (stashed_cookie_rows, stashed_origin_dirs).
    """
    if not cfg.private_domains:
        return (0, 0)
    home = home or paths.real_user_home()
    if cfg.quit_browsers:
        quit_browsers()
        time.sleep(1.0)  # let them release the cookie / IndexedDB files
    manifest = vault.stash(cfg.private_domains, home)
    cookies = sum(len(e["rows"]) for e in manifest.get("cookies", []))
    dirs = len(manifest.get("dirs", []))
    return (cookies, dirs)


# --------------------------------------------------------------------------
# Arm / disarm / status
# --------------------------------------------------------------------------

@dataclass
class ArmResult:
    session_id: str
    stashed_cookies: int
    stashed_dirs: int
    secrets_locked: bool
    screen_locked: bool


def arm(cfg: Config, passphrase: str) -> ArmResult:
    require_elevated()
    if not cfg.is_configured or not cfg.check_passphrase(passphrase):
        raise EngineError("Passphrase does not match. Run `sentinel setup` first.")
    state = read_state()
    if state.armed:
        raise EngineError("Already armed. Disarm first with `sentinel off`.")

    paths.ensure_state_dir()
    platform = get_platform()
    home = paths.real_user_home()

    stashed_cookies, stashed_dirs = stash_private_sites(cfg, home)
    secrets_locked = platform.lock_secrets() if cfg.lock_secrets else False

    session_id = new_session_id()
    pid = _spawn_daemon(session_id, passphrase)

    write_state(State(armed=True, session_id=session_id, pid=pid,
                      started_at=time.time(), platform=platform.name))

    # Decoy mode leaves your session open by default; only lock if asked.
    screen_locked = platform.lock_screen() if cfg.lock_screen else False
    return ArmResult(session_id=session_id, stashed_cookies=stashed_cookies,
                     stashed_dirs=stashed_dirs, secrets_locked=secrets_locked,
                     screen_locked=screen_locked)


def disarm(cfg: Config, passphrase: str) -> str:
    require_elevated()
    if not cfg.is_configured or not cfg.check_passphrase(passphrase):
        raise EngineError("Passphrase does not match.")
    state = read_state()
    if not state.armed:
        raise EngineError("Not currently armed.")

    # Flip the admin-only flag; the daemon polls and stops on its own.
    session_id = state.session_id or ""
    write_state(State(armed=False, session_id=session_id, pid=state.pid,
                      started_at=state.started_at, platform=state.platform))

    _wait_for_daemon_exit(state.pid, timeout=8.0)

    # Put the private-site sessions back so you're logged in again.
    vault.restore()
    return session_id


def status() -> State:
    return read_state()


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

@dataclass
class ReportSummary:
    session_id: str
    started_at: float | None
    stopped_at: float | None
    counts: dict
    snapshots: list[Path]


def report(cfg: Config, passphrase: str, *, session_id: str | None = None,
           out_dir: Path | None = None) -> ReportSummary:
    require_elevated()
    if not cfg.is_configured or not cfg.check_passphrase(passphrase):
        raise EngineError("Passphrase does not match.")
    assert cfg.verifier is not None
    key = key_from_passphrase(passphrase, Verifier.from_dict(cfg.verifier))
    sealer = Sealer(key)

    if session_id:
        session_path = paths.session_dir(session_id)
    else:
        session_path = latest_session(paths.evidence_dir())
    if not session_path or not session_path.exists():
        raise EngineError("No recorded session found.")

    reader = EvidenceReader(session_path, sealer)
    manifest = reader.manifest()
    counts: dict[str, int] = {}
    for ev in reader.events():
        counts[ev["kind"]] = counts.get(ev["kind"], 0) + 1

    out_dir = out_dir or (session_path / "decrypted")
    snapshots = reader.extract_snapshots(out_dir)
    return ReportSummary(
        session_id=session_path.name,
        started_at=manifest.get("started_at"),
        stopped_at=manifest.get("stopped_at"),
        counts=counts,
        snapshots=snapshots,
    )


# --------------------------------------------------------------------------
# Daemon
# --------------------------------------------------------------------------

def _spawn_daemon(session_id: str, passphrase: str) -> int:
    """Launch the recorder as a detached, elevated child; feed passphrase via stdin."""
    args = [sys.executable, "-m", "sentinel", "_daemon", session_id]
    kwargs: dict = {"stdin": subprocess.PIPE}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED | NEW_GROUP
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(args, **kwargs)
    assert proc.stdin is not None
    proc.stdin.write((passphrase + "\n").encode("utf-8"))
    proc.stdin.flush()
    proc.stdin.close()
    return proc.pid


def _wait_for_daemon_exit(pid: int | None, timeout: float) -> None:
    if not pid:
        return
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _pid_alive(pid):
            return
        time.sleep(0.25)
    # Fallback: force it down (we are elevated here).
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, check=False)
        else:
            os.kill(pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"],
                           capture_output=True, text=True, check=False)
        return str(pid) in r.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def run_daemon(session_id: str) -> int:
    """Daemon entry point (invoked as ``sentinel _daemon <id>``).

    Reads the passphrase from stdin, records until the admin-only state file is
    flipped to disarmed (or a SIGTERM arrives), then exits.
    """
    passphrase = sys.stdin.readline().rstrip("\n")
    cfg = config_mod.load()
    if not cfg.is_configured or not cfg.check_passphrase(passphrase):
        return 2
    assert cfg.verifier is not None
    key = key_from_passphrase(passphrase, Verifier.from_dict(cfg.verifier))
    sealer = Sealer(key)

    platform = get_platform()
    writer = EvidenceWriter(paths.session_dir(session_id), sealer,
                            platform=platform.name)

    stop = threading.Event()
    hotkey_disarmed = {"fired": False}

    def on_hotkey() -> None:
        # The combo is the secret in "direct" mode; "password" additionally
        # requires a GUI passphrase prompt (best effort on the user's session).
        if cfg.hotkey.mode == "password":
            entered = _prompt_gui_password()
            if entered is None or not cfg.check_passphrase(entered):
                return
        st = read_state()
        write_state(State(armed=False, session_id=st.session_id, pid=st.pid,
                          started_at=st.started_at, platform=st.platform))
        hotkey_disarmed["fired"] = True
        stop.set()

    recorder = Recorder(platform, writer, cfg, on_hotkey=on_hotkey)
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    def poll_state() -> None:
        while not stop.wait(1.0):
            st = read_state()
            if not st.armed or st.session_id != session_id:
                stop.set()
                return

    threading.Thread(target=poll_state, name="sentinel-statepoll",
                     daemon=True).start()
    recorder.run_forever(stop)

    # Terminal disarm restores the vault in disarm(); a hotkey disarm happens
    # here inside the daemon, so restore the private-site sessions now.
    if hotkey_disarmed["fired"]:
        vault.restore()
    return 0


def _prompt_gui_password() -> str | None:
    """Best-effort GUI passphrase prompt on the operator's desktop session."""
    import shutil

    user = os.environ.get("SUDO_USER")
    env_display = os.environ.get("DISPLAY", ":0")
    for tool, args in (
        ("kdialog", ["--password", "sentinel: enter passphrase to disarm"]),
        ("zenity", ["--password", "--title=sentinel"]),
    ):
        if not shutil.which(tool):
            continue
        cmd = [tool, *args]
        if user and shutil.which("sudo"):
            cmd = ["sudo", "-u", user, "env", f"DISPLAY={env_display}",
                   f"XDG_RUNTIME_DIR=/run/user/{_uid_of(user)}", *cmd]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                               check=False)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 0:
            return r.stdout.rstrip("\n")
    return None


def _uid_of(user: str) -> int:
    try:
        import pwd
        return pwd.getpwnam(user).pw_uid
    except (KeyError, ImportError):
        return 1000
