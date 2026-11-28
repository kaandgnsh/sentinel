import argparse

from sentinel import cli, paths
from sentinel import config as config_mod


def _func_for(argv):
    args = cli.build_parser().parse_args(cli._normalize_argv(argv))
    return args.func


def test_bare_invocation_arms():
    assert _func_for([]) is cli.cmd_on


def test_off_flag_disarms():
    assert _func_for(["--off"]) is cli.cmd_off


def test_action_flag_aliases():
    assert _func_for(["--on"]) is cli.cmd_on
    assert _func_for(["--setup"]) is cli.cmd_setup
    assert _func_for(["--status"]) is cli.cmd_status
    assert _func_for(["--report"]) is cli.cmd_report


def test_subcommands_still_work():
    assert _func_for(["on"]) is cli.cmd_on
    assert _func_for(["off"]) is cli.cmd_off
    assert _func_for(["setup"]) is cli.cmd_setup


def test_flag_passes_through_extra_args():
    args = cli.build_parser().parse_args(
        cli._normalize_argv(["--report", "--session", "20260101-000000"]))
    assert args.func is cli.cmd_report
    assert args.session == "20260101-000000"


def _setup_args(**kw):
    base = dict(lang=None, domains=None, no_webcam=False, no_screenshots=False,
                hotkey=None, no_hotkey=False, no_lock_screen=False, no_lock_secrets=False,
                manual=False, auto=False, passphrase=None, idle=None, on_sleep=None,
                bluetooth=None, layout=None, retention=None, json=None, yes=False)
    base.update(kw)
    return argparse.Namespace(**base)


def test_setup_needs_elevation(monkeypatch):
    monkeypatch.setattr(cli, "is_elevated", lambda: False)
    assert cli.cmd_setup(_setup_args()) == 1


def test_setup_wizard_interactive(monkeypatch):
    monkeypatch.setattr(cli, "is_elevated", lambda: True)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.platform", "linux")
    answers = iter([
        "tr",                 # language
        "a.com, b.com",       # private domains
        "h",                  # webcam? no
        "e",                  # screenshots? yes
        "e",                  # enable hotkey? yes
        "LEFTCTRL+K",         # combo
        "d",                  # mode: direct
        "e",                  # idle auto-arm? yes
        "7",                  # minutes
        "e",                  # on sleep? yes
        "h",                  # bluetooth? no
        "h",                  # lock screen? no
        "h",                  # manual passphrase? no
    ])
    monkeypatch.setattr("builtins.input", lambda *a, **k: next(answers))
    monkeypatch.setattr("sentinel.guard.service_installed", lambda: True)

    assert cli.cmd_setup(_setup_args()) == 0

    cfg = config_mod.load()
    assert cfg.language == "tr"
    assert cfg.private_domains == ["a.com", "b.com"]
    assert cfg.webcam.enabled is False
    assert cfg.screen.enabled is True
    assert cfg.hotkey.enabled is True
    assert cfg.hotkey.combo == ["LEFTCTRL", "K"]
    assert cfg.hotkey.mode == "direct"
    assert cfg.auto.idle_enabled and cfg.auto.idle_minutes == 7
    assert cfg.auto.on_sleep is True
    assert cfg.auto.bluetooth_enabled is False
    assert cfg.lock_screen is False
    assert cfg.auto_unlock is True
    assert cfg.is_configured  # hands-free provisioned a key pair
    # the public mirror carries no secrets
    pub = (paths.public_settings_file()).read_text()
    assert "verifier" not in pub and '"priv"' not in pub


def test_setup_json_never_touches_keys(monkeypatch):
    import io
    monkeypatch.setattr(cli, "is_elevated", lambda: True)
    cfg = config_mod.Config()
    cfg.set_passphrase("pw")
    cfg.auto_unlock = False
    config_mod.save(cfg)
    before = config_mod.load().keypair
    monkeypatch.setattr("sys.stdin", io.StringIO(
        '{"private_domains": ["x.com"], "auto": {"idle_minutes": 3}, '
        '"verifier": null, "keypair": null}'))
    assert cli.cmd_setup(_setup_args(json="-")) == 0
    after = config_mod.load()
    assert after.private_domains == ["x.com"]
    assert after.auto.idle_minutes == 3
    assert after.keypair == before and after.check_passphrase("pw")
