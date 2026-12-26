from __future__ import annotations

from selectgo.config import DEFAULT_GLOSSARY
from selectgo.formatting import (
    build_keyword_regex,
    render_inline,
    render_rich_text,
    split_semantic_paragraphs,
)


def test_short_text_stays_single_paragraph() -> None:
    assert split_semantic_paragraphs("今天的翻译结果很短。") == ["今天的翻译结果很短。"]
    assert split_semantic_paragraphs("") == []
    assert split_semantic_paragraphs("   \n\n  ") == []


def test_long_chinese_text_splits_on_topic_markers() -> None:
    text = (
        "现代处理器采用 out-of-order 执行与 fine-grained 调度，通过乱序发射和寄存器重命名提升指令级并行度。"
        "此外，LLM 推理依赖 token 级 prefill 与 decode 阶段，在长上下文场景下 KV Cache 的容量与带宽成为主要瓶颈。"
        "与此同时，Hypervisor 需要为每个 guest enclave 维护独立的地址空间，并在 host 侧完成调度与隔离。"
        "因此，CXL-3.0 互连与 RISC-V 架构的协同设计变得尤为重要。"
    )
    paragraphs = split_semantic_paragraphs(text)
    assert len(paragraphs) == 3
    assert paragraphs[0].endswith("指令级并行度。")
    assert paragraphs[1].startswith("此外，LLM 推理")
    assert paragraphs[2].startswith("与此同时，Hypervisor")
    assert "".join(paragraphs) == text


def test_long_text_without_markers_splits_near_max_chars() -> None:
    sentence = "这是一段没有任何转折词但长度明显超过阈值的说明文字，用来验证按长度切分段落的行为。"
    text = sentence * 4
    paragraphs = split_semantic_paragraphs(text, max_chars=100, min_chars=64)
    assert len(paragraphs) >= 2
    for para in paragraphs:
        assert len(para) <= 100 + len(sentence) * 2  # 最多一个超长单句的余量
    assert "".join(paragraphs) == text


def test_english_sentences_keep_spaces_and_layout_breaks() -> None:
    text = (
        "The quick brown fox jumps over the lazy dog. This is a second sentence that talks about OpenAI and GPT-5.2. "
        "However, the third sentence explains why fine-grained scheduling matters and keeps going for a while."
    )
    paragraphs = split_semantic_paragraphs(text)
    assert paragraphs[0].startswith("The quick brown fox jumps over the lazy dog. This")
    assert paragraphs[1].startswith("However, the third sentence")
    assert "dog.This" not in paragraphs[0]

    blocks = split_semantic_paragraphs("第一段第一句。\n第一段第二句。\n\n第二段。")
    assert blocks == ["第一段第一句。第一段第二句。", "第二段。"]


def test_list_items_are_kept_as_separate_blocks() -> None:
    items = split_semantic_paragraphs("- 使用 LLM 推理\n- 关注 token 开销\n- 保留原文术语")
    assert items == ["- 使用 LLM 推理", "- 关注 token 开销", "- 保留原文术语"]


def test_render_inline_escapes_html_and_highlights_terms() -> None:
    html = render_inline("<script>alert(1)</script> & **重点** 与 LLM", build_keyword_regex(DEFAULT_GLOSSARY))
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp;" in html
    assert "<script>" not in html
    assert '<b style="color:#FFFFFF; font-weight:700;">重点</b>' in html
    assert '<b style="color:#FFFFFF; font-weight:700;">LLM</b>' in html


def test_keyword_regex_handles_inflections_and_technical_tokens() -> None:
    regex = build_keyword_regex(DEFAULT_GLOSSARY, inflections=True)
    found = [m.group(0) for m in regex.finditer("LLMs decode tokens; fine-grained CXL-3.0 GPT-5.2 OpenAI RISC-V using chat_completion()")]
    for expected in ("LLMs", "decode", "tokens", "fine-grained", "CXL-3.0", "GPT-5.2", "OpenAI", "RISC-V", "chat_completion"):
        assert expected in found, expected
    # 关闭词形兼容后只匹配原形
    plain = build_keyword_regex(DEFAULT_GLOSSARY, inflections=False, auto=False)
    found_plain = [m.group(0) for m in plain.finditer("LLMs tokens decode")]
    assert "decode" in found_plain and "LLMs" not in found_plain and "tokens" not in found_plain
    assert build_keyword_regex((), auto=False) is None
    assert build_keyword_regex(("token",), auto=False) is not None


