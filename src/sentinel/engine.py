"""Arm / disarm orchestration and the armed daemon.

Arming (elevated, **no passphrase needed** — evidence is encrypted to the
owner's public key):
  1. recover from a crashed/rebooted earlier session if needed
  2. quit browsers and move private-site sessions into the admin-only vault
  3. lock the OS secret store
  4. spawn the recording daemon (elevated, so a normal user cannot kill it)
  5. optionally lock the screen

Disarming (elevated; plus the passphrase in manual mode) flips the admin-only
state file; the daemon polls it and stops; the vault is restored. Because the
state file is admin-owned, an ordinary user can neither stop recording nor
forge a disarm.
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
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import config as config_mod
from . import paths, textlog, vault
from .config import Config
from .crypto import Sealer, Verifier, key_from_passphrase, unwrap_session_key, wrap_session_key
from .evidence import (
    Event,
    EvidenceReader,
    EvidenceWriter,
    Integrity,
    latest_session,
    list_sessions,
    new_session_id,
    purge_sessions,
)
from .platforms import get_platform
from .platforms.base import quit_browsers
from .privilege import require_elevated
from .recorder import Recorder


class EngineError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# State file (admin-only) + public mirror
# --------------------------------------------------------------------------

@dataclass
class State:
    armed: bool = False
    session_id: str | None = None
    pid: int | None = None
    started_at: float | None = None
    platform: str | None = None
    reason: str | None = None          # manual | idle | sleep | bluetooth | reboot | gui
    disarm_source: str | None = None   # cli | gui | hotkey | bluetooth
    disarm_at: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> State:
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})

    @property
    def alive(self) -> bool:
        return bool(self.armed and self.pid and _pid_alive(self.pid))


def _read_json(f: Path) -> dict | None:
    try:
        data = json.loads(f.read_text())
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def read_state() -> State:
    data = _read_json(paths.state_file())
    if data is None:  # not elevated: the world-readable mirror
        data = _read_json(paths.public_status_file())
    return State.from_dict(data) if data else State()


def write_state(state: State) -> None:
    paths.ensure_state_dir()
    paths.atomic_write(paths.state_file(), json.dumps(state.to_dict(), indent=2))
    public = {k: getattr(state, k) for k in
              ("armed", "session_id", "pid", "started_at", "platform", "reason")}
    public["updated_at"] = time.time()
    paths.atomic_write(paths.public_status_file(), json.dumps(public, indent=2),
                       public=True)


# --------------------------------------------------------------------------
# Hands-free secret (auto-generated passphrase, admin-only)
# --------------------------------------------------------------------------

def read_secret() -> str | None:
    f = paths.secret_file()
    try:
        return f.read_text().strip() or None
    except OSError:
        return None


def write_secret(passphrase: str) -> None:
    paths.ensure_state_dir()
    paths.atomic_write(paths.secret_file(), passphrase)


def ensure_configured(cfg: Config) -> str:
    """Return a usable passphrase in hands-free mode, provisioning on first use.

    Reuses the stored secret whenever it still matches — a regenerated secret
    would make earlier sessions unreadable. Must run elevated.
    """
    secret = read_secret()
    if secret and cfg.check_passphrase(secret):
        if cfg.keypair is None:
            cfg.ensure_keypair(secret)
            config_mod.save(cfg)
        return secret
    if secret and cfg.verifier is None:
        cfg.set_passphrase(secret)
        cfg.auto_unlock = True
        config_mod.save(cfg)
        return secret
    passphrase = secrets.token_urlsafe(24)
    cfg.set_passphrase(passphrase, old=secret)
    cfg.auto_unlock = True
    config_mod.save(cfg)
    write_secret(passphrase)
    return passphrase


def unlock_passphrase(cfg: Config, given: str | None) -> str | None:
    """The passphrase for disarm/report: typed (manual mode) or stored (auto)."""
    if given:
        return given
    if cfg.auto_unlock:
        return read_secret()
    return None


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
        quit_browsers(uid=paths.operator_uid())
    added = vault.stash(cfg.private_domains, home)
    cookies = sum(len(e["rows"]) for e in added.get("cookies", []))
    return (cookies, len(added.get("dirs", [])))


def restore_private_sites(cfg: Config) -> dict:
    """Close browsers the intruder may have opened, then put sessions back."""
    if not vault.pending():
        return {"cookies": 0, "dirs": 0}
    if cfg.quit_browsers:
        quit_browsers(uid=paths.operator_uid())
    return vault.restore()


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
    recovered: bool = False
    purged: list[str] = field(default_factory=list)


def _ensure_ready(cfg: Config) -> None:
    if cfg.auto_unlock:
        ensure_configured(cfg)
    if not cfg.is_configured:
        raise EngineError("Not set up yet. Run `sentinel setup --manual` first.")


def arm(cfg: Config, passphrase: str | None = None, *, reason: str = "manual") -> ArmResult:
    """Arm guard mode. ``passphrase`` is accepted for compatibility but unused."""
    require_elevated()
    _ensure_ready(cfg)
    state = read_state()
    recovered = False
    if state.armed:
        if state.alive:
            raise EngineError("Already armed. Disarm first with `sentinel off`.")
        recovered = True  # daemon died (crash / reboot): take over, vault merges

    paths.ensure_state_dir()
    purged = purge_sessions(paths.evidence_dir(), cfg.retention_days)
    if purged:
        write_sessions_index()
    platform = get_platform()
    home = paths.real_user_home()

    stashed_cookies, stashed_dirs = stash_private_sites(cfg, home)
    try:
        secrets_locked = platform.lock_secrets() if cfg.lock_secrets else False
        session_id = _unique_session_id()
        pid = _spawn_daemon(session_id, reason, recovered)
        write_state(State(armed=True, session_id=session_id, pid=pid,
                          started_at=time.time(), platform=platform.name, reason=reason))
    except BaseException:
        restore_private_sites(cfg)  # never leave the owner logged out on failure
        raise

    # Decoy mode leaves your session open by default; only lock if asked.
    screen_locked = platform.lock_screen() if cfg.lock_screen else False
    return ArmResult(session_id=session_id, stashed_cookies=stashed_cookies,
                     stashed_dirs=stashed_dirs, secrets_locked=secrets_locked,
                     screen_locked=screen_locked, recovered=recovered, purged=purged)


@dataclass
class DisarmResult:
    session_id: str
    counts: dict
    restored: dict
    was_running: bool


def disarm(cfg: Config, passphrase: str | None, *, source: str = "cli") -> DisarmResult:
    require_elevated()
    if not cfg.auto_unlock or passphrase:
        if not cfg.check_passphrase(passphrase or ""):
            raise EngineError("Passphrase does not match.")
    state = read_state()
    if not state.armed and not vault.pending():
        raise EngineError("Not currently armed.")

    session_id = state.session_id or ""
    was_running = state.alive
    # Flip the admin-only flag; the daemon polls and stops on its own.
    write_state(State(armed=False, session_id=session_id, pid=state.pid,
                      started_at=state.started_at, platform=state.platform,
                      reason=state.reason, disarm_source=source, disarm_at=time.time()))
    _wait_for_daemon_exit(state.pid, timeout=10.0)

    # Put the private-site sessions back so you're logged in again.
    restored = restore_private_sites(cfg)
    counts = {}
    if session_id:
        man = _read_json(paths.session_dir(session_id) / "manifest.json") or {}
        counts = man.get("counts", {})
    write_sessions_index()
    return DisarmResult(session_id=session_id, counts=counts, restored=restored,
                        was_running=was_running)


def status() -> State:
    return read_state()


# --------------------------------------------------------------------------
# Sessions index (world-readable, metadata only)
# --------------------------------------------------------------------------

def write_sessions_index() -> None:
    rows = []
    for s in list_sessions(paths.evidence_dir()):
        m = _read_json(s / "manifest.json") or {}
        rows.append({"id": s.name, "started_at": m.get("started_at"),
                     "stopped_at": m.get("stopped_at"), "reason": m.get("reason"),
                     "counts": m.get("counts", {})})
    paths.atomic_write(paths.state_dir() / "sessions.json", json.dumps(rows, indent=1),
                       public=True)


def read_sessions_index() -> list[dict]:
    data = None
    try:
        data = json.loads((paths.state_dir() / "sessions.json").read_text())
    except (OSError, ValueError):
        pass
    return data if isinstance(data, list) else []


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
    integrity: Integrity | None = None
    lines: list = field(default_factory=list)
    html: Path | None = None
    manifest: dict = field(default_factory=dict)


def session_sealer(cfg: Config, passphrase: str, session_path: Path) -> Sealer:
    """Key for one session: public-key envelope (v3) or legacy passphrase key."""
    man = _read_json(session_path / "manifest.json") or {}
    env = man.get("envelope")
    if env:
        priv = cfg.private_key(passphrase)
        if priv is None:
            raise EngineError("Passphrase does not match.")
        try:
            return Sealer(unwrap_session_key(priv, env))
        except Exception as e:
            raise EngineError("This session was recorded under an older key pair; "
                              "it needs the passphrase that was active then.") from e
    # schema 1: key derived straight from the passphrase + verifier salt
    kdf = man.get("kdf") or cfg.verifier
    if not kdf:
        raise EngineError("Passphrase does not match.")
    return Sealer(key_from_passphrase(passphrase, Verifier.from_dict(kdf)))


def resolve_session(session_id: str | None) -> Path:
    path = paths.session_dir(session_id) if session_id else latest_session(paths.evidence_dir())
    if not path or not path.exists():
        raise EngineError("No recorded session found.")
    return path


def redaction_windows(events: list[dict]) -> list[tuple[float, float]]:
    """Time spans where the *owner* was typing to disarm (sudo/polkit password,
    hotkey passphrase prompt). Their keys are left out of the transcript."""
    spans = []
    hotkey_at = None
    for ev in events:
        d = ev.get("data") or {}
        if ev.get("kind") != "system":
            continue
        if d.get("event") == "disarm_hotkey":
            hotkey_at = ev["ts"]
        if d.get("event") == "disarm_requested":
            src = d.get("source")
            if src in ("cli", "gui"):
                spans.append((ev["ts"] - 30.0, ev["ts"] + 1))
            elif src == "hotkey" and hotkey_at:
                spans.append((hotkey_at, ev["ts"] + 1))
    return spans


def report(cfg: Config, passphrase: str, *, session_id: str | None = None,
           out_dir: Path | None = None, html: bool = False) -> ReportSummary:
    require_elevated()
    session_path = resolve_session(session_id)
    sealer = session_sealer(cfg, passphrase, session_path)

    reader = EvidenceReader(session_path, sealer)
    manifest = reader.manifest()
    try:
        events = list(reader.events())
    except Exception as e:
        raise EngineError("Evidence cannot be decrypted (wrong passphrase or "
                          "altered files).") from e
    integrity = reader.verify()
    counts: dict[str, int] = {}
    for ev in events:
        counts[ev["kind"]] = counts.get(ev["kind"], 0) + 1

    spans = redaction_windows(events)
    visible = [e for e in events
               if not (e["kind"] == "key" and any(a <= e["ts"] <= b for a, b in spans))]
    layout = cfg.keyboard_layout if cfg.keyboard_layout != "auto" \
        else manifest.get("layout", "us")
    lines = textlog.reconstruct(visible, layout)

    out_dir = out_dir or (paths.user_reports_dir() / session_path.name)
    out_dir.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        os.chmod(out_dir, 0o700)
    blobs = reader.extract_blobs(out_dir)
    html_path = None
    if html:
        from . import report_html
        html_path = out_dir / "report.html"
        report_html.write(html_path, session_id=session_path.name, manifest=manifest,
                          events=events, lines=lines, integrity=integrity,
                          blobs={p.stem: p for p in blobs}, redacted=spans,
                          language=cfg.language)
    _chown_tree(out_dir)
    return ReportSummary(session_id=session_path.name,
                         started_at=manifest.get("started_at"),
                         stopped_at=manifest.get("stopped_at"),
                         counts=counts, snapshots=blobs, integrity=integrity,
                         lines=lines, html=html_path, manifest=manifest)


def _chown_tree(d: Path) -> None:
    """Reports belong to the operator (they open them in their browser)."""
    for p in [d.parent.parent, d.parent, d, *d.iterdir()]:
        if p.exists() and p.is_relative_to(paths.real_user_home()):
            paths.chown_to_operator(p)
            if p.is_file():
                paths.make_private(p)


def purge(days: int) -> list[str]:
    require_elevated()
    removed = purge_sessions(paths.evidence_dir(), days)
    write_sessions_index()
    return removed


def delete_session(session_id: str) -> None:
    require_elevated()
    import shutil
    p = paths.session_dir(session_id)
    if not p.exists() or not p.is_relative_to(paths.evidence_dir()):
        raise EngineError("No such session.")
    st = read_state()
    if st.armed and st.session_id == session_id:
        raise EngineError("That session is still recording.")
    shutil.rmtree(p)
    write_sessions_index()


# --------------------------------------------------------------------------
# Daemon
# --------------------------------------------------------------------------

def _unique_session_id() -> str:
    base = new_session_id()
    sid, n = base, 2
    while paths.session_dir(sid).exists():
        sid, n = f"{base}-{n}", n + 1
    return sid


def daemon_command(*args: str) -> list[str]:
    """Re-run this same sentinel package, however it was started.

    The root launcher runs Python with ``-E -s`` (ignore PYTHON* variables and
    the user's site-packages, which an intruder could plant code in), so
    ``-m sentinel`` alone would not find the package: put its location on the
    path explicitly.
    """
    exe = sys.executable
    if sys.platform == "win32" and exe.lower().endswith("python.exe"):
        w = Path(exe).with_name("pythonw.exe")  # no console window
        if w.exists():
            exe = str(w)
    root = str(Path(__file__).resolve().parent.parent)
    boot = (f"import sys; sys.path.insert(0, {root!r}); from sentinel.cli import main; "
            "sys.argv[0] = 'sentinel'; raise SystemExit(main(sys.argv[1:]))")
    flags = [] if sys.platform == "win32" else ["-E", "-s"]
    return [exe, *flags, "-c", boot, *args]


def _spawn_daemon(session_id: str, reason: str, recovered: bool) -> int:
    """Launch the recorder as a detached, elevated child."""
    args = daemon_command("_daemon", session_id, "--reason", reason)
    if recovered:
        args.append("--recovered")
    log = open(paths.state_dir() / "daemon.log", "ab")
    paths.make_private(paths.state_dir() / "daemon.log")
    env = dict(os.environ)
    uid = paths.operator_uid()
    if uid is not None:
        env["SENTINEL_OPERATOR_UID"] = str(uid)
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log,
                    "env": env, "close_fds": True}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED | NEW_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(args, **kwargs)
    finally:
        log.close()
    return proc.pid


def _wait_for_daemon_exit(pid: int | None, timeout: float) -> None:
    if not pid or pid == os.getpid():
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
        try:
            import ctypes
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            k32.GetExitCodeProcess(h, ctypes.byref(code))
            k32.CloseHandle(h)
            return code.value == 259  # STILL_ACTIVE
        except Exception:
            r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"],
                               capture_output=True, text=True, check=False)
            return str(pid) in r.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a zombie child (not reaped yet) counts as gone
    try:
        with open(f"/proc/{pid}/stat") as fh:
            return fh.read().split(") ", 1)[1][0] != "Z"
    except (OSError, IndexError):
        return True


def run_daemon(session_id: str, *, reason: str = "manual", recovered: bool = False) -> int:
    """Daemon entry point (invoked as ``sentinel _daemon <id>``).

    Records until the admin-only state file is flipped to disarmed (or a
    SIGTERM arrives), then exits. Needs no passphrase: the session key is
    random and stored only wrapped to the owner's public key.
    """
    cfg = config_mod.load()
    if not cfg.is_configured or not cfg.keypair:
        return 2
    if cfg.operator_uid is not None and "SENTINEL_OPERATOR_UID" not in os.environ \
            and not os.environ.get("SUDO_USER") and not os.environ.get("PKEXEC_UID"):
        os.environ["SENTINEL_OPERATOR_UID"] = str(cfg.operator_uid)
    session_key, envelope = wrap_session_key(cfg.keypair["pub"])
    sealer = Sealer(session_key)
    del session_key

    platform = get_platform()
    home = paths.real_user_home()
    writer = EvidenceWriter(paths.session_dir(session_id), sealer, platform=platform.name,
                            extra={"envelope": envelope, "reason": reason,
                                   "layout": textlog.detect_layout(home)
                                   if cfg.keyboard_layout == "auto" else cfg.keyboard_layout,
                                   "recovered": recovered})
    if recovered:
        writer.write_event(Event(ts=time.time(), kind="system",
                                 data={"event": "resumed_after_interruption"}))

    stop = threading.Event()
    hotkey_disarmed = {"fired": False}

    def on_hotkey() -> None:
        # The combo is the secret in "direct" mode; "password" additionally
        # requires the passphrase, asked for on the desktop.
        if cfg.hotkey.mode == "password":
            from . import desktop
            from .i18n import t
            entered = desktop.prompt_password("sentinel", t("gui.prompt_disarm"))
            if entered is None or not cfg.check_passphrase(entered):
                writer.write_event(Event(ts=time.time(), kind="auth",
                                         data={"event": "hotkey_wrong_passphrase"}))
                return
        st = read_state()
        if not st.armed or st.session_id != session_id:
            return
        write_state(State(armed=False, session_id=st.session_id, pid=st.pid,
                          started_at=st.started_at, platform=st.platform,
                          reason=st.reason, disarm_source="hotkey",
                          disarm_at=time.time()))
        writer.write_event(Event(ts=time.time(), kind="system",
                                 data={"event": "disarm_requested", "source": "hotkey"}))
        hotkey_disarmed["fired"] = True
        stop.set()

    recorder = Recorder(platform, writer, cfg, on_hotkey=on_hotkey)
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)  # survive the terminal closing

    def poll_state() -> None:
        while not stop.wait(1.0):
            st = read_state()
            if not st.armed or st.session_id != session_id:
                writer.write_event(Event(ts=st.disarm_at or time.time(), kind="system",
                                         data={"event": "disarm_requested",
                                               "source": st.disarm_source or "unknown"}))
                stop.set()
                return

    threading.Thread(target=poll_state, name="sentinel-statepoll",
                     daemon=True).start()
    recorder.run_forever(stop)

    if hotkey_disarmed["fired"]:
        # No terminal is involved: restore the private-site sessions here.
        restore_private_sites(cfg)
    write_sessions_index()
    return 0
