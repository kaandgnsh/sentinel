"""Hands-free (auto_unlock) passphrase provisioning."""

from sentinel import config as config_mod
from sentinel import engine, paths


def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "state_dir", lambda: tmp_path / "state")
    monkeypatch.setattr(paths, "config_file", lambda: tmp_path / "config.json")


def test_ensure_configured_generates_and_persists(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    cfg = config_mod.Config()
    assert not cfg.is_configured

    secret = engine.ensure_configured(cfg)

    assert secret
    assert cfg.is_configured
    assert cfg.check_passphrase(secret)
    assert engine.read_secret() == secret
    # config was written out
    assert (tmp_path / "config.json").exists()


def test_ensure_configured_reuses_existing(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    cfg = config_mod.Config()
    first = engine.ensure_configured(cfg)

    cfg2 = config_mod.load(tmp_path / "config.json")
    second = engine.ensure_configured(cfg2)
    assert second == first  # same stored secret, no regeneration


def test_ensure_configured_regenerates_on_secret_mismatch(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    cfg = config_mod.Config()
    engine.ensure_configured(cfg)
    # Wipe the secret file: a configured cfg with no secret must re-provision.
    paths.secret_file().unlink()
    cfg2 = config_mod.load(tmp_path / "config.json")
    new_secret = engine.ensure_configured(cfg2)
    assert engine.read_secret() == new_secret
    assert cfg2.check_passphrase(new_secret)


def test_read_secret_missing(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    assert engine.read_secret() is None
