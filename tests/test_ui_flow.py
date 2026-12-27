from __future__ import annotations

import ctypes
import time

import pytest
from PySide6.QtCore import QEvent, QEventLoop, QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QFrame, QWidget

from selectgo.config import (
    ROLE_CHAT,
    ROLE_TRANSLATE,
    ConfigStore,
    DisplayConfig,
    ProtectionConfig,
    RuleConfig,
    default_config,
)
from selectgo.controller import AppController
from selectgo.features import FEATURES
from selectgo.ui.result_window import ResultWindow
from selectgo.ui.theme import apply_app_theme
from selectgo.ui.toolbar import PANEL_QSS, SelectionToolbar
from selectgo.win.extractor import ExtractResult
from mock_llm_server import make_profile


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(["SelectGo-Tests"])
    app.setQuitOnLastWindowClosed(False)
    apply_app_theme(app)
    yield app


def pump(ms: int = 120) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait_until(predicate, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.008)
    QApplication.processEvents()
    return bool(predicate())


class FakeExtractor:
    def __init__(self, prefer_uia: bool = True) -> None:
        self.text = ""

    def extract(self) -> ExtractResult:
        return ExtractResult(text=self.text, method="uia", elapsed_ms=1)


def _make_controller(server, tmp_path):
    store = ConfigStore(tmp_path / "config.json")
    cfg = default_config()
    profile = make_profile(server, model="demo-model", timeout=10, api_key="test-key")
    cfg.api_profiles = [profile]
    cfg.active_api_id = profile.id
    cfg.target_language = "English"
    cfg.features["translate"].prompt = "Translate the user's text into {target_language}."
    cfg.rules = [RuleConfig(id="brands", name="品牌", pattern="OpenAI|Windows|macOS", enabled=True)]
    store.save(cfg)
    ctrl = AppController(store, store.load())
    ctrl.extractor = FakeExtractor()
    ctrl._refresh_toolbar_features()
    return ctrl, store


def _make_two_api_controller(server, tmp_path):
    """两套 API：学术翻译用 translate-model，问一问 / 多轮问答用 chat-model。"""
    store = ConfigStore(tmp_path / "config.json")
    cfg = default_config()
    tr = make_profile(server, profile_id="tr", name="翻译配置", model="translate-model", timeout=10, api_key="test-key")
    chat = make_profile(server, profile_id="chat", name="问答配置", model="chat-model", timeout=10, api_key="test-key")
    cfg.api_profiles = [tr, chat]
    cfg.active_api_id = "tr"
    cfg.role_api_ids = {ROLE_TRANSLATE: "", ROLE_CHAT: "chat"}
    cfg.target_language = "简体中文"
    cfg.features["translate"].prompt = "Translate the user's text into {target_language}."
    cfg.rules = []
    store.save(cfg)
    ctrl = AppController(store, store.load())
    ctrl.extractor = FakeExtractor()
    ctrl._refresh_toolbar_features()
    return ctrl, store


# --------------------------------------------------------------------- 按钮条
def test_toolbar_flags_transparency_alignment_and_signal(qapp) -> None:
    tb = SelectionToolbar()
    tb.set_features(list(FEATURES))
    assert [b.text() for b in tb._feature_buttons] == ["学术翻译", "问一问"]
    assert not hasattr(tb, "_settings_btn")
    assert "rgba(21, 25, 36, 0.88)" in PANEL_QSS  # 面板半透明
    assert SelectionToolbar.PANEL_OPACITY < 1.0

    tb.popup_at(700, 360)
    pump(260)
    try:
        assert wait_until(
            lambda: tb.isVisible() and abs(tb.windowOpacity() - SelectionToolbar.PANEL_OPACITY) < 0.03,
            timeout=1.5,
        )
        # 窗口整体带一点透明度，但仍清晰可读
        assert abs(tb.windowOpacity() - SelectionToolbar.PANEL_OPACITY) < 0.03
        exstyle = ctypes.windll.user32.GetWindowLongPtrW(int(tb.winId()), -20)
        # WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
        assert exstyle & 0x08000000
        assert exstyle & 0x00000080
        assert exstyle & 0x00000008

        # 鼠标松开的位置 (700,360) 正好是“学术翻译”按钮的中心
        anchor = QPoint(700, 360)
        assert tb.primary_button_center() == anchor
        assert tb.contains_global(anchor.x(), anchor.y())
        assert not tb.contains_global(anchor.x(), anchor.y() + tb.height() + 10)

        # 靠近屏幕右下角时自动夹在工作区内（主按钮可能被边界推开）
        area = qapp.primaryScreen().availableGeometry()
        tb.popup_at(area.right() - 4, area.bottom() - 4)
        pump(260)
        panel_tl = tb._panel.mapToGlobal(QPoint(0, 0))
        panel_br = tb._panel.mapToGlobal(QPoint(tb._panel.width(), tb._panel.height()))
        assert area.left() <= panel_tl.x() <= area.right()
        assert area.top() <= panel_tl.y() <= area.bottom()
        assert panel_br.x() <= area.right() + 1
        assert panel_br.y() <= area.bottom() + 1

        seen: list[str] = []
        tb.feature_triggered.connect(seen.append)
        tb._feature_buttons[0].click()
        assert seen == ["translate"]
        assert not tb.isVisible()
        assert not hasattr(tb, "settings_triggered")
    finally:
        tb.dismiss()


# --------------------------------------------------------------------- 结果窗
def test_result_window_states_formatting_and_copy(qapp) -> None:
    from selectgo.masking import MaskRule, mask_text
    from selectgo.win.clipboard import capture_clipboard, read_clipboard_text, restore_clipboard

    original_clip = capture_clipboard()
    rw = ResultWindow()
    try:
        text = "OpenAI 发布了 Windows 版本。"
        mask = mask_text(text, [MaskRule("OpenAI|Windows")])
        rw.show_loading(FEATURES[0], "demo-model", QPoint(500, 260), "简体中文")
        pump(180)
        assert rw.isVisible()
        assert rw._stack.currentWidget() is rw._loading_page
        assert "正在翻译" in rw._loading_title.text()
        # 不再显示“→ 简体中文”目标语言徽标
        assert not hasattr(rw, "_target_badge")
        assert not rw._chat_bar.isVisible()
        assert rw._browser.font().pixelSize() == 16  # 结果字体加大
        assert "font-size: 16px" in rw.styleSheet()

        for piece in ["[[K0]] ", "released ", "[[K1]]."]:
            rw.append_delta(piece)
        restore = mask.restore("[[K0]] released [[K1]].")
        rw.finish(restore.text, restore, mask.replaced_count, len(mask.token_map))
        pump(160)
        assert rw._stack.currentWidget() is rw._content_page
        assert rw._final_text == "OpenAI released Windows."
        assert rw._browser.toPlainText() == "OpenAI released Windows."
        # 已按要求移除“已保护 X 处 / 已原样还原”等统计标注
        assert rw._status_label.text() == ""
        assert not rw._status_label.isVisible()
        # 底部“重新生成 / 复制译文”按钮与顶栏移动图标已移除；无状态时底栏整体隐藏
        assert not hasattr(rw, "_copy_btn")
        assert not hasattr(rw, "_retry_btn")
        assert not hasattr(rw, "_drag_hint")
        assert not rw._footer.isVisible()
        # 结果下方出现追问输入框
        assert rw._chat_bar.isVisible()
        assert rw._chat_edit.isEnabled() and rw._send_btn.isEnabled()
        assert "继续提问" in rw._chat_edit.placeholderText()

        # 窗口默认不抢焦点；点击追问输入框后才允许激活窗口以正常键入
        noactivate = 0x08000000
        assert ctypes.windll.user32.GetWindowLongPtrW(int(rw.winId()), -20) & noactivate
        edit_click = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(12, 8),
            QPointF(rw._chat_edit.mapToGlobal(QPoint(12, 8))),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(rw._chat_edit, edit_click)
        pump(80)
        assert rw._keyboard_enabled
        assert not (ctypes.windll.user32.GetWindowLongPtrW(int(rw.winId()), -20) & noactivate)
        assert rw._chat_edit.hasFocus()

        # 缺失占位符 -> 内部还原但不再显示底部提示；新一轮请求重新恢复不抢焦点
        rw.show_loading(FEATURES[0], "demo-model", QPoint(500, 260), "简体中文")
        pump(120)
        assert not rw._keyboard_enabled
        assert ctypes.windll.user32.GetWindowLongPtrW(int(rw.winId()), -20) & noactivate
        rw.append_delta("[[K0]] released.")
        r2 = mask.restore("[[K0]] released.")
        rw.finish(r2.text, r2, mask.replaced_count, len(mask.token_map))
        pump(100)
        # 缺失占位符也只在内部还原，不再在结果窗底部显示统计/警告标注
        assert rw._status_label.text() == ""
        assert rw._status_label.toolTip() == ""
        assert not rw._status_label.isVisible()

        # 错误页：输入框隐藏、结果区仍无目标语言徽标
        rw.fail("API Key 无效或没有访问权限。")
        pump(80)
        assert rw._stack.currentWidget() is rw._error_page
        assert "失败" in rw._error_title.text()
        assert "API Key" in rw._error_detail.text()
        assert not rw._footer.isVisible()
        assert not rw._chat_bar.isVisible()
    finally:
        rw.dismiss()
        if original_clip is not None:
            restore_clipboard(original_clip)


