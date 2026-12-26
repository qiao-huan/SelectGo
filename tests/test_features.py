from __future__ import annotations

from selectgo.config import AppConfig, FeatureConfig, RuleConfig, default_config
from selectgo.features import build_followup_messages, enabled_features, get_feature, prepare_request
from selectgo.masking import MaskRule


def test_translate_request_masks_and_injects_prompt() -> None:
    cfg = default_config()
    cfg.target_language = "日本語"
    cfg.features["translate"].prompt = "请翻译成{target_language}，只输出译文。"
    raw = "  OpenAI 发布了 Windows 版本。\n"
    req = prepare_request(cfg, "translate", raw)

    assert req.feature.id == "translate"
    assert req.original_text == "OpenAI 发布了 Windows 版本。"
    assert req.mask.masked == "[[K0]] 发布了 [[K1]] 版本。"
    assert req.messages[0]["role"] == "system"
    assert "请翻译成日本語，只输出译文。" in req.messages[0]["content"]
    assert "{target_language}" not in req.messages[0]["content"]
    # 即使自定义提示词里没写占位符要求，也会自动追加保护规则
    assert "[[K0]]" in req.messages[0]["content"]
    assert req.messages[1] == {"role": "user", "content": "[[K0]] 发布了 [[K1]] 版本。"}


def test_translate_without_matches_has_no_guard() -> None:
    cfg = default_config()
    cfg.target_language = "English"
    req = prepare_request(cfg, "translate", "今天天气很好。")
    assert req.mask.masked == "今天天气很好。"
    assert "占位符规则" not in req.messages[0]["content"]
    assert "English" in req.messages[0]["content"]


def test_explain_does_not_mask() -> None:
    cfg = default_config()
    raw = "OpenAI 的 Windows 版本"
    req = prepare_request(cfg, "explain", raw)
    assert req.feature.id == "explain"
    assert req.messages[1]["content"] == raw
    assert req.mask.occurrences == []


def test_blank_prompt_falls_back_to_default() -> None:
    cfg = default_config()
    cfg.features["translate"].prompt = "   "
    req = prepare_request(cfg, "translate", "hello")
    # 新默认模板带 {{selection}}，整段作为一条 user 消息发送
    assert req.inline_selection is True
    assert len(req.messages) == 1 and req.messages[0]["role"] == "user"
    content = req.messages[0]["content"]
    assert "计算机体系结构专业的翻译专家" in content
    assert "翻译成简体中文" in content
    assert "# User Input" in content and content.rstrip().endswith("hello")
    assert "{{selection}}" not in content and "{target_language}" not in content


def test_disabled_rule_not_applied() -> None:
    from selectgo.config import RuleConfig

    cfg = default_config()
    cfg.rules = [RuleConfig(id="a", name="off", pattern="OpenAI", enabled=False)]
    cfg.protection.uppercase_non_sentence_start = False  # 只保留术语表；“OpenAI”不在术语表
    req = prepare_request(cfg, "translate", "OpenAI")
    assert req.mask.masked == "OpenAI"
    assert req.messages[-1]["content"].rstrip().endswith("OpenAI")
    assert req.mask.occurrences == []


def test_enabled_features_filter_and_registry() -> None:
    cfg = default_config()
    assert [f.id for f in enabled_features(cfg)] == ["translate", "explain"]
    cfg.features["explain"].enabled = False
    assert [f.id for f in enabled_features(cfg)] == ["translate"]
    assert get_feature("translate").name == "学术翻译"
    assert get_feature("explain").name == "问一问"


def test_prepare_request_accepts_rules_from_config() -> None:
    cfg = AppConfig()
    from selectgo.config import RuleConfig

    cfg.rules = [RuleConfig(id="ver", name="version", pattern=r"\bv\d+\.\d+\b", enabled=True)]
    cfg.features["translate"] = FeatureConfig(True, "Translate to {target_language}.")
    req = prepare_request(cfg, "translate", "升级到 v2.1 版本")
    assert req.messages[1]["content"] == "升级到 [[K0]] 版本"
    assert req.mask.restore("Upgrade to [[K0]] now").text == "Upgrade to v2.1 now"


