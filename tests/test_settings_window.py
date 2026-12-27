from __future__ import annotations

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QLineEdit

from selectgo.config import (
    DEFAULT_GLOSSARY,
    DEFAULT_TRANSLATE_PROMPT,
    ROLE_CHAT,
    ROLE_TRANSLATE,
    ApiConfig,
    ApiProfile,
    ConfigStore,
    DisplayConfig,
    ProtectionConfig,
    RuleConfig,
    default_config,
)
from selectgo.features import FEATURES
from selectgo.ui.settings_window import PAGE_API, PAGE_GENERAL, PAGE_RULES, SettingsWindow
from selectgo.ui.theme import apply_app_theme


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(["SelectGo-Tests"])
    app.setQuitOnLastWindowClosed(False)
    apply_app_theme(app)
    yield app


def pump(ms: int = 30) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


@pytest.fixture()
def win(qapp, tmp_path):
    store = ConfigStore(tmp_path / "config.json")
    cfg = default_config()
    store.save(cfg)
    w = SettingsWindow(store, cfg)
    w.saved_events = []
    w.config_saved.connect(lambda c: w.saved_events.append(c))
    yield w
    try:
        w._dirty = False
        w.close()
    except Exception:
        pass


def _type_api(w: SettingsWindow, url: str, key: str, model: str) -> None:
    w._url_edit.setText(url)
    w._on_api_field_edited()
    w._key_edit.setText(key)
    w._on_api_field_edited()
    w._model_edit.setText(model)
    w._on_api_field_edited()


def test_initial_state_reflects_config(win) -> None:
    assert win.windowTitle() == "选即 · 设置"
    assert win._url_edit.text() == "https://api.deepseek.com/v1"
    assert win._preset_combo.currentText() == "DeepSeek"
    assert win._max_chars_spin.value() == 5000
    assert win._timeout_spin.value() == 45
    assert win._prompts["translate"].toPlainText() == DEFAULT_TRANSLATE_PROMPT
    assert win._target_combo.currentText() == "简体中文"
    assert len(win._rule_rows) == 2
    assert not win._dirty
    assert not win._discard_btn.isEnabled()
    # 预览已按默认内置规则屏蔽（大写词/连字符/术语表）
    preview = win._preview_edit.toPlainText()
    assert "Modern processors use [[K0]] execution and [[K1]] scheduling on [[K2]] platforms." in preview
    assert "[[K3]] inference relies on [[K4]] [[K5]] and [[K6]], while the [[K7]] manages each [[K8]] [[K9]]." in preview
    assert "Modern" in preview  # 句首普通大写词不保护
    assert "命中 10 处" in win._preview_caption.text()
    assert "内置规则 10 处" in win._preview_caption.text()
    assert "自定义正则 0 处" in win._preview_caption.text()
    # 内置保护规则默认开启，术语表包含给定的 15 个词
    assert win._smart_upper_switch.isChecked()
    assert win._smart_hyphen_switch.isChecked()
    assert win._glossary_switch.isChecked()
    assert win._glossary_inflect_switch.isChecked()
    assert win._glossary_edit.toPlainText() == ", ".join(DEFAULT_GLOSSARY)
    assert win._glossary_count.text() == "15 个词"
    assert "# Role" in win._prompts["translate"].toPlainText()
    assert "{{selection}}" in win._prompts["translate"].toPlainText()


def test_save_valid_settings_persists_and_emits(win) -> None:
    _type_api(win, "http://127.0.0.1:11434/v1", "sk-demo-key", "demo-model")
    win._target_combo.setCurrentText("English")
    win._prompts["translate"].setPlainText("Translate into {target_language}, elegantly.")
    win._prompts["explain"].setPlainText("Explain in {target_language} briefly.")
    win._selection_switch.setChecked(True)
    win._max_chars_spin.setValue(8000)
    win._timeout_spin.setValue(60)
    win._feature_switches["explain"].setChecked(False)
    win._go_page(PAGE_RULES)
    win._add_rule()
    rid = win._rules[-1].id
    win._on_rule_name(rid, "版本号")
    win._on_rule_pattern(rid, r"v\d+\.\d+")
    win._sample_edit.setText("升级到 v2.1，使用 OpenAI 与 Windows。")
    assert "[[K0]]" in win._preview_edit.toPlainText() or "v2.1" not in win._preview_edit.toPlainText()
    assert "v2.1" not in win._preview_edit.toPlainText()

    assert win._dirty
    assert win._discard_btn.isEnabled()
    assert win._save() is True
    assert not win._dirty
    assert win.windowTitle() == "选即 · 设置"
    assert "已保存并生效" in win._footer_status.text()
    assert len(win.saved_events) == 1

    loaded = win._store.load()
    active = loaded.active_profile()
    assert active.base_url == "http://127.0.0.1:11434/v1"
    assert active.api_key == "sk-demo-key"
    assert active.model == "demo-model"
    assert active.timeout == 60
    assert loaded.active_api_id == "default"
    assert loaded.role_api_ids == {ROLE_TRANSLATE: "", ROLE_CHAT: ""}
    assert loaded.target_language == "English"
    assert loaded.selection.max_chars == 8000
    assert loaded.features["translate"].prompt == "Translate into {target_language}, elegantly."
    assert loaded.features["explain"].enabled is False
    assert loaded.features["explain"].prompt == "Explain in {target_language} briefly."
    assert [r.pattern for r in loaded.rules][-1] == r"v\d+\.\d+"
    assert loaded.rules[-1].name == "版本号"
    assert loaded.protection == default_config().protection
    assert loaded.autostart is True  # 默认开启开机静默自启


