"""结果展示排版：按语义自动分段 + 关键词加粗，生成安全的富文本 HTML。

该模块只负责把模型输出的纯文本变成适合 QTextBrowser 显示的 HTML，
不改变原始结果文本（复制按钮始终复制纯文本）。
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Iterable, Sequence

from .masking import _glossary_regex

# 自动识别的技术关键词：全大写缩写/型号、CamelCase、连字符术语、snake_case 标识符
_AUTO_KEYWORD_BODY = (
    r"(?<![A-Za-z0-9_])(?:"
    r"[A-Z]{2,}[A-Za-z0-9]*(?:[.\-_/+][A-Za-z0-9]+)*[+#]*"
    r"|[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+"
    r"|[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+"
    r"|[a-z][a-z0-9]*(?:_[a-z0-9]+)+"
    r")(?![A-Za-z0-9_])"
)

_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_BLANK_LINE_RE = re.compile(r"\n\s*\n+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;…])|(?<=\.)\s+(?=[A-Z0-9\"“(\[])")
_LIST_ITEM_RE = re.compile(
    r"^\s*(?:[-*•·–—]\s+|\d+[.、)）]\s+|[（(]\d+[)）]\s*|[A-Za-z][.)]\s+)"
)
_LEADING_CLOSERS_RE = re.compile(r"^[”’」』）)\]】\"']+")
_DISCOURSE_MARKERS = (
    "此外", "另外", "因此", "因而", "所以", "然而", "但是", "不过", "同时", "与此同时",
    "例如", "比如", "首先", "其次", "再次", "最后", "总之", "综上", "换句话说", "具体来说",
    "换言之", "值得注意的是", "一方面", "另一方面", "更重要的是", "在此基础上", "由此",
    "in addition", "however", "therefore", "moreover", "for example", "for instance",
    "finally", "meanwhile", "on the other hand", "in contrast", "as a result", "first",
    "second", "third", "next", "then", "also", "thus", "hence", "consequently",
)


def normalize_text(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def build_keyword_regex(
    glossary_terms: Iterable[str] = (),
    *,
    inflections: bool = True,
    auto: bool = True,
) -> re.Pattern[str] | None:
    """组合术语表与自动技术词的正则；无任何关键词来源时返回 None。"""
    terms = tuple(str(t).strip() for t in glossary_terms if str(t).strip())
    parts: list[str] = []
    if terms:
        glossary_re = _glossary_regex(terms, bool(inflections))
        if glossary_re is not None:
            parts.append(glossary_re.pattern)
    if auto:
        parts.append(_AUTO_KEYWORD_BODY)
    if not parts:
        return None
    return re.compile("(?:" + "|".join(parts) + ")")


def _render_segment(raw: str, regex: re.Pattern[str] | None, emphasize: bool) -> str:
    if not raw:
        return ""
    if regex is None or not emphasize:
        return html.escape(raw).replace("\n", "<br>")
    pieces: list[str] = []
    pos = 0
    for match in regex.finditer(raw):
        if match.end() <= match.start():
            continue
        pieces.append(html.escape(raw[pos:match.start()]))
        pieces.append(
            '<b style="color:#FFFFFF; font-weight:700;">'
            + html.escape(match.group(0))
            + "</b>"
        )
        pos = match.end()
    pieces.append(html.escape(raw[pos:]))
    return "".join(pieces).replace("\n", "<br>")


def render_inline(text: str, regex: re.Pattern[str] | None = None, *, emphasize: bool = True) -> str:
    """转义并加粗关键词；同时支持模型输出的 **Markdown 加粗**。"""
    raw = text or ""
    if not raw:
        return ""
    out: list[str] = []
    pos = 0
    for match in _MD_BOLD_RE.finditer(raw):
        out.append(_render_segment(raw[pos:match.start()], regex, emphasize))
        out.append(
            '<b style="color:#FFFFFF; font-weight:700;">'
            + html.escape(match.group(1))
            + "</b>"
        )
        pos = match.end()
    out.append(_render_segment(raw[pos:], regex, emphasize))
    return "".join(out)


def _looks_like_list(lines: Sequence[str]) -> bool:
    non_empty = [ln for ln in lines if ln.strip()]
    return bool(non_empty) and all(_LIST_ITEM_RE.match(ln) for ln in non_empty)


def _join_flow_lines(lines: Sequence[str]) -> str:
    flow = ""
    for line in lines:
        if not line:
            continue
        if flow and re.match(r"[A-Za-z0-9]", flow[-1]) and re.match(r"[A-Za-z0-9]", line[0]):
            flow += " "
        flow += line
    return flow


def _split_sentences(text: str) -> list[str]:
    raw_parts = _SENTENCE_SPLIT_RE.split(text)
    parts: list[str] = []
    for part in raw_parts:
        piece = (part or "").strip()
        if not piece:
            continue
        if parts:
            closer = _LEADING_CLOSERS_RE.match(piece)
            if closer and len(piece) > closer.end():
                parts[-1] += closer.group(0)
                piece = piece[closer.end():].strip()
        if piece:
            parts.append(piece)
    # 过短的碎片（如 “1.” “e.g.” 被误切）并回上一句
    merged: list[str] = []
    for sentence in parts:
        if merged and len(sentence) <= 3:
            merged[-1] += sentence
        else:
            merged.append(sentence)
    return merged


def _join_sentences(left: str, right: str) -> str:
    if left and right and ord(left[-1]) < 128 and ord(right[0]) < 128:
        if right[0] not in ",.;:!?)]}”’" and left[-1] not in "([{“":
            return left + " " + right
    return left + right


def _starts_new_unit(sentence: str) -> bool:
    head = sentence.lstrip().lower()
    return any(head.startswith(marker) for marker in _DISCOURSE_MARKERS)


def split_semantic_paragraphs(
    text: str,
    *,
    max_chars: int = 120,
    min_chars: int = 64,
) -> list[str]:
    """把较长的纯文本按句子边界与语义转折词切成适中长度的段落。"""
    source = normalize_text(text)
    if not source:
        return []
    max_chars = max(40, int(max_chars))
    min_chars = max(24, min(int(min_chars), max_chars - 12))
    paragraphs: list[str] = []
    for block in _BLANK_LINE_RE.split(source):
        block = block.strip("\n").strip()
        if not block:
            continue
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        if _looks_like_list(lines):
            paragraphs.extend(lines)
            continue
        flow = _join_flow_lines(lines)
        if len(flow) <= min_chars:
            paragraphs.append(flow)
            continue
        sentences = _split_sentences(flow)
        current = ""
        for sentence in sentences:
            if not current:
                current = sentence
                continue
            should_break = False
            if len(current) >= min_chars and _starts_new_unit(sentence):
                should_break = True
            elif len(current) + len(sentence) > max_chars:
                # 当前段太短时先不拆，避免孤零零的短段
                should_break = len(current) >= max(28, min_chars // 2)
            if should_break:
                paragraphs.append(current)
                current = sentence
            else:
                current = _join_sentences(current, sentence)
        if current:
            paragraphs.append(current)
    return paragraphs


def render_rich_text(
    text: str,
    *,
    keywords: Iterable[str] = (),
    inflections: bool = True,
    auto_keywords: bool = True,
    paragraphs: bool = True,
    bold_keywords: bool = True,
    max_chars: int = 120,
) -> str:
    """把纯文本渲染成带段落与关键词加粗的 HTML（用于 QTextBrowser.setHtml）。"""
    source = normalize_text(text)
    if not source:
        return ""
    regex = (
        build_keyword_regex(keywords, inflections=inflections, auto=auto_keywords)
        if bold_keywords
        else None
    )
    if paragraphs:
        parts = split_semantic_paragraphs(source, max_chars=max_chars)
    else:
        parts = [block.strip("\n").strip() for block in _BLANK_LINE_RE.split(source) if block.strip()]
    return "".join(
        '<p style="margin-top:0px; margin-bottom:10px;">' + render_inline(part, regex) + "</p>"
        for part in parts
    )

# ====================================================================== 原文/译文句级对齐辅助
@dataclass(frozen=True)
class SentenceSpan:
    """句子文本及其在所在段落中的字符区间 [start, end)。"""

    text: str
    start: int
    end: int


_SENTENCE_END_CHARS = "。！？!?；;…"
_SENTENCE_CLOSERS = "”’」』）)]】\"'"
_WORD_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[-'’_/][A-Za-z0-9]+)*|[\u4e00-\u9fff]")


def split_sentence_spans(text: str) -> list[SentenceSpan]:
    """把一段文本按句切开，并保留每句在原文本中的字符区间。

    规则与展示排版使用的分句一致：中文句末标点（。！？；… 等）后断开；
    英文句点后跟空白与下一个句首字符时断开；句末紧跟的右引号/右括号归入前一句；
    过短的碎片（如列表序号）并入前一句。
    """
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    n = len(raw)
    if not n:
        return []
    raw_spans: list[list[int]] = []
    start = 0
    i = 0
    while i < n:
        ch = raw[i]
        boundary = -1
        if ch in _SENTENCE_END_CHARS:
            j = i + 1
            while j < n and raw[j] in _SENTENCE_END_CHARS:
                j += 1
            boundary = j
        elif ch == ".":
            j = i + 1
            k = j
            while k < n and raw[k].isspace():
                k += 1
            if k >= n:
                boundary = j
            elif k > j and (raw[k].isupper() or raw[k].isdigit() or raw[k] in '"“([\''):
                boundary = j
        if boundary > 0:
            e = boundary
            while e < n and raw[e] in _SENTENCE_CLOSERS:
                e += 1
            raw_spans.append([start, e])
            start = e
            i = e
            continue
        i += 1
    if start < n:
        raw_spans.append([start, n])

    # 去掉首尾空白并丢弃空片段
    cleaned: list[list[int]] = []
    for s_, e_ in raw_spans:
        while s_ < e_ and raw[s_].isspace():
            s_ += 1
        while e_ > s_ and raw[e_ - 1].isspace():
            e_ -= 1
        if s_ < e_:
            cleaned.append([s_, e_])

    # 与 _split_sentences 一致：过短碎片并入前一句
    merged: list[list[int]] = []
    for s_, e_ in cleaned:
        if merged and (e_ - s_) <= 3:
            merged[-1][1] = e_
        else:
            merged.append([s_, e_])
    return [SentenceSpan(raw[s_:e_], s_, e_) for s_, e_ in merged]


def split_sentences(text: str) -> list[str]:
    """把整段原文按段落/列表整理后切成句子列表（用于原文栏逐句展示）。"""
    source = normalize_text(text)
    if not source:
        return []
    result: list[str] = []
    for block in _BLANK_LINE_RE.split(source):
        block = block.strip("\n").strip()
        if not block:
            continue
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        if _looks_like_list(lines):
            for line in lines:
                result.extend(span.text for span in split_sentence_spans(line))
            continue
        flow = ""
        for line in lines:
            if flow:
                if re.match(r"[A-Za-z0-9]", flow[-1]) and re.match(r"[A-Za-z0-9]", line[0]):
                    flow += " "
                elif flow[-1] in ".!?;:," and re.match(r"[A-Za-z0-9]", line[0]):
                    flow += " "
            flow += line
        result.extend(span.text for span in split_sentence_spans(flow))
    return [sentence for sentence in result if sentence]


def map_sentence_index(index: int, from_count: int, to_count: int) -> int:
    """把译文第 index 句映射到原文句子下标。

    句子数一致时一一对应；数量不一致（模型合并/拆分句子）时按句序中心比例映射，
    并夹取到合法范围。
    """
    if from_count <= 0 or to_count <= 0:
        return 0
    try:
        idx = int(index)
    except (TypeError, ValueError):
        idx = 0
    idx = max(0, min(from_count - 1, idx))
    if from_count == to_count:
        return min(to_count - 1, idx)
    ratio = (idx + 0.5) / float(from_count)
    return max(0, min(to_count - 1, int(ratio * to_count)))


def pick_word_span(sentence: str, ratio: float) -> tuple[int, int] | None:
    """按相对位置（0~1）在原文句子中选出最可能对应的单词区间。

    没有词对齐模型时，用悬浮词在译文句内的相对位置映射到原文句的对应字符位置，
    再取中心最接近该位置的原文词（英文按单词、中文按字）作为下划线目标。
    """
    text = sentence or ""
    if not text.strip():
        return None
    tokens = [m.span() for m in _WORD_TOKEN_RE.finditer(text)]
    if not tokens:
        return None
    try:
        r = float(ratio)
    except (TypeError, ValueError):
        r = 0.0
    r = max(0.0, min(1.0, r))
    target = r * max(1, len(text))
    return min(tokens, key=lambda se: abs(((se[0] + se[1]) / 2.0) - target))