def test_result_window_semantic_paragraphs_bold_and_display_switches(qapp) -> None:
    rw = ResultWindow()
    try:
        display = DisplayConfig(paragraphs=True, bold_keywords=True)
        protection = ProtectionConfig()
        rw.configure_display(display, protection)
        translated = (
            "现代处理器在 Intel 平台上采用 out-of-order 执行与 fine-grained 调度。"
            "此外，LLM 推理依赖 token 级 prefill 与 decode 阶段，KV Cache 的容量与带宽成为主要瓶颈。"
            "与此同时，Hypervisor 需要为每个 guest enclave 维护独立的地址空间，并在 host 侧完成调度与隔离。"
            "因此，CXL-3.0 互连与 RISC-V 架构的协同设计变得尤为重要。"
        )
        rw.show_loading(FEATURES[0], "demo-model", QPoint(520, 240))
        pump(160)
        rw.finish(translated, None, 0, 0)
        pump(180)
        doc = rw._browser.document()
        assert doc.blockCount() >= 2  # 按语义拆成多段
        html = rw._browser.toHtml()
        assert "font-weight:700" in html or "font-weight: 700" in html
        plain = rw._browser.toPlainText()
        assert "out-of-order" in plain and "LLM" in plain
        assert rw._final_text == translated  # 原始结果不被排版改写

        # 关闭分段与加粗后：回到单段、无加粗
        rw.configure_display(DisplayConfig(paragraphs=False, bold_keywords=False), ProtectionConfig(glossary=[]))
        pump(80)
        assert rw._browser.document().blockCount() == 1
        html2 = rw._browser.toHtml()
        assert "font-weight:700" not in html2
    finally:
        rw.dismiss()


def test_result_window_can_be_dragged_by_header(qapp) -> None:
    rw = ResultWindow()
    try:
        rw.show_loading(FEATURES[0], "demo-model", QPoint(560, 260))
        pump(240)
        start = rw.pos()
        header = rw.findChild(QWidget, "resultHeader")
        assert header is not None
        local = QPoint(40, header.height() // 2)
        global_press = header.mapToGlobal(local)
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(local),
            QPointF(global_press),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(header, press)
        delta = QPoint(73, 41)
        move = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(local + delta),
            QPointF(global_press + delta),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(header, move)
        release = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(local + delta),
            QPointF(global_press + delta),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(header, release)
        pump(40)
        assert rw.pos() == start + delta
        # 拖动后窗口位置被固定：继续流式增长 / 重排不会跳回选区附近
        rw._relayout_for_body(rw._body_h)
        pump(40)
        assert rw.pos() == start + delta
        rw.show_loading(FEATURES[1], "demo-model", QPoint(560, 260))
        pump(240)
        # 新一轮请求重新跟随选区定位（不再固定在上次拖动的位置）
        assert rw._pinned_pos is None
        assert rw.pos() != start + delta
    finally:
        rw.dismiss()


# --------------------------------------------------------------------- 控制器：翻译
def test_controller_translate_flow_with_masking(server, qapp, tmp_path) -> None:
    ctrl, store = _make_controller(server, tmp_path)
    try:
        ctrl.extractor.text = "OpenAI 发布了 Windows 和 macOS 版本。"
        server.scripts.append(["[[K0]] ", "released for [[K1]] and [[K2]]."])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        assert ctrl.toolbar.isVisible()
        assert [b.text() for b in ctrl.toolbar._feature_buttons] == ["学术翻译", "问一问"]
        assert ctrl.last_extract is not None and ctrl.last_extract.text.startswith("OpenAI")
        # 弹出时“学术翻译”按钮就在鼠标松开处
        assert ctrl.toolbar.primary_button_center() == QPoint(600, 320)

        ctrl.toolbar._feature_buttons[0].click()
        assert not ctrl.toolbar.isVisible()
        assert wait_until(lambda: ctrl.result._final_text != "")
        pump(120)

        assert ctrl.result.isVisible()
        assert ctrl.result._final_text == "OpenAI released for Windows and macOS."
        assert "[[K" not in ctrl.result._final_text
        assert ctrl.result._status_label.text() == ""
        assert not ctrl.result._status_label.isVisible()
        assert ctrl.result._chat_bar.isVisible()
        assert "针对这段翻译" in ctrl.result._chat_edit.placeholderText()
        assert "OpenAI released for Windows and macOS." in ctrl.result._browser.toPlainText()
        req = server.requests[-1]["body"]
        assert req["stream"] is True
        assert req["messages"][1]["content"] == "[[K0]] 发布了 [[K1]] 和 [[K2]] 版本。"
        assert "[[K0]]" in req["messages"][0]["content"]
        assert "English" in req["messages"][0]["content"]
        assert req["model"] == "demo-model"

        # 翻译结果底部不再提供复制/重新生成按钮，顶栏也不再显示移动图标
        assert not hasattr(ctrl.result, "_copy_btn")
        assert not hasattr(ctrl.result, "_retry_btn")
        assert not hasattr(ctrl.result, "_drag_hint")
        assert not ctrl.result._footer.isVisible()
    finally:
        ctrl.shutdown()


def test_controller_explain_and_retry_after_error(server, qapp, tmp_path) -> None:
    ctrl, store = _make_controller(server, tmp_path)
    try:
        # 问一问：不屏蔽、发送原文
        ctrl.extractor.text = "OpenAI 很强"
        server.scripts.append(["OpenAI 非常强大，", "值得关注。"])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[1].click()
        assert wait_until(lambda: ctrl.result._final_text != "")
        pump(80)
        assert ctrl.result._final_text == "OpenAI 非常强大，值得关注。"
        assert server.requests[-1]["body"]["messages"][1]["content"] == "OpenAI 很强"
        assert "AI 生成" in ctrl.result._status_label.text()
        assert "继续追问" in ctrl.result._chat_edit.placeholderText()

        # 错误密钥 -> 错误页；改回密钥后点重试 -> 成功
        ctrl.config.api_profiles[0].api_key = "wrong-key"
        ctrl.extractor.text = "Windows 很好用"
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: ctrl.result._stack.currentWidget() is ctrl.result._error_page)
        pump(60)
        assert "API Key" in ctrl.result._error_detail.text()

        ctrl.config.api_profiles[0].api_key = "test-key"
        server.scripts.append(["[[K0]] is great."])
        ctrl.result._error_retry_btn.click()
        assert wait_until(lambda: ctrl.result._final_text != "")
        pump(60)
        assert ctrl.result._final_text == "Windows is great."
    finally:
        ctrl.shutdown()


def test_controller_new_selection_cancels_stream_and_tray_toggle(server, qapp, tmp_path) -> None:
    ctrl, store = _make_controller(server, tmp_path)
    try:
        # 流式请求进行中又选中新文本：旧结果收起并取消旧任务
        server.chunk_delay = 0.18
        server.scripts.append(["[[K0]] ", "first ", "second"])
        ctrl.extractor.text = "OpenAI 第一条"
        ctrl._extract_and_show(QPoint(600, 320))
        pump(160)
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: ctrl.result._stack.currentWidget() is ctrl.result._content_page, timeout=2.5)

        ctrl.extractor.text = "新的选区"
        ctrl._extract_and_show(QPoint(600, 380))
        pump(200)
        assert not ctrl.result.isVisible()
        assert ctrl._active_job_id is None
        assert ctrl.toolbar.isVisible()
        pump(500)
        assert not ctrl.result.isVisible()  # 旧任务不会把结果窗重新弹出来
        ctrl.toolbar.dismiss()
        server.chunk_delay = 0.0

        # 托盘开关联动配置与持久化
        assert ctrl._act_toggle.text() == "暂停划词"
        ctrl._on_tray_toggle_triggered()
        pump(60)
        assert ctrl._act_toggle.text() == "启用划词"
        assert ctrl.config.selection.enabled is False
        assert store.load().selection.enabled is False
        ctrl._extract_and_show(QPoint(600, 320))
        pump(160)
        assert not ctrl.toolbar.isVisible()
        ctrl._on_tray_toggle_triggered()
        pump(60)
        assert ctrl._act_toggle.text() == "暂停划词"
        assert store.load().selection.enabled is True
    finally:
        ctrl.shutdown()


def test_controller_default_inline_prompt_with_builtin_protection(server, qapp, tmp_path) -> None:
    """默认四段式提示词（含 {{selection}}）+ 内置大写/连字符/术语表保护的完整请求。"""
    ctrl, store = _make_controller(server, tmp_path)
    try:
        cfg = default_config()
        ctrl.config.features["translate"].prompt = cfg.features["translate"].prompt
        ctrl.config.rules = []
        ctrl.config.target_language = "English"
        source = (
            "Modern processors use out-of-order execution and Intel LLM decode "
            "with out-of-order pipelines."
        )
        ctrl.extractor.text = source
        server.scripts.append(
            ["Modern processors use [[K0]] execution and [[K1]] [[K2]] [[K3]] with [[K0]] pipelines."]
        )
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        assert ctrl.toolbar.isVisible()
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: ctrl.result._final_text != "")
        pump(60)

        assert ctrl.result._final_text == source
        assert ctrl.result._status_label.text() == ""
        assert not ctrl.result._status_label.isVisible()

        body = server.requests[-1]["body"]
        assert len(body["messages"]) == 1 and body["messages"][0]["role"] == "user"
        prompt = body["messages"][0]["content"]
        assert prompt.startswith("# Role")
        assert "计算机体系结构专业的翻译专家" in prompt
        assert "翻译成English" in prompt
        assert "{target_language}" not in prompt and "{{selection}}" not in prompt
        assert (
            "# User Input\n"
            "Modern processors use [[K0]] execution and [[K1]] [[K2]] [[K3]] with [[K0]] pipelines."
        ) in prompt
        # 默认模板已含占位符要求，不再重复追加通用守卫
        assert "【占位符规则 · 最高优先级】" not in prompt
    finally:
        ctrl.shutdown()