def test_invalid_regex_blocks_save_and_marks_row(win) -> None:
    _type_api(win, "http://127.0.0.1:11434/v1", "sk-demo", "demo")
    win._go_page(PAGE_RULES)
    win._add_rule()
    rid = win._rules[-1].id
    win._on_rule_name(rid, "坏规则")
    win._on_rule_pattern(rid, "(unclosed")
    pump(20)
    row = win._rule_rows[rid]
    assert bool(row["row"].property("invalid")) is True
    assert bool(row["pattern"].property("invalid")) is True
    assert "正则无效" in row["status"].text()
    assert "有自定义规则未生效" in win._preview_caption.text()

    before = win._store.path.read_text(encoding="utf-8")
    win._go_page(PAGE_GENERAL)
    assert win._save() is False
    assert win._stack.currentIndex() == PAGE_RULES
    assert "正则无效" in win._footer_status.text()
    assert "坏规则" in win._footer_status.text()
    assert win._store.path.read_text(encoding="utf-8") == before  # 未写入
    assert len(win.saved_events) == 0

    # 修正后即可保存
    win._on_rule_pattern(rid, r"GPT-\d+")
    assert bool(row["row"].property("invalid")) is False
    assert win._save() is True
    assert win._store.load().rules[-1].pattern == r"GPT-\d+"


def test_invalid_disabled_rule_does_not_block_save(win) -> None:
    _type_api(win, "http://127.0.0.1:11434/v1", "sk-demo", "demo")
    win._go_page(PAGE_RULES)
    win._add_rule()
    rid = win._rules[-1].id
    win._on_rule_pattern(rid, "(bad")
    win._on_rule_enabled(rid, False)
    pump(20)
    assert bool(win._rule_rows[rid]["row"].property("invalid")) is False
    assert "已停用" in win._rule_rows[rid]["status"].text()
    assert win._save() is True


def test_at_least_one_feature_must_be_enabled(win) -> None:
    win._feature_switches["translate"].setChecked(False)
    win._feature_switches["explain"].setChecked(False)
    win._go_page(PAGE_RULES)
    assert win._save() is False
    assert win._stack.currentIndex() == PAGE_GENERAL
    assert "至少启用一个功能" in win._footer_status.text()
    assert len(win.saved_events) == 0

    win._feature_switches["translate"].setChecked(True)
    assert win._save() is True


def test_invalid_api_url_blocks_save(win) -> None:
    _type_api(win, "not-a-valid-url", "sk-demo", "demo")
    win._go_page(PAGE_GENERAL)
    assert win._save() is False
    assert win._stack.currentIndex() == PAGE_API
    assert "http" in win._footer_status.text()
    assert "有效地址" in win._url_preview.text()
    assert len(win.saved_events) == 0


def test_save_without_key_succeeds_with_warning(win) -> None:
    _type_api(win, "https://api.deepseek.com/v1", "", "deepseek-chat")
    assert win._save() is True
    assert "还差一步" in win._footer_status.text()
    assert "API Key" in win._footer_status.text()
    assert len(win.saved_events) == 1


def test_local_url_without_key_saves_cleanly(win) -> None:
    _type_api(win, "http://localhost:11434/v1", "", "qwen2.5:7b")
    assert win._save() is True
    assert "已保存并生效" in win._footer_status.text()


def test_preset_fills_url_and_model_and_marks_dirty(win) -> None:
    win._preset_combo.setCurrentText("OpenAI")
    assert win._url_edit.text() == "https://api.openai.com/v1"
    assert win._model_edit.text() == "gpt-4o-mini"
    assert win._dirty
    assert win._save() is True
    assert win._store.load().active_profile().base_url == "https://api.openai.com/v1"
    assert win._store.load().active_profile().model == "gpt-4o-mini"


def test_key_visibility_toggle_and_prompt_reset(win) -> None:
    assert win._key_edit.echoMode() == QLineEdit.EchoMode.Password
    win._eye_action.setChecked(True)
    assert win._key_edit.echoMode() == QLineEdit.EchoMode.Normal
    win._eye_action.setChecked(False)
    assert win._key_edit.echoMode() == QLineEdit.EchoMode.Password

    spec = FEATURES[0]
    win._prompts["translate"].setPlainText("临时提示词")
    assert win._dirty
    win._reset_prompt(spec)
    assert win._prompts["translate"].toPlainText() == spec.default_prompt
    win._reset_prompt(spec)  # 已是默认值，不应出错
    assert win._dirty


