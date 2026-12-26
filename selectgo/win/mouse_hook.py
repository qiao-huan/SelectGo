"""全局鼠标监听（WH_MOUSE_LL）。

运行在独立线程的消息循环中：回调只做坐标记录与信号发射，保证极低延迟，
不会拖慢系统鼠标。Qt 信号跨线程自动排队到主线程。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time
from typing import Optional

from PySide6.QtCore import QObject, Signal

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WH_MOUSE_LL = 14
HC_ACTION = 0
WM_QUIT = 0x0012
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
WM_MOUSEWHEEL = 0x020A
WM_MOUSEHWHEEL = 0x020E
WM_XBUTTONDOWN = 0x020B
WM_USER = 0x0400
PM_NOREMOVE = 0x0000

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)


class POINT(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", POINT),
        ("mouseData", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
user32.UnhookWindowsHookEx.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.PeekMessageW.restype = wt.BOOL
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostThreadMessageW.restype = wt.BOOL
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentThreadId.restype = wt.DWORD

# 低于该位移不视为拖选（避免普通点击、轻微抖动触发）
DRAG_THRESHOLD_PX = 5
# 按下到抬起至少经历该时长才视为拖选（双击的两次点击间隔极短）
MIN_DRAG_SECONDS = 0.055
# 双击/三击检测：两次抬起间隔不超过该时长且位移不超过该距离，视为连续点击
MULTI_CLICK_SECONDS = 0.5
MULTI_CLICK_DISTANCE_PX = 5


class MouseHookListener(QObject):
    """监听全局鼠标：拖选结束、任意按下（用于点击外部收起悬浮条）。"""

    drag_finished = Signal(int, int, int, int, int)  # start_x, start_y, end_x, end_y, duration_ms
    multi_click = Signal(int, int, int)  # 双击/三击：x, y, click_count（2=双击选词，3=三击选段）
    pointer_down = Signal(int, int)  # 鼠标按键按下（左/右/中/X，不含滚轮）时的屏幕坐标
    hook_failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread: Optional[threading.Thread] = None
        self._thread_id: int = 0
        self._hook: int = 0
        self._proc_ref = HOOKPROC(self._hook_proc)
        self._lock = threading.Lock()
        self._running = False
        # 仅 hook 线程访问
        self._down: Optional[tuple[int, int, float]] = None
        self._dragging = False
        self._last_click: Optional[tuple[int, int, float, int]] = None
        self._last_error = ""

    # ------------------------------------------------------------------ 生命周期
    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, name="SelectGo-MouseHook", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 1.2) -> None:
        self._running = False
        with self._lock:
            tid = self._thread_id
        if tid:
            user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None
        self._thread_id = 0

    # ------------------------------------------------------------------ hook 线程
    def _run(self) -> None:
        self._thread_id = int(kernel32.GetCurrentThreadId())
        # 先创建线程消息队列，确保随后 PostThreadMessage(WM_QUIT) 不会丢失
        msg = wt.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, WM_USER, WM_USER, PM_NOREMOVE)

        hmod = kernel32.GetModuleHandleW(None)
        hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._proc_ref, hmod, 0)
        if not hook:
            err = ctypes.get_last_error()
            self._running = False
            self.hook_failed.emit(f"鼠标监听启动失败（错误码 {err}）")
            return
        self._hook = int(hook)

        try:
            while True:
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:  # 0 = WM_QUIT，-1 = 错误
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            try:
                user32.UnhookWindowsHookEx(self._hook)
            except Exception:
                pass
            self._hook = 0
            self._running = False

    def _hook_proc(self, n_code: int, w_param: int, l_param: int) -> int:
        try:
            if n_code == HC_ACTION:
                info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                x = int(info.pt.x)
                y = int(info.pt.y)
                if w_param == WM_LBUTTONDOWN:
                    self._down = (x, y, time.monotonic())
                    self._dragging = False
                    self.pointer_down.emit(x, y)
                elif w_param == WM_MOUSEMOVE:
                    down = self._down
                    if down is not None and not self._dragging:
                        if abs(x - down[0]) >= DRAG_THRESHOLD_PX or abs(y - down[1]) >= DRAG_THRESHOLD_PX:
                            self._dragging = True
                elif w_param == WM_LBUTTONUP:
                    down = self._down
                    was_dragging = self._dragging
                    self._down = None
                    self._dragging = False
                    if down is not None and was_dragging:
                        elapsed = time.monotonic() - down[2]
                        if elapsed >= MIN_DRAG_SECONDS:
                            # 拖选会重置连续点击计数，避免拖选后紧接的单击被误判为双击
                            self._last_click = None
                            self.drag_finished.emit(down[0], down[1], x, y, int(elapsed * 1000))
                    elif down is not None:
                        now = time.monotonic()
                        count = 1
                        last = self._last_click
                        if last is not None:
                            lx, ly, lt, lcount = last
                            if (
                                now - lt <= MULTI_CLICK_SECONDS
                                and abs(x - lx) <= MULTI_CLICK_DISTANCE_PX
                                and abs(y - ly) <= MULTI_CLICK_DISTANCE_PX
                            ):
                                count = min(3, lcount + 1)
                        self._last_click = (x, y, now, count)
                        if count >= 2:
                            self.multi_click.emit(x, y, count)
                elif w_param in (WM_RBUTTONDOWN, WM_MBUTTONDOWN, WM_XBUTTONDOWN):
                    # 仅鼠标按键按下才算“点击外部”；滚轮（WM_MOUSEWHEEL / WM_MOUSEHWHEEL）
                    # 不发射 pointer_down，避免在别处滚动页面时收起结果窗或按钮条。
                    self.pointer_down.emit(x, y)
        except Exception:
            # 钩子回调绝不能抛出异常，否则会被系统静默卸载
            pass
        return int(user32.CallNextHookEx(None, n_code, w_param, l_param))
