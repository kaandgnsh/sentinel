"""Cryptography for sentinel.

* The disarm passphrase is turned into a 256-bit key with scrypt.
* A *verifier* (salt + a derived tag) is stored in the config so `off`/`report`
  can check the passphrase without storing the key.
* Evidence records are sealed with AES-256-GCM. Each record uses a fresh random
  nonce; the output is ``nonce || ciphertext||tag``. The key lives only in the
  armed daemon's memory and is re-derived from the passphrase to read evidence.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# scrypt cost parameters. n must be a power of two; these give a ~100 ms derive
# on a typical desktop, which is fine for an interactive unlock.
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
KEY_LEN = 32
SALT_LEN = 16
NONCE_LEN = 12


def _scrypt(passphrase: str, salt: bytes, *, n: int, r: int, p: int) -> bytes:
    # scrypt needs ~128 * n * r bytes; OpenSSL's default maxmem (32 MiB) is too
    # low for our cost parameters, so size the limit from the parameters.
    maxmem = 128 * n * r + (1 << 20)
    return hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=KEY_LEN,
        maxmem=maxmem,
    )


def derive_key(passphrase: str, salt: bytes, *, n: int = SCRYPT_N, r: int = SCRYPT_R,
               p: int = SCRYPT_P) -> bytes:
    """Derive the 32-byte evidence key from the passphrase and salt."""
    return _scrypt(passphrase, salt, n=n, r=r, p=p)


@dataclass(frozen=True)
class Verifier:
    """What we persist to later check a passphrase, without storing the key."""

    salt: str  # base64
    tag: str  # base64, = SHA256(key) truncated; proves passphrase without key
    n: int = SCRYPT_N
    r: int = SCRYPT_R
    p: int = SCRYPT_P

    def to_dict(self) -> dict:
        return {"salt": self.salt, "tag": self.tag, "n": self.n, "r": self.r, "p": self.p}

    @classmethod
    def from_dict(cls, d: dict) -> Verifier:
        return cls(salt=d["salt"], tag=d["tag"], n=d.get("n", SCRYPT_N),
                   r=d.get("r", SCRYPT_R), p=d.get("p", SCRYPT_P))


def _tag_for_key(key: bytes) -> str:
    return base64.b64encode(hashlib.sha256(b"sentinel-verify" + key).digest()).decode()


def make_verifier(passphrase: str) -> Verifier:
    """Create a fresh verifier for a new passphrase."""
    salt = os.urandom(SALT_LEN)
    key = derive_key(passphrase, salt)
    return Verifier(salt=base64.b64encode(salt).decode(), tag=_tag_for_key(key))


def verify_passphrase(passphrase: str, verifier: Verifier) -> bool:
    """Constant-time check that ``passphrase`` matches the stored verifier."""
    salt = base64.b64decode(verifier.salt)
    key = derive_key(passphrase, salt, n=verifier.n, r=verifier.r, p=verifier.p)
    return hmac.compare_digest(_tag_for_key(key), verifier.tag)


def key_from_passphrase(passphrase: str, verifier: Verifier) -> bytes:
    """Re-derive the evidence key (used by the daemon and by `report`)."""
    salt = base64.b64decode(verifier.salt)
    return derive_key(passphrase, salt, n=verifier.n, r=verifier.r, p=verifier.p)


class Sealer:
    """Seal and open individual evidence records with AES-256-GCM."""

    def __init__(self, key: bytes):
        if len(key) != KEY_LEN:
            raise ValueError("key must be 32 bytes")
        self._aes = AESGCM(key)

    def seal(self, plaintext: bytes, *, aad: bytes | None = None) -> str:
        nonce = os.urandom(NONCE_LEN)
        ct = self._aes.encrypt(nonce, plaintext, aad)
        return base64.b64encode(nonce + ct).decode()

    def open(self, token: str, *, aad: bytes | None = None) -> bytes:
        raw = base64.b64decode(token)
        nonce, ct = raw[:NONCE_LEN], raw[NONCE_LEN:]
        return self._aes.decrypt(nonce, ct, aad)