def test_discard_changes_restores_saved_config(win) -> None:
    _type_api(win, "http://localhost:9999/v1", "changed", "changed-model")
    win._target_combo.setCurrentText("日本語")
    win._go_page(PAGE_RULES)
    win._delete_rule("demo-brands")
    assert len(win._rules) == 1
    assert win._dirty
    win._discard_changes()
    assert not win._dirty
    assert win._url_edit.text() == "https://api.deepseek.com/v1"
    assert win._key_edit.text() == ""
    assert win._target_combo.currentText() == "简体中文"
    assert len(win._rules) == 2
    assert "已撤销" in win._footer_status.text()
    assert win._store.load().active_profile().base_url == "https://api.deepseek.com/v1"
    assert win._url_edit.text() == "https://api.deepseek.com/v1"


def test_delete_all_custom_rules_keeps_builtin_protection(win) -> None:
    win._go_page(PAGE_RULES)
    win._delete_rule("demo-brands")
    win._delete_rule("demo-identifiers")
    assert win._rules == []
    # 没有自定义正则时，内置智能规则仍生效
    assert win._preview_edit.toPlainText() != win._sample_edit.text()
    assert "命中 10 处" in win._preview_caption.text()
    assert "内置规则 10 处" in win._preview_caption.text()
    # 全部内置规则也关闭后，才恢复原文
    win._smart_upper_switch.setChecked(False)
    win._smart_hyphen_switch.setChecked(False)
    win._glossary_switch.setChecked(False)
    assert win._preview_edit.toPlainText() == win._sample_edit.text()
    assert "未被任何已启用的保护规则命中" in win._preview_caption.text()
    assert win._save() is True
    loaded = win._store.load()
    assert loaded.rules == []
    assert loaded.protection.uppercase_non_sentence_start is False
    assert loaded.protection.hyphenated is False
    assert loaded.protection.glossary_enabled is False


def test_repeated_term_in_preview_reuses_placeholder(win) -> None:
    win._delete_rule("demo-brands")
    win._delete_rule("demo-identifiers")
    win._add_rule()
    rid = win._rules[-1].id
    win._on_rule_pattern(rid, "openai|windows")
    win._sample_edit.setText("openai 与 openai 与 windows")
    preview = win._preview_edit.toPlainText()
    assert preview == "[[K0]] 与 [[K0]] 与 [[K1]]"
    assert "命中 3 处" in win._preview_caption.text()
    assert "2 个词" in win._preview_caption.text()


def test_populate_from_config_with_custom_preset(win) -> None:
    cfg = default_config()
    profile = cfg.active_profile()
    profile.base_url = "https://my-gateway.example.com/openai/v1"
    profile.api_key = "k"
    profile.model = "my-model"
    profile.timeout = 77
    cfg.target_language = "Deutsch"
    cfg.features["translate"].prompt = "Benutzerdefiniert {target_language}"
    cfg.features["translate"].enabled = False
    cfg.rules = [RuleConfig(id="x", name="只保护 X", pattern="X", enabled=True)]
    win.present(cfg)
    pump(30)
    assert win._preset_combo.currentText() == "自定义"
    assert win._timeout_spin.value() == 77
    assert win._target_combo.currentText() == "Deutsch"
    assert win._feature_switches["translate"].isChecked() is False
    assert win._prompts["translate"].toPlainText() == "Benutzerdefiniert {target_language}"
    assert len(win._rule_rows) == 1
    assert "实际请求：POST https://my-gateway.example.com/openai/v1/chat/completions" == win._url_preview.text()
    assert not win._dirty


def test_present_while_visible_keeps_unsaved_edits(win) -> None:
    win.present()
    pump(50)
    assert win.isVisible()
    win._key_edit.setText("typed-but-not-saved")
    win._on_api_field_edited()
    assert win._dirty
    # 从托盘再次打开设置不应冲掉正在编辑的内容
    win.present(default_config())
    pump(30)
    assert win._key_edit.text() == "typed-but-not-saved"
    assert win._dirty
    win.hide()


def test_smart_rule_switches_update_preview_and_glossary_controls(win) -> None:
    win._go_page(PAGE_RULES)
    win._sample_edit.setText("Modern systems run out-of-order code on Intel; LLM decodes tokens with CXL-3.0.")
    assert "out-of-order" not in win._preview_edit.toPlainText()
    assert "Intel" not in win._preview_edit.toPlainText()
    assert "LLM" not in win._preview_edit.toPlainText()
    assert "CXL-3.0" not in win._preview_edit.toPlainText()
    assert "Modern" in win._preview_edit.toPlainText()

    # 关闭大写词规则：Intel 恢复显示；out-of-order / CXL-3.0 仍受连字符规则保护
    win._smart_upper_switch.setChecked(False)
    preview = win._preview_edit.toPlainText()
    assert "Intel" in preview and "Modern" in preview
    assert "CXL-3.0" not in preview and "out-of-order" not in preview
    assert "LLM" not in preview  # 术语表仍保护

    # 关闭连字符规则：out-of-order / CXL-3.0 恢复显示；LLM 仍受术语表保护
    win._smart_hyphen_switch.setChecked(False)
    preview = win._preview_edit.toPlainText()
    assert "out-of-order" in preview and "CXL-3.0" in preview
    assert "LLM" not in preview and "tokens" not in preview

    # 关闭术语表：控件禁用，预览完全恢复原文
    win._glossary_switch.setChecked(False)
    assert win._preview_edit.toPlainText() == win._sample_edit.text()
    assert not win._glossary_edit.isEnabled()
    assert not win._glossary_inflect_switch.isEnabled()
    assert not win._reset_glossary_btn.isEnabled()
    assert "未被任何已启用的保护规则命中" in win._preview_caption.text()

    # 重新打开术语表：控件恢复，术语重新屏蔽
    win._glossary_switch.setChecked(True)
    assert win._glossary_edit.isEnabled() and win._glossary_inflect_switch.isEnabled()
    preview = win._preview_edit.toPlainText()
    assert "LLM" not in preview and "decodes" not in preview and "tokens" not in preview
    assert "Intel" in preview and "out-of-order" in preview  # 前两个开关仍是关的
    assert win._dirty


