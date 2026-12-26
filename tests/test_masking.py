from __future__ import annotations

from selectgo.masking import (
    MaskRule,
    compile_pattern,
    mask_rules_from_config,
    mask_text,
)


def test_no_rules_returns_original() -> None:
    text = "OpenAI 发布了 GPT-5。"
    result = mask_text(text, [])
    assert result.masked == text
    assert result.occurrences == []
    restored = result.restore("OpenAI released GPT-5.")
    assert restored.text == "OpenAI released GPT-5."
    assert restored.complete


def test_simple_mask_and_restore() -> None:
    text = "OpenAI 发布了新的 Windows 版本。"
    rules = [MaskRule(pattern="OpenAI|Windows", name="brands")]
    result = mask_text(text, rules)
    assert result.masked == "[[K0]] 发布了新的 [[K1]] 版本。"
    assert [o.text for o in result.occurrences] == ["OpenAI", "Windows"]
    assert result.token_map == {"[[K0]]": "OpenAI", "[[K1]]": "Windows"}
    restored = result.restore("[[K0]] released a new [[K1]] version.")
    assert restored.text == "OpenAI released a new Windows version."
    assert restored.complete
    assert restored.restored == 2
    assert restored.expected == 2


def test_repeated_term_reuses_same_token() -> None:
    text = "DeepSeek 很强，DeepSeek 还在进化。"
    result = mask_text(text, [MaskRule("DeepSeek")])
    assert result.masked == "[[K0]] 很强，[[K0]] 还在进化。"
    assert result.replaced_count == 2
    assert len(result.unique_terms) == 1
    assert len(result.token_map) == 1
    restored = result.restore("[[K0]] is strong, and [[K0]] keeps evolving.")
    assert restored.text == "DeepSeek is strong, and DeepSeek keeps evolving."
    assert restored.complete


def test_overlapping_and_adjacent_spans_merge() -> None:
    text = "OpenAIAPI and iPhone15"
    rules = [MaskRule("OpenAI"), MaskRule("AIAPI"), MaskRule("iPhone"), MaskRule("15")]
    result = mask_text(text, rules)
    # OpenAI + AIAPI 重叠合并；iPhone + 15 相邻合并
    assert [o.text for o in result.occurrences] == ["OpenAIAPI", "iPhone15"]
    assert result.masked == "[[K0]] and [[K1]]"


def test_later_rule_does_not_corrupt_placeholder() -> None:
    # 第二条规则 \d+ 不应匹配到第一条规则生成的占位符中的数字
    text = "模型 GPT4 支持 128K 上下文"
    rules = [MaskRule(r"GPT4"), MaskRule(r"\d+")]
    result = mask_text(text, rules)
    assert result.masked == "模型 [[K0]] 支持 [[K1]]K 上下文"
    restored = result.restore("Model [[K0]] supports [[K1]]K context")
    assert restored.text == "Model GPT4 supports 128K context"
    assert restored.complete


def test_zero_length_matches_ignored() -> None:
    text = "abc"
    result = mask_text(text, [MaskRule("x*"), MaskRule("")])
    assert result.masked == text
    assert result.occurrences == []


def test_case_insensitive_and_multiline() -> None:
    text = "Line1: openai\nLine2: DEEPSEEK"
    rules = [MaskRule(r"(?i)openai|deepseek"), MaskRule(r"(?m)^Line\d+", name="lines")]
    result = mask_text(text, rules)
    assert result.masked == "[[K0]]: [[K1]]\n[[K2]]: [[K3]]"
    restored = result.restore("[[K0]]: [[K1]]\n[[K2]]: [[K3]]")
    assert restored.text == "Line1: openai\nLine2: DEEPSEEK"
    assert restored.complete


def test_adjacent_merging_across_rules() -> None:
    result = mask_text("AB12", [MaskRule("[A-Z]+"), MaskRule(r"\d+")])
    assert result.masked == "[[K0]]"
    assert result.occurrences[0].text == "AB12"


def test_existing_placeholder_in_original_does_not_collide() -> None:
    text = "原文已有 [[K0]] 和 [[K1]]，还要保护 OpenAI。"
    result = mask_text(text, [MaskRule("OpenAI")])
    # 新占位符从 K2 开始，避免覆盖原文中已有的同名标记
    assert "[[K2]]" in result.masked
    assert "[[K0]]" in result.masked and "[[K1]]" in result.masked
    restored = result.restore(result.masked.replace("[[K2]]", "[[K2]]"))
    assert restored.text == text
    assert restored.complete


