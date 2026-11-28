"""Command-line interface.

Hands-free by default: a bare ``sentinel`` arms and ``sentinel --off`` disarms.
On the first run it auto-generates a passphrase, stores it in an admin-only
file, and (when not already elevated) re-launches itself with sudo/pkexec (UAC
on Windows) — so there is nothing to type. Use ``sentinel setup --manual`` if
you'd rather be asked for a passphrase to disarm and read evidence.

    sentinel [on]          arm              sentinel sessions     list sessions
    sentinel off           disarm           sentinel report       decrypt + review
    sentinel status        state            sentinel guard ...    automatic arming
    sentinel setup         settings         sentinel gui          tray app
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, engine, i18n, paths
from . import config as config_mod
from .i18n import t
from .privilege import NotElevatedError, is_elevated

NEEDS_ROOT = {"on", "off", "report", "setup", "purge", "delete", "guard", "_sleep-hook"}


def _hint() -> str:
    return t("hint.win") if sys.platform == "win32" else t("hint.posix")


def _fmt_time(ts: float | None) -> str:
    if not ts:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _bool(v: bool) -> str:
    return t("val.yes") if v else t("val.no")


def _onoff(v: bool) -> str:
    return t("val.on") if v else t("val.off")


def _prompt_new_passphrase() -> str:
    p = getpass.getpass(t("pass.new"))
    again = getpass.getpass(t("pass.confirm"))
    if p != again:
        raise SystemExit(t("pass.mismatch"))
    if not p:
        raise SystemExit(t("pass.empty"))
    return p


_TRUE = {"y", "yes", "e", "evet", "1", "true"}
_FALSE = {"n", "no", "h", "hayır", "hayir", "0", "false"}


def _ask_bool(key: str, default: bool, **kw) -> bool:
    ans = input(t(key, **kw)).strip().lower()
    if not ans:
        return default
    if ans in _TRUE:
        return True
    if ans in _FALSE:
        return False
    return default


def _ask_int(key: str, default: int) -> int:
    ans = input(t(key, d=default)).strip()
    try:
        return int(ans) if ans else default
    except ValueError:
        return default


def _cover_tracks() -> None:
    """Scrub the terminal so a disarm doesn't linger on screen."""
    try:
        sys.stdout.write("\033[3J\033[H\033[2J")  # clear scrollback + screen
        sys.stdout.flush()
    except OSError:
        pass
    tool = shutil.which("fastfetch") or shutil.which("neofetch")
    if tool:
        subprocess.run([tool], check=False)


def _passphrase(cfg: config_mod.Config, args: argparse.Namespace) -> str | None:
    """Passphrase for disarm/report: given, stored (hands-free) or typed once."""
    given = getattr(args, "passphrase", None)
    if getattr(args, "passphrase_stdin", False):
        given = sys.stdin.readline().rstrip("\n")
    p = engine.unlock_passphrase(cfg, given)
    if p:
        return p
    if not sys.stdin.isatty():
        return None
    return getpass.getpass(t("pass.prompt"))


# --------------------------------------------------------------------------
# Self-elevation
# --------------------------------------------------------------------------

def _maybe_reexec(command: str, argv: list[str]) -> None:
    """Re-launch elevated for root commands so the user needn't prefix sudo."""
    if command not in NEEDS_ROOT or is_elevated():
        return
    if command == "guard" and "--status" in argv:
        return
    if os.environ.get("SENTINEL_NO_REEXEC"):
        return
    if sys.platform == "win32":
        _reexec_windows(argv)
        return
    target = shutil.which("sentinel") or "/usr/local/bin/sentinel"
    if not Path(target).exists():
        return
    have_sudo = shutil.which("sudo")
    have_pkexec = shutil.which("pkexec")
    if sys.stdin.isatty() and have_sudo:
        cmd = ["sudo", target, *argv]
    elif have_pkexec:
        cmd = ["pkexec", target, *argv]
    elif have_sudo:
        cmd = ["sudo", target, *argv]
    else:
        return
    try:
        os.execvp(cmd[0], cmd)  # replaces this process
    except OSError:
        return  # fall through; command will report it needs elevation