def test_glossary_edit_count_inflections_reset_and_persistence(win) -> None:
    win._go_page(PAGE_RULES)
    win._sample_edit.setText("Modern systems use tokens and cacheline blocks.")
    assert "tokens" not in win._preview_edit.toPlainText()  # 默认术语表 token + 词形兼容

    # 关闭词形兼容：tokens 不再命中，但 bare token 仍命中
    win._glossary_inflect_switch.setChecked(False)
    assert "tokens" in win._preview_edit.toPlainText()
    win._sample_edit.setText("Modern systems keep token state.")
    assert "token" not in win._preview_edit.toPlainText()

    # 自定义术语表：中文逗号/换行/空格分隔并自动去重
    win._glossary_edit.setPlainText("cacheline， customterm\ncacheline  tlb")
    assert win._glossary_count.text() == "3 个词"
    win._sample_edit.setText("Modern systems use cacheline and customterm data.")
    preview = win._preview_edit.toPlainText()
    assert "cacheline" not in preview and "customterm" not in preview

    # 恢复默认词表：15 个词、词形兼容重新开启
    win._reset_glossary_btn.click()
    pump(20)
    assert win._glossary_edit.toPlainText() == ", ".join(DEFAULT_GLOSSARY)
    assert win._glossary_count.text() == "15 个词"
    assert win._glossary_inflect_switch.isChecked()

    # 修改保护设置并保存
    win._smart_upper_switch.setChecked(False)
    win._smart_hyphen_switch.setChecked(False)
    win._glossary_inflect_switch.setChecked(False)
    win._glossary_edit.setPlainText("customterm, cacheline")
    assert win._save() is True
    loaded = win._store.load()
    assert loaded.protection == ProtectionConfig(
        uppercase_non_sentence_start=False,
        hyphenated=False,
        glossary_enabled=True,
        glossary=["customterm", "cacheline"],
        glossary_inflections=False,
    )
    # 重新载入配置后控件与保存值一致
    win._populate(loaded)
    assert win._glossary_edit.toPlainText() == "customterm, cacheline"
    assert win._glossary_count.text() == "2 个词"
    assert not win._smart_upper_switch.isChecked()
    assert not win._smart_hyphen_switch.isChecked()
    assert not win._glossary_inflect_switch.isChecked()


