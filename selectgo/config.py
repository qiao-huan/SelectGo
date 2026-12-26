"""应用配置：默认值、持久化与容错加载。"""

from __future__ import annotations

import copy
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

APP_VERSION = "2.1.1"

DEFAULT_TARGET_LANGUAGE = "简体中文"

# 翻译上下文：每次学术翻译附带最近 N 次成功翻译记录（最小 0 = 关闭，默认 3）
DEFAULT_CONTEXT_COUNT = 3
MAX_CONTEXT_COUNT = 20

# 划词按钮条自动淡出：划词后该时间内未点击任何功能按钮则淡出消失（0 = 不自动消失，默认 3 秒）
DEFAULT_TOOLBAR_TIMEOUT = 3
MAX_TOOLBAR_TIMEOUT = 30


def normalize_toolbar_timeout(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = DEFAULT_TOOLBAR_TIMEOUT
    return max(0, min(MAX_TOOLBAR_TIMEOUT, number))


def normalize_context_count(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = DEFAULT_CONTEXT_COUNT
    return max(0, min(MAX_CONTEXT_COUNT, number))

DEFAULT_TRANSLATE_PROMPT = """# Role
你是计算机体系结构专业的翻译专家，擅长将用户选中的文本翻译成{target_language}。

# Rules
- 翻译过程中尽量避免长难句、复合句，拆分为符合{target_language}表达习惯的短句。
- 不要有翻译腔，不要使用生僻、晦涩的词汇；专业术语按领域惯例处理。
- 忠实传达原意，不扩写、不漏译；如果原文已经是{target_language}，只需做必要的通顺润色。
- 原文中形如 [[K数字]] 的标记是受保护内容的占位符，必须原样保留在译文中，不要翻译、改写或删除。

# Output Format
1. 直接输出翻译结果，无需寒暄、解释、前缀或后缀。
2. 无需进行术语说明。
3. 保留原文的段落、换行、列表与 Markdown 等格式。

# User Input
{{selection}}"""

# v1.0.0 的内置默认翻译提示词：仅用于升级迁移（用户未改过默认值时自动换成新模板）
LEGACY_DEFAULT_TRANSLATE_PROMPT = """你是一位专业的翻译引擎。请将用户提供的文本翻译成{target_language}。
要求：
1. 只输出译文，不要解释、不要重复原文，也不要添加引号、前缀或后缀。
2. 忠实、自然、地道，保留原文的语气、格式、段落与换行。
3. 如果原文已经是{target_language}，请原样返回，不要擅自扩写。
4. 文本中的 [[K数字]] 是受保护内容的占位符，必须原样保留，不要翻译、改写或删除。"""

DEFAULT_EXPLAIN_PROMPT = """你是一位知识渊博、表达清晰的讲解者。请用{target_language}讲解用户选中的文本。
要求：
1. 先用一两句话概括核心含义，再分点解释关键概念、背景或言外之意。
2. 只输出讲解内容，不要重复原文全文，不要添加寒暄或前后缀。
3. 简洁准确；必要时举例说明，并尽量保留原文中的专有名词、代码与术语。
4. 用户之后可能继续追问，请记住上面的讲解，在后续回答中保持连贯。"""

# v1.1 及更早版本的默认“AI 解释”提示词：仅用于升级迁移
LEGACY_DEFAULT_EXPLAIN_PROMPT = """你是一位知识渊博、表达清晰的讲解者。请用{target_language}解释用户提供的文本。
要求：
1. 先用一两句话概括核心含义，再逐点解释关键概念、背景或言外之意。
2. 只输出讲解内容，不要重复原文全文，不要添加寒暄或前后缀。
3. 简洁准确；必要时举例说明，并尽量保留原文中的专有名词、代码与术语。"""

PLACEHOLDER_GUARD = (
    "【占位符规则 · 最高优先级】原文里形如 [[K0]]、[[K1]] 的标记对应无需翻译的词语。"
    "你必须在译文中逐字原样保留每个标记（包括两边的方括号），不要翻译、改写、拆分或删除它们，"
    "并保持其出现的次数与相对位置。"
)

# 标注法（annotate）开启且本次命中不翻译词时，追加到提示词中的系统规则
ANNOTATION_GUARD = (
    "【标注规则 · 最高优先级】原文中被方括号 [] 括起来的词或短语（例如 [LLM]、[out-of-order]、[prefill]）"
    "是无需翻译的术语或标识符。请在译文中原样保留方括号里的词本身（不翻译、不改写、不拆分），"
    "并把用于标注的这对括号去掉，不要把这对括号带入译文；"
    "原文中本就存在、并非用于标注的方括号（例如引用 [1]、数组 arr[0]、Markdown 链接 [文字](url)）请保持原样。"
)

# 不翻译词的实现方式
METHOD_MASK = "mask"
METHOD_ANNOTATE = "annotate"
PROTECTION_METHODS: tuple[tuple[str, str], ...] = (
    (METHOD_MASK, "屏蔽词方法"),
    (METHOD_ANNOTATE, "标注法"),
)


def normalize_protection_method(value: Any) -> str:
    text = str(value or "").strip().lower()
    return METHOD_ANNOTATE if text == METHOD_ANNOTATE else METHOD_MASK

# 常见 OpenAI 兼容服务预设：(显示名, Base URL, 默认模型)
API_PRESETS: list[tuple[str, str, str]] = [
    ("DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat"),
    ("OpenAI", "https://api.openai.com/v1", "gpt-4o-mini"),
    ("通义千问", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
    ("智谱 GLM", "https://open.bigmodel.cn/api/paas/v4", "glm-4-flash"),
    ("Kimi", "https://api.moonshot.cn/v1", "moonshot-v1-8k"),
    ("硅基流动", "https://api.siliconflow.cn/v1", "Qwen/Qwen2.5-7B-Instruct"),
    ("Ollama 本地", "http://localhost:11434/v1", "qwen2.5:7b"),
]

TARGET_LANGUAGE_PRESETS = [
    "简体中文",
    "繁體中文",
    "English",
    "日本語",
    "한국어",
    "Français",
    "Deutsch",
    "Español",
    "Русский",
]

# 默认术语表：计算机体系结构 / 大模型系统方向常见英文术语
DEFAULT_GLOSSARY: list[str] = [
    "token",
    "decode",
    "prefill",
    "fork",
    "LLM",
    "embedding",
    "agent",
    "agentic",
    "trace",
    "harness",
    "hypervisor",
    "guest",
    "host",
    "enclave",
    "prompt",
]


def parse_glossary_text(text: str) -> list[str]:
    """把逗号/空格/分号/换行分隔的术语文本解析为去重后的列表（保留首次出现的写法）。"""
    import re

    result: list[str] = []
    seen: set[str] = set()
    for piece in re.split(r"[\s,，;；、]+", str(text or "")):
        term = piece.strip().strip("\"'`")
        if not term:
            continue
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            result.append(term)
    return result


def new_rule_id() -> str:
    return uuid.uuid4().hex[:10]


@dataclass
class ApiConfig:
    base_url: str = "https://api.deepseek.com/v1"
    api_key: str = ""
    model: str = "deepseek-chat"
    timeout: int = 45

    def to_dict(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "api_key": self.api_key,
            "model": self.model,
            "timeout": self.timeout,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ApiConfig":
        d = data if isinstance(data, dict) else {}
        timeout = _as_int(d.get("timeout"), 45)
        return cls(
            base_url=str(d.get("base_url", "https://api.deepseek.com/v1") or ""),
            api_key=str(d.get("api_key", "") or ""),
            model=str(d.get("model", "deepseek-chat") or ""),
            timeout=max(5, min(180, timeout)),
        )


ROLE_TRANSLATE = "translate"
ROLE_CHAT = "chat"
# 功能角色：学术翻译 vs 问一问 / 多轮问答（两者可分别指定不同模型配置）
API_ROLES: tuple[tuple[str, str], ...] = (
    (ROLE_TRANSLATE, "学术翻译"),
    (ROLE_CHAT, "问一问 / 多轮问答"),
)


def new_api_id() -> str:
    return "api-" + uuid.uuid4().hex[:8]


@dataclass
class ApiProfile:
    """一套可复用的模型 API 配置（地址 / 密钥 / 模型 / 超时）。"""

    id: str = field(default_factory=new_api_id)
    name: str = "未命名配置"
    base_url: str = "https://api.deepseek.com/v1"
    api_key: str = ""
    model: str = "deepseek-chat"
    timeout: int = 45

    def to_api_config(self) -> ApiConfig:
        return ApiConfig(
            base_url=self.base_url,
            api_key=self.api_key,
            model=self.model,
            timeout=int(self.timeout),
        )

    @classmethod
    def from_api_config(cls, api: ApiConfig, *, name: str, id: str) -> "ApiProfile":
        return cls(
            id=id,
            name=name,
            base_url=api.base_url,
            api_key=api.api_key,
            model=api.model,
            timeout=api.timeout,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "base_url": self.base_url,
            "api_key": self.api_key,
            "model": self.model,
            "timeout": self.timeout,
        }

    @classmethod
    def from_dict(cls, data: Any, *, fallback_id: str = "") -> "ApiProfile":
        d = data if isinstance(data, dict) else {}
        timeout = max(5, min(180, _as_int(d.get("timeout"), 45)))
        return cls(
            id=str(d.get("id") or fallback_id or new_api_id()),
            name=str(d.get("name") or "").strip() or "未命名配置",
            base_url=str(d.get("base_url", "https://api.deepseek.com/v1") or ""),
            api_key=str(d.get("api_key", "") or ""),
            model=str(d.get("model", "deepseek-chat") or ""),
            timeout=timeout,
        )


def default_api_profile() -> ApiProfile:
    return ApiProfile(id="default", name="DeepSeek（默认）")


@dataclass
class DisplayConfig:
    """翻译结果的展示排版选项。"""

    paragraphs: bool = True      # 按语义自动分段
    bold_keywords: bool = True   # 关键词加粗

    def to_dict(self) -> dict[str, Any]:
        return {"paragraphs": self.paragraphs, "bold_keywords": self.bold_keywords}

    @classmethod
    def from_dict(cls, data: Any) -> "DisplayConfig":
        d = data if isinstance(data, dict) else {}
        return cls(
            paragraphs=bool(d.get("paragraphs", True)),
            bold_keywords=bool(d.get("bold_keywords", True)),
        )


@dataclass
class SelectionConfig:
    enabled: bool = True
    max_chars: int = 5000
    # 划词后按钮条自动淡出秒数：0 = 不自动消失
    toolbar_timeout: int = DEFAULT_TOOLBAR_TIMEOUT

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "max_chars": self.max_chars,
            "toolbar_timeout": normalize_toolbar_timeout(self.toolbar_timeout),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "SelectionConfig":
        d = data if isinstance(data, dict) else {}
        max_chars = _as_int(d.get("max_chars"), 5000)
        return cls(
            enabled=bool(d.get("enabled", True)),
            max_chars=max(100, min(50000, max_chars)),
            toolbar_timeout=normalize_toolbar_timeout(
                d.get("toolbar_timeout", DEFAULT_TOOLBAR_TIMEOUT)
            ),
        )


@dataclass
class ProtectionConfig:
    """不翻译词的内置智能保护规则与术语表。"""

    uppercase_non_sentence_start: bool = True
    hyphenated: bool = True
    glossary_enabled: bool = True
    glossary: list[str] = field(default_factory=lambda: list(DEFAULT_GLOSSARY))
    glossary_inflections: bool = True
    # 保护方式：mask = 屏蔽词方法（占位符）；annotate = 标注法（方括号 + 提示词规则）
    method: str = METHOD_MASK

    def to_dict(self) -> dict[str, Any]:
        return {
            "uppercase_non_sentence_start": self.uppercase_non_sentence_start,
            "hyphenated": self.hyphenated,
            "glossary_enabled": self.glossary_enabled,
            "glossary": list(self.glossary),
            "glossary_inflections": self.glossary_inflections,
            "method": normalize_protection_method(self.method),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ProtectionConfig":
        d = data if isinstance(data, dict) else {}
        if "glossary" in d:
            raw_glossary = d.get("glossary")
            if isinstance(raw_glossary, str):
                glossary = parse_glossary_text(raw_glossary)
            elif isinstance(raw_glossary, (list, tuple)):
                merged: list[str] = []
                for item in raw_glossary:
                    if isinstance(item, str):
                        merged.extend(parse_glossary_text(item))
                    elif item is not None:
                        merged.extend(parse_glossary_text(str(item)))
                glossary = parse_glossary_text(" ".join(merged))
            else:
                glossary = []
        else:
            glossary = list(DEFAULT_GLOSSARY)
        return cls(
            uppercase_non_sentence_start=bool(d.get("uppercase_non_sentence_start", True)),
            hyphenated=bool(d.get("hyphenated", True)),
            glossary_enabled=bool(d.get("glossary_enabled", True)),
            glossary=glossary,
            glossary_inflections=bool(d.get("glossary_inflections", True)),
            method=normalize_protection_method(d.get("method")),
        )


@dataclass
class FeatureConfig:
    enabled: bool = True
    prompt: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "prompt": self.prompt}

    @classmethod
    def from_dict(cls, data: Any, default_prompt: str) -> "FeatureConfig":
        d = data if isinstance(data, dict) else {}
        return cls(
            enabled=bool(d.get("enabled", True)),
            prompt=str(d.get("prompt", default_prompt) or default_prompt),
        )


@dataclass
class RuleConfig:
    id: str = field(default_factory=new_rule_id)
    name: str = ""
    pattern: str = ""
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "pattern": self.pattern,
            "enabled": self.enabled,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "RuleConfig":
        d = data if isinstance(data, dict) else {}
        return cls(
            id=str(d.get("id") or new_rule_id()),
            name=str(d.get("name", "") or ""),
            pattern=str(d.get("pattern", "") or ""),
            enabled=bool(d.get("enabled", True)),
        )


@dataclass
class AppConfig:
    api_profiles: list[ApiProfile] = field(default_factory=lambda: [default_api_profile()])
    active_api_id: str = "default"
    role_api_ids: dict[str, str] = field(
        default_factory=lambda: {ROLE_TRANSLATE: "", ROLE_CHAT: ""}
    )
    selection: SelectionConfig = field(default_factory=SelectionConfig)
    protection: ProtectionConfig = field(default_factory=ProtectionConfig)
    display: DisplayConfig = field(default_factory=DisplayConfig)
    target_language: str = DEFAULT_TARGET_LANGUAGE
    features: dict[str, FeatureConfig] = field(default_factory=dict)
    rules: list[RuleConfig] = field(default_factory=list)
    autostart: bool = True  # 默认开机静默自启动（登录后常驻托盘，不弹窗）
    auto_update: bool = True  # 默认启动后自动检查并后台下载更新
    context_count: int = DEFAULT_CONTEXT_COUNT  # 翻译上下文：附带最近 N 次翻译记录（0 = 关闭）

    def __post_init__(self) -> None:
        # 延迟导入，避免 config 与 features 之间的循环依赖
        from .features import FEATURES

        self._normalize_api_profiles()
        self.context_count = normalize_context_count(self.context_count)
        self.display = self.display if isinstance(self.display, DisplayConfig) else DisplayConfig.from_dict(self.display)
        for spec in FEATURES:
            fcfg = self.features.get(spec.id)
            if not isinstance(fcfg, FeatureConfig):
                self.features[spec.id] = FeatureConfig(True, spec.default_prompt)
                continue
            if not fcfg.prompt.strip():
                fcfg.prompt = spec.default_prompt

    def _normalize_api_profiles(self) -> None:
        profiles = [p for p in self.api_profiles if isinstance(p, ApiProfile)]
        if not profiles:
            profiles = [default_api_profile()]
        seen: set[str] = set()
        cleaned: list[ApiProfile] = []
        for profile in profiles:
            if not profile.id or profile.id in seen:
                profile.id = new_api_id()
            seen.add(profile.id)
            cleaned.append(profile)
        self.api_profiles = cleaned
        ids = {p.id for p in cleaned}
        if self.active_api_id not in ids:
            self.active_api_id = cleaned[0].id
        raw_roles = self.role_api_ids if isinstance(self.role_api_ids, dict) else {}
        roles: dict[str, str] = {}
        for key, _label in API_ROLES:
            pid = str(raw_roles.get(key) or "")
            roles[key] = pid if pid in ids else ""
        self.role_api_ids = roles

    # ------------------------------------------------------------------ 多 API 查询
    def active_profile(self) -> ApiProfile:
        for profile in self.api_profiles:
            if profile.id == self.active_api_id:
                return profile
        return self.api_profiles[0]

    def profile_by_id(self, profile_id: str) -> ApiProfile | None:
        for profile in self.api_profiles:
            if profile.id == profile_id:
                return profile
        return None

    def profile_for_role(self, role: str) -> ApiProfile:
        """某个功能角色实际使用的配置；未单独分配时跟随当前启用的配置。"""
        pid = (self.role_api_ids or {}).get(role, "")
        profile = self.profile_by_id(pid) if pid else None
        return profile or self.active_profile()

    def api_for_role(self, role: str) -> ApiConfig:
        return self.profile_for_role(role).to_api_config()

    # ------------------------------------------------------------------ 序列化
    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 2,
            "api_profiles": [p.to_dict() for p in self.api_profiles],
            "active_api_id": self.active_api_id,
            "role_api_ids": dict(self.role_api_ids),
            "selection": self.selection.to_dict(),
            "protection": self.protection.to_dict(),
            "display": self.display.to_dict(),
            "target_language": self.target_language,
            "features": {k: v.to_dict() for k, v in self.features.items()},
            "rules": [r.to_dict() for r in self.rules],
            "autostart": self.autostart,
            "auto_update": bool(self.auto_update),
            "context_count": normalize_context_count(self.context_count),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "AppConfig":
        from .features import FEATURES

        d = data if isinstance(data, dict) else {}
        version = _as_int(d.get("version"), 1)
        raw_features = d.get("features") if isinstance(d.get("features"), dict) else {}
        features: dict[str, FeatureConfig] = {}
        for spec in FEATURES:
            features[spec.id] = FeatureConfig.from_dict(
                raw_features.get(spec.id), spec.default_prompt
            )
        # 升级迁移：旧版内置默认提示词自动替换为最新模板；自定义提示词保持不动
        for feature_id, legacy in (
            ("translate", LEGACY_DEFAULT_TRANSLATE_PROMPT),
            ("explain", LEGACY_DEFAULT_EXPLAIN_PROMPT),
        ):
            fcfg = features.get(feature_id)
            if fcfg is not None and fcfg.prompt.replace("\r\n", "\n").strip() == legacy.strip():
                fcfg.prompt = (
                    DEFAULT_TRANSLATE_PROMPT if feature_id == "translate" else DEFAULT_EXPLAIN_PROMPT
                )

        # 多套 API 配置：旧配置的 "api" 字段迁移为默认配置项
        profiles: list[ApiProfile] = []
        raw_profiles = d.get("api_profiles")
        if isinstance(raw_profiles, list):
            for item in raw_profiles:
                if isinstance(item, dict):
                    profiles.append(ApiProfile.from_dict(item))
        if not profiles:
            legacy_api = ApiConfig.from_dict(d.get("api"))
            profiles = [ApiProfile.from_api_config(legacy_api, id="default", name="默认配置")]
        profile_ids = {p.id for p in profiles}
        active_api_id = str(d.get("active_api_id") or "")
        if active_api_id not in profile_ids:
            active_api_id = profiles[0].id
        raw_roles = d.get("role_api_ids") if isinstance(d.get("role_api_ids"), dict) else {}
        role_api_ids: dict[str, str] = {}
        for key, _label in API_ROLES:
            pid = str(raw_roles.get(key) or "")
            role_api_ids[key] = pid if pid in profile_ids else ""

        # v1 及更早版本的 autostart 默认是关闭；升级后默认开启开机静默自启（之后仍可手动关闭）
        autostart = bool(d.get("autostart", True)) if version >= 2 else True

        raw_rules = d.get("rules") if isinstance(d.get("rules"), list) else []
        rules = [RuleConfig.from_dict(r) for r in raw_rules if isinstance(r, dict)]
        return cls(
            api_profiles=profiles,
            active_api_id=active_api_id,
            role_api_ids=role_api_ids,
            selection=SelectionConfig.from_dict(d.get("selection")),
            protection=ProtectionConfig.from_dict(d.get("protection")),
            display=DisplayConfig.from_dict(d.get("display")),
            target_language=str(d.get("target_language") or DEFAULT_TARGET_LANGUAGE),
            features=features,
            rules=rules,
            autostart=autostart,
            auto_update=bool(d.get("auto_update", True)),
            context_count=normalize_context_count(
                d.get("context_count", DEFAULT_CONTEXT_COUNT)
            ),
        )

    def clone(self) -> "AppConfig":
        return AppConfig.from_dict(copy.deepcopy(self.to_dict()))


def default_config() -> AppConfig:
    """首次启动时的默认配置：附带可编辑/可删除的规则示例。"""
    cfg = AppConfig()
    cfg.rules = [
        RuleConfig(
            id="demo-brands",
            name="常见品牌与产品名",
            pattern="OpenAI|ChatGPT|DeepSeek|Claude|Gemini|Copilot|iPhone|Windows|macOS|Linux|Python",
            enabled=True,
        ),
        RuleConfig(
            id="demo-identifiers",
            name="snake_case 标识符（示例）",
            pattern=r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b",
            enabled=False,
        ),
    ]
    return cfg


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def default_config_dir() -> Path:
    override = os.environ.get("SELECTGO_CONFIG_DIR", "").strip()
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "SelectGo"
    return Path.home() / ".config" / "SelectGo"


def legacy_config_dir() -> Path:
    """更名前（划译 / HuaYi）的配置目录，仅用于首次升级时自动读取旧配置。"""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "HuaYi"
    return Path.home() / ".config" / "HuaYi"


class ConfigStore:
    """把配置保存为 %APPDATA%/SelectGo/config.json，写入采用原子替换。

    首次升级时若新目录还没有配置文件，会自动读取旧版 `%APPDATA%/HuaYi/config.json`，
    下次在设置中保存时再写入新目录，避免用户重新填写 API Key 与提示词。
    """

    def __init__(self, path: Path | str | None = None) -> None:
        self._explicit_path = path is not None
        self.path = Path(path) if path is not None else default_config_dir() / "config.json"

    def _source_path(self) -> Path:
        if self.path.is_file():
            return self.path
        if not self._explicit_path and not os.environ.get("SELECTGO_CONFIG_DIR", "").strip():
            legacy = legacy_config_dir() / "config.json"
            if legacy.is_file():
                return legacy
        return self.path

    @property
    def exists(self) -> bool:
        return self._source_path().is_file()

    @property
    def directory(self) -> Path:
        return self.path.parent

    def load(self) -> AppConfig:
        source = self._source_path()
        if not source.is_file():
            return default_config()
        try:
            raw = json.loads(source.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            self._quarantine_corrupt(source)
            return default_config()
        if not isinstance(raw, dict):
            self._quarantine_corrupt(source)
            return default_config()
        cfg = AppConfig.from_dict(raw)
        # 旧配置没有 rules 字段时视为“未配置规则”，而不是注入示例
        if "rules" not in raw:
            cfg.rules = []
        return cfg

    def save(self, cfg: AppConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.path)

    def _quarantine_corrupt(self, source: Path | None = None) -> None:
        try:
            target = source if source is not None else self.path
            bad = target.with_name(f"config.corrupt-{int(time.time())}.json")
            os.replace(target, bad)
        except OSError:
            pass
