"""Windows 窗口与进程辅助：不抢焦点样式、深色标题栏、命中检测、开机自启。"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CAPTION = 0x00C00000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
GA_ROOT = 2

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.WindowFromPoint.argtypes = [wt.POINT]
user32.WindowFromPoint.restype = wt.HWND
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetForegroundWindow.restype = wt.HWND
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowRect.restype = wt.BOOL
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.MonitorFromWindow.restype = wt.HANDLE
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.c_void_p]
user32.GetMonitorInfoW.restype = wt.BOOL

kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wt.HANDLE,
    wt.DWORD,
    wt.LPWSTR,
    ctypes.POINTER(wt.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.ShowWindow.restype = wt.BOOL

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = -1

dwmapi.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long


def set_no_activate(hwnd: int) -> None:
    """让悬浮窗显示/点击都不激活，从而不打断原应用的焦点与选区。"""
    style = int(user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE))
    style |= WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)


def clear_no_activate(hwnd: int) -> None:
    """允许窗口被激活：用户点击结果窗的追问输入框时需要临时获得键盘焦点。"""
    style = int(user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE))
    style &= ~WS_EX_NOACTIVATE
    style |= WS_EX_TOPMOST | WS_EX_TOOLWINDOW
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)


def keep_topmost_no_activate(hwnd: int) -> None:
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def enable_dark_titlebar(hwnd: int) -> None:
    """Windows 10 1809+ / Windows 11 深色标题栏，并尽量把标题栏底色设为应用配色。"""
    value = ctypes.c_int(1)
    for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE（新旧版本编号不同）
        try:
            result = dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
            if result == 0:
                break
        except Exception:
            continue
    # Windows 11: DWMWA_CAPTION_COLOR = 35，COLORREF 为 0x00BBGGRR（#0E1016）
    try:
        caption = wt.DWORD(0x0016100E)
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
    except Exception:
        pass


def window_pid_at(x: int, y: int) -> int:
    """返回屏幕坐标 (x, y) 处顶层窗口所属进程 PID；无窗口返回 0。"""
    hwnd = user32.WindowFromPoint(wt.POINT(int(x), int(y)))
    if not hwnd:
        return 0
    root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(root, ctypes.byref(pid))
    return int(pid.value)


def is_own_process_at(x: int, y: int) -> bool:
    pid = window_pid_at(x, y)
    return pid != 0 and pid == os.getpid()


def is_foreground_own_process() -> bool:
    """当前前台窗口是否属于本进程（设置窗口激活时无需划词）。"""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) == os.getpid()
    except Exception:
        return False


# --------------------------------------------------------------------- 截图/录屏选区浮层识别
# 这些进程本身是截图/贴图工具：只要在前台就跳过划词取词，避免误发 Ctrl+C 打断截图选区。
SCREENSHOT_PROCESS_NAMES = {
    "snipaste.exe",
    "pixpin.exe",
    "snippingtool.exe",
    "screenclippinghost.exe",
    "fscapture.exe",
    "greenshot.exe",
    "sharex.exe",
    "hypersnap.exe",
    "winsnap.exe",
    "lightshot.exe",
    "flameshot.exe",
    "picpick.exe",
    "screenpresso.exe",
}

# 窗口类名里出现这些关键词时，结合全屏浮层特征也视为截图工具浮层
_SCREENSHOT_CLASS_HINTS = (
    "snip",
    "screenshot",
    "screencap",
    "screenclip",
    "screen cap",
    "pixpin",
    "capture",
    "sniptool",
)


# 双击/三击触发划词时排除的进程（资源管理器里双击多为打开文件/文件夹，不是选字）
CLICK_SELECTION_EXCLUDED_PROCESSES = {"explorer.exe"}


def is_click_trigger_excluded_foreground() -> bool:
    """前台是资源管理器等“双击不代表选字”的应用时，不响应双击划词。"""
    try:
        info = _foreground_window_info()
        if not info:
            return False
        return str(info.get("process", "")).lower() in CLICK_SELECTION_EXCLUDED_PROCESSES
    except Exception:
        return False


def foreground_hwnd() -> int:
    try:
        return int(user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def window_process_name(hwnd: int) -> str:
    """返回窗口所属进程的可执行文件名（小写，如 snipaste.exe）；失败返回空串。"""
    try:
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return ""
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return ""
        try:
            size = wt.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name.lower()
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        pass
    return ""


def window_class_name(hwnd: int) -> str:
    try:
        buf = ctypes.create_unicode_buffer(256)
        length = user32.GetClassNameW(hwnd, buf, 256)
        return buf.value[:length].lower() if length else ""
    except Exception:
        return ""


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """返回窗口屏幕矩形 (left, top, right, bottom)；失败返回全 0。"""
    try:
        rect = wt.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        pass
    return (0, 0, 0, 0)


def window_monitor_rect(hwnd: int) -> tuple[int, int, int, int]:
    """返回窗口所在显示器的工作区外框（完整显示器矩形）。"""
    try:
        hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        if not hmon:
            return (0, 0, 0, 0)
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        pass
    return (0, 0, 0, 0)


def _looks_like_overlay_window(hwnd: int, *, exstyle: int, style: int, rect: tuple[int, int, int, int], monitor: tuple[int, int, int, int], class_name: str) -> bool:
    if not (exstyle & WS_EX_TOPMOST and exstyle & WS_EX_LAYERED):
        return False
    if style & WS_CAPTION:
        return False
    left, top, right, bottom = rect
    if right <= left or bottom <= top:
        return False
    mleft, mtop, mright, mbottom = monitor
    if mright <= mleft or mbottom <= mtop:
        return False
    # 浮层覆盖整个显示器（允许几像素阴影/边框误差）
    covers_monitor = (
        left <= mleft + 8
        and top <= mtop + 8
        and right >= mright - 8
        and bottom >= mbottom - 8
    )
    if not covers_monitor:
        return False
    # 无边框 + 置顶 + 分层 + 铺满屏幕：截图/录屏区域选择浮层的典型特征
    return True


def _foreground_window_info() -> dict | None:
    """读取前台窗口的进程名、类名、样式与矩形（失败返回 None；便于测试替换）。"""
    try:
        hwnd = foreground_hwnd()
        if not hwnd:
            return None
        if not user32.IsWindowVisible(hwnd):
            return None
        return {
            "hwnd": hwnd,
            "process": window_process_name(hwnd),
            "class_name": window_class_name(hwnd),
            "exstyle": int(user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)),
            "style": int(user32.GetWindowLongPtrW(hwnd, GWL_STYLE)),
            "rect": window_rect(hwnd),
            "monitor": window_monitor_rect(hwnd),
        }
    except Exception:
        return None


def is_screenshot_overlay_foreground() -> bool:
    """当前前台是否为截图/录屏工具的选区浮层（Snipaste、PixPin、系统截图、QQ/微信截图等）。

    这类浮层正在等待用户框选区域：如果误把它当作用户划词，UI Automation 取不到文本后会
    回退模拟 Ctrl+C，截图工具会执行“复制并完成选区”导致选区立刻消失。检测到后整个
    划词流程直接跳过，不弹按钮条、不发 Ctrl+C、也不改写剪贴板。
    """
    try:
        info = _foreground_window_info()
        if not info:
            return False
        if str(info.get("process", "")).lower() in SCREENSHOT_PROCESS_NAMES:
            return True
        class_name = str(info.get("class_name", "")).lower()
        if any(hint in class_name for hint in _SCREENSHOT_CLASS_HINTS):
            return True
        return _looks_like_overlay_window(
            info["hwnd"],
            exstyle=info["exstyle"],
            style=info["style"],
            rect=info["rect"],
            monitor=info["monitor"],
            class_name=class_name,
        )
    except Exception:
        return False


# --------------------------------------------------------------------- 开机自启
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _launch_command(*, silent: bool = True) -> str:
    """开机启动命令：默认附带 --silent，登录后只驻留托盘、不弹任何窗口。"""
    suffix = " --silent" if silent else ""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"{suffix}'
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    interpreter = pythonw if pythonw.is_file() else python
    main_script = Path(__file__).resolve().parents[2] / "main.py"
    return f'"{interpreter}" "{main_script}"{suffix}'


def set_autostart(enabled: bool, app_id: str = "SelectGo", *, silent: bool = True) -> tuple[bool, str]:
    """写入/移除 HKCU Run 项；返回 (是否成功, 错误信息)。"""
    try:
        import winreg
    except ImportError:
        return False, "当前系统不支持注册表自启动"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, app_id, 0, winreg.REG_SZ, _launch_command(silent=silent))
            else:
                try:
                    winreg.DeleteValue(key, app_id)
                except FileNotFoundError:
                    pass
            # 清理更名前（HuaYi）遗留的开机启动项，避免旧 exe 仍在登录时自启
            if app_id == "SelectGo":
                for legacy_name in ("HuaYi",):
                    try:
                        winreg.DeleteValue(key, legacy_name)
                    except FileNotFoundError:
                        pass
        return True, ""
    except OSError as exc:
        return False, str(exc)


def get_autostart(app_id: str = "SelectGo") -> bool:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, app_id)
        return True
    except (OSError, ImportError):
        return False