def _reexec_windows(argv: list[str]) -> None:
    """Relaunch elevated via UAC (ShellExecute 'runas') and wait for it."""
    import ctypes
    from ctypes import wintypes

    target = shutil.which("sentinel")
    if target:
        prog, params = target, subprocess.list2cmdline(argv)
    else:  # running from source / venv without a shim
        prog = sys.executable
        params = subprocess.list2cmdline(["-m", "sentinel", *argv])

    class SHELLEXECUTEINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong),
                    ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                    ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
                    ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE),
                    ("hProcess", wintypes.HANDLE)]

    sei = SHELLEXECUTEINFO()
    sei.cbSize = ctypes.sizeof(sei)
    sei.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    sei.lpVerb, sei.lpFile, sei.lpParameters = "runas", prog, params
    sei.nShow = 1
    try:
        if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):  # type: ignore
            return  # declined: fall through; the command prints the hint
        ctypes.windll.kernel32.WaitForSingleObject(sei.hProcess, 0xFFFFFFFF)  # type: ignore
        code = wintypes.DWORD()
        ctypes.windll.kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(code))  # type: ignore
        raise SystemExit(code.value)
    except (OSError, AttributeError):
        return


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def _apply_json(cfg: config_mod.Config, data: dict) -> None:
    """Settings from the tray app. Never touches the verifier / key pair."""
    merged = cfg.to_dict()
    for k, v in data.items():
        if k in ("verifier", "keypair", "version", "operator_uid", "is_configured"):
            continue
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k].update(v)
        elif k in merged:
            merged[k] = v
    new = config_mod.Config.from_dict(merged)
    for f in ("record", "webcam", "screen", "hotkey", "auto", "private_domains",
              "lock_screen", "lock_secrets", "quit_browsers", "cover_tracks", "language",
              "keyboard_layout", "retention_days"):
        setattr(cfg, f, getattr(new, f))


