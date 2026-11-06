from sentinel import cli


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
