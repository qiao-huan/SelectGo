from __future__ import annotations

import ctypes
import time

import pytest

from selectgo.win import clipboard as cb


@pytest.fixture()
def preserved_clipboard():
    snapshot = cb.capture_clipboard()
    if snapshot is None:
        pytest.skip("当前会话无法访问剪贴板")
    try:
        yield snapshot
    finally:
        cb.restore_clipboard(snapshot)


def test_write_and_read_roundtrip(preserved_clipboard) -> None:
    assert cb.write_clipboard_text("你好，选即 👋")
    assert cb.read_clipboard_text() == "你好，选即 👋"


def test_capture_restore_preserves_multiple_formats(preserved_clipboard) -> None:
    assert cb.write_clipboard_text("原始内容")
    fmt = int(cb.user32.RegisterClipboardFormatW("SelectGoTestFmt"))
    assert fmt
    payload = "自定义格式".encode("utf-8") + b"\x00"
    assert cb._open_clipboard()
    handle = cb.kernel32.GlobalAlloc(cb.GMEM_MOVEABLE, len(payload))
    ptr = cb.kernel32.GlobalLock(handle)
    ctypes.memmove(ptr, payload, len(payload))
    cb.kernel32.GlobalUnlock(handle)
    assert cb.user32.SetClipboardData(fmt, handle)
    cb.user32.CloseClipboard()

    snapshot = cb.capture_clipboard()
    assert snapshot is not None
    formats = dict(snapshot.formats)
    assert cb.CF_UNICODETEXT in formats
    assert formats[fmt] == payload

    assert cb.write_clipboard_text("被覆盖")
    assert cb.read_clipboard_text() == "被覆盖"
    assert cb.restore_clipboard(snapshot)
    assert cb.read_clipboard_text() == "原始内容"

    assert cb._open_clipboard()
    try:
        handle = cb.user32.GetClipboardData(fmt)
        assert handle
        ptr = cb.kernel32.GlobalLock(handle)
        try:
            data = ctypes.string_at(ptr, cb.kernel32.GlobalSize(handle))
        finally:
            cb.kernel32.GlobalUnlock(handle)
    finally:
        cb.user32.CloseClipboard()
    assert data == payload


def test_extract_with_simulated_copy_restores_clipboard(preserved_clipboard, monkeypatch) -> None:
    assert cb.write_clipboard_text("原来的剪贴板内容")
    monkeypatch.setattr(cb, "_send_ctrl_c", lambda: cb.write_clipboard_text("被选中的文字"))
    text, copied = cb.extract_selection_via_clipboard(timeout=0.2)
    assert copied is True
    assert text == "被选中的文字"
    assert cb.read_clipboard_text() == "原来的剪贴板内容"


def test_extract_when_copy_has_no_effect(preserved_clipboard, monkeypatch) -> None:
    assert cb.write_clipboard_text("保持不变")
    monkeypatch.setattr(cb, "_send_ctrl_c", lambda: None)
    text, copied = cb.extract_selection_via_clipboard(timeout=0.06)
    assert copied is False
    assert text is None
    assert cb.read_clipboard_text() == "保持不变"


def test_extract_breaks_early_for_non_text_copy(preserved_clipboard, monkeypatch) -> None:
    assert cb.write_clipboard_text("待恢复")

    def copy_image_only() -> None:
        fmt = int(cb.user32.RegisterClipboardFormatW("SelectGoImageOnly"))
        assert cb.user32.OpenClipboard(None)
        cb.user32.EmptyClipboard()
        handle = cb.kernel32.GlobalAlloc(cb.GMEM_MOVEABLE, 4)
        ptr = cb.kernel32.GlobalLock(handle)
        ctypes.memset(ptr, 0, 4)
        cb.kernel32.GlobalUnlock(handle)
        cb.user32.SetClipboardData(fmt, handle)
        cb.user32.CloseClipboard()

    monkeypatch.setattr(cb, "_send_ctrl_c", copy_image_only)
    started = time.perf_counter()
    text, copied = cb.extract_selection_via_clipboard(timeout=0.5)
    elapsed = time.perf_counter() - started
    assert copied is True
    assert text is None
    assert elapsed < 0.25  # 远小于 0.5s 超时，说明检测到非文本后立即返回
    assert cb.read_clipboard_text() == "待恢复"