# --------------------------------------------------------------------- 控制器：点击框外 / 追问 / 多 API
def test_controller_outside_click_dismisses_result_and_cancels_job(server, qapp, tmp_path) -> None:
    ctrl, store = _make_controller(server, tmp_path)
    try:
        ctrl.extractor.text = "OpenAI 发布了 Windows 版本。"
        server.scripts.append(["[[K0]] released [[K1]] version."])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: ctrl.result._final_text != "")
        pump(120)
        rw = ctrl.result
        panel = rw.findChild(QFrame, "resultPanel")
        assert panel is not None
        inside = panel.mapToGlobal(panel.rect().center())
        assert rw.contains_global(inside.x(), inside.y())

        # 点在结果窗（含输入框）内：保持显示
        ctrl._handle_pointer_down(inside)
        assert rw.isVisible()
        edit_center = rw._chat_edit.mapToGlobal(rw._chat_edit.rect().center())
        assert rw.contains_global(edit_center.x(), edit_center.y())
        ctrl._handle_pointer_down(edit_center)
        assert rw.isVisible()

        # 点在结果窗外：结果窗先淡出，再消失
        outside = QPoint(inside.x() + rw.width() + 80, inside.y())
        assert not rw.contains_global(outside.x(), outside.y())
        ctrl._handle_pointer_down(outside)
        assert rw.isVisible() and rw._fade_anim is not None
        pump(50)
        assert rw.isVisible() and 0.0 < rw.windowOpacity() < 1.0
        assert wait_until(lambda: not rw.isVisible(), timeout=1.2)
        assert rw._fade_anim is None and rw.windowOpacity() == 1.0
        assert ctrl._chat_history == []

        # 流式输出进行中点击窗外：取消任务，旧数据不会让窗口重新出现
        server.chunk_delay = 0.2
        server.scripts.append(["part1 ", "part2 ", "part3"])
        ctrl.extractor.text = "OpenAI 新的一条"
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: rw._stack.currentWidget() is rw._content_page, timeout=2.5)
        assert ctrl._active_job_id is not None
        ctrl._handle_pointer_down(outside)
        assert ctrl._active_job_id is None
        assert wait_until(lambda: not rw.isVisible(), timeout=1.2)
        pump(450)
        assert not rw.isVisible()
        server.chunk_delay = 0.0
    finally:
        ctrl.shutdown()


def test_controller_followup_multiturn_role_routing_and_error(server, qapp, tmp_path) -> None:
    ctrl, store = _make_two_api_controller(server, tmp_path)
    try:
        rw = ctrl.result
        ctrl.extractor.text = "现代处理器采用乱序执行提升性能。"
        server.scripts.append(["Modern processors use out-of-order execution to improve performance."])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: rw._final_text != "")
        pump(100)

        # 学术翻译走 translate 角色 → 当前启用的 tr 配置
        first = server.requests[-1]["body"]
        assert first["model"] == "translate-model"
        assert rw._model_badge.text() == "translate-model"
        assert not rw._qa_rounds
        assert rw._chat_edit.isEnabled()

        translation = rw._final_text

        # 第一轮追问：通过真实的输入框 + 发送按钮
        server.scripts.append(["因为 out-of-order 是体系结构常用术语，", "保留原文更准确。"])
        rw._chat_edit.setText("为什么把 out-of-order 保留为原文？")
        rw._send_btn.click()
        assert wait_until(lambda: len(rw._qa_rounds) == 1 and not rw._qa_rounds[0]["pending"])
        pump(120)
        assert rw._qa_rounds[0]["question"] == "为什么把 out-of-order 保留为原文？"
        assert rw._qa_rounds[0]["answer"] == "因为 out-of-order 是体系结构常用术语，保留原文更准确。"
        assert rw._qa_rounds[0]["error"] == ""
        assert rw._final_text == translation  # 追问不改写译文本身
        assert rw._chat_edit.isEnabled() and rw._send_btn.isEnabled()
        assert rw._chat_edit.text() == ""
        assert rw._model_badge.text() == "chat-model"
        plain = rw._browser.toPlainText()
        assert "问：为什么把 out-of-order 保留为原文？" in plain
        assert "因为 out-of-order 是体系结构常用术语，保留原文更准确。" in plain

        # 多轮追问请求：使用 chat 角色配置，携带原文/译文与历史
        req1 = server.requests[-1]["body"]
        assert req1["model"] == "chat-model"
        assert [m["role"] for m in req1["messages"]] == ["system", "user"]
        assert "现代处理器采用乱序执行提升性能。" in req1["messages"][0]["content"]
        assert translation in req1["messages"][0]["content"]
        assert req1["messages"][1]["content"] == "为什么把 out-of-order 保留为原文？"
        assert ctrl._chat_history == [
            {"role": "user", "content": "为什么把 out-of-order 保留为原文？"},
            {"role": "assistant", "content": "因为 out-of-order 是体系结构常用术语，保留原文更准确。"},
        ]

        # 第二轮追问：历史问答被带入 messages
        server.scripts.append(["它描述指令不按程序顺序发射和执行，而是按操作数就绪情况调度。"])
        rw._chat_edit.setText("能展开讲讲吗？")
        rw._send_btn.click()
        assert wait_until(lambda: len(rw._qa_rounds) == 2 and not rw._qa_rounds[1]["pending"])
        pump(100)
        req2 = server.requests[-1]["body"]
        assert req2["model"] == "chat-model"
        assert [m["role"] for m in req2["messages"]] == ["system", "user", "assistant", "user"]
        assert req2["messages"][1]["content"] == "为什么把 out-of-order 保留为原文？"
        assert req2["messages"][2]["content"].startswith("因为 out-of-order")
        assert req2["messages"][3]["content"] == "能展开讲讲吗？"
        assert len(ctrl._chat_history) == 4
        plain = rw._browser.toPlainText()
        assert "能展开讲讲吗？" in plain and "按操作数就绪情况调度" in plain

        # 追问失败：在对话流里显示错误，不写入历史，输入框恢复可用
        ctrl.config.api_profiles[1].model = "bad-400"
        rw._chat_edit.setText("这个会失败")
        rw._send_btn.click()
        assert wait_until(lambda: len(rw._qa_rounds) == 3 and not rw._qa_rounds[2]["pending"])
        pump(120)
        assert "模型拒绝" in rw._qa_rounds[2]["error"]
        assert rw._qa_rounds[2]["answer"] == ""
        assert "追问失败：" in rw._browser.toPlainText()
        assert rw._final_text == translation  # 原有译文与历史仍在
        assert "因为 out-of-order" in rw._browser.toPlainText()
        assert len(ctrl._chat_history) == 4
        assert rw._chat_edit.isEnabled() and rw._send_btn.isEnabled()

        # 修复后可以继续追问成功
        ctrl.config.api_profiles[1].model = "chat-model"
        server.scripts.append(["恢复后的回答。"])
        rw._chat_edit.setText("再试一次")
        rw._send_btn.click()
        assert wait_until(lambda: len(rw._qa_rounds) == 4 and not rw._qa_rounds[3]["pending"])
        pump(100)
        assert rw._qa_rounds[3]["answer"] == "恢复后的回答。"
        assert len(ctrl._chat_history) == 6

        # 提问进行中：输入框与发送按钮禁用，重复发送不会新增轮次
        server.chunk_delay = 0.15
        server.scripts.append(["流式第一段", "流式第二段"])
        rw._chat_edit.setText("等待中的问题")
        rw._send_btn.click()
        pump(30)
        assert rw._chat_pending is True
        assert not rw._chat_edit.isEnabled() and not rw._send_btn.isEnabled()
        assert len(rw._qa_rounds) == 5
        rw._chat_edit.setText("重复点击不应发送")
        rw._on_send_clicked()
        assert len(rw._qa_rounds) == 5
        assert wait_until(lambda: not rw._qa_rounds[4]["pending"], timeout=3.0)
        pump(80)
        assert rw._qa_rounds[4]["answer"] == "流式第一段流式第二段"
        assert rw._chat_edit.isEnabled()
        server.chunk_delay = 0.0

        # “问一问”首轮也走 chat 角色配置，之后追问沿用
        server.scripts.append(["TLB 是快表，用于缓存虚拟地址到物理地址的映射。"])
        ctrl.extractor.text = "TLB 是什么？"
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[1].click()
        assert wait_until(lambda: "TLB 是快表" in rw._final_text)
        pump(100)
        assert server.requests[-1]["body"]["model"] == "chat-model"
        assert rw._model_badge.text() == "chat-model"
        assert not rw._qa_rounds
        assert "继续追问" in rw._chat_edit.placeholderText()

        server.scripts.append(["它通常位于 MMU 中，命中时可避免访问页表。"])
        rw._chat_edit.setText("它在哪里？")
        rw._send_btn.click()
        assert wait_until(lambda: len(rw._qa_rounds) == 1 and not rw._qa_rounds[0]["pending"])
        pump(100)
        req = server.requests[-1]["body"]
        assert req["model"] == "chat-model"
        assert [m["role"] for m in req["messages"]] == ["system", "user"]
        assert "先前的讲解" in req["messages"][0]["content"]
        assert "TLB 是快表" in req["messages"][0]["content"]
        assert req["messages"][1]["content"] == "它在哪里？"
        assert "命中时可避免访问页表" in rw._qa_rounds[0]["answer"]
    finally:
        ctrl.shutdown()