def test_default_prompt_template_and_inline_selection() -> None:
    cfg = default_config()
    assert "# Role" in cfg.features["translate"].prompt
    assert "# Rules" in cfg.features["translate"].prompt
    assert "# Output Format" in cfg.features["translate"].prompt
    assert "{{selection}}" in cfg.features["translate"].prompt
    req = prepare_request(
        cfg,
        "translate",
        "Modern processors use out-of-order execution and fine-grained scheduling on Intel platforms. "
        "LLM inference relies on token-level prefill and decode, while the host manages each guest enclave.",
    )
    assert req.inline_selection
    assert len(req.messages) == 1 and req.messages[0]["role"] == "user"
    content = req.messages[0]["content"]
    assert "Modern processors use [[K0]] execution and [[K1]] scheduling on [[K2]] platforms." in content
    assert "[[K3]] inference relies on [[K4]] [[K5]] and [[K6]], while the [[K7]] manages each [[K8]] [[K9]]." in content
    # 默认提示词自身已写占位符规则，不重复追加通用守卫
    assert "【占位符规则 · 最高优先级】" not in content
    # 原文里的 Modern 在句首，不被大写规则保护
    assert req.mask.occurrences[0].text == "out-of-order"
    assert all(o.text != "Modern" for o in req.mask.occurrences)


def test_inline_selection_supports_single_braces_and_no_rescan() -> None:
    cfg = default_config()
    cfg.protection = type(cfg.protection)()
    cfg.rules = [RuleConfig(id="gpt", name="模型", pattern="GPT-5", enabled=True)]
    cfg.features["translate"].prompt = "把 {selection} 翻译成{target_language}。保留 [[K0]] 原样。"
    req = prepare_request(cfg, "translate", "使用 GPT-5 和 {{selection}} 字面量")
    assert req.inline_selection
    # 替换只做一次：正文中的 {{selection}} 不会被二次替换；GPT-5 被屏蔽且不破坏守卫
    assert req.messages[0]["content"] == "把 使用 [[K0]] 和 {{selection}} 字面量 翻译成简体中文。保留 [[K0]] 原样。"
    assert req.mask.restore("用 [[K0]] 即可").text == "用 GPT-5 即可"


def test_custom_prompt_without_selection_slot_gets_guard_on_system_message() -> None:
    cfg = default_config()
    cfg.protection.uppercase_non_sentence_start = False
    cfg.protection.glossary_enabled = False
    cfg.rules = [RuleConfig(id="x", pattern="OpenAI", enabled=True)]
    cfg.features["translate"].prompt = "只输出译文，翻译成{target_language}。"
    req = prepare_request(cfg, "translate", "OpenAI 很强")
    assert not req.inline_selection
    assert [m["role"] for m in req.messages] == ["system", "user"]
    assert "只输出译文，翻译成简体中文。" in req.messages[0]["content"]
    assert "【占位符规则 · 最高优先级】" in req.messages[0]["content"]
    assert req.messages[1]["content"] == "[[K0]] 很强"


def test_explain_can_also_use_selection_slot() -> None:
    cfg = default_config()
    cfg.features["explain"].prompt = "请用{target_language}解释：{{selection}}"
    req = prepare_request(cfg, "explain", "TLB 是什么？")
    assert req.inline_selection
    assert req.messages == [{"role": "user", "content": "请用简体中文解释：TLB 是什么？"}]
    assert req.mask.occurrences == []


def test_default_explain_prompt_mentions_followup_capability() -> None:
    cfg = default_config()
    prompt = cfg.features["explain"].prompt
    assert "讲解" in prompt and "追问" in prompt
    assert "{target_language}" in prompt


def test_build_followup_messages_translate_keeps_context_and_history() -> None:
    cfg = default_config()
    history = [
        {"role": "user", "content": "为什么 token 没翻译？"},
        {"role": "assistant", "content": "因为它是术语表中的受保护词。"},
    ]
    messages = build_followup_messages(cfg, "translate", "原文 out-of-order", "译文 乱序", history, "能再举个例子吗？")
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    system = messages[0]["content"]
    assert "原文 out-of-order" in system
    assert "译文 乱序" in system
    assert "你的译文" in system
    assert "简体中文" in system
    assert "翻译取舍" in system
    assert messages[1] == history[0] and messages[2] == history[1]
    assert messages[-1] == {"role": "user", "content": "能再举个例子吗？"}


def test_build_followup_messages_explain_uses_prior_explanation_and_drops_bad_history() -> None:
    cfg = default_config()
    cfg.target_language = "English"
    messages = build_followup_messages(
        cfg,
        "explain",
        "TLB 是什么？",
        "TLB 是转换检测缓冲区。",
        [
            {"role": "user", "content": "q"},
            {"role": "assistant", "content": "a"},
            {"role": "system", "content": "不应出现"},
            {"role": "user", "content": "   "},
        ],
        "  example?  ",
    )
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert "先前的讲解" in messages[0]["content"]
    assert "TLB 是转换检测缓冲区" in messages[0]["content"]
    assert "English" in messages[0]["content"]
    assert messages[-1]["content"] == "example?"
    assert all(m["content"].strip() for m in messages)


def _annotate_cfg():
    cfg = default_config()
    cfg.protection.method = "annotate"
    cfg.target_language = "简体中文"
    cfg.rules = []
    return cfg