def test_restore_tolerates_model_output_variants() -> None:
    text = "OpenAI 与 Windows，以及 macOS。"
    result = mask_text(text, [MaskRule("OpenAI|Windows|macOS")])
    variants = [
        "[[K0]] 与 [[K1]]，以及 [[K2]]。",
        "[K0] 与 [K1]，以及 [K2]。",
        "【K0】 与 【K1】，以及 【K2】。",
        "［［K 0］］ 与 ［［K 1］］，以及 ［［K 2］］。",
        "[[k0]] 与 <no>[[ k1 ]]</no>，以及 [【K2】]。",
    ]
    for translated in variants:
        restored = result.restore(translated)
        assert restored.complete, translated
        assert "OpenAI" in restored.text
        assert "Windows" in restored.text
        assert "macOS" in restored.text
        assert "K0" not in restored.text


def test_missing_placeholder_is_reported() -> None:
    text = "OpenAI 发布 Windows 版本，支持 macOS。"
    result = mask_text(text, [MaskRule("OpenAI|Windows|macOS")])
    restored = result.restore("[[K0]] released a [[K1]] version.")
    assert restored.text == "OpenAI released a Windows version."
    assert not restored.complete
    assert restored.missing == ["macOS"]
    assert restored.restored == 2


def test_partial_duplicate_occurrences_missing() -> None:
    text = "DeepSeek 与 DeepSeek"
    result = mask_text(text, [MaskRule("DeepSeek")])
    restored = result.restore("[[K0]] and it")
    assert restored.text == "DeepSeek and it"
    assert restored.missing == ["DeepSeek"]


def test_invalid_regex_is_reported_and_skipped() -> None:
    rules = [MaskRule("(unclosed", name="坏规则"), MaskRule("OpenAI", name="好规则")]
    result = mask_text("OpenAI (unclosed", rules)
    assert result.masked == "[[K0]] (unclosed"
    assert len(result.errors) == 1
    assert "坏规则" in result.errors[0]


def test_compile_pattern_errors() -> None:
    compiled, err = compile_pattern("OpenAI")
    assert compiled is not None and err is None
    compiled, err = compile_pattern("")
    assert compiled is None and err is None
    compiled, err = compile_pattern("[a-")
    assert compiled is None and err and "位置" in err


def test_mask_rules_from_config_adapter() -> None:
    class RC:
        id = "r1"
        name = "品牌"
        pattern = "OpenAI"
        enabled = True

    result = mask_text("OpenAI", mask_rules_from_config([RC()]))
    assert result.masked == "[[K0]]"


def test_restore_does_not_rescan_replacement_text() -> None:
    # 被保护的原文本身看起来像占位符时，不能被二次替换
    text = "A [[K9]] B"
    result = mask_text(text, [MaskRule(r"\[\[K9\]\]"), MaskRule("A"), MaskRule("B")])
    tokens = {v: k for k, v in result.token_map.items()}
    output = " ".join(tokens[t] for t in ["A", "[[K9]]", "B"])
    restored = result.restore(output)
    assert restored.text == "A [[K9]] B"
    assert restored.complete


def test_reserved_indices_include_loose_placeholder_variants() -> None:
    text = "[K0] 和 OpenAI 以及 【K1】"
    result = mask_text(text, [MaskRule("OpenAI")])
    assert result.masked == "[K0] 和 [[K2]] 以及 【K1】"
    restored = result.restore("[K0] 和 [[K2]] 以及 【K1】")
    assert restored.text == text
    assert restored.complete
    assert restored.restored == 1


# ====================================================================== 内置智能规则
from selectgo.config import DEFAULT_GLOSSARY, default_config  # noqa: E402
from selectgo.masking import MaskOptions, mask_options_from_config  # noqa: E402


def _opts(upper: bool = False, hyphen: bool = False, glossary=(), inflections: bool = True, enabled: bool = True) -> MaskOptions:
    return MaskOptions(
        protect_uppercase=upper,
        protect_hyphenated=hyphen,
        glossary=tuple(glossary),
        glossary_enabled=enabled,
        glossary_inflections=inflections,
    )


