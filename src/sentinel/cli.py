"""Command-line interface: ``sentinel setup|on|off|status|report``."""

from __future__ import annotations

import argparse
import getpass
import sys
import time
from pathlib import Path

from . import __version__, engine
from . import config as config_mod
from .privilege import NotElevatedError, elevation_hint, is_elevated


def _prompt_passphrase(confirm: bool = False) -> str:
    p = getpass.getpass("Disarm passphrase: ")
    if confirm:
        again = getpass.getpass("Confirm passphrase: ")
        if p != again:
            raise SystemExit("Passphrases did not match.")
    if not p:
        raise SystemExit("Passphrase must not be empty.")
    return p


def _fmt_time(ts: float | None) -> str:
    if not ts:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def cmd_setup(args: argparse.Namespace) -> int:
    cfg = config_mod.load()
    print("sentinel setup — configure guard mode for THIS (your own) computer.\n")
    passphrase = args.passphrase or _prompt_passphrase(confirm=True)
    cfg.set_passphrase(passphrase)

    if args.domains is not None:
        domains = args.domains
    else:
        raw = input("Private domains to log out on arm (comma-separated, blank=none): ")
        domains = [d.strip() for d in raw.split(",") if d.strip()]
    cfg.private_domains = domains

    if args.no_webcam:
        cfg.webcam.enabled = False
    if args.no_lock_secrets:
        cfg.lock_secrets = False
    if args.no_lock_screen:
        cfg.lock_screen = False

    path = config_mod.save(cfg)
    print(f"\nSaved config to {path}")
    print(f"  private domains : {', '.join(cfg.private_domains) or '(none)'}")
    print(f"  webcam          : {'on' if cfg.webcam.enabled else 'off'}")
    print(f"  lock secrets    : {'on' if cfg.lock_secrets else 'off'}")
    print(f"  lock screen     : {'on' if cfg.lock_screen else 'off'}")
    print("\nArm with:  sudo sentinel on     (Windows: run as Administrator)")
    return 0


def cmd_on(args: argparse.Namespace) -> int:
    cfg = config_mod.load()
    if not cfg.is_configured:
        print("Not configured yet. Run `sentinel setup` first.", file=sys.stderr)
        return 1
    if not is_elevated():
        print(f"Arming needs elevation. {elevation_hint()}", file=sys.stderr)
        return 1
    passphrase = args.passphrase or _prompt_passphrase()
    try:
        res = engine.arm(cfg, passphrase)
    except (engine.EngineError, NotElevatedError) as e:
        print(f"Could not arm: {e}", file=sys.stderr)
        return 1
    print("sentinel ARMED.")
    print(f"  session        : {res.session_id}")
    print(f"  cookies cleared: {res.cookies_cleared}")
    print(f"  secrets locked : {res.secrets_locked}")
    print(f"  screen locked  : {res.screen_locked}")
    print("\nDisarm with:  sudo sentinel off")
    return 0


def cmd_off(args: argparse.Namespace) -> int:
    cfg = config_mod.load()
    if not is_elevated():
        print(f"Disarming needs elevation. {elevation_hint()}", file=sys.stderr)
        return 1
    passphrase = args.passphrase or _prompt_passphrase()
    try:
        session_id = engine.disarm(cfg, passphrase)
    except (engine.EngineError, NotElevatedError) as e:
        print(f"Could not disarm: {e}", file=sys.stderr)
        return 1
    print(f"sentinel DISARMED. Recorded session: {session_id}")
    print("Review with:  sudo sentinel report")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    st = engine.status()
    if st.armed:
        print("sentinel: ARMED")
        print(f"  session   : {st.session_id}")
        print(f"  since     : {_fmt_time(st.started_at)}")
        print(f"  daemon pid: {st.pid}")
        print(f"  platform  : {st.platform}")
    else:
        print("sentinel: not armed")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    cfg = config_mod.load()
    if not is_elevated():
        print(f"Reading evidence needs elevation. {elevation_hint()}", file=sys.stderr)
        return 1
    passphrase = args.passphrase or _prompt_passphrase()
    out_dir = Path(args.out) if args.out else None
    try:
        summary = engine.report(cfg, passphrase, session_id=args.session,
                                out_dir=out_dir)
    except (engine.EngineError, NotElevatedError) as e:
        print(f"Could not read report: {e}", file=sys.stderr)
        return 1
    print(f"Session {summary.session_id}")
    print(f"  started : {_fmt_time(summary.started_at)}")
    print(f"  stopped : {_fmt_time(summary.stopped_at)}")
    print("  events  :")
    for kind, n in sorted(summary.counts.items()):
        print(f"      {kind:<10} {n}")
    if summary.snapshots:
        print(f"  webcam snapshots decrypted to: {summary.snapshots[0].parent}")
        for s in summary.snapshots:
            print(f"      {s.name}")
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    return engine.run_daemon(args.session_id)


# --------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------

# Bare `sentinel` arms; `sentinel --off` disarms. These flag aliases map onto
# the subcommands so both styles work.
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
        description="Guard mode for your own computer. Arm it when you step away.",
        epilog="Shortcuts: `sentinel` alone arms; `sentinel --off` disarms "
               "(both need elevation, e.g. `sudo sentinel`).",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"sentinel {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("setup", help="set passphrase and options")
    s.add_argument("--passphrase", help="set non-interactively (discouraged)")
    s.add_argument("--domains", nargs="*", help="private domains to log out on arm")
    s.add_argument("--no-webcam", action="store_true")
    s.add_argument("--no-lock-secrets", action="store_true")
    s.add_argument("--no-lock-screen", action="store_true")
    s.set_defaults(func=cmd_setup)

    o = sub.add_parser("on", help="arm (needs elevation)")
    o.add_argument("--passphrase", help="supply non-interactively (discouraged)")
    o.set_defaults(func=cmd_on)

    f = sub.add_parser("off", help="disarm (needs elevation + passphrase)")
    f.add_argument("--passphrase", help="supply non-interactively (discouraged)")
    f.set_defaults(func=cmd_off)

    sub.add_parser("status", help="show armed state").set_defaults(func=cmd_status)

    r = sub.add_parser("report", help="decrypt and summarize a session")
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
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