def cmd_setup(args: argparse.Namespace) -> int:
    if not is_elevated():
        print(t("err.needs_elevation_setup", hint=_hint()), file=sys.stderr)
        return 1
    cfg = config_mod.load()
    if getattr(args, "json", None):
        raw = sys.stdin.read() if args.json == "-" else Path(args.json).read_text()
        try:
            _apply_json(cfg, json.loads(raw))
        except (ValueError, TypeError) as e:
            print(f"invalid settings: {e}", file=sys.stderr)
            return 2
        if cfg.auto_unlock:
            engine.ensure_configured(cfg)
        config_mod.save(cfg)
        print(t("setup.saved", path=paths.config_file()))
        return 0

    interactive = sys.stdin.isatty() and not getattr(args, "yes", False)

    # language first, so the rest of the wizard speaks it
    if args.lang:
        cfg.language = i18n.normalize(args.lang) or cfg.language
    elif interactive:
        v = input(t("wiz.lang", d=cfg.language)).strip()
        if v:
            cfg.language = i18n.normalize(v) or cfg.language
    i18n.set_language(cfg.language)
    print(t("setup.header"))

    # private domains to hide while armed
    if args.domains is not None:
        cfg.private_domains = args.domains
    elif interactive:
        cur = ", ".join(cfg.private_domains)
        raw = input(t("setup.ask_domains", d=cur or t("val.none")))
        if raw.strip() == "-":
            cfg.private_domains = []
        elif raw.strip():
            cfg.private_domains = [d.strip() for d in raw.split(",") if d.strip()]

    # webcam + screenshots
    if args.no_webcam:
        cfg.webcam.enabled = False
    elif interactive:
        cfg.webcam.enabled = _ask_bool("wiz.webcam", cfg.webcam.enabled)
    if getattr(args, "no_screenshots", False):
        cfg.screen.enabled = False
    elif interactive:
        cfg.screen.enabled = _ask_bool("wiz.screen", cfg.screen.enabled)

    # secret disarm hotkey
    if args.no_hotkey:
        cfg.hotkey.enabled = False
    elif getattr(args, "hotkey", None):
        cfg.hotkey.enabled = True
        cfg.hotkey.combo = [k.strip().upper() for k in args.hotkey.split("+") if k.strip()]
    elif interactive:
        if _ask_bool("wiz.hotkey", cfg.hotkey.enabled):
            cfg.hotkey.enabled = True
            print(t("wiz.combo_hint"))
            combo = input(t("wiz.hotkey_combo", d="+".join(cfg.hotkey.combo))).strip()
            if combo:
                cfg.hotkey.combo = [k.strip().upper()
                                    for k in combo.split("+") if k.strip()]
            mode = input(t("wiz.hotkey_mode", d=cfg.hotkey.mode[0])).strip().lower()
            if mode.startswith("p"):
                cfg.hotkey.mode = "password"
            elif mode.startswith("d"):
                cfg.hotkey.mode = "direct"
        else:
            cfg.hotkey.enabled = False

    # automatic arming
    if getattr(args, "idle", None) is not None:
        cfg.auto.idle_enabled = args.idle > 0
        if args.idle > 0:
            cfg.auto.idle_minutes = args.idle
    elif interactive:
        if _ask_bool("wiz.idle", cfg.auto.idle_enabled):
            cfg.auto.idle_enabled = True
            cfg.auto.idle_minutes = max(1, _ask_int("wiz.idle_min", cfg.auto.idle_minutes))
        else:
            cfg.auto.idle_enabled = False
    if getattr(args, "on_sleep", None) is not None:
        cfg.auto.on_sleep = args.on_sleep
    elif interactive:
        cfg.auto.on_sleep = _ask_bool("wiz.sleep", cfg.auto.on_sleep)
    if getattr(args, "bluetooth", None) is not None:
        cfg.auto.bluetooth_enabled = bool(args.bluetooth)
        cfg.auto.bluetooth_mac = args.bluetooth.upper()
    elif interactive and sys.platform.startswith("linux"):
        if _ask_bool("wiz.bt", cfg.auto.bluetooth_enabled):
            mac = input(t("wiz.bt_mac", d=cfg.auto.bluetooth_mac or "-")).strip()
            if mac:
                cfg.auto.bluetooth_mac = mac.upper()
            cfg.auto.bluetooth_enabled = bool(cfg.auto.bluetooth_mac)
        else:
            cfg.auto.bluetooth_enabled = False

    # lock screen (off = decoy mode, your session stays open)
    if args.no_lock_screen:
        cfg.lock_screen = False
    elif interactive:
        cfg.lock_screen = _ask_bool("wiz.lock", cfg.lock_screen)
    if args.no_lock_secrets:
        cfg.lock_secrets = False
    if getattr(args, "layout", None):
        cfg.keyboard_layout = args.layout
    if getattr(args, "retention", None) is not None:
        cfg.retention_days = max(0, args.retention)

    # unlock mode: hands-free (default) vs typed passphrase
    want_manual = args.manual or (interactive and not args.auto and _ask_bool(
        "wiz.manual", not cfg.auto_unlock))
    if want_manual:
        old = engine.read_secret() if cfg.auto_unlock else None
        if cfg.is_configured and not old:
            old = getpass.getpass(t("pass.current")) if interactive else None
        new = args.passphrase or _prompt_new_passphrase()
        kept = cfg.set_passphrase(new, old=old)
        cfg.auto_unlock = False
        try:
            paths.secret_file().unlink()
        except OSError:
            pass
        if not kept and old is not None:
            print(t("setup.keys_new"))
    else:
        if not cfg.auto_unlock and cfg.is_configured:
            # switching manual -> hands-free: keep old sessions readable
            old = args.passphrase or (getpass.getpass(t("pass.current"))
                                      if interactive else None)
            if old and cfg.check_passphrase(old):
                engine.write_secret(old)
        cfg.auto_unlock = True
        engine.ensure_configured(cfg)

    path = config_mod.save(cfg)
    hk = ("+".join(cfg.hotkey.combo) + f" ({cfg.hotkey.mode})"
          if cfg.hotkey.enabled else t("val.off"))
    auto = []
    if cfg.auto.idle_enabled:
        auto.append(t("auto.idle", m=cfg.auto.idle_minutes))
    if cfg.auto.on_sleep:
        auto.append(t("auto.sleep"))
    if cfg.auto.bluetooth_enabled:
        auto.append(t("auto.bt", v=cfg.auto.bluetooth_mac))
    print(t("setup.saved", path=path))
    print(t("setup.line_domains", v=", ".join(cfg.private_domains) or t("val.none")))
    print(t("setup.line_webcam", v=_onoff(cfg.webcam.enabled)))
    print(t("setup.line_screens", v=_onoff(cfg.screen.enabled)))
    print(t("setup.line_hotkey", v=hk))
    print(t("setup.line_auto", v=", ".join(auto) or t("val.off")))
    print(t("setup.line_secrets", v=_onoff(cfg.lock_secrets)))
    print(t("setup.line_screen", v=_onoff(cfg.lock_screen)))
    print(t("setup.line_lang", v=cfg.language))
    print(t("setup.line_mode",
            v=t("mode.auto") if cfg.auto_unlock else t("mode.manual")))
    if auto:
        from . import guard
        if not guard.service_installed():
            print(t("setup.guard_hint"))
    print(t("setup.auto_note") if cfg.auto_unlock else t("setup.arm_hint"))
    return 0


