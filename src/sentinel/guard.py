"""`sentinel guard` — arms guard mode on its own.

A small elevated background service (systemd on Linux, a scheduled task on
Windows, launchd on macOS). It does nothing unless one of the ``auto`` options
is on:

* **idle** — no keyboard/mouse input for N minutes (a playing video that asks
  the system not to idle blocks it). Only the *time* of the last input is
  tracked; what was typed is never looked at while not armed.
* **sleep** — right before suspend / lid close (Linux: systemd sleep hook), and
  on every OS immediately after waking up (detected by a wall-clock jump).
* **bluetooth** — your phone has been out of range for N seconds (Linux).
  Optionally disarms when it comes back (off by default: MACs can be spoofed).
* **reboot** — if the machine restarted while armed, recording resumes.

After any disarm it waits for a full idle period before idle-arming again, so
it never re-arms the moment you come back.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import config as config_mod
from . import engine
from .platforms import get_platform

TICK = 1.0
JUMP_S = 20.0          # wall clock ran ahead of the monotonic clock: we slept
BT_EVERY_S = 10.0
INHIBIT_EVERY_S = 30.0
RELOAD_EVERY_S = 10.0


def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


class Guard:
    def __init__(self, platform=None):
        self.platform = platform or get_platform()
        self.cfg = config_mod.load()
        self._cfg_at = time.monotonic()
        self._last_wall = time.time()
        self._last_mono = time.monotonic()
        self._last_disarm = time.time()
        self._was_armed = engine.read_state().armed
        self._bt_at = 0.0
        self._bt_seen_at: float | None = None
        self._bt_away_since: float | None = None
        self._bt_was_away = False
        self._inh_at = 0.0
        self._inhibited = False
        self._retry_at = 0.0
        self._dead_seen: str | None = None

    # ---- helpers -------------------------------------------------------
    def _reload(self) -> None:
        if time.monotonic() - self._cfg_at >= RELOAD_EVERY_S:
            self._cfg_at = time.monotonic()
            try:
                self.cfg = config_mod.load()
            except Exception as e:
                log(f"config reload failed: {e}")
        if self.cfg.operator_uid is not None:
            os.environ["SENTINEL_OPERATOR_UID"] = str(self.cfg.operator_uid)

    def arm(self, reason: str) -> bool:
        if time.time() < self._retry_at:
            return False
        self._retry_at = time.time() + 60  # back off if it fails; reset on success
        try:
            res = engine.arm(self.cfg, reason=reason)
        except engine.EngineError as e:
            log(f"arm ({reason}) skipped: {e}")
            return False
        except Exception as e:
            log(f"arm ({reason}) failed: {e!r}")
            return False
        log(f"armed ({reason}) session {res.session_id}")
        self._was_armed = True
        self._retry_at = 0.0
        return True

    def disarm(self, source: str) -> None:
        try:
            engine.disarm(self.cfg, engine.read_secret(), source=source)
            log(f"disarmed ({source})")
        except Exception as e:
            log(f"disarm ({source}) failed: {e}")

    def _bt_probe(self, now: float) -> bool | None:
        a = self.cfg.auto
        if not (a.bluetooth_enabled and a.bluetooth_mac):
            return None
        if now - self._bt_at < BT_EVERY_S:
            return None
        self._bt_at = now
        present = self.platform.bluetooth_present(a.bluetooth_mac)
        if present is True:
            self._bt_seen_at = now
            self._bt_away_since = None
        elif present is False and self._bt_seen_at is not None \
                and self._bt_away_since is None:
            self._bt_away_since = now
        return present

    def _idle_inhibited(self, now: float) -> bool:
        if now - self._inh_at >= INHIBIT_EVERY_S:
            self._inh_at = now
            try:
                self._inhibited = self.platform.idle_inhibited()
            except Exception:
                self._inhibited = False
        return self._inhibited

    # ---- one tick ----------------------------------------------------------
    def tick(self) -> None:
        self._reload()
        a = self.cfg.auto
        now, mono = time.time(), time.monotonic()
        slept = (now - self._last_wall) - (mono - self._last_mono) > JUMP_S
        self._last_wall, self._last_mono = now, mono

        st = engine.read_state()
        if self._was_armed and not st.armed:
            self._last_disarm = now  # someone disarmed: start a fresh idle period
            self._bt_was_away = False
            # You disarmed, so you're here: the phone must be seen again before its
            # absence can re-arm (it may still be off/away right now).
            self._bt_seen_at = None
            self._bt_away_since = None
        self._was_armed = st.armed

        if st.armed and not st.alive:
            # Must look dead on two ticks in a row for the same session: a disarm in
            # progress flips the flag right after the recorder exits.
            if self._dead_seen == st.session_id:
                if a.resume_after_reboot and now >= self._retry_at:
                    self.arm("reboot")
                self._dead_seen = None
            else:
                self._dead_seen = st.session_id
            return
        self._dead_seen = None

        present = self._bt_probe(now)

        if st.armed:
            self._bt_away_since = None  # absence only counts while not armed
            if present is False:
                self._bt_was_away = True
            if a.bluetooth_disarm and present is True and self._bt_was_away \
                    and self.cfg.auto_unlock:
                self.disarm("bluetooth")
            return

        if slept and a.on_sleep:
            self.arm("sleep")
            return
        if self._bt_away_since is not None and now - self._bt_away_since >= a.bluetooth_away_s:
            self._bt_away_since = None
            self._bt_was_away = True
            self.arm("bluetooth")
            return
        if a.idle_enabled:
            limit = max(1, a.idle_minutes) * 60
            idle = self.platform.idle_seconds()
            if idle is not None and idle >= limit and now - self._last_disarm >= limit:
                if a.respect_inhibit and self._idle_inhibited(now):
                    return
                self.arm("idle")

    def run(self) -> int:
        log("guard started")
        while True:
            try:
                self.tick()
            except Exception as e:  # never die: a dead guard protects nothing
                log(f"tick error: {e!r}")
            time.sleep(TICK)


def sleep_hook() -> int:
    """Called by the systemd sleep hook right before suspend."""
    cfg = config_mod.load()
    if not cfg.auto.on_sleep:
        return 0
    st = engine.read_state()
    if st.armed and st.alive:
        return 0
    try:
        engine.arm(cfg, reason="sleep")
    except Exception as e:
        log(f"sleep arm failed: {e}")
        return 1
    return 0


# --------------------------------------------------------------------------
# Service install / uninstall
# --------------------------------------------------------------------------

_UNIT = """[Unit]
Description=sentinel guard (automatic arming)
After=multi-user.target