# ====================================================================== 多套模型配置 / 功能分配 / 排版 / 自启
def test_multi_api_profiles_crud_activation_and_role_assignment(win) -> None:
    assert len(win._api_profiles) == 1
    assert len(win._api_rows) == 1
    assert not win._api_rows["default"]["delete"].isEnabled()  # 只有一套时不能删

    win._delete_api_profile("default")
    assert len(win._api_profiles) == 1
    assert "至少保留一套" in win._footer_status.text()

    win._add_api_btn.click()
    pump(20)
    assert len(win._api_profiles) == 2
    new = win._api_profiles[-1]
    assert new.name == "新配置 1"
    assert win._selected_api_id == new.id
    assert win._api_name_edit.text() == "新配置 1"
    assert win._key_edit.text() == ""  # 新配置不复制密钥
    assert win._url_edit.text() == "https://api.deepseek.com/v1"
    assert win._active_api_id == "default"  # 新增不会自动启用
    assert win._dirty

    win._api_name_edit.setText("Kimi 问答")
    win._on_api_field_edited()
    win._url_edit.setText("https://api.moonshot.cn/v1")
    win._on_api_field_edited()
    win._key_edit.setText("sk-kimi")
    win._on_api_field_edited()
    win._model_edit.setText("kimi-k2")
    win._on_api_field_edited()
    win._timeout_spin.setValue(60)
    pump(20)
    assert win._profile_by_id(new.id).name == "Kimi 问答"
    assert win._api_rows[new.id]["name"].text() == "Kimi 问答"
    assert "kimi-k2" in win._api_rows[new.id]["meta"].text()
    assert "api.moonshot.cn" in win._api_rows[new.id]["meta"].text()

    # 切换编辑对象：编辑器与预览随之切换
    win._api_rows["default"]["edit"].click()
    pump(20)
    assert win._selected_api_id == "default"
    assert win._api_name_edit.text() == "DeepSeek（默认）"
    assert win._model_edit.text() == "deepseek-chat"
    win._api_rows[new.id]["edit"].click()
    pump(20)
    assert win._api_name_edit.text() == "Kimi 问答"
    assert win._model_edit.text() == "kimi-k2"
    assert win._timeout_spin.value() == 60

    # 启用 Kimi 配置：当前启用切换，角色“跟随当前启用”跟随它
    win._api_rows[new.id]["active"].click()
    pump(20)
    assert win._active_api_id == new.id
    assert win._api_rows[new.id]["active"].text() == "已启用"
    assert not win._api_rows[new.id]["active"].isEnabled()
    assert win._api_rows["default"]["active"].text() == "启用"
    assert win._api_rows["default"]["active"].isEnabled()
    assert "Kimi 问答" in win._translate_api_combo.itemText(0)

    # 功能分配：问一问 / 多轮问答改用默认配置，学术翻译仍跟随当前启用（Kimi）
    win._chat_api_combo.setCurrentIndex(win._chat_api_combo.findData("default"))
    pump(20)
    assert win._role_api_ids[ROLE_CHAT] == "default"
    assert win._role_api_ids[ROLE_TRANSLATE] == ""
    # 页面不再显示“当前生效……”那行提示；配置关系仍可通过功能分配下拉框与保存结果确认
    assert not hasattr(win, "_role_hint")
    assert win._profile_for_role(ROLE_TRANSLATE).id == new.id
    assert win._profile_for_role(ROLE_CHAT).id == "default"

    assert win._save() is True
    loaded = win._store.load()
    assert loaded.active_api_id == new.id
    assert [p.name for p in loaded.api_profiles] == ["DeepSeek（默认）", "Kimi 问答"]
    assert loaded.role_api_ids == {ROLE_TRANSLATE: "", ROLE_CHAT: "default"}
    kimi = loaded.profile_by_id(new.id)
    assert (kimi.base_url, kimi.api_key, kimi.model, kimi.timeout) == (
        "https://api.moonshot.cn/v1",
        "sk-kimi",
        "kimi-k2",
        60,
    )
    assert loaded.profile_for_role(ROLE_TRANSLATE).id == new.id
    assert loaded.profile_for_role(ROLE_CHAT).id == "default"
    assert win._store.load().display == DisplayConfig(paragraphs=True, bold_keywords=True)

    # 重新载入配置：控件状态与保存值一致
    win._populate(loaded)
    pump(20)
    assert win._selected_api_id == new.id
    assert win._api_name_edit.text() == "Kimi 问答"
    assert win._chat_api_combo.currentData() == "default"
    assert win._translate_api_combo.currentData() == ""
    assert len(win._api_rows) == 2
    assert not win._dirty

    # 删除当前启用的配置：回退到剩余第一套，角色分配自动清理
    win._delete_api_profile(new.id)
    pump(20)
    assert [p.id for p in win._api_profiles] == ["default"]
    assert win._active_api_id == "default"
    assert win._role_api_ids == {ROLE_TRANSLATE: "", ROLE_CHAT: "default"}
    assert win._save() is True
    loaded2 = win._store.load()
    assert [p.id for p in loaded2.api_profiles] == ["default"]
    assert loaded2.active_api_id == "default"


def test_invalid_url_in_second_profile_blocks_save_and_selects_it(win) -> None:
    win._add_api_profile()
    pump(20)
    new_id = win._api_profiles[-1].id
    win._url_edit.setText("not-a-url")
    win._on_api_field_edited()
    # 切回第一套并离开 API 页，再点保存
    win._select_api_profile("default")
    win._go_page(PAGE_RULES)
    assert win._save() is False
    assert win._stack.currentIndex() == PAGE_API
    assert win._selected_api_id == new_id
    assert win._api_name_edit.text() == "新配置 1"
    assert "新配置 1" in win._footer_status.text()
    assert "http" in win._footer_status.text()
    assert "有效地址" in win._url_preview.text()
    assert len(win.saved_events) == 0
    assert len(win._store.load().api_profiles) == 1  # 未写入

    # 修正地址后即可保存
    win._url_edit.setText("https://api.moonshot.cn/v1")
    win._on_api_field_edited()
    assert win._save() is True
    assert len(win._store.load().api_profiles) == 2


def test_role_combos_follow_rename_and_activation(win) -> None:
    win._add_api_profile()
    pump(20)
    new_id = win._api_profiles[-1].id
    # 当前启用仍是默认配置：下拉第 0 项显示默认配置名
    assert "DeepSeek（默认）" in win._translate_api_combo.itemText(0)
    win._translate_api_combo.setCurrentIndex(win._translate_api_combo.findData(new_id))
    pump(20)
    assert win._role_api_ids[ROLE_TRANSLATE] == new_id
    assert not hasattr(win, "_role_hint")

    # 改名后两个下拉同步更新
    win._api_name_edit.setText("Kimi 翻译")
    win._on_api_field_edited()
    assert "Kimi 翻译" in win._translate_api_combo.itemText(win._translate_api_combo.findData(new_id))
    assert "Kimi 翻译" in win._chat_api_combo.itemText(win._chat_api_combo.findData(new_id))

    # 学术翻译改回“跟随当前启用”：两者都跟随默认配置
    win._translate_api_combo.setCurrentIndex(0)
    pump(20)
    assert win._role_api_ids[ROLE_TRANSLATE] == ""
    assert win._profile_for_role(ROLE_TRANSLATE).id == "default"
    assert win._profile_for_role(ROLE_CHAT).id == "default"

    # 启用新配置后，跟随当前启用的学术翻译自动指向它（仍与默认的问答不同）
    win._chat_api_combo.setCurrentIndex(win._chat_api_combo.findData("default"))
    win._set_active_api(new_id)
    pump(20)
    assert win._profile_for_role(ROLE_TRANSLATE).id == new_id
    assert win._profile_for_role(ROLE_CHAT).id == "default"
    assert win._selected_api_id == new_id  # 编辑器之前已为该配置展开，保持选中