def test_annotate_mode_inline_default_prompt_uses_brackets_and_appends_guard() -> None:
    from selectgo.config import ANNOTATION_GUARD, PLACEHOLDER_GUARD
    from selectgo.masking import AnnotationResult

    cfg = _annotate_cfg()
    source = (
        "Modern processors use out-of-order execution and fine-grained scheduling on Intel platforms. "
        "LLM inference relies on token-level prefill and decode, while the host manages each guest enclave."
    )
    req = prepare_request(cfg, "translate", source)
    assert req.method == "annotate"
    assert isinstance(req.mask, AnnotationResult)
    assert req.inline_selection
    assert len(req.messages) == 1 and req.messages[0]["role"] == "user"
    content = req.messages[0]["content"]
    assert "Modern processors use [out-of-order] execution and [fine-grained] scheduling on [Intel] platforms." in content
    assert "[LLM] inference relies on [token-level] [prefill] and [decode]" in content
    assert "[[K0]]" not in content
    assert PLACEHOLDER_GUARD not in content
    assert content.endswith(ANNOTATION_GUARD)
    assert content.count(ANNOTATION_GUARD) == 1
    restored = req.mask.restore("现代处理器在 [Intel] 平台上采用 [out-of-order] 执行。")
    assert "[Intel]" not in restored.text and "Intel" in restored.text
    assert restored.method == "annotate"


def test_annotate_mode_without_hits_adds_no_guard() -> None:
    from selectgo.config import ANNOTATION_GUARD

    cfg = _annotate_cfg()
    req = prepare_request(cfg, "translate", "今天天气很好，适合散步。")
    content = req.messages[0]["content"]
    assert "今天天气很好，适合散步。" in content
    assert ANNOTATION_GUARD not in content
    assert "[[K" not in req.mask.masked


def test_annotate_mode_system_message_prompt_without_slot_and_custom_rule_not_duplicated() -> None:
    from selectgo.config import ANNOTATION_GUARD

    cfg = _annotate_cfg()
    cfg.protection.uppercase_non_sentence_start = False
    cfg.protection.hyphenated = False
    cfg.protection.glossary = ["LLM"]
    cfg.protection.glossary_enabled = True
    cfg.rules = [RuleConfig(id="x", name="品牌", pattern="OpenAI", enabled=True)]
    cfg.features["translate"].prompt = "把文本翻译成{target_language}，只输出译文。"
    req = prepare_request(cfg, "translate", "OpenAI 和 LLM 很强")
    assert not req.inline_selection
    assert [m["role"] for m in req.messages] == ["system", "user"]
    assert req.messages[0]["content"] == "把文本翻译成简体中文，只输出译文。\n\n" + ANNOTATION_GUARD
    assert req.messages[1]["content"] == "[OpenAI] 和 [LLM] 很强"

    # 提示词本身已经写明方括号规则时不再重复追加
    cfg.features["translate"].prompt = "原文中方括号内的词不翻译并去掉方括号，其余翻译成{target_language}。"
    req2 = prepare_request(cfg, "translate", "OpenAI 和 LLM 很强")
    assert ANNOTATION_GUARD not in req2.messages[0]["content"]
    assert req2.messages[0]["content"].count("方括号") == 2

    # 选区正文里出现“方括号 / 不翻译”字样不影响守卫判定（按模板判定）
    cfg.features["translate"].prompt = "请翻译：{selection}"
    req3 = prepare_request(cfg, "translate", "方括号里不翻译 OpenAI")
    assert req3.inline_selection
    assert "请翻译：方括号里不翻译 [OpenAI]\n\n" + ANNOTATION_GUARD == req3.messages[0]["content"]


def test_annotate_method_does_not_affect_explain_feature() -> None:
    from selectgo.config import ANNOTATION_GUARD

    cfg = _annotate_cfg()
    req = prepare_request(cfg, "explain", "Use LLM on Intel.")
    assert req.method == "mask"
    assert req.mask.occurrences == []
    assert req.messages[1]["content"] == "Use LLM on Intel."
    assert ANNOTATION_GUARD not in req.messages[0]["content"]
    assert "[[K" not in req.messages[1]["content"]


def test_mask_mode_never_appends_annotation_guard() -> None:
    from selectgo.config import ANNOTATION_GUARD

    cfg = default_config()
    req = prepare_request(cfg, "translate", "Modern systems run LLM on Intel.")
    assert req.method == "mask"
    assert "[[K0]]" in req.messages[0]["content"]
    assert ANNOTATION_GUARD not in req.messages[0]["content"]