[Service]
Type=simple
ExecStart={exe} guard
Restart=always
RestartSec=3
# Recorders the guard starts must outlive a guard restart/upgrade: only stop
# the guard process itself, never its children.
KillMode=process
Nice=10
IOSchedulingClass=idle

[Install]
WantedBy=multi-user.target
"""

_SLEEP_UNIT = """[Unit]
Description=sentinel: arm before sleep
Before=sleep.target
StopWhenUnneeded=yes

[Service]
Type=oneshot
ExecStart={exe} _sleep-hook
TimeoutStartSec=25

[Install]
WantedBy=sleep.target
"""

_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>io.github.sentinel.guard</string>
<key>ProgramArguments</key><array><string>{exe}</string><string>guard</string></array>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
<key>StandardOutPath</key><string>/Library/Logs/sentinel-guard.log</string>
<key>StandardErrorPath</key><string>/Library/Logs/sentinel-guard.log</string>
</dict></plist>
"""

_TASK = "sentinel guard"


def _launcher() -> str:
    exe = shutil.which("sentinel")
    if exe:
        return exe
    if sys.platform == "win32":
        return f'"{sys.executable}" -m sentinel'
    return "/usr/local/bin/sentinel"


def install_service() -> str:
    exe = _launcher()
    if sys.platform.startswith("linux"):
        d = Path("/etc/systemd/system")
        (d / "sentinel-guard.service").write_text(_UNIT.format(exe=exe))
        (d / "sentinel-sleep.service").write_text(_SLEEP_UNIT.format(exe=exe))
        subprocess.run(["systemctl", "daemon-reload"], check=False)
        subprocess.run(["systemctl", "enable", "--now", "sentinel-guard.service"], check=False)
        subprocess.run(["systemctl", "enable", "sentinel-sleep.service"], check=False)
        return "systemd: sentinel-guard.service, sentinel-sleep.service"
    if sys.platform == "darwin":
        p = Path("/Library/LaunchDaemons/io.github.sentinel.guard.plist")
        p.write_text(_PLIST.format(exe=exe))
        subprocess.run(["launchctl", "load", "-w", str(p)], check=False)
        return f"launchd: {p}"
    # Windows: at logon, in the user's session, with highest privileges (no UAC
    # prompt each time) so idle time and the desktop are reachable.
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe") if py.with_name("pythonw.exe").exists() else py
    subprocess.run(["schtasks", "/Create", "/F", "/TN", _TASK, "/SC", "ONLOGON",
                    "/RL", "HIGHEST", "/TR", f'"{pyw}" -m sentinel guard'],
                   capture_output=True, check=False)
    subprocess.run(["schtasks", "/Run", "/TN", _TASK], capture_output=True, check=False)
    return f"Task Scheduler: {_TASK}"


def uninstall_service() -> str:
    if sys.platform.startswith("linux"):
        subprocess.run(["systemctl", "disable", "--now", "sentinel-guard.service",
                        "sentinel-sleep.service"], check=False, capture_output=True)
        for n in ("sentinel-guard.service", "sentinel-sleep.service"):
            Path("/etc/systemd/system", n).unlink(missing_ok=True)
        subprocess.run(["systemctl", "daemon-reload"], check=False)
        return "removed systemd units"
    if sys.platform == "darwin":
        p = Path("/Library/LaunchDaemons/io.github.sentinel.guard.plist")
        subprocess.run(["launchctl", "unload", "-w", str(p)], check=False)
        p.unlink(missing_ok=True)
        return "removed launchd job"
    subprocess.run(["schtasks", "/Delete", "/F", "/TN", _TASK], capture_output=True,
                   check=False)
    return "removed scheduled task"


def service_installed() -> bool:
    if sys.platform.startswith("linux"):
        return Path("/etc/systemd/system/sentinel-guard.service").exists()
    if sys.platform == "darwin":
        return Path("/Library/LaunchDaemons/io.github.sentinel.guard.plist").exists()
    r = subprocess.run(["schtasks", "/Query", "/TN", _TASK], capture_output=True,
                       check=False)
    return r.returncode == 0