def test_display_switches_persist_and_restore(win) -> None:
    assert win._fmt_paragraphs_switch.isChecked()
    assert win._fmt_bold_switch.isChecked()
    win._fmt_paragraphs_switch.setChecked(False)
    win._fmt_bold_switch.setChecked(False)
    assert win._dirty
    assert win._save() is True
    loaded = win._store.load()
    assert loaded.display == DisplayConfig(paragraphs=False, bold_keywords=False)
    win._populate(loaded)
    assert not win._fmt_paragraphs_switch.isChecked()
    assert not win._fmt_bold_switch.isChecked()
    assert not win._dirty


def test_autostart_toggle_calls_registry_only_on_change_with_silent(win, monkeypatch) -> None:
    calls: list[tuple[bool, bool]] = []

    def fake_set_autostart(enabled: bool, silent: bool = True):
        calls.append((bool(enabled), bool(silent)))
        return True, ""

    monkeypatch.setattr("selectgo.ui.settings_window.set_autostart", fake_set_autostart)
    _type_api(win, "http://127.0.0.1:11434/v1", "", "qwen2.5:7b")
    # 默认值没有变化：保存不写注册表（启动时由程序入口登记）
    assert win._save() is True
    assert calls == []

    win._autostart_switch.setChecked(False)
    assert win._save() is True
    assert calls == [(False, True)]
    assert win._store.load().autostart is False

    win._autostart_switch.setChecked(True)
    assert win._save() is True
    assert calls == [(False, True), (True, True)]
    assert win._store.load().autostart is True


def test_autostart_registry_failure_is_reported_and_keeps_previous(win, monkeypatch) -> None:
    monkeypatch.setattr(
        "selectgo.ui.settings_window.set_autostart",
        lambda enabled, silent=True: (False, "拒绝访问"),
    )
    _type_api(win, "http://127.0.0.1:11434/v1", "", "qwen2.5:7b")
    win._autostart_switch.setChecked(False)
    assert win._save() is True
    assert win._autostart_switch.isChecked() is True  # 回滚开关
    assert "开机自启设置失败" in win._footer_status.text()
    assert "拒绝访问" in win._footer_status.text()
    assert win._store.load().autostart is True


def test_protection_method_switch_updates_hints_preview_and_persists(win) -> None:
    from selectgo.config import ANNOTATION_GUARD, METHOD_ANNOTATE, METHOD_MASK

    win._go_page(PAGE_RULES)
    assert win._method_control.options() == [(METHOD_MASK, "屏蔽词方法"), (METHOD_ANNOTATE, "标注法")]
    assert win._method_control.value() == METHOD_MASK
    tip_mask = win._method_info.toolTip()
    assert "占位符" in tip_mask
    assert "占位符规则" in tip_mask
    assert "最稳妥" in tip_mask
    preview_mask = win._preview_edit.toPlainText()
    assert "[[K0]]" in preview_mask and "[out-of-order]" not in preview_mask
    assert "命中 10 处" in win._preview_caption.text()

    # 点“标注法”按钮切换
    win._method_control.button(METHOD_ANNOTATE).click()
    pump(40)
    assert win._method_control.value() == METHOD_ANNOTATE
    assert win._method_control.button(METHOD_ANNOTATE).isChecked()
    assert not win._method_control.button(METHOD_MASK).isChecked()
    assert win._dirty
    tip_ann = win._method_info.toolTip()
    assert "方括号" in tip_ann
    assert "【标注规则 · 最高优先级】" in tip_ann
    assert ANNOTATION_GUARD in tip_ann
    preview_ann = win._preview_edit.toPlainText()
    assert "[out-of-order]" in preview_ann and "[LLM]" in preview_ann and "[[K" not in preview_ann
    assert "已标注 10 处" in win._preview_caption.text()
    assert "系统提示词" in win._preview_caption.text()
    assert "标注法" in win._footer_status.text()

    # 再点当前项不会反选，也不会再次触发 changed
    changes: list[str] = []
    win._method_control.changed.connect(changes.append)
    win._method_control.button(METHOD_ANNOTATE).click()
    pump(20)
    assert win._method_control.value() == METHOD_ANNOTATE
    assert win._method_control.button(METHOD_ANNOTATE).isChecked()
    assert changes == []

    # 保存并重新读取
    assert win._save() is True
    loaded = win._store.load()
    assert loaded.protection.method == METHOD_ANNOTATE
    assert loaded.protection.uppercase_non_sentence_start is True

    # 重新载入窗口后保持标注法并立即显示标注预览
    win._populate(loaded)
    pump(30)
    assert win._method_control.value() == METHOD_ANNOTATE
    assert "[out-of-order]" in win._preview_edit.toPlainText()
    assert not win._dirty

    # 切回屏蔽词方法并保存
    win._method_control.button(METHOD_MASK).click()
    pump(30)
    assert win._method_control.value() == METHOD_MASK
    assert "[[K0]]" in win._preview_edit.toPlainText()
    assert win._save() is True
    assert win._store.load().protection.method == METHOD_MASK