def cmd_on(args: argparse.Namespace) -> int:
    if not is_elevated():
        print(t("err.needs_elevation_arm", hint=_hint()), file=sys.stderr)
        return 1
    cfg = config_mod.load()
    try:
        res = engine.arm(cfg, reason=args.reason)
    except (engine.EngineError, NotElevatedError) as e:
        print(t("on.could_not", e=e), file=sys.stderr)
        return 1
    if args.quiet:
        return 0
    print(t("on.armed"))
    if res.recovered:
        print(t("on.recovered"))
    print(t("on.session", v=res.session_id))
    print(t("on.stashed", c=res.stashed_cookies, d=res.stashed_dirs))
    print(t("on.secrets", v=_bool(res.secrets_locked)))
    print(t("on.screen", v=_bool(res.screen_locked)))
    if res.purged:
        print(t("on.purged", n=len(res.purged)))
    print(t("on.disarm_hint"))
    return 0


def cmd_off(args: argparse.Namespace) -> int:
    if not is_elevated():
        print(t("err.needs_elevation_disarm", hint=_hint()), file=sys.stderr)
        return 1
    cfg = config_mod.load()
    passphrase = _passphrase(cfg, args)
    try:
        res = engine.disarm(cfg, passphrase, source=args.source)
    except (engine.EngineError, NotElevatedError) as e:
        print(t("off.could_not", e=e), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"session_id": res.session_id, "counts": res.counts,
                          "restored": res.restored}))
        return 0
    if cfg.cover_tracks and sys.stdout.isatty() and args.source == "cli":
        _cover_tracks()
        # the summary goes to a notification instead of the scrubbed terminal
        from . import desktop
        desktop.notify(t("notify.disarmed"), _activity_line(res.counts))
        return 0
    print(t("off.disarmed", v=res.session_id))
    print(_activity_line(res.counts))
    print(t("off.review_hint"))
    return 0


def _activity_line(counts: dict) -> str:
    keys = counts.get("key", 0)
    if not any(counts.get(k) for k in ("key", "button", "move", "process", "device", "auth")):
        return t("off.no_activity")
    return t("off.activity", k=keys // 2 if keys else 0, p=counts.get("webcam", 0),
             s=counts.get("screen", 0), r=counts.get("process", 0),
             a=counts.get("auth", 0))


def cmd_status(args: argparse.Namespace) -> int:
    st = engine.status()
    alive = st.alive
    if args.json:
        d = st.to_dict()
        d["alive"] = alive
        print(json.dumps(d))
        return 0
    if st.armed:
        print(t("status.armed") if alive else t("status.stale"))
        print(t("status.session", v=st.session_id))
        print(t("status.since", v=_fmt_time(st.started_at)))
        print(t("status.reason", v=t(f"reason.{st.reason or 'manual'}")))
        print(t("status.pid", v=st.pid))
        print(t("status.platform", v=st.platform))
    else:
        print(t("status.not_armed"))
    return 0