def test_controller_footer_removed_and_explain_status_footer_visible(server, qapp, tmp_path) -> None:
    ctrl, store = _make_two_api_controller(server, tmp_path)
    try:
        ctrl.extractor.text = "现代处理器采用乱序执行提升性能。"
        server.scripts.append(["Modern processors improve performance with out-of-order execution."])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[0].click()
        rw = ctrl.result
        assert wait_until(lambda: rw._final_text != "")
        pump(80)
        # 学术翻译结果：无底部按钮、无移动图标，底栏隐藏
        assert not hasattr(rw, "_copy_btn") and not hasattr(rw, "_retry_btn") and not hasattr(rw, "_drag_hint")
        assert not rw._footer.isVisible()
        # 追问仍可正常进行
        server.scripts.append(["补充说明。"])
        rw._chat_edit.setText("再解释一下")
        rw._send_btn.click()
        assert wait_until(lambda: len(rw._qa_rounds) == 1 and not rw._qa_rounds[0]["pending"])
        pump(80)
        assert rw._qa_rounds[0]["answer"] == "补充说明。"

        # 问一问结果：底部仅保留 AI 生成提示（底栏显示），同样没有按钮
        server.scripts.append(["这是讲解内容。"])
        ctrl.extractor.text = "解释一下。"
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[1].click()
        assert wait_until(lambda: rw._final_text == "这是讲解内容。")
        pump(120)
        assert rw._footer.isVisible()
        assert rw._status_label.isVisible()
        assert "AI 生成" in rw._status_label.text()
        assert not hasattr(rw, "_copy_btn") and not hasattr(rw, "_retry_btn")
    finally:
        ctrl.shutdown()


def test_segmented_control_click_switches_keeps_one_selected_and_emits(qapp) -> None:
    from selectgo.ui.widgets import SegmentedControl

    ctl = SegmentedControl([("mask", "屏蔽词方法"), ("annotate", "标注法")], "mask")
    seen: list[str] = []
    ctl.changed.connect(seen.append)
    b_mask = ctl.button("mask")
    b_ann = ctl.button("annotate")
    assert ctl.value() == "mask" and b_mask.isChecked() and not b_ann.isChecked()
    assert b_mask.property("selected") == "true" and b_ann.property("selected") == "false"

    b_ann.click()
    pump(20)
    assert ctl.value() == "annotate" and seen == ["annotate"]
    assert b_ann.isChecked() and not b_mask.isChecked()
    assert b_ann.property("selected") == "true" and b_mask.property("selected") == "false"

    b_ann.click()
    pump(20)  # 重复点击当前项保持选中，不触发 changed
    assert ctl.value() == "annotate" and b_ann.isChecked() and seen == ["annotate"]

    b_mask.click()
    pump(20)
    assert ctl.value() == "mask" and seen == ["annotate", "mask"] and b_mask.isChecked()

    ctl.setValue("annotate", emit=False)
    pump(20)
    assert ctl.value() == "annotate" and seen == ["annotate", "mask"]
    assert b_ann.isChecked() and not b_mask.isChecked()


def test_controller_annotation_method_full_flow_and_missing_warning(server, qapp, tmp_path) -> None:
    from selectgo.config import ANNOTATION_GUARD, PLACEHOLDER_GUARD

    ctrl, store = _make_controller(server, tmp_path)
    try:
        cfg = default_config()
        ctrl.config.features["translate"].prompt = cfg.features["translate"].prompt
        ctrl.config.protection.method = "annotate"
        ctrl.config.rules = []
        ctrl.config.target_language = "简体中文"
        source = "Modern systems run LLM inference on Intel platforms and fork guest host."
        # 命中：LLM(术语表+大写)、Intel(大写)、fork/guest/host(术语表)
        ctrl.extractor.text = source
        server.scripts.append(
            ["现代系统在 [Intel] 平台上运行 [LLM] 推理，并通过 [fork] 创建 [guest] 与 [host]。"]
        )
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        assert ctrl.toolbar.isVisible()
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: ctrl.result._final_text != "")
        pump(80)

        expected = "现代系统在 Intel 平台上运行 LLM 推理，并通过 fork 创建 guest 与 host。"
        assert ctrl.result._final_text == expected
        assert "[" not in ctrl.result._final_text
        assert ctrl.result._status_label.text() == ""
        assert not ctrl.result._status_label.isVisible()
        body = server.requests[-1]["body"]
        assert len(body["messages"]) == 1 and body["messages"][0]["role"] == "user"
        prompt = body["messages"][0]["content"]
        assert prompt.startswith("# Role")
        assert (
            "# User Input\n"
            "Modern systems run [LLM] inference on [Intel] platforms and [fork] [guest] [host]."
        ) in prompt
        assert "[[K" not in prompt.replace("[[K数字]]", "")
        assert prompt.endswith(ANNOTATION_GUARD)
        assert prompt.count(ANNOTATION_GUARD) == 1
        assert PLACEHOLDER_GUARD not in prompt

        # 再来一次：模型没有保留标注词 -> 状态栏黄色提示，列出缺失词并建议切换屏蔽词方法
        ctrl.extractor.text = "Use LLM on Intel."
        server.scripts.append(["在 英特尔 上使用 大模型。"])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: ctrl.result._final_text == "在 英特尔 上使用 大模型。")
        pump(60)
        assert ctrl.result._status_label.text() == ""
        assert ctrl.result._status_label.toolTip() == ""
        assert not ctrl.result._status_label.isVisible()
        body2 = server.requests[-1]["body"]
        assert "Use [LLM] on [Intel]." in body2["messages"][0]["content"]
    finally:
        ctrl.shutdown()


def test_result_window_pin_blocks_outside_dismiss_and_keeps_topmost(server, qapp, tmp_path, monkeypatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(
        "selectgo.win.winutil.keep_topmost_no_activate",
        lambda hwnd: calls.append(int(hwnd)),
    )
    ctrl, store = _make_controller(server, tmp_path)
    try:
        ctrl.extractor.text = "OpenAI 发布了 Windows 版本。"
        server.scripts.append(["[[K0]] released [[K1]] version."])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: ctrl.result._final_text != "")
        pump(120)
        rw = ctrl.result
        # 原右上角关闭按钮已移除，换成可点亮的“钉住”按钮
        assert not hasattr(rw, "_close_btn")
        assert not hasattr(rw, "close_requested")
        assert rw._pin_btn.isVisible() and rw._pin_btn.isCheckable()
        assert not rw._pin_btn.icon().isNull()
        assert not rw.is_pinned() and not rw._pin_timer.isActive()
        pin_right = rw._pin_btn.mapTo(rw, QPoint(rw._pin_btn.width(), 0)).x()
        pin_center = rw._pin_btn.mapTo(rw, rw._pin_btn.rect().center())
        assert pin_right > rw.width() - rw.SHADOW_X - 20  # 位于标题栏最右侧
        assert pin_center.y() < 50

        rw._pin_btn.click()
        pump(40)
        assert rw.is_pinned() and rw._pin_btn.isChecked()
        assert rw._pin_timer.isActive() and rw._pin_timer.interval() <= 600
        assert len(calls) >= 1  # 点亮时立即置顶一次
        before = len(calls)
        assert rw._enforce_pinned_topmost() is True
        assert len(calls) == before + 1
        assert "已钉住" in rw._pin_btn.toolTip()

        # 点击外部：钉住状态下不关闭、不淡出、不取消请求，并再次置顶
        panel = rw.findChild(QFrame, "resultPanel")
        inside = panel.mapToGlobal(panel.rect().center())
        outside = QPoint(inside.x() + rw.width() + 80, inside.y())
        assert not rw.contains_global(outside.x(), outside.y())
        before = len(calls)
        ctrl._handle_pointer_down(outside)
        pump(280)
        assert rw.isVisible() and rw.is_pinned() and rw._fade_anim is None
        assert rw.windowOpacity() > 0.95
        assert len(calls) >= before + 1
        # 点击内部同样保持显示
        ctrl._handle_pointer_down(inside)
        pump(30)
        assert rw.isVisible()

        # 取消钉住后点击外部才会淡出消失，并停止置顶看门狗
        rw._pin_btn.click()
        pump(30)
        assert not rw.is_pinned() and not rw._pin_btn.isChecked()
        assert not rw._pin_timer.isActive()
        assert "点击外部不关闭" in rw._pin_btn.toolTip()
        ctrl._handle_pointer_down(outside)
        assert wait_until(lambda: not rw.isVisible(), timeout=1.2)
        assert not rw.is_pinned() and not rw._pin_timer.isActive()

        # 钉住状态下发起新一轮请求：窗口照常切换到新结果，且新结果默认不钉住
        rw.show_loading(FEATURES[0], "demo-model", QPoint(560, 280))
        pump(220)
        rw._pin_btn.click()
        pump(30)
        assert rw.is_pinned()
        ctrl.extractor.text = "OpenAI 再来一次"
        server.scripts.append(["[[K0]] again."])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(200)  # 旧结果淡出并收起，按钮条出现
        assert not rw.isVisible()
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: rw._final_text == "OpenAI again.")
        pump(100)
        assert rw.isVisible() and not rw.is_pinned() and not rw._pin_timer.isActive()
    finally:
        ctrl.shutdown()