def test_protection_method_switch_keeps_other_rules_and_dirty_tracking(win) -> None:
    win._go_page(PAGE_RULES)
    win._delete_rule("demo-brands")
    win._delete_rule("demo-identifiers")
    win._method_control.button("annotate").click()
    pump(30)
    preview = win._preview_edit.toPlainText()
    assert preview.count("[") == 10 and "[out-of-order]" in preview
    assert win._preview_caption.text().startswith("已标注 10 处")
    # 关闭大写规则后立即反映在标注预览中
    win._smart_upper_switch.setChecked(False)
    preview2 = win._preview_edit.toPlainText()
    assert "[Intel]" not in preview2 and "Intel" in preview2
    assert "[out-of-order]" in preview2 and "[LLM]" in preview2
    assert win._save() is True
    loaded = win._store.load()
    assert loaded.protection.method == "annotate"
    assert loaded.rules == []
    assert loaded.protection.uppercase_non_sentence_start is False


def test_context_count_stepper_defaults_bounds_and_persistence(win) -> None:
    win._go_page(PAGE_GENERAL)
    assert win._context_spin.value() == 3
    spin = win._context_spin.spinbox()
    assert spin.minimum() == 0
    assert spin.maximum() == 20
    assert "翻译上下文" in win._context_spin.toolTip() or "0" in win._context_spin.toolTip()

    win._context_spin.setValue(0)
    pump(20)
    assert win._dirty
    assert win._save() is True
    assert win._store.load().context_count == 0
    assert win._collect_config().context_count == 0

    win._populate(win._store.load())
    pump(20)
    assert win._context_spin.value() == 0
    assert not win._dirty

    # 最小值为 0：设为负数会被夹回 0
    win._context_spin.setValue(-5)
    assert win._context_spin.value() == 0
    win._context_spin.setValue(7)
    pump(20)
    assert win._save() is True
    assert win._store.load().context_count == 7
    win._populate(win._store.load())
    assert win._context_spin.value() == 7


def test_toolbar_timeout_stepper_defaults_bounds_and_persistence(win) -> None:
    win._go_page(PAGE_GENERAL)
    assert win._toolbar_timeout_spin.value() == 3
    spin = win._toolbar_timeout_spin.spinbox()
    assert spin.minimum() == 0
    assert spin.maximum() == 30
    assert "自动消失" in win._toolbar_timeout_spin.toolTip() or "0" in win._toolbar_timeout_spin.toolTip()

    win._toolbar_timeout_spin.setValue(0)
    pump(20)
    assert win._dirty
    assert win._save() is True
    assert win._store.load().selection.toolbar_timeout == 0
    assert win._collect_config().selection.toolbar_timeout == 0

    win._populate(win._store.load())
    pump(20)
    assert win._toolbar_timeout_spin.value() == 0
    assert not win._dirty

    win._toolbar_timeout_spin.setValue(-3)
    assert win._toolbar_timeout_spin.value() == 0
    win._toolbar_timeout_spin.setValue(12)
    pump(20)
    assert win._save() is True
    assert win._store.load().selection.toolbar_timeout == 12
    win._populate(win._store.load())
    assert win._toolbar_timeout_spin.value() == 12


def test_api_combos_ignore_mouse_wheel_and_do_not_switch(win) -> None:
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from selectgo.ui.widgets import SoftComboBox

    def wheel(delta_y: int) -> QWheelEvent:
        return QWheelEvent(
            QPointF(8, 8),
            QPointF(8, 8),
            QPoint(0, 0),
            QPoint(0, delta_y),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )

    win.show()
    pump(80)
    win._go_page(PAGE_API)
    pump(60)
    preset = win._preset_combo
    assert isinstance(preset, SoftComboBox)
    assert preset.currentText() == "DeepSeek"
    # 连续上下滚动：服务预设保持原选项，不应被滚轮切换
    for delta in (-120, -120, 120, 240, -120):
        QApplication.sendEvent(preset, wheel(delta))
    pump(30)
    assert preset.currentText() == "DeepSeek"
    assert win._url_edit.text() == "https://api.deepseek.com/v1"
    assert not win._dirty

    # 目标语言下拉、功能分配下拉同样忽略滚轮
    win._go_page(PAGE_GENERAL)
    pump(40)
    target = win._target_combo
    target_before = target.currentText()
    QApplication.sendEvent(target, wheel(-120))
    QApplication.sendEvent(target, wheel(120))
    pump(20)
    assert target.currentText() == target_before

    win._go_page(PAGE_API)
    pump(40)
    role_combo = win._chat_api_combo
    role_before = role_combo.currentIndex()
    QApplication.sendEvent(role_combo, wheel(-120))
    pump(20)
    assert role_combo.currentIndex() == role_before
    # SoftComboBox.wheelEvent 直接 ignore，事件不改变值
    ev = wheel(-120)
    role_combo.wheelEvent(ev)
    assert not ev.isAccepted()
    assert role_combo.currentIndex() == role_before


