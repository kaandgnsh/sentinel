"""Reach the operator's graphical session from an elevated process.

The daemon and the guard run as root (Linux/macOS) — they have no
``DISPLAY``/``WAYLAND_DISPLAY`` and no session D-Bus, and a GUI tool run as
root can't talk to the user's compositor anyway. These helpers find the
operator's desktop environment (from one of their own session processes) and
run a command *as the operator* inside it: screenshots, secret-store locking,
the disarm password prompt, active-window lookup.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import paths

_KEEP = ("WAYLAND_DISPLAY", "DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR",
         "DBUS_SESSION_BUS_ADDRESS", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE",
         "XDG_SESSION_DESKTOP", "DESKTOP_SESSION", "KDE_FULL_SESSION", "KDE_SESSION_VERSION",
         "KDE_SESSION_UID", "HOME", "USER",
         "LOGNAME", "LANG", "LC_ALL", "PATH", "QT_QPA_PLATFORMTHEME")
# Processes that reliably carry the full graphical environment.
_PREFERRED = ("plasmashell", "kwin_wayland", "ksmserver", "gnome-shell",
              "gnome-session-binary", "xfce4-session", "cinnamon-session", "mate-session",
              "sway", "Hyprland", "Xwayland")

_cache: dict[int, tuple[float, dict]] = {}


def _proc_env(pid: str) -> dict[str, str]:
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return {}
    env = {}
    for item in raw.split(b"\0"):
        k, sep, v = item.partition(b"=")
        if sep:
            env[k.decode(errors="replace")] = v.decode(errors="replace")
    return env


def session_env(uid: int | None = None) -> dict[str, str]:
    """Environment of the operator's graphical session (Linux). Cached 30 s."""
    if uid is None:
        uid = paths.operator_uid()
    if uid is None or not sys.platform.startswith("linux"):
        return dict(os.environ)
    hit = _cache.get(uid)
    if hit and time.time() - hit[0] < 30:
        return dict(hit[1])
    best: dict[str, str] = {}
    best_rank = 999
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != uid:
                continue
            comm = Path(f"/proc/{pid}/comm").read_text().strip()
        except OSError:
            continue
        rank = _PREFERRED.index(comm) if comm in _PREFERRED else 500
        if rank >= best_rank:
            continue
        env = _proc_env(pid)
        if not (env.get("WAYLAND_DISPLAY") or env.get("DISPLAY")):
            continue
        best, best_rank = env, rank
        if rank == 0:
            break
    out = {k: v for k, v in best.items() if k in _KEEP}
    out.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    out.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus")
    out.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    try:
        import pwd
        pw = pwd.getpwuid(uid)
        out.setdefault("HOME", pw.pw_dir)
        out.setdefault("USER", pw.pw_name)
        out.setdefault("LOGNAME", pw.pw_name)
    except (KeyError, ImportError):
        pass
    _cache[uid] = (time.time(), out)
    return dict(out)


def has_display(env: dict[str, str]) -> bool:
    return bool(env.get("WAYLAND_DISPLAY") or env.get("DISPLAY"))


def run_as_user(cmd: list[str], *, timeout: float = 15.0, capture: bool = True,
                input_text: str | None = None, uid: int | None = None
                ) -> subprocess.CompletedProcess | None:
    """Run ``cmd`` as the operator inside their desktop session. Never raises.

    On Windows (UAC keeps the same user and session) and when not elevated
    this is a plain subprocess call.
    """
    kw: dict = {"capture_output": capture, "text": True, "timeout": timeout,
                "check": False}
    if input_text is not None:
        kw["input"] = input_text
    if sys.platform.startswith("linux"):
        uid = paths.operator_uid() if uid is None else uid
        env = session_env(uid)
        kw["env"] = env
        if os.geteuid() == 0 and uid is not None:
            try:
                import pwd
                pw = pwd.getpwuid(uid)
                kw.update(user=pw.pw_uid, group=pw.pw_gid, extra_groups=[],
                          cwd=pw.pw_dir)
            except (KeyError, ImportError):
                return None
    elif sys.platform == "darwin" and os.geteuid() == 0 and uid is None:
        op = paths.operator_ids()
        if op:
            cmd = ["launchctl", "asuser", str(op[0]), "sudo", "-u", f"#{op[0]}", *cmd]
    try:
        return subprocess.run(cmd, **kw)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def which(tool: str) -> str | None:
    return shutil.which(tool, path=os.environ.get("PATH", "") + ":/usr/bin:/usr/local/bin")


# ---------------------------------------------------------------------------
# Disarm passphrase prompt (secret hotkey in "password" mode)
# ---------------------------------------------------------------------------

def prompt_password(title: str, text: str) -> str | None:
    """Ask the person at the screen for the disarm passphrase. None = cancelled."""
    if sys.platform == "win32":
        return _prompt_tk(title, text)
    if sys.platform == "darwin":
        script = (f'display dialog "{text}" with title "{title}" default answer "" '
                  'with hidden answer buttons {"Cancel","OK"} default button "OK"')
        r = run_as_user(["osascript", "-e", script, "-e", "text returned of result"],
                        timeout=120)
        return r.stdout.rstrip("\n") if r and r.returncode == 0 else None
    for tool, args in (("kdialog", ["--title", title, "--password", text]),
                       ("zenity", ["--password", f"--title={title}"]),
                       ("yad", ["--entry", "--hide-text", f"--title={title}",
                                f"--text={text}"])):
        if not which(tool):
            continue
        r = run_as_user([tool, *args], timeout=120)
        if r is None:
            continue
        return r.stdout.rstrip("\n") if r.returncode == 0 else None
    return None


def _prompt_tk(title: str, text: str) -> str | None:
    try:
        import tkinter
        from tkinter import simpledialog
    except ImportError:
        return None
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return simpledialog.askstring(title, text, show="•", parent=root)
    finally:
        root.destroy()


def notify(title: str, body: str) -> None:
    """Desktop notification for the operator. Best effort, never raises."""
    if sys.platform.startswith("linux"):
        if which("notify-send"):
            run_as_user(["notify-send", "-a", "sentinel", "-i", "security-high", title, body],
                        timeout=5)
    elif sys.platform == "darwin":
        body_q = body.replace('"', "'")
        title_q = title.replace('"', "'")
        run_as_user(["osascript", "-e",
                     f'display notification "{body_q}" with title "{title_q}"'], timeout=5)
