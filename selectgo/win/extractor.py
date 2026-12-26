"""划词文本提取：优先 UI Automation，失败时回退到剪贴板复制。"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .clipboard import extract_selection_via_clipboard
from .uia import extract_selection_uia


@dataclass
class ExtractResult:
    text: str
    method: str  # "uia" | "clipboard" | "none"
    elapsed_ms: int


def normalize_text(text: str) -> str:
    return (
        text.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\x00", "")
        .replace("\u2028", "\n")
        .replace("\u2029", "\n")
        .strip()
    )


class SelectionExtractor:
    def __init__(self, prefer_uia: bool = True) -> None:
        self.prefer_uia = prefer_uia

    def extract(self) -> ExtractResult:
        started = time.perf_counter()
        if self.prefer_uia:
            try:
                raw = extract_selection_uia()
            except Exception:
                raw = None
            text = normalize_text(raw or "")
            if text:
                return ExtractResult(text, "uia", int((time.perf_counter() - started) * 1000))

        try:
            raw, _copied = extract_selection_via_clipboard()
        except Exception:
            raw = None
        text = normalize_text(raw or "")
        elapsed = int((time.perf_counter() - started) * 1000)
        if text:
            return ExtractResult(text, "clipboard", elapsed)
        return ExtractResult("", "none", elapsed)
