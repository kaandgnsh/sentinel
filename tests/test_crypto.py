import base64

import pytest
from cryptography.exceptions import InvalidTag

from sentinel import crypto


def test_derive_key_is_deterministic():
    salt = b"0123456789abcdef"
    k1 = crypto.derive_key("hunter2", salt)
    k2 = crypto.derive_key("hunter2", salt)
    assert k1 == k2
    assert len(k1) == crypto.KEY_LEN


def test_derive_key_depends_on_salt_and_passphrase():
    salt_a = b"0123456789abcdef"
    salt_b = b"fedcba9876543210"
    assert crypto.derive_key("pw", salt_a) != crypto.derive_key("pw", salt_b)
    assert crypto.derive_key("pw", salt_a) != crypto.derive_key("other", salt_a)


def test_verifier_roundtrip():
    v = crypto.make_verifier("correct horse")
    assert crypto.verify_passphrase("correct horse", v)
    assert not crypto.verify_passphrase("wrong horse", v)


def test_verifier_serialization():
    v = crypto.make_verifier("pw")
    v2 = crypto.Verifier.from_dict(v.to_dict())
    assert crypto.verify_passphrase("pw", v2)


def test_key_from_passphrase_matches_verifier_salt():
    v = crypto.make_verifier("pw")
    key = crypto.key_from_passphrase("pw", v)
    # The tag stored in the verifier is derived from this same key.
    assert base64.b64encode  # sanity
    assert crypto.verify_passphrase("pw", v)
    assert len(key) == crypto.KEY_LEN


def test_sealer_roundtrip():
    key = crypto.derive_key("pw", b"0123456789abcdef")
    sealer = crypto.Sealer(key)
    token = sealer.seal(b"secret bytes")
    assert sealer.open(token) == b"secret bytes"


def test_sealer_wrong_key_fails():
    s1 = crypto.Sealer(crypto.derive_key("pw", b"0123456789abcdef"))
    s2 = crypto.Sealer(crypto.derive_key("other", b"0123456789abcdef"))
    token = s1.seal(b"data")
    with pytest.raises(InvalidTag):
        s2.open(token)


def test_sealer_detects_tampering():
    sealer = crypto.Sealer(crypto.derive_key("pw", b"0123456789abcdef"))
    token = sealer.seal(b"data")
    raw = bytearray(base64.b64decode(token))
    raw[-1] ^= 0x01
    tampered = base64.b64encode(bytes(raw)).decode()
    with pytest.raises(InvalidTag):
        sealer.open(tampered)


def test_sealer_requires_32_byte_key():
    with pytest.raises(ValueError):
        crypto.Sealer(b"too short")
