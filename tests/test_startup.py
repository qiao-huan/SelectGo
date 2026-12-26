from __future__ import annotations

from selectgo import app as app_module
from selectgo.win import winutil


def test_cli_accepts_silent_settings_and_ignores_unknown_flags() -> None:
    args = app_module._parse_args(["--silent", "--unknown-flag=1"])
    assert args.silent is True
    assert args.settings is False
    args2 = app_module._parse_args(["--settings", "--silent"])
    assert args2.settings is True and args2.silent is True
    args3 = app_module._parse_args([])
    assert args3.silent is False and args3.settings is False


def test_autostart_launch_command_is_silent_by_default() -> None:
    silent_cmd = winutil._launch_command(silent=True)
    loud_cmd = winutil._launch_command(silent=False)
    assert silent_cmd.endswith(" --silent")
    assert not loud_cmd.endswith("--silent")
    # 默认参数即为静默启动
    assert winutil._launch_command().endswith(" --silent")
    # 开发环境命令指向 main.py，打包后指向可执行文件
    assert "main.py" in silent_cmd or silent_cmd.lower().endswith(".exe --silent")
