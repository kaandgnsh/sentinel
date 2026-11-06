"""User configuration: load, save, defaults, and passphrase management.

Stored as JSON in the per-user config dir. It holds settings plus the passphrase
*verifier* (salt + tag) — never the key or the passphrase itself.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import paths
from .crypto import Verifier, make_verifier, verify_passphrase


@dataclass
class RecordConfig:
    keyboard: bool = True
    mouse: bool = True
    mouse_sample_ms: int = 100


@dataclass
class WebcamConfig:
    enabled: bool = True
    on_failed_unlock: bool = True
    device_index: int = 0


@dataclass
class Config:
    version: int = 1
    verifier: dict | None = None  # Verifier.to_dict()
    record: RecordConfig = field(default_factory=RecordConfig)
    webcam: WebcamConfig = field(default_factory=WebcamConfig)
    private_domains: list[str] = field(default_factory=list)
    lock_screen: bool = True
    lock_secrets: bool = True
    quit_browsers: bool = True
    # Hands-free mode: use an auto-generated passphrase kept in an admin-only
    # file, so arming/disarming only needs admin rights (no typed passphrase).
    auto_unlock: bool = True
    language: str = "en"

    # ---- persistence -------------------------------------------------
    def to_dict(self) -> dict:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Config:
        return cls(
            version=d.get("version", 1),
            verifier=d.get("verifier"),
            record=RecordConfig(**d.get("record", {})),
            webcam=WebcamConfig(**d.get("webcam", {})),
            private_domains=list(d.get("private_domains", [])),
            lock_screen=d.get("lock_screen", True),
            lock_secrets=d.get("lock_secrets", True),
            quit_browsers=d.get("quit_browsers", True),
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
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg.to_dict(), fh, indent=2)
    os.replace(tmp, path)
    if sys.platform != "win32":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return path