def test_render_rich_text_paragraphs_and_bold_toggles() -> None:
    text = (
        "现代处理器采用 out-of-order 执行与 fine-grained 调度，通过乱序发射和寄存器重命名提升指令级并行度。"
        "此外，LLM 推理依赖 token 级 prefill 与 decode 阶段，在长上下文场景下 KV Cache 的容量与带宽成为主要瓶颈。"
        "与此同时，Hypervisor 需要为每个 guest enclave 维护独立的地址空间，并在 host 侧完成调度与隔离。"
    )
    rich = render_rich_text(text, keywords=DEFAULT_GLOSSARY, paragraphs=True, bold_keywords=True)
    assert rich.count("<p ") == 3
    assert '<b style="color:#FFFFFF; font-weight:700;">LLM</b>' in rich
    assert '<b style="color:#FFFFFF; font-weight:700;">out-of-order</b>' in rich

    no_bold = render_rich_text(text, keywords=DEFAULT_GLOSSARY, paragraphs=True, bold_keywords=False)
    assert "<b " not in no_bold
    assert "out-of-order" in no_bold

    no_para = render_rich_text(
        "第一段第一行。\n第一段第二行。\n\n第二段 LLM。", keywords=DEFAULT_GLOSSARY, paragraphs=False, bold_keywords=True
    )
    assert no_para.count("<p ") == 2
    assert "<br>" in no_para
    assert '<b style="color:#FFFFFF; font-weight:700;">LLM</b>' in no_para

    assert render_rich_text("") == ""
    assert render_rich_text("纯文本。", keywords=(), bold_keywords=True).startswith("<p ")


# --------------------------------------------------------------------- 原文/译文句级对齐辅助
def test_split_sentences_spans_and_alignment_helpers() -> None:
    from selectgo.formatting import (
        map_sentence_index,
        pick_word_span,
        split_sentence_spans,
        split_sentences,
    )

    source = (
        "Modern processors use out-of-order execution. "
        "They rely on branch prediction! "
        "这是第二句。"
    )
    spans = split_sentence_spans(source)
    assert [sp.text for sp in spans] == [
        "Modern processors use out-of-order execution.",
        "They rely on branch prediction!",
        "这是第二句。",
    ]
    for sp in spans:
        assert source[sp.start:sp.end] == sp.text

    # 多段落/多行原文按块整理后再分句
    assert split_sentences("第一句。第二句！") == ["第一句。", "第二句！"]
    assert split_sentences("First line.\nSecond line?\n\nThird block.") == [
        "First line.",
        "Second line?",
        "Third block.",
    ]
    assert split_sentences("") == []
    assert split_sentence_spans("") == []

    # 句序映射：数量一致一一对应；不一致按中心比例映射并夹取
    assert map_sentence_index(0, 2, 2) == 0
    assert map_sentence_index(1, 2, 2) == 1
    assert map_sentence_index(0, 3, 2) == 0
    assert map_sentence_index(1, 3, 2) == 1
    assert map_sentence_index(2, 3, 2) == 1
    assert map_sentence_index(99, 3, 2) == 1
    assert map_sentence_index(0, 0, 3) == 0
    assert map_sentence_index(0, 3, 0) == 0

    # 悬浮位置比例映射到原文单词：0.625 对应 out-of-order
    sentence = spans[0].text
    assert pick_word_span(sentence, (7 + 0.5) / 12) == (22, 34)
    assert sentence[22:34] == "out-of-order"
    assert pick_word_span("", 0.5) is None
    assert pick_word_span("。。。", 0.5) is None