def test_uppercase_non_sentence_initial_words() -> None:
    text = (
        "Modern processors from Intel use CXL and TLB entries. "
        "Out-of-order pipelines run LLM inference."
    )
    result = mask_text(text, [], options=_opts(upper=True))
    # Modern 句首不保护；Out-of-order 位于第二句句首，也不受大写规则保护
    assert result.masked == (
        "Modern processors from [[K0]] use [[K1]] and [[K2]] entries. "
        "Out-of-order pipelines run [[K3]] inference."
    )
    assert [o.text for o in result.occurrences] == ["Intel", "CXL", "TLB", "LLM"]
    assert all(o.source == "uppercase" for o in result.occurrences)
    assert result.restore(result.masked).text == text


def test_uppercase_sentence_boundaries_and_wrapped_lines() -> None:
    text = (
        "CPUs are fast. Modern CPUs are faster.\n"
        "如图。TLB 很关键。\n"
        "普通折行\nTLB 继续上一行的内容。\n"
        "\n"
        "New paragraph begins here.\n"
        "- Fetch data from Intel\n"
        "- Decode via CXL"
    )
    result = mask_text(text, [], options=_opts(upper=True))
    # 句首 CPUs/Modern/TLB(句号后)/New/Fetch/Decode 不保护；
    # 第二句的 CPUs、普通折行后的 TLB、Intel、CXL 受保护
    assert [o.text for o in result.occurrences] == ["CPUs", "TLB", "Intel", "CXL"]
    assert result.masked.startswith("CPUs are fast. Modern [[K0]] are faster.")
    assert "如图。TLB 很关键。\n普通折行\n[[K1]] 继续上一行" in result.masked
    assert "\n\nNew paragraph begins here.\n- Fetch data from [[K2]]\n- Decode via [[K3]]" in result.masked


def test_uppercase_quotes_parentheses_and_colon_are_not_sentence_starts() -> None:
    text = 'He said "Modern CPUs" (Intel) work: TLB entries matter.'
    result = mask_text(text, [], options=_opts(upper=True))
    # 引号/括号内与冒号后的首字母大写词不是句首；引号前的 He 是句首
    assert [o.text for o in result.occurrences] == ["Modern", "CPUs", "Intel", "TLB"]


def test_hyphenated_tokens_are_protected() -> None:
    text = (
        "Use out-of-order, fine-grained and state-of-the-art methods; "
        "CXL-3.0, GPT-5.2, x86-64, 2020-2025, end-to-end. --flag and - item and --- are not words."
    )
    result = mask_text(text, [], options=_opts(hyphen=True))
    assert [o.text for o in result.occurrences] == [
        "out-of-order", "fine-grained", "state-of-the-art", "CXL-3.0",
        "GPT-5.2", "x86-64", "2020-2025", "end-to-end",
    ]
    assert result.masked == (
        "Use [[K0]], [[K1]] and [[K2]] methods; [[K3]], [[K4]], [[K5]], [[K6]], [[K7]]. "
        "--flag and - item and --- are not words."
    )
    assert all(o.source == "hyphen" for o in result.occurrences)


def test_hyphenated_sentence_initial_still_protected_by_hyphen_rule() -> None:
    text = "State-of-the-art designs use Out-of-Order execution on Intel chips."
    result = mask_text(text, [], options=_opts(upper=True, hyphen=True))
    assert [o.text for o in result.occurrences] == ["State-of-the-art", "Out-of-Order", "Intel"]
    assert result.occurrences[0].source == "hyphen"
    assert result.occurrences[1].source == "hyphen+uppercase"
    assert result.occurrences[2].source == "uppercase"


def test_default_glossary_covers_base_and_inflected_forms() -> None:
    text = (
        "LLMs decode tokens; the harness traces agentic agents with prefilled prompts. "
        "Embedding tables help each hypervisor isolate a guest enclave. "
        "FORK and HOST are case-insensitive; promptly, decoder and tokenizer are not matched."
    )
    opts = _opts(glossary=DEFAULT_GLOSSARY)
    result = mask_text(text, [], options=opts)
    assert [o.text for o in result.occurrences] == [
        "LLMs", "decode", "tokens", "harness", "traces", "agentic", "agents",
        "prefilled", "prompts", "Embedding", "hypervisor", "guest", "enclave", "FORK", "HOST",
    ]
    assert all(o.source == "glossary" for o in result.occurrences)
    for untouched in ("promptly", "decoder", "tokenizer"):
        assert untouched in result.masked
    assert result.restore(result.masked).text == text


