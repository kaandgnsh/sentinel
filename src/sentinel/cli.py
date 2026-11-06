"""Command-line interface: ``sentinel setup|on|off|status|report``.

Hands-free by default: a bare ``sentinel`` arms and ``sentinel --off`` disarms.
On the first run it auto-generates a passphrase, stores it in an admin-only
file, and (when not already elevated) re-launches itself with sudo/pkexec — so
there is nothing to type. Use ``sentinel setup --manual`` if you'd rather be
prompted for a passphrase each time.
"""

from __future__ import annotations

import argparse
import getpass
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, engine, i18n
from . import config as config_mod
from .i18n import t
from .privilege import NotElevatedError, is_elevated

NEEDS_ROOT = {"on", "off", "report"}


def _hint() -> str:
    return t("hint.win") if sys.platform == "win32" else t("hint.posix")


def _fmt_time(ts: float | None) -> str:
    if not ts:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _bool(v: bool) -> str:
    return t("val.yes") if v else t("val.no")


def _prompt_new_passphrase() -> str:
    p = getpass.getpass(t("pass.prompt"))
    again = getpass.getpass(t("pass.confirm"))
    if p != again:
        raise SystemExit(t("pass.mismatch"))
    if not p:
        raise SystemExit(t("pass.empty"))
    return p


_TRUE = {"y", "yes", "e", "evet", "1", "true"}
_FALSE = {"n", "no", "h", "hayır", "hayir", "0", "false"}


def _ask_bool(key: str, default: bool) -> bool:
    ans = input(t(key)).strip().lower()
    if not ans:
        return default
    if ans in _TRUE:
        return True
    if ans in _FALSE:
        return False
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


def _obtain_passphrase(cfg: config_mod.Config, args: argparse.Namespace,
                       *, create: bool) -> str:
    """Resolve the passphrase for an action without nagging in auto mode."""
    if getattr(args, "passphrase", None):
        return args.passphrase
    if cfg.auto_unlock:
        if create:  # arming: provision on first use, reuse afterwards
            return engine.ensure_configured(cfg)
        secret = engine.read_secret()
        if secret:
            return secret
    # Manual mode (or auto with no stored secret yet): prompt once.
    return getpass.getpass(t("pass.prompt"))


# --------------------------------------------------------------------------
# Self-elevation
# --------------------------------------------------------------------------

def _maybe_reexec(command: str, argv: list[str]) -> None:
    """Re-launch elevated for root commands so the user needn't prefix sudo."""
    if command not in NEEDS_ROOT or is_elevated():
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
    """Relaunch elevated via UAC (ShellExecute 'runas') in a new console."""
    import ctypes

    target = shutil.which("sentinel")
    if target:
        prog, params = target, subprocess.list2cmdline(argv)
    else:  # running from source
        prog = sys.executable
        params = subprocess.list2cmdline(["-m", "sentinel", *argv])
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", prog, params, None, 1)
    except Exception:
        return  # fall through; command will print the elevation hint
    if rc > 32:  # success: the elevated copy took over
        raise SystemExit(0)


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def cmd_setup(args: argparse.Namespace) -> int:
    cfg = config_mod.load()
    interactive = sys.stdin.isatty()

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
        raw = input(t("setup.ask_domains"))
        cfg.private_domains = [d.strip() for d in raw.split(",") if d.strip()]

    # webcam
    if args.no_webcam:
        cfg.webcam.enabled = False
    elif interactive:
        cfg.webcam.enabled = _ask_bool("wiz.webcam", cfg.webcam.enabled)

    # secret disarm hotkey
    if args.no_hotkey:
        cfg.hotkey.enabled = False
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

    # lock screen (off = decoy mode, your session stays open)
    if args.no_lock_screen:
        cfg.lock_screen = False
    elif interactive:
        cfg.lock_screen = _ask_bool("wiz.lock", cfg.lock_screen)
    if args.no_lock_secrets:
        cfg.lock_secrets = False

    # unlock mode: hands-free (default) vs typed passphrase
    if args.manual:
        cfg.auto_unlock = False
        cfg.set_passphrase(args.passphrase or _prompt_new_passphrase())
    elif interactive and _ask_bool("wiz.manual", not cfg.auto_unlock):
        cfg.auto_unlock = False
        cfg.set_passphrase(_prompt_new_passphrase())
    else:
        cfg.auto_unlock = True

    path = config_mod.save(cfg)
    hk = ("+".join(cfg.hotkey.combo) + f" ({cfg.hotkey.mode})"
          if cfg.hotkey.enabled else t("val.off"))
    print(t("setup.saved", path=path))
    print(t("setup.line_domains", v=", ".join(cfg.private_domains) or t("val.none")))
    print(t("setup.line_webcam", v=t("val.on") if cfg.webcam.enabled else t("val.off")))
    print(t("setup.line_hotkey", v=hk))
    print(t("setup.line_secrets", v=t("val.on") if cfg.lock_secrets else t("val.off")))
    print(t("setup.line_screen", v=t("val.on") if cfg.lock_screen else t("val.off")))
    print(t("setup.line_lang", v=cfg.language))
    print(t("setup.line_mode",
            v=t("mode.auto") if cfg.auto_unlock else t("mode.manual")))
    print(t("setup.auto_note") if cfg.auto_unlock else t("setup.arm_hint"))
    return 0