def cmd_sessions(args: argparse.Namespace) -> int:
    rows = engine.read_sessions_index()
    if args.json:
        print(json.dumps(rows))
        return 0
    if not rows:
        print(t("sessions.none"))
        return 0
    for r in rows:
        c = r.get("counts") or {}
        print(f"{r['id']:<20} {_fmt_time(r.get('started_at'))}  "
              f"{t('reason.' + (r.get('reason') or 'manual')):<22} {_activity_line(c)}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    if not is_elevated():
        print(t("err.needs_elevation_report", hint=_hint()), file=sys.stderr)
        return 1
    cfg = config_mod.load()
    passphrase = _passphrase(cfg, args)
    if not passphrase:
        print(t("report.could_not", e=t("pass.needed")), file=sys.stderr)
        return 1
    out_dir = Path(args.out) if args.out else None
    try:
        s = engine.report(cfg, passphrase, session_id=args.session, out_dir=out_dir,
                          html=args.html or args.open)
    except (engine.EngineError, NotElevatedError) as e:
        print(t("report.could_not", e=e), file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"session_id": s.session_id, "html": str(s.html or ""),
                          "counts": s.counts, "ok": s.integrity.ok if s.integrity else None,
                          "problems": s.integrity.problems if s.integrity else []}))
    else:
        print(t("report.session", v=s.session_id))
        print(t("report.started", v=_fmt_time(s.started_at)))
        print(t("report.stopped", v=_fmt_time(s.stopped_at)))
        if s.integrity:
            print(t("report.integrity_ok") if s.integrity.ok else t("report.integrity_bad"))
            for p in s.integrity.problems:
                print(f"      - {p}")
        print(t("report.events"))
        for kind, n in sorted(s.counts.items()):
            print(f"      {kind:<10} {n}")
        if s.lines:
            print(t("report.typed"))
            for ln in s.lines[:40]:
                print(f"      {time.strftime('%H:%M:%S', time.localtime(ln.start))}  "
                      f"{ln.text}")
            if len(s.lines) > 40:
                print(f"      … +{len(s.lines) - 40}")
        if s.snapshots:
            print(t("report.snapshots", v=s.snapshots[0].parent))
        if s.html:
            print(t("report.html", v=s.html))
    if args.open and s.html:
        from . import desktop
        opener = ["xdg-open"] if sys.platform.startswith("linux") else \
            ["open"] if sys.platform == "darwin" else None
        if opener:
            desktop.run_as_user([*opener, str(s.html)], capture=False, timeout=10)
        else:
            os.startfile(str(s.html))  # type: ignore[attr-defined]
    return 0


def cmd_purge(args: argparse.Namespace) -> int:
    removed = engine.purge(args.days)
    print(t("purge.done", n=len(removed)))
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    try:
        engine.delete_session(args.session)
    except engine.EngineError as e:
        print(e, file=sys.stderr)
        return 1
    print(t("delete.done", v=args.session))
    return 0


def cmd_guard(args: argparse.Namespace) -> int:
    from . import guard
    if args.status:
        print(t("guard.installed") if guard.service_installed() else t("guard.missing"))
        return 0
    if not is_elevated():
        print(t("err.needs_elevation_arm", hint=_hint()), file=sys.stderr)
        return 1
    if args.install:
        print(guard.install_service())
        return 0
    if args.uninstall:
        print(guard.uninstall_service())
        return 0
    return guard.Guard().run()


def cmd_sleep_hook(args: argparse.Namespace) -> int:
    from . import guard
    return guard.sleep_hook()


def cmd_gui(args: argparse.Namespace) -> int:
    try:
        from . import gui
    except ImportError as e:
        print(t("gui.no_qt", e=e), file=sys.stderr)
        return 1
    return gui.main(tray_only=args.tray)


def cmd_daemon(args: argparse.Namespace) -> int:
    return engine.run_daemon(args.session_id, reason=args.reason, recovered=args.recovered)


# --------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------

_ACTION_FLAGS = {
    "--on": "on", "--off": "off", "--setup": "setup",
    "--status": "status", "--report": "report", "--gui": "gui",
}