def test_glossary_inflections_can_be_disabled() -> None:
    text = "LLMs decode tokens with prefilled prompts; LLM and decode remain."
    result = mask_text(text, [], options=_opts(glossary=DEFAULT_GLOSSARY, inflections=False))
    # 关闭词形兼容后：LLMs 不命中（整词边界），只有独立的 LLM 与 decode 命中
    assert [o.text for o in result.occurrences] == ["decode", "LLM", "decode"]
    assert "tokens" in result.masked and "prefilled" in result.masked and "prompts" in result.masked


def test_glossary_matches_next_to_chinese_without_partial_words() -> None:
    text = "使用LLM推理，通过token级prefill和decode加速；避免误伤tokenizer与myhost。"
    result = mask_text(text, [], options=_opts(glossary=DEFAULT_GLOSSARY))
    assert [o.text for o in result.occurrences] == ["LLM", "token", "prefill", "decode"]
    assert result.masked == "使用[[K0]]推理，通过[[K1]]级[[K2]]和[[K3]]加速；避免误伤tokenizer与myhost。"


def test_glossary_custom_terms_and_disable_switch() -> None:
    text = "NVIDIA Hopper uses Tensor units and NVLink."
    result = mask_text(text, [], options=_opts(glossary=["Tensor", "NVLink"], enabled=True))
    assert [o.text for o in result.occurrences] == ["Tensor", "NVLink"]
    # 关闭术语表开关后不再命中
    result2 = mask_text(text, [], options=_opts(glossary=["Tensor", "NVLink"], enabled=False))
    assert result2.occurrences == []


def test_smart_rules_merge_with_regex_and_record_sources() -> None:
    cfg = default_config()
    options = mask_options_from_config(cfg.protection)
    text = "Modern systems run LLM-based token-level work on token-level pipelines with OpenAI."
    rules = [MaskRule(pattern="OpenAI", name="品牌")]
    result = mask_text(text, rules, options=options)
    by_text = {o.text: o for o in result.occurrences}
    assert by_text["LLM-based"].source == "glossary+hyphen+uppercase"
    assert by_text["token-level"].source == "glossary+hyphen"
    token_levels = [o for o in result.occurrences if o.text == "token-level"]
    assert len(token_levels) == 2 and token_levels[0].token == token_levels[1].token
    assert by_text["OpenAI"].source == "regex+uppercase"
    assert "Modern" not in by_text
    assert result.masked.count("[[K0]]") >= 1
    assert result.restore(result.masked).text == text


def test_all_smart_rules_can_be_disabled() -> None:
    text = "Modern processors use out-of-order execution, LLM decode and Intel chips."
    opts = _opts(upper=False, hyphen=False, glossary=DEFAULT_GLOSSARY, enabled=False)
    result = mask_text(text, [], options=opts)
    assert result.occurrences == []
    assert result.masked == text


def test_code_style_uppercase_tokens_and_punctuation() -> None:
    text = "We use C++ and C# compilers; GPT-5.2: CUDA, PCIe 5.0 and DDR5 work."
    result = mask_text(text, [], options=_opts(upper=True, hyphen=True))
    assert [o.text for o in result.occurrences] == ["C++", "C#", "GPT-5.2", "CUDA", "PCIe", "DDR5"]
    assert result.masked == "We use [[K0]] and [[K1]] compilers; [[K2]]: [[K3]], [[K4]] 5.0 and [[K5]] work."


# ====================================================================== 标注法
from selectgo.masking import AnnotationResult, annotate_text  # noqa: E402


def _ann_opts(upper: bool = True, hyphen: bool = True, glossary=(), inflections: bool = True):
    return MaskOptions(
        protect_uppercase=upper,
        protect_hyphenated=hyphen,
        glossary=tuple(glossary),
        glossary_enabled=True,
        glossary_inflections=inflections,
    )


def test_annotate_wraps_protected_words_with_square_brackets() -> None:
    text = (
        "Modern processors use out-of-order execution and fine-grained scheduling on Intel platforms. "
        "LLM inference relies on token-level prefill and decode, while the host manages each guest enclave."
    )
    result = annotate_text(text, [], options=_ann_opts(glossary=DEFAULT_GLOSSARY))
    assert isinstance(result, AnnotationResult)
    assert result.annotated == (
        "Modern processors use [out-of-order] execution and [fine-grained] scheduling on [Intel] platforms. "
        "[LLM] inference relies on [token-level] [prefill] and [decode], while the [host] manages each [guest] [enclave]."
    )
    assert result.masked == result.annotated
    assert result.replaced_count == 10
    assert "[[K" not in result.annotated
    assert [o.text for o in result.occurrences][:4] == ["out-of-order", "fine-grained", "Intel", "LLM"]
    assert result.unique_terms[0] == "out-of-order"
    assert result.errors == []