def cmd_on(args: argparse.Namespace) -> int:
    cfg = config_mod.load()
    if not is_elevated():
        print(t("err.needs_elevation_arm", hint=_hint()), file=sys.stderr)
        return 1
    if not cfg.auto_unlock and not cfg.is_configured:
        print(t("on.not_configured"), file=sys.stderr)
        return 1
    passphrase = _obtain_passphrase(cfg, args, create=True)
    try:
        res = engine.arm(cfg, passphrase)
    except (engine.EngineError, NotElevatedError) as e:
        print(t("on.could_not", e=e), file=sys.stderr)
        return 1
    print(t("on.armed"))
    print(t("on.session", v=res.session_id))
    print(t("on.stashed", c=res.stashed_cookies, d=res.stashed_dirs))
    print(t("on.secrets", v=_bool(res.secrets_locked)))
    print(t("on.screen", v=_bool(res.screen_locked)))
    print(t("on.disarm_hint"))
    return 0


def cmd_off(args: argparse.Namespace) -> int:
    cfg = config_mod.load()
    if not is_elevated():
        print(t("err.needs_elevation_disarm", hint=_hint()), file=sys.stderr)
        return 1
    passphrase = _obtain_passphrase(cfg, args, create=False)
    try:
        session_id = engine.disarm(cfg, passphrase)
    except (engine.EngineError, NotElevatedError) as e:
        print(t("off.could_not", e=e), file=sys.stderr)
        return 1
    print(t("off.disarmed", v=session_id))
    print(t("off.review_hint"))
    if cfg.cover_tracks and sys.stdout.isatty():
        _cover_tracks()
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    st = engine.status()
    if st.armed:
        print(t("status.armed"))
        print(t("status.session", v=st.session_id))
        print(t("status.since", v=_fmt_time(st.started_at)))
        print(t("status.pid", v=st.pid))
        print(t("status.platform", v=st.platform))
    else:
        print(t("status.not_armed"))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    cfg = config_mod.load()
    if not is_elevated():
        print(t("err.needs_elevation_report", hint=_hint()), file=sys.stderr)
        return 1
    passphrase = _obtain_passphrase(cfg, args, create=False)
    out_dir = Path(args.out) if args.out else None
    try:
        summary = engine.report(cfg, passphrase, session_id=args.session,
                                out_dir=out_dir)
    except (engine.EngineError, NotElevatedError) as e:
        print(t("report.could_not", e=e), file=sys.stderr)
        return 1
    print(t("report.session", v=summary.session_id))
    print(t("report.started", v=_fmt_time(summary.started_at)))
    print(t("report.stopped", v=_fmt_time(summary.stopped_at)))
    print(t("report.events"))
    for kind, n in sorted(summary.counts.items()):
        print(f"      {kind:<10} {n}")
    if summary.snapshots:
        print(t("report.snapshots", v=summary.snapshots[0].parent))
        for s in summary.snapshots:
            print(f"      {s.name}")
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    return engine.run_daemon(args.session_id)


# --------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------

_ACTION_FLAGS = {
    "--on": "on", "--off": "off", "--setup": "setup",
    "--status": "status", "--report": "report",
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
    s.add_argument("--manual", action="store_true",
                   help="require a typed passphrase instead of hands-free mode")
    s.add_argument("--domains", nargs="*", help="private domains to log out on arm")
    s.add_argument("--lang", choices=i18n.SUPPORTED, help=t("help.lang"))
    s.add_argument("--no-webcam", action="store_true")
    s.add_argument("--no-hotkey", action="store_true")
    s.add_argument("--no-lock-secrets", action="store_true")
    s.add_argument("--no-lock-screen", action="store_true")
    s.set_defaults(func=cmd_setup)

    o = sub.add_parser("on", help=t("help.on"))
    o.add_argument("--passphrase", help="supply non-interactively (discouraged)")
    o.set_defaults(func=cmd_on)

    f = sub.add_parser("off", help=t("help.off"))
    f.add_argument("--passphrase", help="supply non-interactively (discouraged)")
    f.set_defaults(func=cmd_off)

    sub.add_parser("status", help=t("help.status")).set_defaults(func=cmd_status)

    r = sub.add_parser("report", help=t("help.report"))
    r.add_argument("--passphrase", help="supply non-interactively (discouraged)")
    r.add_argument("--session", help="session id (default: latest)")
    r.add_argument("--out", help="directory for decrypted webcam snapshots")
    r.set_defaults(func=cmd_report)

    d = sub.add_parser("_daemon", help=argparse.SUPPRESS)
    d.add_argument("session_id")
    d.set_defaults(func=cmd_daemon)

    return p


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    argv = _normalize_argv(argv)

    # Resolve language before building help/messages.
    try:
        _cfg = config_mod.load()
        lang_source = _cfg.language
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
