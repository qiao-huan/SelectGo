"""占位符保护：把“不翻译的单词”替换为占位符，并在模型返回后原样还原。

三类保护来源统一作用在**原文**上：
1. 自定义正则规则（启用 + 合法才生效）；
2. 内置智能规则：含大写字母且非句首的词、含连字符 ``-`` 的词；
3. 可编辑术语表：整词、不区分大小写，可选兼容常见词形变化。

所有命中区间合并重叠/相邻部分后按位置分配占位符：相同原词复用 ``[[K0]]``，
并避开原文已有的同名标记；还原时容忍模型常见的括号/空格/大小写变体。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Iterable

from .config import METHOD_ANNOTATE, METHOD_MASK

# 还原时允许的占位符变体：[[K0]]、[K0]、【K0】、［［K 0］］、[[k0]] 等
TOKEN_RE = re.compile(
    r"[\[【［]\s*[\[【［]?\s*K\s*(\d+)\s*[\]】］]?\s*[\]】］]",
    re.IGNORECASE,
)
# 仅用于检测原文里已有的严格标记（保留给外部/调试用）
EXISTING_TOKEN_RE = re.compile(r"\[\[\s*K\s*(\d+)\s*\]\]", re.IGNORECASE)

# 英文/数字/代码 token：支持 GPT-5.2、out-of-order、CXL-3.0、C++、C#、LLM's、TCP/IP 等
_LATIN_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_@])[A-Za-z0-9_]+(?:(?:[.\-_/+'’]+)[A-Za-z0-9_]+)*[+#]*"
)

# 句首判定用到的符号
_SENTENCE_ENDINGS = frozenset(".!?。！？…")
_INLINE_WRAPPERS = frozenset("\"'“”‘’«»「『（(【[《〈{<>*_`")
_BLOCK_PREFIX_RE = re.compile(
    r"(?:>\s*|#{1,6}\s+|[-*+•·–—]\s+|\d+[.)、]\s+|[（(]\d+[)）]\s+|[A-Za-z][.)]\s+)"
)


def token_for(index: int) -> str:
    return f"[[K{index}]]"


def regex_error_text(exc: re.error) -> str:
    """把 re.error 转成简洁的中文提示。"""
    msg = str(exc.msg or "语法错误")
    pos = f"（位置 {exc.pos}）" if exc.pos is not None else ""
    return f"正则无效：{msg}{pos}"


def compile_pattern(pattern: str) -> tuple[re.Pattern[str] | None, str | None]:
    """编译单条正则规则；空表达式返回 (None, None)。"""
    if not pattern:
        return None, None
    try:
        return re.compile(pattern), None
    except re.error as exc:
        return None, regex_error_text(exc)


@dataclass(frozen=True)
class MaskRule:
    pattern: str
    name: str = ""
    enabled: bool = True
    id: str = ""


@dataclass(frozen=True)
class MaskOptions:
    """内置智能保护规则的开关与术语表。"""

    protect_uppercase: bool = False       # 包含大写字母且非句首的词
    protect_hyphenated: bool = False      # 包含 ASCII 连字符 '-' 的词
    glossary: tuple[str, ...] = ()
    glossary_enabled: bool = True
    glossary_inflections: bool = True     # 兼容复数/过去式/-ing（tokens、LLMs、decoding…）


@dataclass(frozen=True)
class ProtectedOccurrence:
    token: str
    text: str
    start: int
    end: int
    source: str = "regex"  # regex / hyphen / uppercase / glossary，合并时用 '+' 连接


@dataclass
class RestoreResult:
    text: str
    restored: int
    expected: int
    missing: list[str] = field(default_factory=list)
    method: str = METHOD_MASK  # mask = 占位符还原；annotate = 标注法（去掉标注方括号）

    @property
    def complete(self) -> bool:
        return not self.missing and self.restored >= self.expected


@dataclass
class MaskResult:
    original: str
    masked: str
    occurrences: list[ProtectedOccurrence] = field(default_factory=list)
    token_map: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @property
    def replaced_count(self) -> int:
        return len(self.occurrences)

    @property
    def unique_terms(self) -> list[str]:
        seen: list[str] = []
        for occ in self.occurrences:
            if occ.text not in seen:
                seen.append(occ.text)
        return seen

    def restore(self, translated: str) -> RestoreResult:
        """把译文中的占位符换回原文，并统计模型丢失的占位符。"""
        if not self.occurrences:
            return RestoreResult(translated, 0, 0, [])
        found: Counter[str] = Counter()

        def _replace(match: re.Match[str]) -> str:
            idx = int(match.group(1))
            token = token_for(idx)
            if token in self.token_map:
                found[token] += 1
                return self.token_map[token]
            return match.group(0)

        restored = TOKEN_RE.sub(_replace, translated)
        expected = Counter(occ.token for occ in self.occurrences)
        missing: list[str] = []
        for token, count in expected.items():
            deficit = count - min(found[token], count)
            if deficit > 0:
                missing.extend([self.token_map[token]] * deficit)
        total_restored = sum(min(found[t], c) for t, c in expected.items())
        return RestoreResult(
            text=restored,
            restored=total_restored,
            expected=len(self.occurrences),
            missing=missing,
        )


# ====================================================================== 内置智能规则
def _strip_block_prefixes(text: str) -> str:
    current = text.lstrip()
    while True:
        stripped = _BLOCK_PREFIX_RE.sub("", current, count=1).lstrip()
        if stripped == current:
            return current
        current = stripped


def _is_sentence_initial(text: str, start: int) -> bool:
    """判断 text[start:] 处的词是否位于句首（含段首、标题/列表项首词）。

    只有“真正的句子开头”才返回 True：
    - 文本/段落/行首，或行首列表标记、标题标记、引用标记之后的首个内容词；
    - 句末标点（. ! ? 。 ！ ？ …）之后，允许中间夹着引号/括号/强调符号；
    - 换行后如果上一行以句末标点或冒号结尾，或当前行带列表/标题标记，也视为句首。
    普通折行（上一行没有结束标点）不当作句首，避免 PDF 折行漏保护专有名词。
    """
    prefix = text[:start]
    nl = prefix.rfind("\n")
    line_start = nl + 1
    line_before = prefix[line_start:]
    stripped_line = line_before.lstrip()

    # 当前行、当前词之前是否只有列表/标题/引用标记与包裹符号（没有实际内容）
    remainder = _strip_block_prefixes(stripped_line)
    has_block_marker = remainder != stripped_line
    first_on_line = all(ch.isspace() or ch in _INLINE_WRAPPERS for ch in remainder)

    if first_on_line:
        if nl < 0:
            return True
        previous_block = prefix[:line_start].rstrip()
        if not previous_block:
            return True
        previous_line = previous_block.rsplit("\n", 1)[-1].rstrip()
        if not previous_line:
            return True
        last_char = previous_line[-1]
        if last_char in _SENTENCE_ENDINGS or last_char in ":：":
            return True
        # 行首是列表项/标题：它本身就是一个新的句首
        return has_block_marker

    # 当前词不是行首内容：向左跳过空白与引号/括号/强调符号，看是否紧跟在句末标点后
    i = len(prefix) - 1
    while i >= 0 and (prefix[i].isspace() or prefix[i] in _INLINE_WRAPPERS):
        i -= 1
    if i < 0:
        return True
    return prefix[i] in _SENTENCE_ENDINGS


def _contains_ascii_upper(token: str) -> bool:
    return any("A" <= ch <= "Z" for ch in token)


def _term_variant_pattern(term: str, inflections: bool) -> str:
    escaped = re.escape(term)
    if not inflections or not re.fullmatch(r"[A-Za-z]+", term):
        return escaped
    lower = term.lower()
    if len(term) > 2 and lower.endswith("e"):
        # decode -> decode / decodes / decoded / decoding；trace -> trace / traces / traced / tracing
        stem = term[:-1]
        return rf"(?:{escaped}(?:s|d)?|{re.escape(stem)}ing)"
    if lower.endswith(("s", "x", "z", "ch", "sh")):
        # harness -> harness / harnesses / harnessed / harnessing
        return rf"{escaped}(?:es|ed|ing)?"
    # token -> token / tokens / tokened / tokening；fork -> fork / forks / forked / forking
    return rf"{escaped}(?:s|ed|ing)?"


@lru_cache(maxsize=64)
def _glossary_regex(terms: tuple[str, ...], inflections: bool) -> re.Pattern[str] | None:
    variants: list[str] = []
    seen: set[str] = set()
    for raw in sorted(terms, key=lambda item: (-len(item), item.casefold())):
        term = str(raw).strip().strip("\"'`")
        if not term:
            continue
        key = term.casefold()
        if key in seen:
            continue
        seen.add(key)
        variants.append(_term_variant_pattern(term, inflections))
    if not variants:
        return None
    # 边界只限制拉丁字母/数字/下划线：中英文紧邻（如“使用LLM推理”）也能命中
    return re.compile(
        r"(?<![A-Za-z0-9_])(?:" + "|".join(variants) + r")(?![A-Za-z0-9_])",
        re.IGNORECASE,
    )


def _append_builtin_spans(text: str, options: MaskOptions, spans: list[tuple[int, int, str]]) -> None:
    if options.protect_uppercase or options.protect_hyphenated:
        for match in _LATIN_TOKEN_RE.finditer(text):
            token = match.group(0)
            if not token:
                continue
            start, end = match.span()
            if options.protect_hyphenated and "-" in token:
                spans.append((start, end, "hyphen"))
            if (
                options.protect_uppercase
                and _contains_ascii_upper(token)
                and not _is_sentence_initial(text, start)
            ):
                spans.append((start, end, "uppercase"))

    if options.glossary_enabled and options.glossary:
        regex = _glossary_regex(tuple(options.glossary), bool(options.glossary_inflections))
        if regex is not None:
            for match in regex.finditer(text):
                start, end = match.span()
                if end > start:
                    spans.append((start, end, "glossary"))


# ====================================================================== 命中查找
def _collect_merged_spans(
    text: str,
    rules: Iterable[MaskRule],
    options: MaskOptions | None,
) -> tuple[list[list], list[str]]:
    """收集自定义正则与内置规则的全部命中，合并重叠/相邻区间；返回 (merged, errors)。"""
    raw_spans: list[tuple[int, int, str]] = []
    errors: list[str] = []
    for rule in rules:
        if not rule.enabled or not rule.pattern:
            continue
        compiled, err = compile_pattern(rule.pattern)
        if err:
            label = f"「{rule.name}」" if rule.name else "未命名规则"
            errors.append(f"{label}：{err}")
            continue
        if compiled is None:
            continue
        for match in compiled.finditer(text):
            start, end = match.span()
            if end > start:  # 忽略零长度匹配
                raw_spans.append((start, end, "regex"))

    if options is not None:
        _append_builtin_spans(text, options, raw_spans)

    if not raw_spans:
        return [], errors

    # 合并重叠或首尾相接的区间，并记录保护来源
    raw_spans.sort(key=lambda item: (item[0], item[1]))
    merged: list[list] = []  # [start, end, set_of_sources]
    for start, end, source in raw_spans:
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1][1] = end
            merged[-1][2].add(source)
        else:
            merged.append([start, end, {source}])
    return merged, errors


# ====================================================================== 主流程（屏蔽词方法）
def mask_text(
    text: str,
    rules: Iterable[MaskRule] = (),
    *,
    options: MaskOptions | None = None,
) -> MaskResult:
    """按自定义正则 + 内置智能规则屏蔽原文中的受保护词（占位符方式）。"""
    if not text:
        return MaskResult(original=text, masked=text)

    merged, errors = _collect_merged_spans(text, rules, options)
    if not merged:
        return MaskResult(original=text, masked=text, errors=errors)

    # 用与还原同样宽松的匹配检查原文，避免原文里的 [K0] / 【K0】 / [[K0]] 与占位符编号冲突
    reserved = {int(m.group(1)) for m in TOKEN_RE.finditer(text)}
    next_index = 0

    def allocate() -> int:
        nonlocal next_index
        while next_index in reserved:
            next_index += 1
        idx = next_index
        reserved.add(idx)
        next_index += 1
        return idx

    term_to_token: dict[str, str] = {}
    token_map: dict[str, str] = {}
    occurrences: list[ProtectedOccurrence] = []
    pieces: list[str] = []
    cursor = 0

    for start, end, sources in merged:
        term = text[start:end]
        token = term_to_token.get(term)
        if token is None:
            token = token_for(allocate())
            term_to_token[term] = token
            token_map[token] = term
        pieces.append(text[cursor:start])
        pieces.append(token)
        cursor = end
        occurrences.append(
            ProtectedOccurrence(
                token=token,
                text=term,
                start=start,
                end=end,
                source="+".join(sorted(sources)),
            )
        )
    pieces.append(text[cursor:])

    return MaskResult(
        original=text,
        masked="".join(pieces),
        occurrences=occurrences,
        token_map=token_map,
        errors=errors,
    )


# ====================================================================== 标注法
@dataclass
class AnnotationResult:
    """标注法结果：原文中命中的词被方括号 [] 框住，不产生占位符。

    为与 MaskResult 共用上层流程，提供同名的 ``masked`` / ``replaced_count`` /
    ``unique_terms`` / ``restore()`` 接口。
    """

    original: str
    annotated: str
    occurrences: list[ProtectedOccurrence] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def masked(self) -> str:
        return self.annotated

    @property
    def replaced_count(self) -> int:
        return len(self.occurrences)

    @property
    def unique_terms(self) -> list[str]:
        seen: list[str] = []
        for occ in self.occurrences:
            if occ.text not in seen:
                seen.append(occ.text)
        return seen

    def restore(self, translated: str) -> RestoreResult:
        """去掉标注方括号（仅限框住受保护词的对），并统计模型未保留的受保护词。"""
        if not self.occurrences:
            return RestoreResult(translated, 0, 0, [], method=METHOD_ANNOTATE)
        canonical: dict[str, str] = {}
        expected: Counter[str] = Counter()
        for occ in self.occurrences:
            key = occ.text.casefold()
            canonical.setdefault(key, occ.text)
            expected[key] += 1

        cleaned = _strip_annotation_brackets(translated or "", canonical)
        found: Counter[str] = Counter()
        for key, term in canonical.items():
            pattern = re.compile(
                r"(?<![A-Za-z0-9_])" + re.escape(term) + r"(?![A-Za-z0-9_])",
                re.IGNORECASE,
            )
            found[key] = sum(1 for _ in pattern.finditer(cleaned))

        missing: list[str] = []
        for key, count in expected.items():
            deficit = count - min(found[key], count)
            if deficit > 0:
                missing.extend([canonical[key]] * deficit)
        total_restored = sum(min(found[key], count) for key, count in expected.items())
        return RestoreResult(
            text=cleaned,
            restored=total_restored,
            expected=len(self.occurrences),
            missing=missing,
            method=METHOD_ANNOTATE,
        )


def _strip_annotation_brackets(translated: str, canonical: dict[str, str]) -> str:
    """把模型保留的 ``[LLM]`` / ``【LLM】`` 等标注括号去掉并还原为规范写法。

    只处理括号内容恰好是受保护词的情况；后面紧跟 ``(`` / ``[`` 的视为 Markdown 链接或引用，不动。
    """
    if not translated or not canonical:
        return translated
    terms = sorted(canonical.values(), key=lambda item: (-len(item), item))
    alternation = "|".join(re.escape(term) for term in terms)
    pattern = re.compile(
        r"[\[【［]\s*(" + alternation + r")\s*[\]】］](?!\(|\[)",
        re.IGNORECASE,
    )

    def _replace(match: re.Match[str]) -> str:
        return canonical.get(match.group(1).casefold(), match.group(1))

    return pattern.sub(_replace, translated)


def annotate_text(
    text: str,
    rules: Iterable[MaskRule] = (),
    *,
    options: MaskOptions | None = None,
) -> AnnotationResult:
    """标注法：给命中的受保护词套上方括号，如 ``use [out-of-order] execution``。

    已在原文中被方括号包住的命中（如 ``[LLM]``）不会重复套括号。
    """
    if not text:
        return AnnotationResult(original=text, annotated=text)
    merged, errors = _collect_merged_spans(text, rules, options)
    if not merged:
        return AnnotationResult(original=text, annotated=text, errors=errors)

    pieces: list[str] = []
    occurrences: list[ProtectedOccurrence] = []
    cursor = 0
    for start, end, sources in merged:
        term = text[start:end]
        pieces.append(text[cursor:start])
        already = start > 0 and end < len(text) and text[start - 1] == "[" and text[end] == "]"
        pieces.append(term if already else f"[{term}]")
        cursor = end
        occurrences.append(
            ProtectedOccurrence(
                token=term,
                text=term,
                start=start,
                end=end,
                source="+".join(sorted(sources)),
            )
        )
    pieces.append(text[cursor:])
    return AnnotationResult(
        original=text,
        annotated="".join(pieces),
        occurrences=occurrences,
        errors=errors,
    )


def mask_rules_from_config(rule_configs: Iterable[object]) -> list[MaskRule]:
    """把配置对象（RuleConfig）转换为 MaskRule，保持解耦。"""
    result: list[MaskRule] = []
    for rc in rule_configs:
        result.append(
            MaskRule(
                pattern=str(getattr(rc, "pattern", "") or ""),
                name=str(getattr(rc, "name", "") or ""),
                enabled=bool(getattr(rc, "enabled", True)),
                id=str(getattr(rc, "id", "") or ""),
            )
        )
    return result


def mask_options_from_config(protection: object | None) -> MaskOptions:
    """把 ProtectionConfig（或任何同名属性对象）转换为 MaskOptions。"""
    if protection is None:
        return MaskOptions()
    if isinstance(protection, MaskOptions):
        return protection
    raw_glossary = getattr(protection, "glossary", ()) or ()
    glossary = tuple(str(item).strip() for item in raw_glossary if str(item).strip())
    return MaskOptions(
        protect_uppercase=bool(getattr(protection, "uppercase_non_sentence_start", True)),
        protect_hyphenated=bool(getattr(protection, "hyphenated", True)),
        glossary=glossary,
        glossary_enabled=bool(getattr(protection, "glossary_enabled", True)),
        glossary_inflections=bool(getattr(protection, "glossary_inflections", True)),
    )