def test_result_window_dismiss_fades_out_and_new_request_cancels_fade(qapp) -> None:
    rw = ResultWindow()
    try:
        rw.show_loading(FEATURES[0], "demo-model", QPoint(520, 200))
        pump(230)
        assert rw.isVisible() and rw.windowOpacity() > 0.95
        rw.dismiss()
        assert rw.isVisible() and rw._fade_anim is not None
        pump(55)
        mid = rw.windowOpacity()
        assert rw.isVisible() and 0.0 < mid < 1.0
        assert wait_until(lambda: not rw.isVisible(), timeout=1.0)
        assert rw._fade_anim is None and rw.windowOpacity() == 1.0
        # 已隐藏时重复 dismiss 安全
        rw.dismiss()
        rw.dismiss(immediate=True)
        assert not rw.isVisible()

        # 淡出中途来新请求：取消淡出、恢复正常不透明显示
        rw.show_loading(FEATURES[1], "demo-model", QPoint(520, 240))
        pump(210)
        rw.dismiss()
        pump(40)
        assert rw.isVisible() and 0.0 < rw.windowOpacity() < 1.0 and rw._fade_anim is not None
        rw.show_loading(FEATURES[0], "demo-model", QPoint(520, 260))
        pump(260)
        assert rw.isVisible() and rw.windowOpacity() > 0.95
        assert rw._fade_anim is None and rw._title.text() == "学术翻译"
    finally:
        rw.dismiss(immediate=True)


def test_result_window_grows_with_smooth_geometry_animation(qapp) -> None:
    rw = ResultWindow()
    try:
        rw.show_loading(FEATURES[0], "demo-model", QPoint(520, 140))
        pump(230)
        start = rw.geometry()
        long_text = (
            "现代处理器在 Intel 平台上采用 out-of-order 执行与 fine-grained 调度，LLM 推理依赖 token 级 prefill 与 decode 阶段。"
            "此外，KV Cache 的容量与带宽成为主要瓶颈，Hypervisor 需要为每个 guest enclave 维护独立的地址空间。"
            "与此同时，CXL-3.0 互连与 RISC-V 架构的协同设计变得尤为重要。"
            "因此，研究者开始使用 trace、harness 与 agentic 系统评估真实负载。"
        ) * 2
        rw.finish(long_text, None, 0, 0)
        target = QRect(rw._grow_target_rect)
        assert rw._grow_anim is not None
        assert target.height() > start.height() + 80
        assert rw._stack.height() == rw.MAX_BODY_H
        # 中间帧：高度介于起始与目标之间，说明不是一次性跳变；顶部锚点保持不动
        assert wait_until(
            lambda: start.height() < rw.geometry().height() < target.height(), timeout=0.5
        )
        mid = rw.geometry()
        assert mid.x() == start.x() and mid.top() == start.top()
        assert wait_until(lambda: rw._grow_anim is None, timeout=1.5)
        assert rw.geometry() == target
        assert rw._stack.height() == rw.MAX_BODY_H

        # 靠近屏幕底部：向上展开，底部锚点始终（含动画中间帧）保持不变
        area = qapp.primaryScreen().availableGeometry()
        rw.show_loading(FEATURES[0], "demo-model", QPoint(520, area.bottom() - 60))
        pump(250)
        assert rw._place_above
        g0 = rw.geometry()
        rw.finish(long_text[:320], None, 0, 0)
        target2 = QRect(rw._grow_target_rect)
        assert target2.height() > g0.height() and target2.top() < g0.top()
        assert wait_until(
            lambda: g0.top() > rw.geometry().top() > target2.top(), timeout=0.5
        )
        mid2 = rw.geometry()
        assert abs((mid2.y() + mid2.height()) - (g0.y() + g0.height())) <= 2
        assert wait_until(lambda: rw._grow_anim is None, timeout=1.5)
        end2 = rw.geometry()
        assert end2 == target2
        assert abs((end2.y() + end2.height()) - (g0.y() + g0.height())) <= 2
    finally:
        rw.dismiss(immediate=True)


def test_result_window_streaming_growth_is_animated_and_continuous(qapp) -> None:
    rw = ResultWindow()
    try:
        rw.show_loading(FEATURES[0], "demo-model", QPoint(520, 140))
        pump(230)
        start = rw.geometry()
        rw.append_delta("第一段流式文本内容。" * 20)
        assert wait_until(
            lambda: rw._grow_anim is not None and rw.geometry().height() > start.height(),
            timeout=0.8,
        )
        mid = rw.geometry()
        assert rw._grow_anim is not None
        assert mid.height() > start.height()
        assert mid.x() == start.x() and mid.top() == start.top()
        last_h = mid.height()
        for _ in range(4):
            rw.append_delta("更多流式内容。" * 4)
            pump(60)
            cur = rw.geometry()
            assert cur.x() == start.x() and cur.top() == start.top()
            assert cur.height() >= last_h
            last_h = cur.height()
        rw.finish(rw._stream_buffer, None, 0, 0)
        assert wait_until(lambda: rw._grow_anim is None, timeout=1.5)
        final = rw.geometry()
        assert final.height() == rw._grow_target_rect.height()
        assert final.x() == start.x() and final.y() == start.y()
    finally:
        rw.dismiss(immediate=True)


def test_controller_translation_context_history_limit_and_dedupe(server, qapp, tmp_path) -> None:
    ctrl, store = _make_controller(server, tmp_path)
    try:
        rw = ctrl.result

        def translate(src: str, reply: str) -> dict:
            ctrl.extractor.text = src
            server.scripts.append([reply])
            ctrl._extract_and_show(QPoint(600, 320))
            pump(180)
            ctrl.toolbar._feature_buttons[0].click()
            assert wait_until(lambda: rw._final_text == reply)
            pump(80)
            return server.requests[-1]["body"]

        ctrl.config.context_count = 2
        b1 = translate("alpha one", "译文一")
        assert "【翻译上下文" not in b1["messages"][0]["content"]
        assert ctrl.translation_history == [{"source": "alpha one", "translation": "译文一"}]

        b2 = translate("beta two", "译文二")
        sys2 = b2["messages"][0]["content"]
        assert sys2.startswith("Translate the user's text into English.")
        assert "【翻译上下文 · 仅供参照】" in sys2
        assert "alpha one" in sys2 and "译文一" in sys2
        assert "beta two" not in sys2 and b2["messages"][1]["content"] == "beta two"

        b3 = translate("gamma three", "译文三")
        assert b3["messages"][1]["content"] == "gamma three"
        sys3 = b3["messages"][0]["content"]
        assert "alpha one" in sys3 and "译文一" in sys3 and "beta two" in sys3
        assert [i["source"] for i in ctrl.translation_history] == ["alpha one", "beta two", "gamma three"]

        # 第 4 次：只保留最近 2 条（alpha 被挤出，beta / gamma 保留）
        b4 = translate("delta four", "译文四")
        sys4 = b4["messages"][0]["content"]
        assert "beta two" in sys4 and "译文二" in sys4
        assert "gamma three" in sys4 and "译文三" in sys4
        assert "alpha one" not in sys4
        assert [i["source"] for i in ctrl.translation_history] == ["alpha one", "beta two", "gamma three", "delta four"]

        # 问一问不读上下文、不写入翻译记录
        ctrl.extractor.text = "epsilon five"
        server.scripts.append(["解释五"])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(170)
        ctrl.toolbar._feature_buttons[1].click()
        assert wait_until(lambda: rw._final_text == "解释五")
        pump(60)
        b_explain = server.requests[-1]["body"]
        assert "【翻译上下文" not in b_explain["messages"][0]["content"]
        assert all("解释五" != i["translation"] for i in ctrl.translation_history)
        assert ctrl.translation_history[-1]["source"] == "delta four"

        # 设为 0 关闭上下文：提示词不再附带历史，但成功翻译仍记录历史
        ctrl.config.context_count = 0
        b5 = translate("zeta six", "译文六")
        assert "【翻译上下文" not in b5["messages"][0]["content"]
        assert ctrl.translation_history[-1] == {"source": "zeta six", "translation": "译文六"}

        # 同一原文再次翻译成功：上下文只保留旧的一条（最新），完成后历史去重并更新
        ctrl.config.context_count = 3
        b6 = translate("zeta six", "译文六（修订）")
        ctx6 = b6["messages"][0]["content"]
        assert "译文六" in ctx6 and "gamma three" in ctx6 and "delta four" in ctx6
        assert "alpha one" not in ctx6
        assert [i["source"] for i in ctrl.translation_history].count("zeta six") == 1
        assert ctrl.translation_history[-1]["translation"] == "译文六（修订）"
        b7 = translate("eta seven", "译文七")
        assert "译文六（修订）" in b7["messages"][0]["content"]
        assert "zeta six" in b7["messages"][0]["content"]

        # 失败的翻译不写入上下文历史
        history_before = ctrl.translation_history
        ctrl.config.api_profiles[0].api_key = "wrong-key"
        ctrl.extractor.text = "theta eight"
        ctrl._extract_and_show(QPoint(600, 320))
        pump(170)
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: rw._stack.currentWidget() is rw._error_page)
        pump(60)
        assert ctrl.translation_history == history_before
        assert all("theta" not in i["source"] for i in ctrl.translation_history)
        ctrl.config.api_profiles[0].api_key = "test-key"
    finally:
        ctrl.shutdown()


