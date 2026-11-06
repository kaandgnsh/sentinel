from sentinel import config as config_mod


def test_defaults():
    cfg = config_mod.Config()
    assert cfg.version == 2
    assert cfg.is_configured is False
    assert cfg.record.keyboard and cfg.record.mouse
    assert cfg.webcam.enabled
    assert cfg.private_domains == []
    assert cfg.lock_screen is False  # decoy mode: session stays open
    assert cfg.hotkey.enabled is False


def test_set_and_check_passphrase():
    cfg = config_mod.Config()
    cfg.set_passphrase("s3cret")
    assert cfg.is_configured
    assert cfg.check_passphrase("s3cret")
    assert not cfg.check_passphrase("nope")


def test_empty_passphrase_rejected():
    cfg = config_mod.Config()
    try:
        cfg.set_passphrase("")
    except ValueError:
        pass
    else:
        raise AssertionError("empty passphrase should raise")


def test_save_load_roundtrip(tmp_path):
    cfg = config_mod.Config()
    cfg.set_passphrase("pw")
    cfg.private_domains = ["bank.example", "mail.example"]
    cfg.webcam.enabled = False
    path = tmp_path / "config.json"
    config_mod.save(cfg, path)

    loaded = config_mod.load(path)
    assert loaded.private_domains == ["bank.example", "mail.example"]
    assert loaded.webcam.enabled is False
    assert loaded.check_passphrase("pw")


def test_load_missing_returns_defaults(tmp_path):
    loaded = config_mod.load(tmp_path / "does-not-exist.json")
    assert loaded.is_configured is False


def test_v1_config_migrates_to_decoy(tmp_path):
    import json
    p = tmp_path / "config.json"
    p.write_text(json.dumps({
        "version": 1, "lock_screen": True, "private_domains": ["bank.com"],
        "webcam": {"enabled": True, "on_failed_unlock": True},  # old field
    }))
    cfg = config_mod.load(p)
    assert cfg.version == 2
    assert cfg.lock_screen is False          # migrated to decoy
    assert cfg.private_domains == ["bank.com"]  # preserved
    assert cfg.webcam.enabled is True        # unknown old field ignored cleanly
