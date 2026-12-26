"""选即应用入口：单实例、主题、托盘控制器与本地服务。"""

from __future__ import annotations

import argparse
import ctypes
import os
import sys
import time
from typing import Sequence

from PySide6.QtCore import QCoreApplication, QTimer, Qt
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from . import APP_NAME, __version__
from .config import ConfigStore
from .controller import SINGLE_INSTANCE_NAME, AppController, instance_suffix
from .ui import icons
from .ui.theme import apply_app_theme


def _set_app_user_model_id() -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SelectGo.Translate.1")
    except Exception:
        pass


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="SelectGo", description="选即 · 选中即用的 Windows AI 助手")
    parser.add_argument("--settings", action="store_true", help="启动后立即打开设置窗口")
    parser.add_argument("--silent", action="store_true", help="静默启动：只驻留系统托盘，不显示任何窗口或气泡")
    parser.add_argument("--version", action="store_true", help="显示版本号后退出")
    parser.add_argument("--diagnose", metavar="REPORT.json", help="生成环境自检报告后退出")
    parser.add_argument("--debug", action="store_true", help=argparse.SUPPRESS)
    # 忽略未知参数（例如 Windows 开机启动/安装器附带的参数），避免启动失败
    args, _unknown = parser.parse_known_args(list(argv))
    return args


def _notify_existing_instance(show_settings: bool = True) -> bool:
    socket = QLocalSocket()
    socket.connectToServer(SINGLE_INSTANCE_NAME)
    if not socket.waitForConnected(260):
        return False
    try:
        socket.write(b"show-settings" if show_settings else b"ping")
        socket.flush()
        socket.waitForBytesWritten(260)
    finally:
        socket.disconnectFromServer()
    return True


_MUTEX_NAME = "Local\\SelectGo_SingleInstance_Mutex_v1" + (
    f"_{instance_suffix()}" if instance_suffix() else ""
)
_ERROR_ALREADY_EXISTS = 183


def _acquire_instance_mutex() -> tuple[int, bool]:
    """命名互斥体保证同会话只运行一个实例；返回 (句柄, 是否已存在)。"""
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.SetLastError(0)  # 清除本线程可能残留的 183，避免误判“已有实例”
        handle = kernel32.CreateMutexW(None, 0, _MUTEX_NAME)
        already = ctypes.get_last_error() == _ERROR_ALREADY_EXISTS
        return int(handle or 0), already
    except Exception:
        return 0, False


def run(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(list(sys.argv[1:] if argv is None else argv))
    if args.version:
        # 无控制台打包时 stdout 可能为 None，安全处理
        try:
            print(f"SelectGo {__version__}")
        except Exception:
            pass
        return 0
    if args.diagnose:
        from .diagnostics import write_report

        return write_report(args.diagnose)

    _set_app_user_model_id()
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication([sys.argv[0] if argv is None else "SelectGo"])
    QCoreApplication.setOrganizationName("SelectGo")
    QCoreApplication.setApplicationName("SelectGo")
    QCoreApplication.setApplicationVersion(__version__)
    QApplication.setApplicationDisplayName(APP_NAME)
    QApplication.setWindowIcon(icons.brand_icon())
    QApplication.setQuitOnLastWindowClosed(False)
    apply_app_theme(app)

    # 单实例：互斥体保证快速双击/并发启动也只会有一个常驻进程
    _mutex_handle, already_running = _acquire_instance_mutex()
    if already_running:
        # 已有实例可能刚启动、命名管道尚未就绪，短暂重试通知它弹出设置窗；
        # 若是开机自启（--silent）的重复触发，则不打扰用户。
        for _ in range(25):
            if _notify_existing_instance(not args.silent):
                break
            time.sleep(0.1)
        return 0

    store = ConfigStore()
    first_run = not store.exists
    config = store.load()

    # 开机自启：确保注册表启动项指向当前可执行文件（带 --silent 静默进托盘）。
    # 设置了 SELECTGO_CONFIG_DIR 的临时/测试环境不触碰真实注册表。
    if not os.environ.get("SELECTGO_CONFIG_DIR"):
        try:
            from .win.winutil import set_autostart

            set_autostart(bool(config.autostart), silent=True)
        except Exception:
            pass

    controller = AppController(store, config)
    controller.start()

    QLocalServer.removeServer(SINGLE_INSTANCE_NAME)
    server = QLocalServer(app)
    if server.listen(SINGLE_INSTANCE_NAME):
        controller.attach_server(server)

    app.aboutToQuit.connect(controller.shutdown)

    # 静默启动：默认只驻留系统托盘；只有显式 --settings（或再次运行程序）才打开设置窗口。
    if args.settings:
        QTimer.singleShot(80, controller.open_settings)
    elif first_run and not args.silent:
        QTimer.singleShot(700, lambda: controller.notify_startup(True))

    return app.exec()