def test_result_window_dismiss_mid_growth_freezes_height_and_fades(qapp) -> None:
    rw = ResultWindow()
    try:
        rw.show_loading(FEATURES[0], "demo-model", QPoint(520, 140))
        pump(230)
        start = rw.geometry()
        long_text = (
            "现代处理器在 Intel 平台上采用 out-of-order 执行与 fine-grained 调度，LLM 推理依赖 token 级 prefill 与 decode 阶段。"
            "此外，KV Cache 的容量与带宽成为主要瓶颈，Hypervisor 需要为每个 guest enclave 维护独立的地址空间。"
        ) * 3
        rw.finish(long_text, None, 0, 0)
        assert wait_until(
            lambda: rw._grow_anim is not None and rw.geometry().height() > start.height(),
            timeout=0.6,
        )
        frozen = rw.geometry()
        target_h = rw._grow_target_rect.height()
        assert frozen.height() < target_h
        rw.dismiss()
        assert rw.isVisible() and rw._grow_anim is None and rw._fade_anim is not None
        assert rw.geometry() == frozen  # 冻结在当前高度，不跳变到最终高度
        assert wait_until(lambda: not rw.isVisible(), timeout=1.0)
        assert rw.windowOpacity() == 1.0
    finally:
        rw.dismiss(immediate=True)


