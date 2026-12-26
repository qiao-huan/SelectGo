"""剪贴板底层工具：多格式快照/还原，以及“模拟 Ctrl+C 取词”的兜底方案。"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import time
from dataclasses import dataclass, field

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CF_TEXT = 1
CF_BITMAP = 2
CF_METAFILEPICT = 3
CF_OEMTEXT = 7
CF_DIB = 8
CF_PALETTE = 9
CF_UNICODETEXT = 13
CF_ENHMETAFILE = 14
CF_HDROP = 15
CF_LOCALE = 16

GMEM_MOVEABLE = 0x0002
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_C = 0x43

MAX_FORMAT_BYTES = 48 * 1024 * 1024
MAX_TOTAL_BYTES = 96 * 1024 * 1024

user32.OpenClipboard.argtypes = [wt.HWND]
user32.OpenClipboard.restype = wt.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wt.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wt.BOOL
user32.EnumClipboardFormats.argtypes = [wt.UINT]
user32.EnumClipboardFormats.restype = wt.UINT
user32.GetClipboardData.argtypes = [wt.UINT]
user32.GetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = [wt.UINT, ctypes.c_void_p]
user32.SetClipboardData.restype = ctypes.c_void_p
user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wt.DWORD
user32.RegisterClipboardFormatW.argtypes = [wt.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wt.UINT
user32.keybd_event.argtypes = [wt.BYTE, wt.BYTE, wt.DWORD, ctypes.c_size_t]
user32.keybd_event.restype = None

kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
kernel32.GlobalFree.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalUnlock.restype = wt.BOOL
kernel32.GlobalSize.argtypes = [ctypes.c_void_p]
kernel32.GlobalSize.restype = ctypes.c_size_t


def clipboard_sequence() -> int:
    return int(user32.GetClipboardSequenceNumber())


def _open_clipboard(retries: int = 16, delay: float = 0.003) -> bool:
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(delay)
    return False


def _is_non_global_format(fmt: int) -> bool:
    """GDI 句柄、私有格式等不适合按 HGLOBAL 原样恢复的格式。"""
    if fmt in (CF_BITMAP, CF_METAFILEPICT, CF_PALETTE, CF_ENHMETAFILE, 0xFFFF):
        return True
    if 0x0080 <= fmt <= 0x00FF:  # CF_OWNERDISPLAY / CF_DSP*
        return True
    if 0x0200 <= fmt <= 0x03FF:  # CF_PRIVATEFIRST..LAST / CF_GDIOBJFIRST..LAST
        return True
    return False


@dataclass
class ClipboardSnapshot:
    formats: list[tuple[int, bytes]] = field(default_factory=list)


def capture_clipboard() -> ClipboardSnapshot | None:
    """保存当前剪贴板上的全部 HGLOBAL 格式（文本、HTML、图片等）。"""
    if not _open_clipboard():
        return None
    saved: list[tuple[int, bytes]] = []
    total = 0
    try:
        fmt = 0
        while True:
            fmt = int(user32.EnumClipboardFormats(fmt))
            if fmt == 0:
                break
            if _is_non_global_format(fmt):
                continue
            handle = user32.GetClipboardData(fmt)
            if not handle:
                continue
            try:
                size = int(kernel32.GlobalSize(handle))
            except Exception:
                continue
            if size <= 0 or size > MAX_FORMAT_BYTES or total + size > MAX_TOTAL_BYTES:
                continue
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                continue
            try:
                data = ctypes.string_at(ptr, size)
            finally:
                kernel32.GlobalUnlock(handle)
            saved.append((fmt, data))
            total += size
        return ClipboardSnapshot(formats=saved)
    finally:
        user32.CloseClipboard()


_EXCLUDE_FORMATS = (
    "ExcludeClipboardContentFromMonitorProcessing",
    "CanIncludeInClipboardHistory",
    "CanUploadToCloudClipboard",
)


def _set_dword_format(fmt_name: str, value: int = 0) -> None:
    fmt = int(user32.RegisterClipboardFormatW(fmt_name))
    if not fmt:
        return
    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, 4)
    if not handle:
        return
    ptr = kernel32.GlobalLock(handle)
    if not ptr:
        kernel32.GlobalFree(handle)
        return
    try:
        ctypes.cast(ptr, ctypes.POINTER(wt.DWORD))[0] = value
    finally:
        kernel32.GlobalUnlock(handle)
    if not user32.SetClipboardData(fmt, handle):
        kernel32.GlobalFree(handle)


def restore_clipboard(snapshot: ClipboardSnapshot) -> bool:
    """用快照覆盖当前剪贴板；尽力恢复全部格式。"""
    if not _open_clipboard():
        return False
    try:
        user32.EmptyClipboard()
        for fmt, data in snapshot.formats:
            handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, max(1, len(data)))
            if not handle:
                continue
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                kernel32.GlobalFree(handle)
                continue
            try:
                ctypes.memmove(ptr, data, len(data))
            finally:
                kernel32.GlobalUnlock(handle)
            if not user32.SetClipboardData(fmt, handle):
                kernel32.GlobalFree(handle)
        # 还原旧内容时不再写入剪贴板历史
        for name in _EXCLUDE_FORMATS:
            _set_dword_format(name, 0)
        return True
    finally:
        user32.CloseClipboard()


def read_clipboard_text() -> str | None:
    """读取 CF_UNICODETEXT；没有文本格式时返回 None。"""
    if not _open_clipboard():
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def write_clipboard_text(text: str) -> bool:
    """安全写入纯文本（供“复制译文”使用，不残留旧格式）。"""
    if not _open_clipboard():
        return False
    try:
        data = (text + "\0").encode("utf-16-le")
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            return False
        return True
    finally:
        user32.CloseClipboard()


def _send_ctrl_c() -> None:
    user32.keybd_event(VK_CONTROL, 0, 0, 0)
    user32.keybd_event(VK_C, 0, 0, 0)
    user32.keybd_event(VK_C, 0, KEYEVENTF_KEYUP, 0)
    user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)


def extract_selection_via_clipboard(timeout: float = 0.22) -> tuple[str | None, bool]:
    """通过模拟 Ctrl+C 获取当前选中文本（兜底方案）。

    返回 (text, copied)。text 为 None 表示未捕获到文本；copied 表示剪贴板是否被目标程序改写。
    无论成功失败，只要剪贴板被改写，就恢复原有内容与格式。
    """
    snapshot = capture_clipboard()
    if snapshot is None:
        return None, False

    before = clipboard_sequence()
    copied = False
    text: str | None = None
    try:
        _send_ctrl_c()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            seq = clipboard_sequence()
            if seq != before:
                copied = True
                current = read_clipboard_text()
                if current is not None and current.strip():
                    text = current
                    break
                # 目标复制的是图片 / 文件 / 空选区：没有文本格式，不必等到超时
                time.sleep(0.006)
                current = read_clipboard_text()
                if current is not None and current.strip():
                    text = current
                break
            time.sleep(0.004)
        return text, copied
    finally:
        if copied or clipboard_sequence() != before:
            restore_clipboard(snapshot)
