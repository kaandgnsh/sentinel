"""User configuration: load, save, defaults, and passphrase management.

Stored as JSON in the per-user config dir. It holds settings plus the passphrase
*verifier* (salt + tag) — never the key or the passphrase itself.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import paths
from .crypto import Verifier, make_verifier, verify_passphrase


def _build(cls, data: dict):
    """Construct a dataclass from a dict, ignoring unknown keys."""
    known = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class RecordConfig:
    keyboard: bool = True
    mouse: bool = True
    mouse_sample_ms: int = 100


@dataclass
class WebcamConfig:
    enabled: bool = True
    on_activity: bool = True   # snapshot when someone starts using the machine
    interval_s: int = 0        # >0 also snapshots on this interval (seconds)
    device_index: int = 0


@dataclass
class HotkeyConfig:
    """Secret key combo that disarms without touching a terminal."""

    enabled: bool = False
    combo: list[str] = field(
        default_factory=lambda: ["CTRL", "ALT", "SHIFT", "K"])
    mode: str = "direct"  # "direct" = combo disarms; "password" = combo prompts


@dataclass
class Config:
    version: int = 2
    verifier: dict | None = None  # Verifier.to_dict()
    record: RecordConfig = field(default_factory=RecordConfig)
    webcam: WebcamConfig = field(default_factory=WebcamConfig)
    hotkey: HotkeyConfig = field(default_factory=HotkeyConfig)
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

    # ---- persistence -------------------------------------------------
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Config:
        version = d.get("version", 2)
        lock_screen = d.get("lock_screen", False)
        # Migration: v1 predates decoy mode and locked the screen for everyone.
        # Decoy (no lock) is the intended default from v2 on, so heal old files.
        if version < 2:
            lock_screen = False
            version = 2
        return cls(
            version=version,
            verifier=d.get("verifier"),
            record=_build(RecordConfig, d.get("record", {})),
            webcam=_build(WebcamConfig, d.get("webcam", {})),
            hotkey=_build(HotkeyConfig, d.get("hotkey", {})),
            private_domains=list(d.get("private_domains", [])),
            lock_screen=lock_screen,
            lock_secrets=d.get("lock_secrets", True),
            quit_browsers=d.get("quit_browsers", True),
            cover_tracks=d.get("cover_tracks", True),
            auto_unlock=d.get("auto_unlock", True),
            language=d.get("language", "en"),
        )

    # ---- passphrase --------------------------------------------------
    @property
    def is_configured(self) -> bool:
        return self.verifier is not None

    def set_passphrase(self, passphrase: str) -> None:
        if not passphrase:
            raise ValueError("passphrase must not be empty")
        self.verifier = make_verifier(passphrase).to_dict()

    def check_passphrase(self, passphrase: str) -> bool:
        if self.verifier is None:
            return False
        return verify_passphrase(passphrase, Verifier.from_dict(self.verifier))


def load(path: Path | None = None) -> Config:
    path = path or paths.config_file()
    if not path.exists():
        return Config()
    with open(path, encoding="utf-8") as fh:
        return Config.from_dict(json.load(fh))


def save(cfg: Config, path: Path | None = None) -> Path:
    path = path or paths.config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    # If we're creating this under sudo/pkexec, the user's own config dir must
    # stay owned by the user so they can run `sentinel setup` without root.
    paths.chown_to_operator(path.parent)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg.to_dict(), fh, indent=2)
    os.replace(tmp, path)
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    paths.chown_to_operator(path)
    return path