def test_annotate_merges_overlaps_skips_existing_brackets_and_uses_regex() -> None:
    text = "Use [LLM] and token-level work with OpenAI; keep refs [1], arr[0] and [LLM](https://x)."
    rules = [MaskRule(pattern="OpenAI|LLM", name="品牌")]
    result = annotate_text(text, rules, options=_ann_opts(glossary=("token",)))
    # [LLM] 与 markdown 链接中的 [LLM] 已经带方括号，不重复套；引用 [1]、arr[0] 不动
    assert result.annotated == (
        "Use [LLM] and [token-level] work with [OpenAI]; keep refs [1], arr[0] and [LLM](https://x)."
    )
    assert "[[LLM]]" not in result.annotated
    assert [o.text for o in result.occurrences] == ["LLM", "token-level", "OpenAI", "LLM"]
    assert result.occurrences[1].source == "glossary+hyphen"
    assert "regex" in result.occurrences[2].source
    assert result.replaced_count == 4


def test_annotate_restore_strips_annotation_brackets_but_keeps_other_brackets() -> None:
    text = "Use Intel and LLM and out-of-order; see [1], arr[0] and [LLM](https://x)."
    result = annotate_text(text, [], options=_ann_opts(glossary=("LLM",)))
    assert result.annotated == (
        "Use [Intel] and [LLM] and [out-of-order]; see [1], arr[0] and [LLM](https://x)."
    )
    translated = (
        "使用 [Intel]、【LLM】 以及 [ out-of-order ] 协同；"
        "参见 [1]、arr[0] 与 [LLM](https://x)、以及 [中文说明]。"
    )
    restored = result.restore(translated)
    assert restored.text == (
        "使用 Intel、LLM 以及 out-of-order 协同；"
        "参见 [1]、arr[0] 与 [LLM](https://x)、以及 [中文说明]。"
    )
    # [1]、arr[0]、[中文说明] 与 Markdown 链接 [LLM](https://x) 的方括号保持原样
    assert restored.restored == 4
    assert restored.expected == 4
    assert restored.missing == []
    assert restored.complete is True
    assert restored.method == "annotate"


def test_annotate_restore_canonicalizes_case_and_reports_missing() -> None:
    text = "Use Intel and LLM and Intel again."
    result = annotate_text(text, [], options=_ann_opts(upper=True, hyphen=False, glossary=("LLM",)))
    assert result.annotated == "Use [Intel] and [LLM] and [Intel] again."
    ok = result.restore("在 [intel] 上运行 [llm]，再次提到 [INTEL]。")
    assert ok.text == "在 Intel 上运行 LLM，再次提到 Intel。"
    assert ok.complete and ok.restored == 3
    bad = result.restore("在英特尔上运行大模型，再次提到 Intel。")
    assert bad.text == "在英特尔上运行大模型，再次提到 Intel。"
    assert bad.missing == ["Intel", "LLM"]
    assert bad.restored == 1 and bad.expected == 3 and not bad.complete


def test_annotate_without_hits_or_text_returns_unchanged() -> None:
    assert annotate_text("", []).annotated == ""
    plain = "现代处理器使用乱序执行。"
    r = annotate_text(plain, [], options=_ann_opts(glossary=DEFAULT_GLOSSARY))
    assert r.annotated == plain and r.occurrences == []
    restored = r.restore("现代处理器使用乱序执行。")
    assert restored.text == "现代处理器使用乱序执行。" and restored.method == "annotate"


def test_annotate_invalid_regex_is_reported_but_builtin_still_works() -> None:
    r = annotate_text(
        "Use [Intel] with OpenAI.",
        [MaskRule(pattern="([", name="坏规则"), MaskRule(pattern="OpenAI", name="品牌")],
        options=_ann_opts(upper=True, hyphen=False),
    )
    assert r.errors and "坏规则" in r.errors[0]
    assert r.annotated == "Use [Intel] with [OpenAI]."
    assert [o.text for o in r.occurrences] == ["Intel", "OpenAI"]