def test_toolbar_draggable_by_brand_logo_and_anchor_follows(qapp) -> None:
    tb = SelectionToolbar()
    tb.set_features(list(FEATURES))
    tb.set_auto_hide_seconds(0)  # 本用例专注拖动
    tb.popup_at(700, 360)
    pump(240)
    try:
        assert tb.isVisible()
        start = tb.pos()
        brand = tb._brand
        assert brand.cursor().shape() == Qt.CursorShape.SizeAllCursor
        local = QPoint(brand.width() // 2, brand.height() // 2)
        global_press = brand.mapToGlobal(local)
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(local),
            QPointF(global_press),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(brand, press)
        delta = QPoint(90, 46)
        move = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(local + delta),
            QPointF(global_press + delta),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(brand, move)
        assert tb.is_dragging()
        assert tb.pos() == start + delta
        release = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(local + delta),
            QPointF(global_press + delta),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(brand, release)
        pump(40)
        assert not tb.is_dragging()
        assert tb.pos() == start + delta
        # 拖动后锚点更新到“学术翻译”按钮的新中心，结果窗将跟随新位置
        assert tb.anchor() == tb.primary_button_center()
        assert tb.anchor() != QPoint(700, 360)

        seen: list[str] = []
        tb.feature_triggered.connect(seen.append)
        tb._feature_buttons[0].click()
        assert seen == ["translate"]
        assert not tb.isVisible()
    finally:
        tb.dismiss()


def test_toolbar_auto_hide_configurable_and_fades_out(qapp) -> None:
    tb = SelectionToolbar()
    tb.set_features(list(FEATURES))
    try:
        # 0 秒 = 不自动消失
        tb.set_auto_hide_seconds(0)
        tb.popup_at(700, 360)
        pump(520)
        assert tb.isVisible()

        # 可配置时长：到点后淡出消失（期间透明度逐渐降低）
        tb.set_auto_hide_seconds(0.35)
        tb.popup_at(700, 360)
        pump(180)
        assert tb.isVisible()
        assert tb.auto_hide_seconds() == pytest.approx(0.35)
        assert wait_until(lambda: tb.windowOpacity() < SelectionToolbar.PANEL_OPACITY - 0.05, timeout=1.2)
        assert wait_until(lambda: not tb.isVisible(), timeout=1.5)

        # 拖拽期间暂停自动消失，松手后重新计时
        tb.set_auto_hide_seconds(0.3)
        tb.popup_at(700, 360)
        pump(180)
        brand = tb._brand
        local = QPoint(brand.width() // 2, brand.height() // 2)
        g = brand.mapToGlobal(local)
        QApplication.sendEvent(
            brand,
            QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(local),
                QPointF(g),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        pump(420)
        assert tb.isVisible() and tb.is_dragging()
        QApplication.sendEvent(
            brand,
            QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                QPointF(local),
                QPointF(g),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            ),
        )
        # 松手后重新计时，很快开始淡出并隐藏
        assert wait_until(lambda: not tb.isVisible(), timeout=1.6)
    finally:
        tb.set_auto_hide_seconds(0)
        tb.dismiss()


def test_controller_toolbar_timeout_follows_config(server, qapp, tmp_path) -> None:
    ctrl, store = _make_controller(server, tmp_path)
    try:
        assert ctrl.toolbar.auto_hide_seconds() == pytest.approx(3.0)
        cfg = ctrl.config.clone()
        cfg.selection.toolbar_timeout = 7
        ctrl._on_config_saved(cfg)
        assert ctrl.toolbar.auto_hide_seconds() == pytest.approx(7.0)
        cfg.selection.toolbar_timeout = 0
        ctrl._on_config_saved(cfg)
        assert ctrl.toolbar.auto_hide_seconds() == pytest.approx(0.0)
        # 新配置从磁盘加载后也生效
        store.save(cfg)
        ctrl2 = AppController(store, store.load())
        try:
            assert ctrl2.toolbar.auto_hide_seconds() == pytest.approx(0.0)
        finally:
            ctrl2.shutdown()
    finally:
        ctrl.shutdown()


def test_result_window_source_column_sentence_hover_and_underline(qapp) -> None:
    from PySide6.QtGui import QTextCursor

    source = (
        "Modern processors use out-of-order execution. "
        "They rely on branch prediction!"
    )
    translated = "现代处理器采用乱序执行。它们依赖分支预测！"
    rw = ResultWindow()
    try:
        rw.show_loading(FEATURES[0], "demo-model", QPoint(520, 260), "简体中文", source_text=source)
        pump(180)
        # 有原文的学术翻译：窗口加宽并准备原文栏（加载页期间内容页未显示，但原文栏已不是隐藏状态）
        assert not rw._source_panel.isHidden()
        assert rw._panel_w == rw.PANEL_W + rw.SOURCE_W
        assert rw.width() == rw.PANEL_W + rw.SOURCE_W + rw.SHADOW_X * 2
        assert rw._source_sentences == [
            "Modern processors use out-of-order execution.",
            "They rely on branch prediction!",
        ]
        assert "翻译完成后" in rw._source_label.text()

        rw.append_delta(translated)
        rw.finish(translated, None, 0, 0)
        pump(220)
        assert rw._stack.currentWidget() is rw._content_page
        assert rw._source_panel.isVisible()
        assert rw._result_block_count >= 1
        assert "悬浮" in rw._source_label.text()
        assert rw._source_caption.text() == ""

        doc = rw._browser.document()
        block = doc.findBlockByNumber(0)
        viewport = rw._browser.viewport()

        def hover_at(offset: int) -> None:
            cursor = QTextCursor(block)
            cursor.setPosition(block.position() + offset)
            point = rw._browser.cursorRect(cursor).center()
            event = QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(point),
                QPointF(viewport.mapToGlobal(point)),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            QApplication.sendEvent(viewport, event)
            pump(20)

        # 悬浮第一句（“乱序”附近）-> 左侧显示第一句原文，并给对应单词 out-of-order 加下划线
        hover_at(7)
        assert rw._source_caption.text() == "1 / 2"
        label = rw._source_label.text()
        assert "Modern processors use" in label
        assert "<u>out-of-order</u>" in label
        assert "branch prediction" not in label

        # 悬浮第二句 -> 切换到第二句原文并更新下划线单词
        hover_at(14)
        assert rw._source_caption.text() == "2 / 2"
        label2 = rw._source_label.text()
        assert label2.startswith("They ")
        assert "branch prediction!" in label2
        assert "<u>rely</u>" in label2
        assert "out-of-order" not in label2

        # 鼠标离开译文区域 -> 恢复提示，不残留上一句
        leave = QEvent(QEvent.Type.Leave)
        QApplication.sendEvent(viewport, leave)
        pump(20)
        assert rw._source_caption.text() == ""
        assert "悬浮" in rw._source_label.text()
        assert "<u>" not in rw._source_label.text()
    finally:
        rw.dismiss(immediate=True)


def test_result_window_source_column_only_for_translate_with_source(qapp) -> None:
    rw = ResultWindow()
    try:
        # 问一问：即使误传原文也不显示原文栏
        rw.show_loading(FEATURES[1], "demo-model", QPoint(520, 240), source_text="Source text.")
        pump(150)
        assert not rw._source_panel.isVisible()
        assert rw._panel_w == rw.PANEL_W
        assert rw.width() == rw.PANEL_W + rw.SHADOW_X * 2

        # 学术翻译但拿不到原文（如空选区/直调）：不展开原文栏，保持旧宽度
        rw.show_loading(FEATURES[0], "demo-model", QPoint(520, 240))
        pump(150)
        assert not rw._source_panel.isVisible()
        assert rw._panel_w == rw.PANEL_W
        rw.append_delta("译文一句。")
        rw.finish("译文一句。", None, 0, 0)
        pump(180)
        assert not rw._source_panel.isVisible()
        assert rw._source_label.text() == ""

        # 切回带原文的学术翻译：原文栏重新准备并加宽，进入内容页后可见
        rw.show_loading(
            FEATURES[0],
            "demo-model",
            QPoint(520, 240),
            source_text="One source sentence.",
        )
        pump(150)
        assert not rw._source_panel.isHidden()
        assert rw._panel_w == rw.PANEL_W + rw.SOURCE_W
        rw.append_delta("一句译文。")
        rw.finish("一句译文。", None, 0, 0)
        pump(160)
        assert rw._source_panel.isVisible()
    finally:
        rw.dismiss(immediate=True)


def test_controller_translate_passes_source_and_hover_shows_sentence(server, qapp, tmp_path) -> None:
    ctrl, store = _make_controller(server, tmp_path)
    try:
        source = (
            "Modern processors use out-of-order execution. "
            "They rely on branch prediction!"
        )
        translated = "现代处理器采用乱序执行。它们依赖分支预测！"
        ctrl.extractor.text = source
        server.scripts.append([translated])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[0].click()
        assert wait_until(lambda: ctrl.result._final_text != "")
        pump(220)

        rw = ctrl.result
        assert rw.isVisible()
        assert rw._source_panel.isVisible()
        assert rw._source_sentences == [
            "Modern processors use out-of-order execution.",
            "They rely on branch prediction!",
        ]
        assert rw._panel_w == rw.PANEL_W + rw.SOURCE_W
        # 窗口整体仍在屏幕工作区内
        area = qapp.primaryScreen().availableGeometry()
        assert rw.x() >= area.left() - rw.SHADOW_X
        assert rw.x() + rw.width() <= area.right() + rw.SHADOW_X + 2
    finally:
        ctrl.shutdown()


def test_controller_explain_has_no_source_column(server, qapp, tmp_path) -> None:
    ctrl, store = _make_controller(server, tmp_path)
    try:
        ctrl.extractor.text = "Explain this paragraph."
        server.scripts.append(["这是讲解内容。"])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        ctrl.toolbar._feature_buttons[1].click()
        assert wait_until(lambda: ctrl.result._final_text != "")
        pump(160)
        rw = ctrl.result
        assert not rw._source_panel.isVisible()
        assert rw._source_sentences == []
        assert rw._panel_w == rw.PANEL_W
    finally:
        ctrl.shutdown()


def test_screenshot_overlay_detection_rules(monkeypatch) -> None:
    from selectgo.win import winutil

    base = {
        "hwnd": 100,
        "process": "code.exe",
        "class_name": "Chrome_WidgetWin_1",
        "exstyle": winutil.WS_EX_TOPMOST,
        "style": winutil.WS_CAPTION,
        "rect": (0, 0, 1920, 1080),
        "monitor": (0, 0, 1920, 1080),
    }
    overlay_fullscreen = dict(
        base,
        exstyle=winutil.WS_EX_TOPMOST | winutil.WS_EX_LAYERED,
        style=0,  # 无标题栏
    )
    # 1) 知名截图工具进程：即使不是全屏浮层也直接跳过（Snipaste 等）
    for proc in ("snipaste.exe", "pixpin.exe", "snippingtool.exe", "screenclippinghost.exe"):
        monkeypatch.setattr(winutil, "_foreground_window_info", lambda p=proc: dict(base, process=p))
        assert winutil.is_screenshot_overlay_foreground() is True

    # 2) 普通应用全屏带标题栏、非分层：不跳过（浏览器 F11 等仍可正常划词）
    monkeypatch.setattr(winutil, "_foreground_window_info", lambda: dict(base))
    assert winutil.is_screenshot_overlay_foreground() is False

    # 3) 无边框置顶分层且铺满显示器：即使进程是 QQ/微信，也视为截图选区浮层
    monkeypatch.setattr(
        winutil,
        "_foreground_window_info",
        lambda: dict(overlay_fullscreen, process="qq.exe", class_name="Overlay"),
    )
    assert winutil.is_screenshot_overlay_foreground() is True

    # 4) 分层置顶但不是全屏（普通悬浮窗/贴图窗）不跳过
    monkeypatch.setattr(
        winutil,
        "_foreground_window_info",
        lambda: dict(overlay_fullscreen, process="qq.exe", rect=(100, 100, 500, 400)),
    )
    assert winutil.is_screenshot_overlay_foreground() is False

    # 5) 类名包含截图关键词直接跳过
    monkeypatch.setattr(
        winutil,
        "_foreground_window_info",
        lambda: dict(base, process="unknown.exe", class_name="SnipasteOverlay"),
    )
    assert winutil.is_screenshot_overlay_foreground() is True

    # 6) 无前台窗口/不可见时不跳过，且异常安全
    monkeypatch.setattr(winutil, "_foreground_window_info", lambda: None)
    assert winutil.is_screenshot_overlay_foreground() is False
    monkeypatch.setattr(winutil, "_foreground_window_info", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert winutil.is_screenshot_overlay_foreground() is False


def test_controller_skips_selection_when_screenshot_overlay_active(server, qapp, tmp_path, monkeypatch) -> None:
    from selectgo.win import winutil as winutil_mod

    ctrl, store = _make_controller(server, tmp_path)
    try:
        ctrl.extractor.text = "这段文字不应该被取走"
        monkeypatch.setattr(winutil_mod, "is_foreground_own_process", lambda: False)
        monkeypatch.setattr(winutil_mod, "is_own_process_at", lambda x, y: False)
        monkeypatch.setattr(winutil_mod, "is_screenshot_overlay_foreground", lambda: True)

        # 模拟在 Snipaste 选区浮层里拖动框选后松开鼠标
        ctrl._on_drag_finished(300, 260, 720, 480, 420)
        pump(120)
        assert not ctrl.toolbar.isVisible()
        assert ctrl.last_extract is None  # 没有调用取词器，也就不会模拟 Ctrl+C 打断截图
        assert ctrl._active_job_id is None

        # 即使已经排入了延迟取词，进入 _extract_and_show 时也会再次拦截
        ctrl._extract_and_show(QPoint(600, 320))
        pump(80)
        assert not ctrl.toolbar.isVisible()
        assert ctrl.last_extract is None

        # 截图浮层结束（前台回到普通应用）后，划词功能恢复正常
        monkeypatch.setattr(winutil_mod, "is_screenshot_overlay_foreground", lambda: False)
        ctrl.extractor.text = "OpenAI 发布了 Windows 版本。"
        server.scripts.append(["[[K0]] released [[K1]] version."])
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        assert ctrl.toolbar.isVisible()
        assert ctrl.last_extract is not None
    finally:
        ctrl.shutdown()


def test_toolbar_copy_button_is_rightmost_and_copies_selection(server, qapp, tmp_path) -> None:
    from selectgo.win.clipboard import capture_clipboard, read_clipboard_text, restore_clipboard

    original = capture_clipboard()
    ctrl, store = _make_controller(server, tmp_path)
    try:
        ctrl.extractor.text = "OpenAI 发布了 Windows 版本。"
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        tb = ctrl.toolbar
        assert tb.isVisible()
        assert tb._copy_button.text() == "复制"
        assert tb._copy_button.toolTip() == "复制选中的文字到剪贴板"
        # 功能按钮仍只有学术翻译/问一问，复制按钮独立放在最右侧
        assert [b.text() for b in tb._feature_buttons] == ["学术翻译", "问一问"]
        last_feature = tb._feature_buttons[-1]
        assert tb._copy_button.mapTo(tb._panel, QPoint(0, 0)).x() > last_feature.mapTo(tb._panel, QPoint(0, 0)).x()

        seen: list[str] = []
        tb.feature_triggered.connect(seen.append)
        tb._copy_button.click()
        pump(40)
        assert read_clipboard_text() == "OpenAI 发布了 Windows 版本。"
        assert seen == []  # 复制不会触发翻译/问答请求
        assert not tb.isVisible()
        assert ctrl._active_job_id is None
    finally:
        ctrl.shutdown()
        if original is not None:
            restore_clipboard(original)


def test_controller_double_click_triggers_selection_but_not_in_screenshot(server, qapp, tmp_path, monkeypatch) -> None:
    from selectgo.win import winutil

    ctrl, store = _make_controller(server, tmp_path)
    try:
        ctrl.extractor.text = "双击选中的段落文本"
        monkeypatch.setattr(winutil, "is_foreground_own_process", lambda: False)
        monkeypatch.setattr(winutil, "is_own_process_at", lambda x, y: False)
        monkeypatch.setattr(winutil, "is_screenshot_overlay_foreground", lambda: False)
        monkeypatch.setattr(winutil, "is_click_trigger_excluded_foreground", lambda: False)

        # 双击（count=2）：去抖后触发取词并弹出按钮条
        ctrl._on_multi_click(600, 320, 2)
        assert ctrl._multi_click_timer.isActive()
        pump(260)
        assert ctrl.toolbar.isVisible()
        assert ctrl.last_extract is not None
        assert ctrl.last_extract.text == "双击选中的段落文本"

        ctrl.toolbar.dismiss()
        ctrl.last_extract = None

        # 连续双击+三击去抖：只处理最后一次，不重复弹两次
        ctrl._on_multi_click(600, 320, 2)
        ctrl._on_multi_click(600, 320, 3)
        pump(260)
        assert ctrl.toolbar.isVisible()
        assert ctrl.last_extract is not None
        ctrl.toolbar.dismiss()
        ctrl.last_extract = None

        # 截图工具浮层前台时（Snipaste 框选/处理中）：双击也不能取词或弹按钮条
        monkeypatch.setattr(winutil, "is_screenshot_overlay_foreground", lambda: True)
        ctrl._on_multi_click(600, 320, 2)
        pump(260)
        assert not ctrl.toolbar.isVisible()
        assert ctrl.last_extract is None

        # 资源管理器里双击通常是打开文件/文件夹，不触发划词
        monkeypatch.setattr(winutil, "is_screenshot_overlay_foreground", lambda: False)
        monkeypatch.setattr(winutil, "is_click_trigger_excluded_foreground", lambda: True)
        ctrl._on_multi_click(600, 320, 2)
        pump(260)
        assert not ctrl.toolbar.isVisible()
        assert ctrl.last_extract is None
    finally:
        ctrl.shutdown()


def test_toolbar_copy_button_is_rightmost_and_copies_selection(server, qapp, tmp_path) -> None:
    from selectgo.win.clipboard import capture_clipboard, read_clipboard_text, restore_clipboard

    original = capture_clipboard()
    ctrl, store = _make_controller(server, tmp_path)
    try:
        ctrl.extractor.text = "OpenAI 发布了 Windows 版本。"
        ctrl._extract_and_show(QPoint(600, 320))
        pump(180)
        tb = ctrl.toolbar
        assert tb.isVisible()
        assert tb._copy_button.text() == "复制"
        assert tb._copy_button.toolTip() == "复制选中的文字到剪贴板"
        # 功能按钮仍只有学术翻译/问一问，复制按钮独立放在最右侧
        assert [b.text() for b in tb._feature_buttons] == ["学术翻译", "问一问"]
        last_feature = tb._feature_buttons[-1]
        assert tb._copy_button.mapTo(tb._panel, QPoint(0, 0)).x() > last_feature.mapTo(tb._panel, QPoint(0, 0)).x()

        seen: list[str] = []
        tb.feature_triggered.connect(seen.append)
        tb._copy_button.click()
        pump(40)
        assert read_clipboard_text() == "OpenAI 发布了 Windows 版本。"
        assert seen == []  # 复制不会触发翻译/问答请求
        assert not tb.isVisible()
        assert ctrl._active_job_id is None
    finally:
        ctrl.shutdown()
        if original is not None:
            restore_clipboard(original)


def test_controller_double_click_triggers_selection_but_not_in_screenshot(server, qapp, tmp_path, monkeypatch) -> None:
    from selectgo.win import winutil

    ctrl, store = _make_controller(server, tmp_path)
    try:
        ctrl.extractor.text = "双击选中的段落文本"
        monkeypatch.setattr(winutil, "is_foreground_own_process", lambda: False)
        monkeypatch.setattr(winutil, "is_own_process_at", lambda x, y: False)
        monkeypatch.setattr(winutil, "is_screenshot_overlay_foreground", lambda: False)
        monkeypatch.setattr(winutil, "is_click_trigger_excluded_foreground", lambda: False)

        # 双击（count=2）：去抖后触发取词并弹出按钮条
        ctrl._on_multi_click(600, 320, 2)
        assert ctrl._multi_click_timer.isActive()
        pump(260)
        assert ctrl.toolbar.isVisible()
        assert ctrl.last_extract is not None
        assert ctrl.last_extract.text == "双击选中的段落文本"

        ctrl.toolbar.dismiss()
        ctrl.last_extract = None

        # 连续双击+三击去抖：只处理最后一次，不重复弹两次
        ctrl._on_multi_click(600, 320, 2)
        ctrl._on_multi_click(600, 320, 3)
        pump(260)
        assert ctrl.toolbar.isVisible()
        assert ctrl.last_extract is not None
        ctrl.toolbar.dismiss()
        ctrl.last_extract = None

        # 截图工具浮层前台时（Snipaste 框选/处理中）：双击也不能取词或弹按钮条
        monkeypatch.setattr(winutil, "is_screenshot_overlay_foreground", lambda: True)
        ctrl._on_multi_click(600, 320, 2)
        pump(260)
        assert not ctrl.toolbar.isVisible()
        assert ctrl.last_extract is None

        # 资源管理器里双击通常是打开文件/文件夹，不触发划词
        monkeypatch.setattr(winutil, "is_screenshot_overlay_foreground", lambda: False)
        monkeypatch.setattr(winutil, "is_click_trigger_excluded_foreground", lambda: True)
        ctrl._on_multi_click(600, 320, 2)
        pump(260)
        assert not ctrl.toolbar.isVisible()
        assert ctrl.last_extract is None
    finally:
        ctrl.shutdown()


def test_controller_auto_update_check_download_and_install_flow(server, qapp, tmp_path, monkeypatch) -> None:
    import sys

    from selectgo import updater

    ctrl, store = _make_controller(server, tmp_path)
    try:
        monkeypatch.delenv("SELECTGO_DISABLE_UPDATE_CHECK", raising=False)
        assert ctrl._act_check_update.text() == "检查更新"
        assert not ctrl._act_install_update.isVisible()

        asset = updater.ReleaseAsset(
            name="SelectGo-Setup-9.9.9.exe",
            download_url="https://example.com/setup.exe",
            size=10,
        )
        info = updater.UpdateInfo("9.9.9", "v9.9.9", "选即 v9.9.9", "notes", "https://example.com", asset)
        installer = tmp_path / "SelectGo-Setup-9.9.9.exe"
        installer.write_bytes(b"fake-setup")

        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(updater, "fetch_latest_release", lambda *a, **k: info)
        monkeypatch.setattr(updater, "download_update", lambda i, *a, **k: installer)

        ctrl.check_for_updates(manual=True)
        assert wait_until(lambda: ctrl._pending_update is not None, timeout=4.0)
        pump(40)
        assert ctrl._pending_update == (info, installer)
        assert ctrl._act_install_update.text() == "安装更新 v9.9.9 并重启"
        assert ctrl._act_install_update.isVisible()
        assert not ctrl._update_checking and not ctrl._update_downloading

        # 点击托盘“安装更新”：调用静默安装器并退出当前程序
        calls: list[tuple] = []
        monkeypatch.setattr(
            updater,
            "launch_installer",
            lambda path, current_exe=None: calls.append((path, current_exe)) or tmp_path / "x.cmd",
        )
        monkeypatch.setattr(ctrl, "shutdown", lambda: None)
        monkeypatch.setattr(QApplication, "quit", staticmethod(lambda: None))
        ctrl._on_install_update_triggered()
        assert calls and calls[0][0] == installer
        assert calls[0][1] == sys.executable

        # 已是最新版本：不产生下载/待安装状态
        ctrl._pending_update = None
        ctrl._act_install_update.setVisible(False)
        monkeypatch.setattr(updater, "fetch_latest_release", lambda *a, **k: updater.UpdateInfo("2.1.0", "v2.1.0", "", "", ""))
        ctrl.check_for_updates(manual=False)
        assert wait_until(lambda: not ctrl._update_checking, timeout=3.0)
        assert ctrl._pending_update is None
        assert not ctrl._act_install_update.isVisible()

        # 检查失败：状态复位，不弹窗崩溃
        monkeypatch.setattr(updater, "fetch_latest_release", lambda *a, **k: (_ for _ in ()).throw(updater.UpdateError("超时")))
        ctrl.check_for_updates(manual=True)
        assert wait_until(lambda: not ctrl._update_checking, timeout=3.0)
        assert ctrl._pending_update is None
    finally:
        ctrl.shutdown()


def test_result_window_reading_font_uses_times_new_roman_and_yahei(qapp) -> None:
    rw = ResultWindow()
    try:
        font = rw._browser.font()
        families = list(font.families())
        assert families[0] == "Times New Roman"
        assert "Microsoft YaHei" in families
        assert font.pixelSize() == 16
        doc_families = list(rw._browser.document().defaultFont().families())
        assert doc_families[0] == "Times New Roman"
        assert "Microsoft YaHei" in doc_families
        qss = rw.styleSheet()
        assert '"Times New Roman", "Microsoft YaHei"' in qss
    finally:
        rw.dismiss(immediate=True)
