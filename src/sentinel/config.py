"""Configuration: load, save, defaults, migration and passphrase management.

The authoritative config lives in the admin-only state dir (see ``paths``), so
an intruder using the unlocked session cannot switch recording off, swap the
passphrase verifier or disable auto-arm. A world-readable mirror without the
verifier (``settings.json``) lets the tray app and unprivileged commands show
the current settings.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from pathlib import Path

from . import paths
from .crypto import (
    Verifier,
    make_verifier,
    new_keypair,
    rewrap_keypair,
    unwrap_private,
    verify_passphrase,
)

VERSION = 3


@dataclass
class RecordConfig:
    keyboard: bool = True
    mouse: bool = True
    mouse_sample_ms: int = 100
    processes: bool = True     # programs the intruder starts
    devices: bool = True       # USB devices plugged in / removed
    windows: bool = True       # active window titles (where the OS allows it)


@dataclass
class WebcamConfig:
    enabled: bool = True
    on_activity: bool = True       # snapshot when someone starts using the machine
    on_failed_unlock: bool = True  # snapshot on a wrong password (sudo, lock screen…)
    interval_s: int = 0            # >0 also snapshots on this interval (seconds)
    device_index: int = 0


@dataclass
class ScreenConfig:
    """Screenshots of what the intruder is looking at."""

    enabled: bool = True
    on_activity: bool = True
    interval_s: int = 30  # while there is input; 0 = only the first one


@dataclass
class HotkeyConfig:
    """Secret key combo that disarms without touching a terminal."""

    enabled: bool = False
    combo: list[str] = field(
        default_factory=lambda: ["CTRL", "ALT", "SHIFT", "K"])
    mode: str = "direct"  # "direct" = combo disarms; "password" = combo prompts


@dataclass
class AutoConfig:
    """Arm without being asked (run by the `sentinel guard` service)."""

    idle_enabled: bool = False
    idle_minutes: int = 10
    respect_inhibit: bool = True    # a playing video (idle inhibitor) blocks idle-arm
    on_sleep: bool = False          # arm right before suspend / lid close
    bluetooth_enabled: bool = False
    bluetooth_mac: str = ""         # your phone; arms when it goes out of range
    bluetooth_away_s: int = 45
    bluetooth_disarm: bool = False  # disarm when it comes back (spoofable: off by default)
    resume_after_reboot: bool = True


def _build(cls, data):
    """Construct a (possibly nested) dataclass from a dict, ignoring unknown keys."""
    if not isinstance(data, dict):
        return cls()
    kw = {}
    for f in fields(cls):
        if f.name not in data:
            continue
        default = cls.__dataclass_fields__[f.name]
        factory = default.default_factory  # type: ignore[misc]
        sample = factory() if callable(factory) else None
        if is_dataclass(sample):
            kw[f.name] = _build(type(sample), data[f.name])
        else:
            kw[f.name] = data[f.name]
    return cls(**kw)


@dataclass
class Config:
    version: int = VERSION
    verifier: dict | None = None  # Verifier.to_dict()
    keypair: dict | None = None   # X25519 public key + passphrase-sealed private key
    record: RecordConfig = field(default_factory=RecordConfig)
    webcam: WebcamConfig = field(default_factory=WebcamConfig)
    screen: ScreenConfig = field(default_factory=ScreenConfig)
    hotkey: HotkeyConfig = field(default_factory=HotkeyConfig)
    auto: AutoConfig = field(default_factory=AutoConfig)
    private_domains: list[str] = field(default_factory=list)
    # Decoy mode: by default the screen is NOT locked — your own session stays
    # open and usable; only the private sites appear logged out.
    lock_screen: bool = False
    lock_secrets: bool = True
    quit_browsers: bool = True
    cover_tracks: bool = True  # after a terminal disarm, clear screen + fastfetch
    # Hands-free: auto-generated passphrase kept in an admin-only file.
    auto_unlock: bool = True
    language: str = "en"
    keyboard_layout: str = "auto"   # "auto" | "us" | "tr" — for typed-text reconstruction
    retention_days: int = 0         # >0: sessions older than this are purged on arm
    operator_uid: int | None = None  # whose desktop/browsers (services have no SUDO_USER)

    # ---- persistence -------------------------------------------------
    def to_dict(self) -> dict:
        return asdict(self)

    def public_dict(self) -> dict:
        d = self.to_dict()
        d.pop("verifier", None)
        if d.get("keypair"):
            d["keypair"] = {"pub": d["keypair"]["pub"]}
        d["is_configured"] = self.is_configured
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Config:
        cfg = _build(cls, d)
        version = d.get("version", 1)
        # v1 predates decoy mode and locked the screen for everyone; heal it.
        if version < 2:
            cfg.lock_screen = False
        cfg.version = VERSION
        cfg.private_domains = [str(x).strip() for x in cfg.private_domains if str(x).strip()]
        if cfg.hotkey.mode not in ("direct", "password"):
            cfg.hotkey.mode = "direct"
        return cfg

    # ---- passphrase --------------------------------------------------
    @property
    def is_configured(self) -> bool:
        return self.verifier is not None and self.keypair is not None

    def set_passphrase(self, passphrase: str, old: str | None = None) -> bool:
        """Set a new passphrase. Returns True if earlier sessions stay readable.

        With the current passphrase (``old``) the existing key pair is re-sealed,
        so every recorded session can still be opened. Without it a new key
        pair is made and sessions recorded under the old one need the old
        passphrase (they are not deleted).
        """
        if not passphrase:
            raise ValueError("passphrase must not be empty")
        kept = False
        if self.keypair and old and self.check_passphrase(old):
            try:
                self.keypair = rewrap_keypair(self.keypair, old, passphrase)
                kept = True
            except Exception:
                self.keypair = None
        if not kept:
            self.keypair = new_keypair(passphrase)
        self.verifier = make_verifier(passphrase).to_dict()
        return kept

    def ensure_keypair(self, passphrase: str) -> None:
        """Give a pre-v3 config (verifier only) its key pair."""
        if self.keypair is None and self.check_passphrase(passphrase):
            self.keypair = new_keypair(passphrase)

    def private_key(self, passphrase: str) -> bytes | None:
        if not self.keypair or not self.check_passphrase(passphrase):
            return None
        try:
            return unwrap_private(self.keypair, passphrase)
        except Exception:
            return None

    def check_passphrase(self, passphrase: str) -> bool:
        if self.verifier is None or not passphrase:
            return False
        return verify_passphrase(passphrase, Verifier.from_dict(self.verifier))


def _read(path: Path) -> dict | None:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def load(path: Path | None = None) -> Config:
    """Load the config.

    Elevated callers get the full config (with verifier). Unprivileged callers
    get the public mirror. A legacy per-user config is migrated on first
    elevated load.
    """
    if path is not None:
        data = _read(path)
        return Config.from_dict(data) if data else Config()
    data = _read(paths.config_file())
    if data is not None:
        return Config.from_dict(data)
    pub = _read(paths.public_settings_file())
    if pub is not None and paths.config_file().exists():
        return Config.from_dict(pub)  # exists but unreadable for us: mirror
    legacy = paths.legacy_config_file()
    # A relocated state dir (tests, sandboxes) must never consume the real
    # per-user config of an older install.
    data = None if os.environ.get("SENTINEL_STATE_DIR") else _read(legacy)
    if data is not None:
        cfg = Config.from_dict(data)
        if _can_write_state():
            save(cfg)
            try:
                legacy.rename(legacy.with_name("config.json.migrated"))
            except OSError:
                pass
        return cfg
    if pub is not None:
        return Config.from_dict(pub)
    return Config()


def _can_write_state() -> bool:
    d = paths.state_dir()
    probe = d if d.exists() else d.parent
    return os.access(probe, os.W_OK)


def save(cfg: Config, path: Path | None = None) -> Path:
    """Write the admin-only config and its public mirror (needs elevation)."""
    if path is None:
        paths.ensure_state_dir()
        path = paths.config_file()
        mirror = paths.public_settings_file()
    else:
        mirror = path.with_name("settings.json")
    if cfg.operator_uid is None:
        cfg.operator_uid = paths.operator_uid()
    paths.atomic_write(path, json.dumps(cfg.to_dict(), indent=2))
    paths.atomic_write(mirror, json.dumps(cfg.public_dict(), indent=2), public=True)
    return path