def test_removed_sidebar_status_card_and_api_hint_text(win) -> None:
    from PySide6.QtWidgets import QLabel

    assert not hasattr(win, "_listen_title")
    assert not hasattr(win, "_listen_sub")
    assert not hasattr(win, "_listen_dot")
    texts = [lbl.text() for lbl in win.findChildren(QLabel)]
    joined = "\n".join(texts)
    assert "划词监听中" not in joined
    assert "后台运行 · 随时可用" not in joined
    assert "点击「编辑」在下方修改" not in joined
    assert "至少要保留一套配置" not in joined
    # 顶部“划词已开启”状态胶囊仍保留并随开关联动
    assert win._hero_pill.text() == "● 划词已开启"
    win._selection_switch.setChecked(False)
    pump(20)
    assert win._hero_pill.text() == "○ 划词已暂停"


def test_auto_update_toggle_and_about_update_button(win) -> None:
    from selectgo.ui.settings_window import PAGE_ABOUT

    win._go_page(PAGE_GENERAL)
    assert win._auto_update_switch.isChecked() is True
    win._auto_update_switch.setChecked(False)
    pump(20)
    assert win._dirty
    assert win._save() is True
    assert win._store.load().auto_update is False
    assert win._collect_config().auto_update is False
    win._populate(win._store.load())
    assert win._auto_update_switch.isChecked() is False
    assert not win._dirty

    win._go_page(PAGE_ABOUT)
    seen: list[bool] = []
    win.update_check_requested.connect(lambda: seen.append(True))
    assert win._update_btn.text() == "检查更新"
    win._update_btn.click()
    assert seen == [True]
    win.set_update_status("发现新版本 v9.9.9，正在后台下载安装包…")
    pump(20)
    assert not win._update_status.isHidden()
    assert "9.9.9" in win._update_status.text()
    win.set_update_status("")
    assert win._update_status.isHidden()


def test_api_edit_card_hidden_until_edit_or_add(win) -> None:
    from selectgo.ui.settings_window import PAGE_API

    win._go_page(PAGE_API)
    pump(20)
    # 默认不展示“编辑配置”卡片，只看到配置列表与功能分配
    assert win._api_edit_card.isHidden()
    assert not win._api_editor_open
    assert win._api_edit_title.text() == "编辑配置"
    assert win._api_edit_badge.isHidden()

    # 点「编辑」才展开编辑区并载入对应配置
    win._api_rows["default"]["edit"].click()
    pump(30)
    assert not win._api_edit_card.isHidden()
    assert win._api_editor_open
    assert win._selected_api_id == "default"
    assert "DeepSeek（默认）" in win._api_edit_title.text()
    assert win._api_rows["default"]["row"].property("selected") is True

    # 点「完成」收起编辑区，修改保留在列表里
    win._api_name_edit.setText("改名后的配置")
    win._on_api_field_edited()
    win._api_edit_close_btn.click()
    pump(20)
    assert win._api_edit_card.isHidden()
    assert not win._api_editor_open
    assert win._api_rows["default"]["name"].text() == "改名后的配置"
    assert win._api_rows["default"]["row"].property("selected") is False

    # 点「新增配置」也会展开编辑区并聚焦新配置名称
    win._add_api_btn.click()
    pump(30)
    assert not win._api_edit_card.isHidden()
    assert win._api_editor_open
    assert win._selected_api_id == win._api_profiles[-1].id
    assert win._api_name_edit.text() == "新配置 1"

    # 未展开编辑区时切换启用不会强行打开编辑卡片
    win._api_edit_close_btn.click()
    pump(20)
    assert win._api_edit_card.isHidden()
    win._set_active_api(win._api_profiles[-1].id)
    pump(20)
    assert win._api_edit_card.isHidden()
    assert not win._api_editor_open


def test_rules_page_uses_info_badges_instead_of_long_texts(win) -> None:
    from PySide6.QtWidgets import QLabel
    from selectgo.ui.settings_window import PAGE_RULES

    win._go_page(PAGE_RULES)
    pump(20)
    texts = [lbl.text() for lbl in win.findChildren(QLabel)]
    joined = "\n".join(texts)
    # 原来的大段说明文字不再直接显示在页面上
    assert "两种方式共用同一套内置智能规则" not in joined
    assert "不翻译词的实现方式" not in joined
    assert "针对英文论文与计算机体系结构文本" not in joined
    assert "包含大写字母且不是句首单词" not in joined
    assert "用 Python 正则精确补充" not in joined
    assert "下面这段示例只用于预览" not in joined
    # 说明文字挪到感叹号图标的悬停提示中
    assert win._method_info.objectName() == "infoBadge"
    assert win._method_info.text() == "!"
    assert "屏蔽词方法" in win._method_info.toolTip() or "占位符" in win._method_info.toolTip()
    badges = [lbl for lbl in win.findChildren(QLabel) if lbl.objectName() == "infoBadge"]
    assert len(badges) >= 5
    all_tips = "\n".join(b.toolTip() for b in badges)
    assert "包含大写字母且不是句首单词" in all_tips
    assert "默认区分大小写" in all_tips
    assert "下面这段示例只用于预览" in all_tips
    assert "固定术语表" in all_tips or "中英文紧邻" in all_tips
    # “保护方式”只出现一次（与实现方式合并）
    assert texts.count("保护方式") == 1
