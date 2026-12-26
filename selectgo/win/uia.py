"""UI Automation 取词：不触碰剪贴板、不抢焦点，是首选的“无感”取词方式。

浏览器、记事本、Office、Electron 等标准控件都支持 TextPattern.GetSelection；
失败时由 extractor 自动回退到剪贴板方案。
"""

from __future__ import annotations

import threading

_lock = threading.Lock()
_uia = None
_uia_module = None
_init_failed = False


def _get_uia():
    global _uia, _uia_module, _init_failed
    if _uia is not None:
        return _uia, _uia_module
    if _init_failed:
        return None, None
    with _lock:
        if _uia is not None:
            return _uia, _uia_module
        try:
            import comtypes
            import comtypes.client

            try:
                comtypes.CoInitialize()
            except OSError:
                # 已以其他模型初始化（例如 STA），对 UIA 调用通常仍可用
                pass
            module = comtypes.client.GetModule("UIAutomationCore.dll")
            _uia = comtypes.client.CreateObject(module.CUIAutomation, interface=module.IUIAutomation)
            _uia_module = module
            return _uia, _uia_module
        except Exception:
            _init_failed = True
            return None, None


def warm_up() -> None:
    """在主线程提前初始化 UIA，避免第一次划词时多花初始化时间。"""
    _get_uia()


def probe() -> tuple[bool, str]:
    """自检：COM/UIAutomation 是否能正常创建并读取焦点控件。"""
    uia, _module = _get_uia()
    if uia is None:
        return False, "无法加载 UIAutomationCore / comtypes"
    try:
        element = uia.GetFocusedElement()
        control_type = ""
        if element is not None:
            try:
                control_type = f"，焦点控件类型 {int(element.CurrentControlType)}"
            except Exception:
                control_type = ""
        return True, f"UI Automation 可用{control_type}"
    except Exception as exc:  # pragma: no cover - 依赖真实桌面环境
        return False, f"UI Automation 调用失败：{exc}"


def _selection_text(element, module) -> str:
    if element is None:
        return ""
    try:
        pattern = element.GetCurrentPattern(module.UIA_TextPatternId)
    except Exception:
        return ""
    if not pattern:
        return ""
    try:
        text_pattern = pattern.QueryInterface(module.IUIAutomationTextPattern)
        ranges = text_pattern.GetSelection()
        count = int(ranges.Length)
        parts: list[str] = []
        for i in range(count):
            text_range = ranges.GetElement(i)
            piece = text_range.GetText(-1)
            if piece:
                parts.append(piece)
        return "".join(parts)
    except Exception:
        return ""


def extract_selection_uia(max_parents: int = 3) -> str | None:
    """读取当前焦点控件的选中文本；不支持或失败时返回 None。"""
    uia, module = _get_uia()
    if uia is None:
        return None
    try:
        element = uia.GetFocusedElement()
    except Exception:
        return None
    text = _selection_text(element, module)
    if text:
        return text
    # 焦点可能在文档内部的某个子元素上，向上找几层
    try:
        walker = uia.ControlViewWalker
    except Exception:
        return None
    current = element
    for _ in range(max_parents):
        try:
            current = walker.GetParentElement(current)
        except Exception:
            break
        if current is None:
            break
        text = _selection_text(current, module)
        if text:
            return text
    return None
