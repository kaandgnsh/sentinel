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


def test_setup_wizard_interactive(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "config_file", lambda: tmp_path / "config.json")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    answers = iter([
        "tr",                 # language
        "a.com, b.com",       # private domains
        "h",                  # webcam? no
        "e",                  # enable hotkey? yes
        "LEFTCTRL+K",         # combo
        "d",                  # mode: direct
        "h",                  # lock screen? no
        "h",                  # manual passphrase? no
    ])
    monkeypatch.setattr("builtins.input", lambda *a, **k: next(answers))

    args = argparse.Namespace(lang=None, domains=None, no_webcam=False,
                              no_hotkey=False, no_lock_screen=False,
                              no_lock_secrets=False, manual=False, passphrase=None)
    assert cli.cmd_setup(args) == 0

    cfg = config_mod.load(tmp_path / "config.json")
    assert cfg.language == "tr"
    assert cfg.private_domains == ["a.com", "b.com"]
    assert cfg.webcam.enabled is False
    assert cfg.hotkey.enabled is True
    assert cfg.hotkey.combo == ["LEFTCTRL", "K"]
    assert cfg.hotkey.mode == "direct"
    assert cfg.lock_screen is False
    assert cfg.auto_unlock is True