def test_context_records_are_filtered_truncated_and_ordered() -> None:
    from selectgo.features import (
        CONTEXT_ITEM_MAX_CHARS,
        build_translation_context_block,
        normalize_context_records,
    )

    records = [
        {"source": "s1", "translation": "t1"},
        {"source": "  ", "translation": "bad"},
        {"source": "s2", "translation": "t2"},
        {"source": "s3", "translation": "t3"},
        {"source": "s4", "translation": "t4"},
    ]
    assert normalize_context_records(records, 0) == []
    assert [r["source"] for r in normalize_context_records(records, 2)] == ["s3", "s4"]
    assert normalize_context_records(None, 3) == []
    assert normalize_context_records(["bad", ("x",)], 3) == []
    assert normalize_context_records([("pair-s", "pair-t")], 3) == [
        {"source": "pair-s", "translation": "pair-t"}
    ]

    block = build_translation_context_block(records, 2)
    assert block.startswith("【翻译上下文 · 仅供参照】")
    assert "不要翻译、改写、复述或输出它们" in block
    assert "--- 记录 1 · 原文 ---\ns3" in block
    assert "--- 记录 1 · 译文 ---\nt3" in block
    assert "--- 记录 2 · 原文 ---\ns4" in block
    assert "s1" not in block and "记录 3" not in block

    long_text = "字" * (CONTEXT_ITEM_MAX_CHARS + 50)
    long_block = build_translation_context_block(
        [{"source": long_text, "translation": long_text}], 3
    )
    assert long_text not in long_block and "…" in long_block
    assert build_translation_context_block([], 3) == ""


def test_prepare_request_appends_context_for_translate_only() -> None:
    cfg = default_config()
    cfg.target_language = "简体中文"
    cfg.features["translate"].prompt = "请把{selection}翻译成{target_language}。"
    cfg.rules = [RuleConfig(id="brands", name="品牌", pattern="OpenAI|LLM", enabled=True)]
    history = [{"source": f"old {i} OpenAI", "translation": f"旧 {i} 接口"} for i in range(1, 5)]

    req = prepare_request(cfg, "translate", "OpenAI 发布 LLM。", context=history)
    assert req.context_used == 3
    content = req.messages[0]["content"]
    # 选区被屏蔽，上下文保持原文不参与屏蔽
    assert "请把[[K0]] 发布 [[K1]]。翻译成简体中文。" in content
    assert "old 1" not in content
    assert "old 2 OpenAI" in content and "旧 2 接口" in content
    assert "old 4 OpenAI" in content and "旧 4 接口" in content
    assert content.index("old 2") < content.index("old 3") < content.index("old 4")
    # 追加顺序：提示词 → 上下文 → 保护规则（最高优先级在末尾）
    assert content.index("发布 [[K1]]") < content.index("【翻译上下文 · 仅供参照】") < content.index("【占位符规则 · 最高优先级】")
    assert "[[K" not in content[content.index("【翻译上下文"):content.index("【占位符规则")]

    # context_count=0 关闭上下文
    cfg.context_count = 0
    off = prepare_request(cfg, "translate", "OpenAI 发布 LLM。", context=history)
    assert off.context_used == 0 and "【翻译上下文" not in off.messages[0]["content"]
    # context_count=1 只带最近 1 条
    cfg.context_count = 1
    one = prepare_request(cfg, "translate", "OpenAI 发布 LLM。", context=history)
    assert one.context_used == 1
    assert "old 4" in one.messages[0]["content"] and "old 3" not in one.messages[0]["content"]

    # 问一问：不附带上下文，也不改变原文
    cfg.context_count = 3
    explain = prepare_request(cfg, "explain", "OpenAI 发布 LLM。", context=history)
    assert explain.context_used == 0
    assert "【翻译上下文" not in explain.messages[0]["content"]
    assert explain.messages[1]["content"] == "OpenAI 发布 LLM。"


def test_prepare_request_context_in_system_message_mode() -> None:
    cfg = default_config()
    cfg.features["translate"].prompt = "只输出译文，翻译成{target_language}。"
    cfg.rules = []
    history = [{"source": "alpha", "translation": "阿尔法"}]
    req = prepare_request(cfg, "translate", "beta", context=history)
    assert not req.inline_selection and req.context_used == 1
    assert [m["role"] for m in req.messages] == ["system", "user"]
    system = req.messages[0]["content"]
    assert system.startswith("只输出译文，翻译成简体中文。")
    assert "【翻译上下文 · 仅供参照】" in system and "alpha" in system and "阿尔法" in system
    assert req.messages[1]["content"] == "beta"
    # 无上下文时不追加段落
    plain = prepare_request(cfg, "translate", "beta")
    assert plain.context_used == 0 and "【翻译上下文" not in plain.messages[0]["content"]