def _normalize_argv(argv: list[str]) -> list[str]:
    if not argv:
        return ["on"]  # bare `sentinel` => arm
    if argv[0] in _ACTION_FLAGS:
        return [_ACTION_FLAGS[argv[0]], *argv[1:]]
    return argv


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="sentinel",
        description=t("help.desc"),
        epilog=t("help.epilog"),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"sentinel {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("setup", help=t("help.setup"))
    s.add_argument("--passphrase", help="set non-interactively (discouraged)")
    mode = s.add_mutually_exclusive_group()
    mode.add_argument("--manual", action="store_true",
                      help="require a typed passphrase instead of hands-free mode")
    mode.add_argument("--auto", action="store_true", help="hands-free mode (default)")
    s.add_argument("--domains", nargs="*", help="private domains to log out on arm")
    s.add_argument("--lang", choices=i18n.SUPPORTED, help=t("help.lang"))
    s.add_argument("--layout", choices=["auto", "us", "tr"],
                   help="keyboard layout for typed-text reconstruction")
    s.add_argument("--no-webcam", action="store_true")
    s.add_argument("--no-screenshots", action="store_true")
    s.add_argument("--hotkey", metavar="COMBO", help="enable the disarm hotkey, e.g. CTRL+ALT+K")
    s.add_argument("--no-hotkey", action="store_true")
    s.add_argument("--no-lock-secrets", action="store_true")
    s.add_argument("--no-lock-screen", action="store_true")
    s.add_argument("--idle", type=int, metavar="MIN",
                   help="auto-arm after MIN idle minutes (0=off)")
    s.add_argument("--on-sleep", dest="on_sleep", action="store_true", default=None)
    s.add_argument("--no-on-sleep", dest="on_sleep", action="store_false")
    s.add_argument("--bluetooth", metavar="MAC", help="auto-arm when this device leaves ('' = off)")
    s.add_argument("--retention", type=int, metavar="DAYS", help="purge sessions older than DAYS")
    s.add_argument("--json", metavar="FILE", help="apply settings from JSON ('-' = stdin)")
    s.add_argument("-y", "--yes", action="store_true", help="no questions; keep the rest")
    s.set_defaults(func=cmd_setup)

    o = sub.add_parser("on", help=t("help.on"))
    o.add_argument("--passphrase", help=argparse.SUPPRESS)
    o.add_argument("--reason", default="manual", help=argparse.SUPPRESS)
    o.add_argument("-q", "--quiet", action="store_true")
    o.set_defaults(func=cmd_on)

    f = sub.add_parser("off", help=t("help.off"))
    f.add_argument("--passphrase", help="supply non-interactively (discouraged)")
    f.add_argument("--passphrase-stdin", action="store_true", help=argparse.SUPPRESS)
    f.add_argument("--source", default="cli", help=argparse.SUPPRESS)
    f.add_argument("--json", action="store_true")
    f.set_defaults(func=cmd_off)

    st = sub.add_parser("status", help=t("help.status"))
    st.add_argument("--json", action="store_true")
    st.set_defaults(func=cmd_status)

    ss = sub.add_parser("sessions", help=t("help.sessions"))
    ss.add_argument("--json", action="store_true")
    ss.set_defaults(func=cmd_sessions)

    r = sub.add_parser("report", help=t("help.report"))
    r.add_argument("--passphrase", help="supply non-interactively (discouraged)")
    r.add_argument("--passphrase-stdin", action="store_true", help=argparse.SUPPRESS)
    r.add_argument("--session", help="session id (default: latest)")
    r.add_argument("--out", help="directory for the decrypted report")
    r.add_argument("--html", action="store_true", help="also write report.html")
    r.add_argument("--open", action="store_true", help="write report.html and open it")
    r.add_argument("--json", action="store_true")
    r.set_defaults(func=cmd_report)

    pg = sub.add_parser("purge", help=t("help.purge"))
    pg.add_argument("--days", type=int, required=True)
    pg.set_defaults(func=cmd_purge)

    dl = sub.add_parser("delete", help=t("help.delete"))
    dl.add_argument("session")
    dl.set_defaults(func=cmd_delete)

    g = sub.add_parser("guard", help=t("help.guard"))
    gx = g.add_mutually_exclusive_group()
    gx.add_argument("--install", action="store_true")
    gx.add_argument("--uninstall", action="store_true")
    gx.add_argument("--status", action="store_true")
    g.set_defaults(func=cmd_guard)

    gu = sub.add_parser("gui", help=t("help.gui"))
    gu.add_argument("--tray", action="store_true", help="start hidden in the tray")
    gu.set_defaults(func=cmd_gui)

    sh = sub.add_parser("_sleep-hook", help=argparse.SUPPRESS)
    sh.set_defaults(func=cmd_sleep_hook)

    d = sub.add_parser("_daemon", help=argparse.SUPPRESS)
    d.add_argument("session_id")
    d.add_argument("--reason", default="manual")
    d.add_argument("--recovered", action="store_true")
    d.set_defaults(func=cmd_daemon)

    return p


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    argv = _normalize_argv(argv)

    # Resolve language before building help/messages.
    try:
        lang_source = config_mod.load().language
    except Exception:
        lang_source = None
    i18n.set_language(i18n.resolve(lang_source))

    # Self-elevate for root commands so a bare `sentinel` just works.
    _maybe_reexec(argv[0] if argv else "", argv)

    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
