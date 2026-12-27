"""设置窗口：通用 / 模型 API / 提示词 / 不翻译词 / 关于。"""

from __future__ import annotations

import os
import threading
from dataclasses import replace

from PySide6.QtCore import QObject, QPoint, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config import (
    ANNOTATION_GUARD,
    API_PRESETS,
    API_ROLES,
    APP_VERSION,
    DEFAULT_GLOSSARY,
    DEFAULT_TARGET_LANGUAGE,
    MAX_CONTEXT_COUNT,
    MAX_TOOLBAR_TIMEOUT,
    METHOD_ANNOTATE,
    METHOD_MASK,
    PROTECTION_METHODS,
    ROLE_CHAT,
    ROLE_TRANSLATE,
    TARGET_LANGUAGE_PRESETS,
    ApiConfig,
    ApiProfile,
    AppConfig,
    ConfigStore,
    DisplayConfig,
    FeatureConfig,
    ProtectionConfig,
    RuleConfig,
    SelectionConfig,
    new_api_id,
    new_rule_id,
    normalize_protection_method,
    parse_glossary_text,
)
from ..features import FEATURES, FeatureSpec
from ..llm import LLMError, is_local_url, normalize_chat_url, test_connection
from ..masking import MaskRule, annotate_text, compile_pattern, mask_options_from_config, mask_text
from ..win import winutil
from ..win.winutil import set_autostart
from . import icons
from .theme import (
    ACCENT,
    DANGER,
    FAINT,
    MUTED,
    SUCCESS,
    TEXT,
    TEXT_2,
    WARNING,
    settings_qss,
    ui_font,
)
from .widgets import (
    ElidedLabel,
    NavButton,
    NumberStepper,
    SegmentedControl,
    SoftComboBox,
    Spinner,
    ToggleSwitch,
)

PAGE_GENERAL = 0
PAGE_API = 1
PAGE_PROMPTS = 2
PAGE_RULES = 3
PAGE_ABOUT = 4

NAV_ITEMS = [
    ("sliders", "通用"),
    ("zap", "模型 API"),
    ("message", "提示词"),
    ("shield", "不翻译词"),
    ("info", "关于"),
]

DEFAULT_RULE_SAMPLE = (
    "Modern processors use out-of-order execution and fine-grained scheduling on Intel platforms. "
    "LLM inference relies on token-level prefill and decode, while the host manages each guest enclave."
)

PROTECTION_METHOD_HINTS = {
    METHOD_MASK: (
        "发送前把命中的词替换为 [[K0]]、[[K1]] 等占位符，译文返回后自动还原为原词；"
        "不依赖模型是否遵循指令，最稳妥（推荐）。"
    ),
    METHOD_ANNOTATE: (
        "在原文中用方括号 [ ] 框住命中的词（例如 [LLM]、[out-of-order]），"
        "并把“方括号里的词不翻译、去掉标注括号”的规则追加进提示词；"
        "译文返回后去掉标注方括号。效果取决于模型是否遵循提示词。"
    ),
}
PROTECTION_METHOD_NOTES = {
    METHOD_MASK: "当前使用屏蔽词方法：命中词 → 占位符 → 译文返回后原样还原；提示词未写占位符要求时会自动追加占位符规则，原文中的现有标记不会被破坏。",
    METHOD_ANNOTATE: "当前使用标注法：命中词在原文中写成 [词]，并自动把以下系统提示词追加到提示词末尾：\n" + ANNOTATION_GUARD,
}


class _TestEmitter(QObject):
    finished = Signal(int, bool, str)


def _repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def _set_invalid(widget: QWidget, flag: bool) -> None:
    if bool(widget.property("invalid")) == flag:
        return
    widget.setProperty("invalid", flag)
    _repolish(widget)


class SettingsWindow(QWidget):
    config_saved = Signal(object)
    update_check_requested = Signal()

    def __init__(self, store: ConfigStore, config: AppConfig) -> None:
        super().__init__(None)
        self._store = store
        self._saved_config = config.clone()
        self._rules: list[RuleConfig] = []
        self._rule_rows: dict[str, dict] = {}
        self._feature_switches: dict[str, ToggleSwitch] = {}
        self._prompts: dict[str, QPlainTextEdit] = {}
        self._prompt_counts: dict[str, QLabel] = {}
        self._loading = True
        self._dirty = False
        self._api_editor_open = False
        self._test_gen = 0
        self._test_emitter: _TestEmitter | None = None
        self._test_thread: threading.Thread | None = None
        self._test_running = False

        self.setWindowTitle("选即 · 设置")
        self.setWindowIcon(icons.brand_icon())
        self.resize(1000, 680)
        self.setMinimumSize(900, 600)
        self.setStyleSheet(settings_qss())
        self.setFont(ui_font(13))

        self._build_ui()
        self._populate(self._saved_config)
        self._center_on_screen()

        # Ctrl+S 保存并应用
        self._save_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Save), self)
        self._save_shortcut.activated.connect(self._save)

    # ================================================================== 构建界面
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_sidebar())

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)

        content = QWidget(self)
        content.setObjectName("contentArea")
        self._content_layout = QVBoxLayout(content)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(0)

        self._stack = QStackedWidget(content)
        self._scrolls: list[QScrollArea] = []
        builders = [
            self._build_general_page,
            self._build_api_page,
            self._build_prompts_page,
            self._build_rules_page,
            self._build_about_page,
        ]
        for builder in builders:
            page = builder()
            scroll = QScrollArea(self._stack)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(page)
            scroll.viewport().setAutoFillBackground(False)
            self._scrolls.append(scroll)
            self._stack.addWidget(scroll)
        self._content_layout.addWidget(self._stack)
        right.addWidget(content, 1)
        right.addWidget(self._build_footer())
        root.addLayout(right, 1)

    def _build_sidebar(self) -> QWidget:
        side = QWidget(self)
        side.setObjectName("sidebar")
        side.setFixedWidth(214)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(16, 22, 14, 18)
        layout.setSpacing(0)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(9)
        logo = QLabel(side)
        logo.setPixmap(icons.brand_pixmap(34))
        logo.setFixedSize(34, 34)
        brand_row.addWidget(logo)
        name = QLabel("选即", side)
        name.setObjectName("brandName")
        brand_row.addWidget(name)
        brand_row.addStretch(1)
        ver = QLabel(f"v{APP_VERSION}", side)
        ver.setObjectName("versionPill")
        brand_row.addWidget(ver)
        layout.addLayout(brand_row)

        tag = QLabel("选中即用的 AI 助手", side)
        tag.setStyleSheet("color: #67738B; font-size: 11.5px; padding-left: 43px; margin-top: 2px;")
        layout.addWidget(tag)
        layout.addSpacing(26)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: list[NavButton] = []
        for index, (icon_name, text) in enumerate(NAV_ITEMS):
            btn = NavButton(icon_name, text, side)
            self._nav_group.addButton(btn, index)
            btn.clicked.connect(lambda _checked=False, i=index: self._go_page(i))
            layout.addWidget(btn)
            if index != len(NAV_ITEMS) - 1:
                layout.addSpacing(4)
            self._nav_buttons.append(btn)
        layout.addStretch(1)

        self._nav_buttons[0].setChecked(True)
        return side

    def _build_footer(self) -> QWidget:
        footer = QFrame(self)
        footer.setObjectName("footer")
        footer.setFixedHeight(66)
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(24, 0, 24, 0)
        layout.setSpacing(9)

        self._footer_icon = QLabel(footer)
        self._footer_icon.setFixedSize(17, 17)
        self._footer_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._footer_icon)

        self._footer_status = QLabel("", footer)
        self._footer_status.setStyleSheet(f"color: {MUTED}; font-size: 12.5px;")
        layout.addWidget(self._footer_status)
        layout.addStretch(1)

        self._discard_btn = QPushButton("撤销修改", footer)
        self._discard_btn.setObjectName("ghostButton")
        self._discard_btn.setIcon(icons.icon("rotate", "#A9B5CC", 14))
        self._discard_btn.setIconSize(QSize(14, 14))
        self._discard_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._discard_btn.setToolTip("放弃未保存的修改，恢复到上次保存的配置")
        self._discard_btn.clicked.connect(self._discard_changes)
        layout.addWidget(self._discard_btn)

        self._save_btn = QPushButton("保存并应用", footer)
        self._save_btn.setObjectName("primaryButton")
        self._save_btn.setIcon(icons.icon("check", "#0A0D15", 15))
        self._save_btn.setIconSize(QSize(15, 15))
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.clicked.connect(self._save)
        layout.addWidget(self._save_btn)
        return footer

    # ------------------------------------------------------------------ 通用页
    def _new_page(self, title: str, subtitle: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        page.setObjectName("pageBody")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(34, 26, 34, 28)
        layout.setSpacing(14)
        title_label = QLabel(title, page)
        title_label.setObjectName("pageTitle")
        sub_label = QLabel(subtitle, page)
        sub_label.setObjectName("pageSubtitle")
        sub_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(sub_label)
        layout.addSpacing(2)
        return page, layout

    def _new_card(self) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(4)
        return card, layout

    def _card_header(self, layout: QVBoxLayout, title: str, desc: str = "", parent: QWidget | None = None) -> None:
        title_label = QLabel(title, parent or layout.parentWidget())
        title_label.setObjectName("cardTitle")
        layout.addWidget(title_label)
        if desc:
            desc_label = QLabel(desc, parent or layout.parentWidget())
            desc_label.setObjectName("cardDesc")
            desc_label.setWordWrap(True)
            layout.addWidget(desc_label)

    def _icon_badge(self, icon_name: str, color: str, size: int = 30, neutral: bool = False) -> QFrame:
        badge = QFrame()
        badge.setObjectName("iconBadgeNeutral" if neutral else "iconBadge")
        badge.setFixedSize(size, size)
        bl = QHBoxLayout(badge)
        bl.setContentsMargins(0, 0, 0, 0)
        label = QLabel(badge)
        label.setPixmap(icons.pixmap(icon_name, color, int(size * 0.55)))
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bl.addWidget(label)
        return badge

    def _setting_row(self, title: str, desc: str, control: QWidget, parent: QWidget) -> QWidget:
        row = QWidget(parent)
        hl = QHBoxLayout(row)
        hl.setContentsMargins(0, 10, 0, 10)
        hl.setSpacing(16)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        t = QLabel(title, row)
        t.setObjectName("rowTitle")
        d = QLabel(desc, row)
        d.setObjectName("rowDesc")
        d.setWordWrap(True)
        texts.addWidget(t)
        texts.addWidget(d)
        hl.addLayout(texts, 1)
        hl.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _row_sep(self, parent: QWidget) -> QFrame:
        sep = QFrame(parent)
        sep.setObjectName("rowSep")
        sep.setFixedHeight(1)
        return sep

    def _info_badge(self, tooltip: str, parent: QWidget) -> QLabel:
        """小感叹号标志：鼠标悬停时显示解释文字，避免页面上堆放大段说明。"""
        badge = QLabel("!", parent)
        badge.setObjectName("infoBadge")
        badge.setFixedSize(16, 16)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setToolTip(tooltip)
        badge.setCursor(Qt.CursorShape.WhatsThisCursor)
        return badge

    def _title_row(self, title: str, info: str, parent: QWidget) -> QWidget:
        """带小感叹号说明的标题行。"""
        holder = QWidget(parent)
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(6)
        label = QLabel(title, holder)
        label.setObjectName("cardTitle")
        hl.addWidget(label, 0, Qt.AlignmentFlag.AlignVCenter)
        if info:
            hl.addWidget(self._info_badge(info, holder), 0, Qt.AlignmentFlag.AlignVCenter)
        hl.addStretch(1)
        return holder

    def _compact_row(self, title: str, info: str, control: QWidget, parent: QWidget) -> QWidget:
        """只显示标题（+ 感叹号说明）与右侧控件的紧凑设置行。"""
        row = QWidget(parent)
        hl = QHBoxLayout(row)
        hl.setContentsMargins(0, 10, 0, 10)
        hl.setSpacing(8)
        t = QLabel(title, row)
        t.setObjectName("rowTitle")
        hl.addWidget(t, 0, Qt.AlignmentFlag.AlignVCenter)
        if info:
            hl.addWidget(self._info_badge(info, row), 0, Qt.AlignmentFlag.AlignVCenter)
        hl.addStretch(1)
        hl.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _build_general_page(self) -> QWidget:
        page, layout = self._new_page("通用", "划词方式、启动行为与功能开关。")

        hero = QFrame(page)
        hero.setObjectName("card")
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(20, 18, 20, 18)
        hl.setSpacing(16)
        big_logo = QLabel(hero)
        big_logo.setPixmap(icons.brand_pixmap(46))
        big_logo.setFixedSize(46, 46)
        hl.addWidget(big_logo)
        texts = QVBoxLayout()
        texts.setSpacing(4)
        hero_title = QLabel("选中即用，快人一步", hero)
        hero_title.setObjectName("heroTitle")
        hero_desc = QLabel(
            "应用默认静默驻留系统托盘；在任意应用中拖动选中文字并松开鼠标，“学术翻译”按钮会直接出现在指针下；"
            "结果窗可拖动、可钉住置顶、可继续追问，点击窗外淡出消失。",
            hero,
        )
        hero_desc.setObjectName("heroDesc")
        hero_desc.setWordWrap(True)
        texts.addWidget(hero_title)
        texts.addWidget(hero_desc)
        hl.addLayout(texts, 1)
        self._hero_pill = QLabel("划词已开启", hero)
        self._hero_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hl.addWidget(self._hero_pill, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(hero)

        card, cl = self._new_card()
        self._card_header(cl, "划词行为", "选即静默驻留系统托盘，右键托盘图标打开设置；只有拖动选中文本才会触发按钮条。")
        cl.addSpacing(2)

        self._selection_switch = ToggleSwitch(True)
        self._selection_switch.toggled.connect(self._on_listen_toggled)
        cl.addWidget(
            self._setting_row(
                "启用划词翻译",
                "关闭后拖动选中不再弹出按钮条，其他设置保持不变。",
                self._selection_switch,
                card,
            )
        )
        cl.addWidget(self._row_sep(card))

        self._autostart_switch = ToggleSwitch(True)
        self._autostart_switch.toggled.connect(self._mark_dirty)
        cl.addWidget(
            self._setting_row(
                "开机自动启动（静默）",
                "登录 Windows 后自动在系统托盘静默运行（不弹窗、不打开设置）；需要改设置时右键托盘图标即可。",
                self._autostart_switch,
                card,
            )
        )
        cl.addWidget(self._row_sep(card))

        self._auto_update_switch = ToggleSwitch(True)
        self._auto_update_switch.setToolTip("启动后自动检查并下载新版本安装包")
        self._auto_update_switch.toggled.connect(self._mark_dirty)
        cl.addWidget(
            self._setting_row(
                "自动检查并下载更新",
                "启动后在后台检查 GitHub Releases 最新版本；发现新版本自动下载安装包，并在托盘提示「安装更新并重启」。"
                "关闭后仍可在托盘菜单或“关于”页手动检查更新。",
                self._auto_update_switch,
                card,
            )
        )
        cl.addWidget(self._row_sep(card))

        self._max_chars_spin = NumberStepper(200, 20000, 200, " 字", card)
        self._max_chars_spin.setToolTip("超过该长度的选区会被忽略")
        self._max_chars_spin.valueChanged.connect(self._mark_dirty)
        cl.addWidget(
            self._setting_row(
                "最大选中长度",
                "超过该长度的选区会被忽略，避免误选整页内容触发请求。",
                self._max_chars_spin,
                card,
            )
        )
        cl.addWidget(self._row_sep(card))

        self._toolbar_timeout_spin = NumberStepper(0, MAX_TOOLBAR_TIMEOUT, 1, " 秒", card)
        self._toolbar_timeout_spin.setToolTip("划词后按钮条停留时间；0 秒表示不自动消失，默认 3 秒")
        self._toolbar_timeout_spin.valueChanged.connect(self._mark_dirty)
        cl.addWidget(
            self._setting_row(
                "按钮条自动消失",
                "划词后若在该时间内没有点击任何功能按钮，悬浮按钮条会自动淡出消失；"
                "设为 0 秒则保持显示。默认 3 秒，可设 0–30 秒。",
                self._toolbar_timeout_spin,
                card,
            )
        )
        cl.addWidget(self._row_sep(card))

        self._context_spin = NumberStepper(0, MAX_CONTEXT_COUNT, 1, " 条", card)
        self._context_spin.setToolTip("设为 0 可关闭翻译上下文；默认 3 条")
        self._context_spin.valueChanged.connect(self._mark_dirty)
        cl.addWidget(
            self._setting_row(
                "翻译上下文记录数",
                "每次学术翻译时，附带最近 N 次已完成的翻译记录（原文 + 译文）作为参考，帮助模型保持术语与语境一致；"
                "这些记录仅作参照、不会再次翻译或输出，仅在本次运行期间保存在内存中。默认 3 条，最小 0（关闭）。",
                self._context_spin,
                card,
            )
        )
        layout.addWidget(card)

        card2, cl2 = self._new_card()
        self._card_header(cl2, "已启用功能", "按钮条按固定顺序展示已开启的功能，至少保留一个；模型可在“模型 API”页按功能分配，提示词可在“提示词”页分别定制。")
        cl2.addSpacing(2)
        for index, spec in enumerate(FEATURES):
            row = QWidget(card2)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 10, 0, 10)
            rl.setSpacing(12)
            rl.addWidget(self._icon_badge(spec.icon, "#AFC1FF", 30))
            texts = QVBoxLayout()
            texts.setSpacing(3)
            t = QLabel(spec.name, row)
            t.setObjectName("rowTitle")
            d = QLabel(spec.description, row)
            d.setObjectName("rowDesc")
            d.setWordWrap(True)
            texts.addWidget(t)
            texts.addWidget(d)
            rl.addLayout(texts, 1)
            sw = ToggleSwitch(True)
            sw.toggled.connect(self._mark_dirty)
            rl.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
            self._feature_switches[spec.id] = sw
            cl2.addWidget(row)
            if index != len(FEATURES) - 1:
                cl2.addWidget(self._row_sep(card2))
        layout.addWidget(card2)

        fmt_card, fl = self._new_card()
        self._card_header(fl, "译文显示", "只影响结果浮窗的排版，不改变复制的原文/译文；结果字号固定加大到 16px 并加宽行距。")
        fl.addSpacing(2)
        self._fmt_paragraphs_switch = ToggleSwitch(True)
        self._fmt_paragraphs_switch.setToolTip("按语义自动分段")
        self._fmt_paragraphs_switch.toggled.connect(self._mark_dirty)
        fl.addWidget(
            self._setting_row(
                "按语义自动分段",
                "较长的结果按句子与语义转折词（此外、因此、However 等）自动分成多个段落，短文本保持原样。",
                self._fmt_paragraphs_switch,
                fmt_card,
            )
        )
        fl.addWidget(self._row_sep(fmt_card))
        self._fmt_bold_switch = ToggleSwitch(True)
        self._fmt_bold_switch.setToolTip("关键词加粗")
        self._fmt_bold_switch.toggled.connect(self._mark_dirty)
        fl.addWidget(
            self._setting_row(
                "关键词加粗",
                "自动加粗术语表词汇、大写缩写（LLM、CXL）、连字符术语（out-of-order）与模型用 **加粗** 标出的词。",
                self._fmt_bold_switch,
                fmt_card,
            )
        )
        layout.addWidget(fmt_card)

        steps = QFrame(page)
        steps.setObjectName("softPanel")
        sl = QHBoxLayout(steps)
        sl.setContentsMargins(16, 12, 16, 12)
        sl.setSpacing(8)
        step_texts = ["拖动选中文字", "点击学术翻译 / 问一问", "查看结果、复制或继续追问"]
        for i, text in enumerate(step_texts):
            chip = QLabel(f"{i + 1}", steps)
            chip.setFixedSize(19, 19)
            chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chip.setStyleSheet(
                "background: #1E2A46; color: #A9BCFF; border-radius: 9px; font-size: 11px; font-weight: 700;"
            )
            sl.addWidget(chip)
            lbl = QLabel(text, steps)
            lbl.setObjectName("stepText")
            sl.addWidget(lbl)
            if i != len(step_texts) - 1:
                arrow = QLabel("→", steps)
                arrow.setObjectName("stepArrow")
                sl.addSpacing(4)
                sl.addWidget(arrow)
                sl.addSpacing(4)
        sl.addStretch(1)
        layout.addWidget(steps)
        layout.addSpacing(96)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ API 页
    def _field(self, layout: QVBoxLayout, label: str, widget: QWidget, hint: str = "", parent: QWidget | None = None) -> None:
        holder = parent or layout.parentWidget()
        lbl = QLabel(label, holder)
        lbl.setObjectName("fieldLabel")
        layout.addWidget(lbl)
        layout.addWidget(widget)
        if hint:
            h = QLabel(hint, holder)
            h.setObjectName("hint")
            h.setWordWrap(True)
            layout.addWidget(h)

    def _build_api_page(self) -> QWidget:
        page, layout = self._new_page(
            "模型 API",
            "可保存多套模型配置并选择一套启用；学术翻译与问一问 / 多轮问答也可以分别使用不同的配置。",
        )

        # ---------------- 配置列表
        list_card, ll = self._new_card()
        head = QHBoxLayout()
        head.setSpacing(10)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        title = QLabel("我的模型配置", list_card)
        title.setObjectName("cardTitle")
        texts.addWidget(title)
        head.addLayout(texts, 1)
        self._add_api_btn = QPushButton(" 新增配置", list_card)
        self._add_api_btn.setObjectName("ghostButton")
        self._add_api_btn.setIcon(icons.icon("plus", "#9DB1FF", 15))
        self._add_api_btn.setIconSize(QSize(15, 15))
        self._add_api_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_api_btn.setToolTip("复制当前配置的地址、模型与超时，新建一套独立配置")
        self._add_api_btn.clicked.connect(self._add_api_profile)
        head.addWidget(self._add_api_btn, 0, Qt.AlignmentFlag.AlignTop)
        ll.addLayout(head)
        ll.addSpacing(6)
        self._api_list_host = QWidget(list_card)
        self._api_list_layout = QVBoxLayout(self._api_list_host)
        self._api_list_layout.setContentsMargins(0, 0, 0, 0)
        self._api_list_layout.setSpacing(8)
        ll.addWidget(self._api_list_host)
        layout.addWidget(list_card)

        # ---------------- 编辑配置（默认隐藏：点击列表中的「编辑」或「新增配置」才展开）
        conn_card, cl = self._new_card()
        self._api_edit_card = conn_card
        edit_head = QHBoxLayout()
        edit_head.setSpacing(8)
        self._api_edit_title = QLabel("编辑配置", conn_card)
        self._api_edit_title.setObjectName("cardTitle")
        edit_head.addWidget(self._api_edit_title)
        self._api_edit_badge = QLabel("当前启用", conn_card)
        self._api_edit_badge.setObjectName("activeBadge")
        edit_head.addWidget(self._api_edit_badge)
        edit_head.addStretch(1)
        self._api_edit_close_btn = QPushButton("完成", conn_card)
        self._api_edit_close_btn.setObjectName("ghostButton")
        self._api_edit_close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._api_edit_close_btn.setToolTip("收起编辑区（修改会保留在上方列表里，记得保存并应用）")
        self._api_edit_close_btn.clicked.connect(self._close_api_editor)
        edit_head.addWidget(self._api_edit_close_btn)
        cl.addLayout(edit_head)
        edit_desc = QLabel(
            "兼容 DeepSeek、OpenAI、通义千问、智谱 GLM、Kimi、硅基流动、Ollama 等 Chat Completions 服务；"
            "修改会立即记录到上方列表，点击底部「保存并应用」后写入配置文件。",
            conn_card,
        )
        edit_desc.setObjectName("cardDesc")
        edit_desc.setWordWrap(True)
        cl.addWidget(edit_desc)
        cl.addSpacing(8)

        self._api_name_edit = QLineEdit(conn_card)
        self._api_name_edit.setPlaceholderText("给这套配置起个名字，例如 DeepSeek 主力 / Kimi 问答")
        self._api_name_edit.setMaxLength(40)
        self._api_name_edit.textEdited.connect(self._on_api_field_edited)
        self._field(cl, "配置名称", self._api_name_edit, "名称只用于在列表和功能分配下拉框中识别。", conn_card)
        cl.addSpacing(6)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(10)
        p_label = QLabel("服务预设", conn_card)
        p_label.setObjectName("fieldLabel")
        preset_row.addWidget(p_label)
        self._preset_combo = SoftComboBox(conn_card)
        for name, _url, _model in API_PRESETS:
            self._preset_combo.addItem(name)
        self._preset_combo.addItem("自定义")
        self._preset_combo.setFixedWidth(190)
        self._preset_combo.currentTextChanged.connect(self._on_preset_changed)
        preset_row.addWidget(self._preset_combo)
        p_hint = QLabel("切换预设会覆盖当前配置的 API 地址与模型名称", conn_card)
        p_hint.setObjectName("hint")
        preset_row.addWidget(p_hint)
        preset_row.addStretch(1)
        cl.addLayout(preset_row)
        cl.addSpacing(8)

        self._url_edit = QLineEdit(conn_card)
        self._url_edit.setPlaceholderText("https://api.deepseek.com/v1")
        self._url_edit.textEdited.connect(self._on_api_field_edited)
        self._url_edit.textChanged.connect(self._on_url_changed)
        self._field(
            cl,
            "API 地址",
            self._url_edit,
            "可填写到 /v1，也可直接粘贴完整的 /chat/completions 地址；未带路径时会自动补全 /v1/chat/completions。",
            conn_card,
        )
        self._url_preview = QLabel("", conn_card)
        self._url_preview.setObjectName("mono")
        self._url_preview.setWordWrap(True)
        self._url_preview.setStyleSheet("color: #74819A; padding-left: 2px;")
        cl.addWidget(self._url_preview)
        cl.addSpacing(6)

        key_holder = QWidget(conn_card)
        key_row = QHBoxLayout(key_holder)
        key_row.setContentsMargins(0, 0, 0, 0)
        self._key_edit = QLineEdit(key_holder)
        self._key_edit.setPlaceholderText("sk-...（本地 Ollama 可留空）")
        self._key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_edit.textEdited.connect(self._on_api_field_edited)
        key_row.addWidget(self._key_edit, 1)
        self._eye_action = QAction(icons.icon("eye", "#8E9AB2", 16), "显示密钥", self._key_edit)
        self._eye_action.setCheckable(True)
        self._eye_action.setToolTip("显示 / 隐藏密钥")
        self._eye_action.toggled.connect(self._on_toggle_key_visibility)
        self._key_edit.addAction(self._eye_action, QLineEdit.ActionPosition.TrailingPosition)
        self._field(
            cl,
            "API Key",
            key_holder,
            "密钥只保存在本机配置文件中，仅发送给你填写的模型服务；本地 Ollama 等无需密钥的服务可留空。",
            conn_card,
        )
        cl.addSpacing(6)

        self._model_edit = QLineEdit(conn_card)
        self._model_edit.setPlaceholderText("deepseek-chat")
        self._model_edit.textEdited.connect(self._on_api_field_edited)
        self._field(
            cl,
            "模型名称",
            self._model_edit,
            "例如 deepseek-chat、gpt-4o-mini、qwen-plus、glm-4-flash、qwen2.5:7b。",
            conn_card,
        )
        cl.addSpacing(6)

        timeout_holder = QWidget(conn_card)
        t_row = QHBoxLayout(timeout_holder)
        t_row.setContentsMargins(0, 0, 0, 0)
        t_row.setSpacing(12)
        self._timeout_spin = NumberStepper(10, 180, 5, " 秒", timeout_holder)
        self._timeout_spin.valueChanged.connect(self._on_api_field_edited)
        t_row.addWidget(self._timeout_spin)
        t_hint = QLabel("请求在无响应超过该时间后中断，默认 45 秒。", timeout_holder)
        t_hint.setObjectName("hint")
        t_row.addWidget(t_hint)
        t_row.addStretch(1)
        lbl = QLabel("超时时间", conn_card)
        lbl.setObjectName("fieldLabel")
        cl.addWidget(lbl)
        cl.addWidget(timeout_holder)
        cl.addSpacing(8)

        test_row = QHBoxLayout()
        test_row.setSpacing(9)
        self._test_btn = QPushButton("测试连接", conn_card)
        self._test_btn.setObjectName("ghostButton")
        self._test_btn.setIcon(icons.icon("zap", "#9DB1FF", 15))
        self._test_btn.setIconSize(QSize(15, 15))
        self._test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._test_btn.setToolTip("用当前编辑中的地址、密钥与模型发送一条最小请求，不会保存设置")
        self._test_btn.clicked.connect(self._start_test)
        test_row.addWidget(self._test_btn)
        self._test_spinner = Spinner(16, "#839DFF", conn_card)
        self._test_spinner.hide()
        test_row.addWidget(self._test_spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        self._test_status = QLabel("", conn_card)
        self._test_status.setWordWrap(True)
        self._test_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._test_status.setStyleSheet("font-size: 12px;")
        self._test_status.hide()
        test_row.addWidget(self._test_status, 1)
        test_row.addStretch(1)
        cl.addLayout(test_row)
        conn_card.setVisible(False)
        layout.addWidget(conn_card)

        # ---------------- 功能分配
        assign_card, al = self._new_card()
        self._card_header(
            al,
            "功能使用的配置",
            "未单独指定时跟随“当前启用”的配置；可以为学术翻译与问一问 / 多轮问答分别挑选不同的模型配置。",
            assign_card,
        )
        al.addSpacing(4)
        self._translate_api_combo = SoftComboBox(assign_card)
        self._translate_api_combo.setFixedWidth(288)
        self._translate_api_combo.setToolTip("学术翻译使用的模型配置")
        self._translate_api_combo.currentIndexChanged.connect(
            lambda _i: self._on_role_combo_changed(ROLE_TRANSLATE)
        )
        al.addWidget(
            self._setting_row(
                "学术翻译",
                "选中文字后点击“学术翻译”发起的请求使用这套配置。",
                self._translate_api_combo,
                assign_card,
            )
        )
        al.addWidget(self._row_sep(assign_card))
        self._chat_api_combo = SoftComboBox(assign_card)
        self._chat_api_combo.setFixedWidth(288)
        self._chat_api_combo.setToolTip("问一问与结果下方多轮追问使用的模型配置")
        self._chat_api_combo.currentIndexChanged.connect(
            lambda _i: self._on_role_combo_changed(ROLE_CHAT)
        )
        al.addWidget(
            self._setting_row(
                "问一问 / 多轮问答",
                "“问一问”首轮回答，以及结果浮窗里继续追问时的多轮对话，共用这套配置。",
                self._chat_api_combo,
                assign_card,
            )
        )
        layout.addWidget(assign_card)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ 多 API 配置管理
    def _profile_by_id(self, profile_id: str) -> ApiProfile | None:
        for profile in self._api_profiles:
            if profile.id == profile_id:
                return profile
        return None

    def _profile_for_role(self, role: str) -> ApiProfile | None:
        profile = self._profile_by_id(self._role_api_ids.get(role, ""))
        if profile is not None:
            return profile
        return self._profile_by_id(self._active_api_id) or (
            self._api_profiles[0] if self._api_profiles else None
        )

    def _refresh_api_rows(self) -> None:
        while self._api_list_layout.count():
            item = self._api_list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._api_rows = {}
        for profile in self._api_profiles:
            row = QFrame(self._api_list_host)
            row.setObjectName("apiRow")
            row.setProperty("selected", self._api_editor_open and profile.id == self._selected_api_id)
            row.setProperty("active", profile.id == self._active_api_id)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(12, 9, 8, 9)
            rl.setSpacing(8)
            mark = QLabel(row)
            mark.setFixedSize(8, 8)
            mark.setStyleSheet(
                "background: #45DDA0; border-radius: 4px;"
                if profile.id == self._active_api_id
                else "background: #3C4860; border-radius: 4px;"
            )
            rl.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(2)
            name_row = QHBoxLayout()
            name_row.setSpacing(6)
            name_label = QLabel(profile.name, row)
            name_label.setObjectName("rowTitle")
            name_row.addWidget(name_label)
            if profile.id == self._active_api_id:
                badge = QLabel("当前启用", row)
                badge.setObjectName("activeBadge")
                name_row.addWidget(badge)
            if self._role_api_ids.get(ROLE_TRANSLATE) == profile.id:
                badge = QLabel("学术翻译", row)
                badge.setObjectName("roleBadge")
                name_row.addWidget(badge)
            if self._role_api_ids.get(ROLE_CHAT) == profile.id:
                badge = QLabel("问一问", row)
                badge.setObjectName("roleBadge")
                name_row.addWidget(badge)
            name_row.addStretch(1)
            texts.addLayout(name_row)
            meta = QLabel(
                f"{profile.model.strip() or '未填模型'}  ·  {profile.base_url.strip() or '未填 API 地址'}",
                row,
            )
            meta.setObjectName("rowDesc")
            meta.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            texts.addWidget(meta)
            rl.addLayout(texts, 1)

            edit_btn = QPushButton("编辑", row)
            edit_btn.setObjectName("linkButton")
            edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            edit_btn.setToolTip("在下方编辑这套配置")
            edit_btn.clicked.connect(lambda _c=False, pid=profile.id: self._select_api_profile(pid))
            rl.addWidget(edit_btn)

            if profile.id == self._active_api_id:
                active_btn = QPushButton("已启用", row)
                active_btn.setObjectName("activePill")
                active_btn.setEnabled(False)
                active_btn.setToolTip("当前启用的配置")
            else:
                active_btn = QPushButton("启用", row)
                active_btn.setObjectName("enableBtn")
                active_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                active_btn.setToolTip("把这套配置设为当前启用")
                active_btn.clicked.connect(lambda _c=False, pid=profile.id: self._set_active_api(pid))
            rl.addWidget(active_btn)

            del_btn = QPushButton(row)
            del_btn.setObjectName("dangerIconButton")
            del_btn.setIcon(icons.icon("trash", "#C08A96", 15))
            del_btn.setIconSize(QSize(15, 15))
            del_btn.setFixedSize(28, 28)
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.setToolTip("删除这套配置" if len(self._api_profiles) > 1 else "至少保留一套配置")
            del_btn.setEnabled(len(self._api_profiles) > 1)
            del_btn.clicked.connect(lambda _c=False, pid=profile.id: self._delete_api_profile(pid))
            rl.addWidget(del_btn)
            self._api_list_layout.addWidget(row)
            self._api_rows[profile.id] = {
                "row": row,
                "name": name_label,
                "meta": meta,
                "edit": edit_btn,
                "active": active_btn,
                "delete": del_btn,
            }

    def _refresh_role_combos(self) -> None:
        active = self._profile_by_id(self._active_api_id)
        active_name = active.name if active is not None else "当前启用"
        for role, combo in (
            (ROLE_TRANSLATE, self._translate_api_combo),
            (ROLE_CHAT, self._chat_api_combo),
        ):
            current = self._role_api_ids.get(role, "")
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem(f"跟随当前启用 · {active_name}", "")
                for profile in self._api_profiles:
                    combo.addItem(profile.name, profile.id)
                idx = combo.findData(current)
                if idx < 0:
                    idx = 0
                combo.setCurrentIndex(idx)
            self._role_api_ids[role] = str(combo.currentData() or "")

    def _load_profile_into_editor(self, profile: ApiProfile | None = None) -> None:
        if profile is None:
            profile = self._profile_by_id(self._selected_api_id)
        if profile is None:
            profile = self._api_profiles[0] if self._api_profiles else None
        if profile is None:
            return
        previous_loading = self._loading
        self._loading = True
        try:
            self._selected_api_id = profile.id
            self._api_name_edit.setText(profile.name)
            self._url_edit.setText(profile.base_url)
            self._key_edit.setText(profile.api_key)
            self._model_edit.setText(profile.model)
            self._timeout_spin.setValue(int(profile.timeout))
            self._select_preset_for(profile.base_url, profile.model)
            self._update_url_preview()
            self._reset_test_ui()
            self._api_edit_title.setText(f"编辑配置 · {profile.name}")
            self._api_edit_badge.setVisible(profile.id == self._active_api_id)
        finally:
            self._loading = previous_loading

    def _sync_editor_to_profile(self) -> None:
        if self._loading:
            return
        profile = self._profile_by_id(self._selected_api_id)
        if profile is None:
            return
        profile.name = self._api_name_edit.text().strip() or "未命名配置"
        profile.base_url = self._url_edit.text().strip()
        profile.api_key = self._key_edit.text().strip()
        profile.model = self._model_edit.text().strip()
        profile.timeout = int(self._timeout_spin.value())

    def _open_api_editor(self, profile_id: str) -> None:
        """展开「编辑配置」卡片并把指定配置载入编辑器。"""
        profile = self._profile_by_id(profile_id)
        if profile is None:
            return
        if self._api_editor_open and self._selected_api_id and self._selected_api_id != profile_id:
            self._sync_editor_to_profile()
        self._api_editor_open = True
        self._api_edit_card.setVisible(True)
        self._load_profile_into_editor(profile)
        self._refresh_api_rows()
        QTimer.singleShot(0, self._scroll_to_api_editor)

    def _scroll_to_api_editor(self) -> None:
        try:
            self._scrolls[PAGE_API].ensureWidgetVisible(self._api_edit_card, 20, 24)
        except RuntimeError:
            pass

    def _close_api_editor(self) -> None:
        self._sync_editor_to_profile()
        self._api_editor_open = False
        self._api_edit_card.setVisible(False)
        self._api_edit_title.setText("编辑配置")
        self._api_edit_badge.setVisible(False)
        self._refresh_api_rows()

    def _select_api_profile(self, profile_id: str) -> None:
        profile = self._profile_by_id(profile_id)
        if profile is None:
            return
        if profile_id == self._selected_api_id and self._api_editor_open:
            self._scroll_to_api_editor()
            return
        self._open_api_editor(profile_id)

    def _add_api_profile(self) -> None:
        base = self._profile_by_id(self._selected_api_id) or self._profile_by_id(self._active_api_id)
        names = {p.name for p in self._api_profiles}
        index = 1
        while f"新配置 {index}" in names:
            index += 1
        profile = ApiProfile(
            id=new_api_id(),
            name=f"新配置 {index}",
            base_url=base.base_url if base is not None else "https://api.deepseek.com/v1",
            api_key="",
            model=base.model if base is not None else "deepseek-chat",
            timeout=base.timeout if base is not None else 45,
        )
        self._sync_editor_to_profile()
        self._api_profiles.append(profile)
        self._api_editor_open = True
        self._api_edit_card.setVisible(True)
        self._load_profile_into_editor(profile)
        self._refresh_api_rows()
        self._refresh_role_combos()
        self._mark_dirty()
        self._set_footer_status(f"已新增「{profile.name}」，填写后记得保存并应用。", "hint")
        QTimer.singleShot(0, self._scroll_to_api_editor)
        QTimer.singleShot(0, self._focus_new_api_name)

    def _focus_new_api_name(self) -> None:
        try:
            self._api_name_edit.setFocus(Qt.FocusReason.OtherFocusReason)
            self._api_name_edit.selectAll()
        except RuntimeError:
            pass

    def _delete_api_profile(self, profile_id: str) -> None:
        if len(self._api_profiles) <= 1:
            self._set_footer_status("至少保留一套模型配置。", "error")
            return
        removed = self._profile_by_id(profile_id)
        if removed is None:
            return
        self._api_profiles = [p for p in self._api_profiles if p.id != profile_id]
        for role, _label in API_ROLES:
            if self._role_api_ids.get(role) == profile_id:
                self._role_api_ids[role] = ""
        if self._active_api_id == profile_id:
            self._active_api_id = self._api_profiles[0].id
        if self._selected_api_id == profile_id:
            self._selected_api_id = self._active_api_id
            self._load_profile_into_editor(self._profile_by_id(self._selected_api_id))
            if not self._api_editor_open:
                self._api_edit_title.setText("编辑配置")
                self._api_edit_badge.setVisible(False)
        self._refresh_api_rows()
        self._refresh_role_combos()
        self._mark_dirty()
        self._set_footer_status(f"已删除「{removed.name}」，保存并应用后生效。", "hint")

    def _set_active_api(self, profile_id: str) -> None:
        profile = self._profile_by_id(profile_id)
        if profile is None or self._active_api_id == profile_id:
            return
        self._active_api_id = profile_id
        if self._api_editor_open and self._selected_api_id != profile_id:
            self._sync_editor_to_profile()
        self._selected_api_id = profile_id
        self._load_profile_into_editor(profile)
        if not self._api_editor_open:
            self._api_edit_title.setText("编辑配置")
            self._api_edit_badge.setVisible(False)
        self._refresh_api_rows()
        self._refresh_role_combos()
        self._mark_dirty()
        self._set_footer_status(f"已切换当前启用的配置为「{profile.name}」。", "hint")

    def _on_role_combo_changed(self, role: str) -> None:
        if self._loading:
            return
        combo = self._translate_api_combo if role == ROLE_TRANSLATE else self._chat_api_combo
        self._role_api_ids[role] = str(combo.currentData() or "")
        self._refresh_api_rows()
        self._mark_dirty()

    # ------------------------------------------------------------------ 提示词页
    def _build_prompts_page(self) -> QWidget:
        page, layout = self._new_page("提示词", "按你的习惯定义翻译与解释的风格；修改只影响之后发起的请求。")

        tgt_card, tl = self._new_card()
        row = QHBoxLayout()
        row.setSpacing(16)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        tt = QLabel("目标语言", tgt_card)
        tt.setObjectName("cardTitle")
        td = QLabel("替换提示词里的 {target_language} 变量；可直接输入任意语言，例如「粤语」「Italian」。", tgt_card)
        td.setObjectName("cardDesc")
        td.setWordWrap(True)
        texts.addWidget(tt)
        texts.addWidget(td)
        row.addLayout(texts, 1)
        self._target_combo = SoftComboBox(tgt_card)
        self._target_combo.setEditable(True)
        self._target_combo.addItems(TARGET_LANGUAGE_PRESETS)
        self._target_combo.setFixedWidth(190)
        self._target_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._target_combo.currentTextChanged.connect(self._mark_dirty)
        row.addWidget(self._target_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        tl.addLayout(row)
        layout.addWidget(tgt_card)

        for spec in FEATURES:
            layout.addWidget(self._build_prompt_card(spec))
        layout.addStretch(1)
        return page

    def _build_prompt_card(self, spec: FeatureSpec) -> QWidget:
        card, cl = self._new_card()
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(self._icon_badge(spec.icon, "#AFC1FF", 30))
        texts = QVBoxLayout()
        texts.setSpacing(1)
        title = QLabel(f"{spec.name}提示词", card)
        title.setObjectName("cardTitle")
        desc = QLabel(spec.description, card)
        desc.setObjectName("cardDesc")
        desc.setWordWrap(True)
        texts.addWidget(title)
        texts.addWidget(desc)
        head.addLayout(texts, 1)
        reset = QPushButton("恢复默认", card)
        reset.setObjectName("linkButton")
        reset.setIcon(icons.icon("rotate", "#8FA5FF", 13))
        reset.setIconSize(QSize(13, 13))
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.setToolTip("恢复为内置的默认提示词")
        reset.clicked.connect(lambda _checked=False, s=spec: self._reset_prompt(s))
        head.addWidget(reset, 0, Qt.AlignmentFlag.AlignTop)
        cl.addLayout(head)
        cl.addSpacing(4)

        if spec.uses_protection:
            note = QLabel(
                "发送前会按“不翻译词”页所选保护方式处理：屏蔽词方法替换为 [[K0]] 等占位符并自动还原；"
                "标注法用方括号 [ ] 框住受保护词，并自动把标注规则追加到提示词末尾。"
                "把 {{selection}} 写进提示词时，整段模板作为一条消息发送；不写时提示词作为系统消息、选中文本作为用户消息。",
                card,
            )
            note.setObjectName("hint")
            note.setWordWrap(True)
            cl.addWidget(note)

        edit = QPlainTextEdit(card)
        edit.setObjectName("promptEdit")
        edit.setFont(ui_font(13))
        edit.setFixedHeight(286 if spec.id == "translate" else 126)
        edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        edit.setTabChangesFocus(True)
        edit.setPlaceholderText("在这里编写提示词…")
        edit.textChanged.connect(lambda s=spec: self._on_prompt_changed(s))
        self._prompts[spec.id] = edit
        cl.addWidget(edit)
        cl.addSpacing(3)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        var_hint = QLabel("可用变量：{target_language} → 当前目标语言；{{selection}} → 选中的文本（可选）", card)
        var_hint.setObjectName("hint")
        foot.addWidget(var_hint)
        foot.addStretch(1)
        count = QLabel("0 字", card)
        count.setObjectName("countLabel")
        self._prompt_counts[spec.id] = count
        foot.addWidget(count)
        cl.addLayout(foot)
        return card

    # ------------------------------------------------------------------ 规则页
    def _build_rules_page(self) -> QWidget:
        page, layout = self._new_page(
            "不翻译的单词",
            "用内置规则与自定义正则保护不希望被翻译的词。",
        )

        # ---------------- 保护方式（把“保护方式”和“实现方式”合并成一个设置块，说明放进感叹号提示）
        method_card, ml = self._new_card()
        mrow = QWidget(method_card)
        mh = QHBoxLayout(mrow)
        mh.setContentsMargins(0, 6, 0, 6)
        mh.setSpacing(8)
        mt = QLabel("保护方式", mrow)
        mt.setObjectName("rowTitle")
        mh.addWidget(mt, 0, Qt.AlignmentFlag.AlignVCenter)
        self._method_info = self._info_badge("", mrow)
        mh.addWidget(self._method_info, 0, Qt.AlignmentFlag.AlignVCenter)
        mh.addStretch(1)
        self._method_control = SegmentedControl(list(PROTECTION_METHODS), METHOD_MASK, mrow)
        self._method_control.changed.connect(self._on_protection_method_changed)
        mh.addWidget(self._method_control, 0, Qt.AlignmentFlag.AlignVCenter)
        ml.addWidget(mrow)
        layout.addWidget(method_card)

        # ---------------- 内置智能规则 + 术语表
        smart_card, sl = self._new_card()
        sl.addWidget(
            self._title_row(
                "内置智能规则",
                "针对英文论文与计算机体系结构文本的常见保留词；保存后对新请求立即生效。",
                smart_card,
            )
        )
        sl.addSpacing(2)

        self._smart_upper_switch = ToggleSwitch(True)
        self._smart_upper_switch.setToolTip("保护包含大写字母且非句首的单词")
        self._smart_upper_switch.toggled.connect(self._on_protection_toggled)
        sl.addWidget(
            self._compact_row(
                "大写词（非句首）",
                "包含大写字母且不是句首单词的词保持原文，如 Intel、Xeon、CXL、TLB、GPT-5.2；"
                "句首普通首字母大写的词（如 Modern）照常翻译。",
                self._smart_upper_switch,
                smart_card,
            )
        )
        sl.addWidget(self._row_sep(smart_card))

        self._smart_hyphen_switch = ToggleSwitch(True)
        self._smart_hyphen_switch.setToolTip("保护包含连字符 '-' 的词")
        self._smart_hyphen_switch.toggled.connect(self._on_protection_toggled)
        sl.addWidget(
            self._compact_row(
                "含连字符的词",
                "包含 '-' 的词保持原文，例如 out-of-order、fine-grained、state-of-the-art、CXL-3.0、GPT-5.2。",
                self._smart_hyphen_switch,
                smart_card,
            )
        )
        sl.addWidget(self._row_sep(smart_card))

        gloss_host = QWidget(smart_card)
        gl = QVBoxLayout(gloss_host)
        gl.setContentsMargins(0, 10, 0, 0)
        gl.setSpacing(8)

        gh = QHBoxLayout()
        gh.setSpacing(8)
        gt = QLabel("固定术语表", gloss_host)
        gt.setObjectName("rowTitle")
        gh.addWidget(gt, 0, Qt.AlignmentFlag.AlignVCenter)
        self._glossary_info = self._info_badge(
            "列表中的词保持原文；整词匹配、不区分大小写，中英文紧邻也能命中（如“使用LLM推理”）。"
            "可自由增删，每行、逗号或空格分隔均可。",
            gloss_host,
        )
        gh.addWidget(self._glossary_info, 0, Qt.AlignmentFlag.AlignVCenter)
        gh.addStretch(1)
        self._glossary_switch = ToggleSwitch(True)
        self._glossary_switch.setToolTip("启用 / 停用固定术语表")
        self._glossary_switch.toggled.connect(self._on_glossary_toggled)
        gh.addWidget(self._glossary_switch, 0, Qt.AlignmentFlag.AlignVCenter)
        gl.addLayout(gh)

        self._glossary_edit = QPlainTextEdit(gloss_host)
        self._glossary_edit.setObjectName("glossaryEdit")
        self._glossary_edit.setFont(ui_font(13))
        self._glossary_edit.setFixedHeight(78)
        self._glossary_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self._glossary_edit.setTabChangesFocus(True)
        self._glossary_edit.setPlaceholderText("每行或逗号分隔一个词，例如：token, decode, prefill, LLM, agent")
        self._glossary_edit.textChanged.connect(self._on_glossary_changed)
        gl.addWidget(self._glossary_edit)

        gfoot = QHBoxLayout()
        gfoot.setSpacing(8)
        self._glossary_inflect_switch = ToggleSwitch(True, gloss_host)
        self._glossary_inflect_switch.setToolTip("兼容常见词形变化（tokens、LLMs、prompting、decoding）")
        self._glossary_inflect_switch.toggled.connect(self._on_protection_toggled)
        gfoot.addWidget(self._glossary_inflect_switch)
        inflect_label = QLabel("兼容常见词形变化", gloss_host)
        inflect_label.setObjectName("hint")
        inflect_label.setToolTip("tokens、LLMs、prompting、decoding 等常见词形变化也能命中术语表")
        gfoot.addWidget(inflect_label)
        gfoot.addStretch(1)
        self._glossary_count = QLabel("0 个词", gloss_host)
        self._glossary_count.setObjectName("countLabel")
        gfoot.addWidget(self._glossary_count)
        self._reset_glossary_btn = QPushButton("恢复默认词表", gloss_host)
        self._reset_glossary_btn.setObjectName("linkButton")
        self._reset_glossary_btn.setIcon(icons.icon("rotate", "#8FA5FF", 13))
        self._reset_glossary_btn.setIconSize(QSize(13, 13))
        self._reset_glossary_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reset_glossary_btn.setToolTip("恢复为随软件附带的 15 个计算机体系结构常用术语")
        self._reset_glossary_btn.clicked.connect(self._reset_glossary)
        gfoot.addWidget(self._reset_glossary_btn)
        gl.addLayout(gfoot)
        sl.addWidget(gloss_host)
        layout.addWidget(smart_card)

        # ---------------- 自定义正则规则
        custom_info = (
            "用 Python 正则精确补充品牌名、版本号、模板变量等；所有启用的正则规则与上面的内置规则同时生效，"
            "重叠或相邻的命中会合并为一个保护区间（例如 token-level 同时命中连字符与术语 token）。\n"
            "每条规则都是一个 Python 正则表达式，默认区分大小写；需要忽略大小写时在开头加 (?i)，"
            "例如 (?i)openai|deepseek。非法正则会标红并阻止保存；未填写表达式或停用的规则会被忽略。"
        )
        layout.addWidget(self._title_row("自定义正则规则", custom_info, page))

        self._rules_host = QWidget(page)
        self._rules_layout = QVBoxLayout(self._rules_host)
        self._rules_layout.setContentsMargins(0, 0, 0, 0)
        self._rules_layout.setSpacing(8)
        layout.addWidget(self._rules_host)

        self._add_rule_btn = QPushButton(page)
        self._add_rule_btn.setObjectName("addRuleButton")
        self._add_rule_btn.setIcon(icons.icon("plus", "#A6B7FF", 15))
        self._add_rule_btn.setIconSize(QSize(15, 15))
        self._add_rule_btn.setText(" 添加规则")
        self._add_rule_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._add_rule_btn.setMinimumHeight(38)
        self._add_rule_btn.clicked.connect(self._add_rule)
        layout.addWidget(self._add_rule_btn)

        # ---------------- 即时预览
        preview_card, pl = self._new_card()
        pl.addWidget(
            self._title_row(
                "即时预览",
                "下面这段示例只用于预览，不会被保存。修改内置规则、术语表或正则后，立刻看到实际发给模型的文本。",
                preview_card,
            )
        )
        pl.addSpacing(4)
        self._sample_edit = QLineEdit(DEFAULT_RULE_SAMPLE, preview_card)
        self._sample_edit.setCursorPosition(0)
        self._sample_edit.setPlaceholderText("输入一段示例文本，看看哪些词会被保护…")
        self._sample_edit.textChanged.connect(self._update_rule_preview)
        pl.addWidget(self._sample_edit)
        self._preview_edit = QPlainTextEdit(preview_card)
        self._preview_edit.setObjectName("previewEdit")
        self._preview_edit.setReadOnly(True)
        self._preview_edit.setFixedHeight(88)
        self._preview_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self._preview_edit.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        pl.addSpacing(4)
        pl.addWidget(self._preview_edit)
        self._preview_caption = QLabel("", preview_card)
        self._preview_caption.setObjectName("hint")
        self._preview_caption.setWordWrap(True)
        pl.addWidget(self._preview_caption)
        layout.addWidget(preview_card)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------ 关于页
    def _build_about_page(self) -> QWidget:
        page, layout = self._new_page("关于", "选即 · 选中即用的 Windows AI 助手")

        card, cl = self._new_card()
        head = QHBoxLayout()
        head.setSpacing(14)
        logo = QLabel(card)
        logo.setPixmap(icons.brand_pixmap(54))
        logo.setFixedSize(54, 54)
        head.addWidget(logo)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        name = QLabel("选即", card)
        name.setStyleSheet("font-size: 20px; font-weight: 700; color: #F4F7FD;")
        name_row.addWidget(name)
        ver = QLabel(f"v{__version__}", card)
        ver.setObjectName("versionPill")
        name_row.addWidget(ver)
        name_row.addStretch(1)
        texts.addLayout(name_row)
        tagline = QLabel("选中文字，学术翻译就在指针下；结果可拖动、可追问。", card)
        tagline.setObjectName("cardDesc")
        tagline.setWordWrap(True)
        texts.addWidget(tagline)
        head.addLayout(texts, 1)
        cl.addLayout(head)
        cl.addSpacing(10)

        bullets = [
            ("book-open", "学术翻译", "流式输出，16px 大字排版、按语义分段与关键词加粗；结果窗可拖动，右上角可钉住置顶（钉住后点击窗外不关闭），消失时淡出。"),
            ("message-circle", "问一问 · 多轮问答", "先讲解选中文字，再在结果下方输入框继续追问；多轮上下文自动保留，可随时重新提问。"),
            ("shield", "不翻译词保护", "内置大写词、连字符词与术语表，加上自定义正则；支持“屏蔽词方法”（占位符替换并还原）与“标注法”（方括号标注 + 提示词规则）切换。"),
            ("cpu", "多套模型配置", "可保存多套 API 并选择一套启用；学术翻译与问一问 / 多轮问答可分别使用不同配置。"),
            ("sparkles", "翻译上下文", "每次学术翻译自动附带最近 N 次成功翻译记录（默认 3 条，最小 0 可关闭）作为参考上下文，帮助保持术语与语气一致。"),
            ("mouse", "丝滑划词 · 静默托盘", "UI Automation 无感取词优先；学术翻译按钮直接出现在指针下；默认开机静默自启，右键托盘图标打开设置。"),
        ]
        for icon_name, title, desc in bullets:
            row = QHBoxLayout()
            row.setSpacing(11)
            row.addWidget(self._icon_badge(icon_name, "#AFC1FF", 30))
            col = QVBoxLayout()
            col.setSpacing(2)
            t = QLabel(title, card)
            t.setObjectName("rowTitle")
            d = QLabel(desc, card)
            d.setObjectName("rowDesc")
            d.setWordWrap(True)
            col.addWidget(t)
            col.addWidget(d)
            row.addLayout(col, 1)
            cl.addLayout(row)
            cl.addSpacing(7)
        layout.addWidget(card)

        data_card, dl = self._new_card()
        self._card_header(dl, "配置与隐私", "所有设置、提示词和 API Key 都只保存在你的电脑上；文字只会发送给你在“模型 API”中配置的服务。")
        dl.addSpacing(6)
        path_label = QLabel(str(self._store.path), data_card)
        path_label.setObjectName("mono")
        path_label.setWordWrap(True)
        path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        path_label.setStyleSheet("color: #9DB0D2; background: #0F131B; border: 1px solid #222B3C; border-radius: 8px; padding: 9px 11px;")
        dl.addWidget(path_label)
        dl.addSpacing(8)
        btn_row = QHBoxLayout()
        self._update_btn = QPushButton("检查更新", data_card)
        self._update_btn.setObjectName("ghostButton")
        self._update_btn.setIcon(icons.icon("refresh", "#A9B5CC", 15))
        self._update_btn.setIconSize(QSize(15, 15))
        self._update_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_btn.setToolTip("检查 GitHub Releases 上是否有新版本")
        self._update_btn.clicked.connect(self.update_check_requested.emit)
        btn_row.addWidget(self._update_btn)
        open_btn = QPushButton("打开配置目录", data_card)
        open_btn.setObjectName("ghostButton")
        open_btn.setIcon(icons.icon("folder", "#A9B5CC", 15))
        open_btn.setIconSize(QSize(15, 15))
        open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_btn.clicked.connect(self._open_config_dir)
        btn_row.addWidget(open_btn)
        btn_row.addStretch(1)
        dl.addLayout(btn_row)
        self._update_status = QLabel("", data_card)
        self._update_status.setObjectName("hint")
        self._update_status.setWordWrap(True)
        self._update_status.hide()
        dl.addWidget(self._update_status)
        layout.addWidget(data_card)

        foot = QLabel(f"选即 v{__version__} · 本地工具 · 配置采用原子写入，损坏时自动备份重建", page)
        foot.setObjectName("hint")
        foot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(foot)
        layout.addStretch(1)
        return page

    # ================================================================== 数据填充与状态
    def _center_on_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        width = max(900, min(1000, area.width() - 32))
        height = max(600, min(680, area.height() - 58))
        self.resize(width, height)
        self.move(area.center().x() - width // 2, area.center().y() - height // 2)

    def present(self, config: AppConfig | None = None) -> None:
        """从托盘/菜单打开设置：未打开时载入上次保存的配置；已打开则保留当前编辑。"""
        if config is not None:
            self._saved_config = config.clone()
        if not self.isVisible():
            self._populate(self._saved_config)
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        winutil.enable_dark_titlebar(int(self.winId()))

    def sync_listen_state(self, enabled: bool) -> None:
        """托盘切换“启用划词”时同步界面（不影响其他未保存修改）。"""
        self._saved_config.selection.enabled = bool(enabled)
        if self._selection_switch.isChecked() != enabled:
            with QSignalBlocker(self._selection_switch):
                self._selection_switch.setChecked(enabled)
        self._update_sidebar_status()
        if self.isVisible() and not self._dirty:
            self._saved_config = self._saved_config.clone()
            self._populate(self._saved_config)
            self._set_footer_status("已同步托盘中的划词开关", "hint")

    def _populate(self, config: AppConfig) -> None:
        cfg = config.clone()
        self._loading = True
        try:
            self._selection_switch.setChecked(cfg.selection.enabled)
            self._autostart_switch.setChecked(cfg.autostart)
            self._auto_update_switch.setChecked(bool(cfg.auto_update))
            self._max_chars_spin.setValue(cfg.selection.max_chars)
            self._toolbar_timeout_spin.setValue(int(cfg.selection.toolbar_timeout))
            self._context_spin.setValue(int(cfg.context_count))

            for spec in FEATURES:
                fcfg = cfg.features.get(spec.id, FeatureConfig(True, spec.default_prompt))
                self._feature_switches[spec.id].setChecked(bool(fcfg.enabled))
                edit = self._prompts[spec.id]
                edit.setPlainText(fcfg.prompt or spec.default_prompt)
            self._update_prompt_counts()

            self._target_combo.setCurrentText(cfg.target_language or DEFAULT_TARGET_LANGUAGE)
            self._fmt_paragraphs_switch.setChecked(bool(cfg.display.paragraphs))
            self._fmt_bold_switch.setChecked(bool(cfg.display.bold_keywords))

            # 多套 API 配置：列表 + 当前选中编辑项 + 功能分配
            self._api_profiles = [ApiProfile.from_dict(p.to_dict(), fallback_id=p.id) for p in cfg.api_profiles]
            self._active_api_id = cfg.active_api_id if self._profile_by_id(cfg.active_api_id) else self._api_profiles[0].id
            self._role_api_ids = {
                ROLE_TRANSLATE: cfg.role_api_ids.get(ROLE_TRANSLATE, ""),
                ROLE_CHAT: cfg.role_api_ids.get(ROLE_CHAT, ""),
            }
            self._selected_api_id = self._active_api_id
            self._api_editor_open = False
            self._api_edit_card.setVisible(False)
            self._refresh_api_rows()
            self._refresh_role_combos()
            self._load_profile_into_editor(self._profile_by_id(self._selected_api_id))
            self._api_edit_title.setText("编辑配置")
            self._api_edit_badge.setVisible(False)

            # 不翻译词：保护方式 + 内置智能规则 + 术语表
            prot = cfg.protection
            self._method_control.setValue(normalize_protection_method(prot.method), emit=False)
            self._update_method_hint()
            self._smart_upper_switch.setChecked(bool(prot.uppercase_non_sentence_start))
            self._smart_hyphen_switch.setChecked(bool(prot.hyphenated))
            self._glossary_switch.setChecked(bool(prot.glossary_enabled))
            self._glossary_inflect_switch.setChecked(bool(prot.glossary_inflections))
            self._glossary_edit.setPlainText(", ".join(prot.glossary))
            self._glossary_count.setText(f"{len(parse_glossary_text(self._glossary_edit.toPlainText()))} 个词")
            self._update_glossary_enabled()

            self._rules = [replace(r) for r in cfg.rules]
            self._rebuild_rule_rows()
            self._update_sidebar_status()
        finally:
            self._loading = False
        self._dirty = False
        self._update_dirty_ui()
        self._set_footer_status("修改完成后点击“保存并应用”", "hint")

    def _select_preset_for(self, base_url: str, model: str) -> None:
        target = "自定义"
        for name, url, preset_model in API_PRESETS:
            if url.rstrip("/") == (base_url or "").strip().rstrip("/") and preset_model == (model or "").strip():
                target = name
                break
        with QSignalBlocker(self._preset_combo):
            idx = self._preset_combo.findText(target)
            if idx >= 0:
                self._preset_combo.setCurrentIndex(idx)

    # ================================================================== 通用事件
    def _go_page(self, index: int) -> None:
        if not (0 <= index < self._stack.count()):
            return
        self._stack.setCurrentIndex(index)
        if 0 <= index < len(self._nav_buttons):
            self._nav_buttons[index].setChecked(True)
        self._scrolls[index].verticalScrollBar().setValue(0)

    def _mark_dirty(self, *_args) -> None:
        if self._loading:
            return
        if not self._dirty:
            self._dirty = True
            self._update_dirty_ui()
        self._set_footer_status("有未保存的修改", "warning")

    def _update_dirty_ui(self) -> None:
        self._discard_btn.setEnabled(self._dirty)
        self.setWindowTitle("选即 · 设置 *" if self._dirty else "选即 · 设置")

    def _set_footer_status(self, text: str, kind: str = "hint") -> None:
        mapping = {
            "success": ("check", "#7CE0B4"),
            "warning": ("alert", WARNING),
            "error": ("alert", DANGER),
            "hint": ("info", "#7F8BA3"),
        }
        icon_name, color = mapping.get(kind, mapping["hint"])
        self._footer_icon.setPixmap(icons.pixmap(icon_name, color, 14))
        self._footer_status.setText(text)
        self._footer_status.setStyleSheet(f"color: {color}; font-size: 12.5px;")

    def _update_sidebar_status(self) -> None:
        enabled = self._selection_switch.isChecked()
        if enabled:
            self._hero_pill.setText("● 划词已开启")
            self._hero_pill.setStyleSheet(
                "background: rgba(69, 221, 160, 0.11); color: #79E3B8; border: 1px solid rgba(69, 221, 160, 0.22); "
                "border-radius: 11px; padding: 4px 10px; font-size: 11.5px; font-weight: 600;"
            )
        else:
            self._hero_pill.setText("○ 划词已暂停")
            self._hero_pill.setStyleSheet(
                "background: #1A2030; color: #8C99B2; border: 1px solid #2A3449; "
                "border-radius: 11px; padding: 4px 10px; font-size: 11.5px; font-weight: 600;"
            )

    def _on_listen_toggled(self, *_args) -> None:
        self._update_sidebar_status()
        self._mark_dirty()

    # ------------------------------------------------------------------ API 交互
    def _on_preset_changed(self, name: str) -> None:
        if self._loading:
            return
        for preset_name, url, model in API_PRESETS:
            if preset_name == name:
                with QSignalBlocker(self._url_edit):
                    self._url_edit.setText(url)
                with QSignalBlocker(self._model_edit):
                    self._model_edit.setText(model)
                self._on_api_field_edited()
                return

    def _on_api_field_edited(self, *_args) -> None:
        if self._loading:
            return
        self._sync_editor_to_profile()
        profile = self._profile_by_id(self._selected_api_id)
        if profile is not None:
            self._api_edit_title.setText(f"编辑配置 · {profile.name}")
            self._api_edit_badge.setVisible(profile.id == self._active_api_id)
        self._update_url_preview()
        self._refresh_api_rows()
        self._refresh_role_combos()
        self._mark_dirty()

    def _on_url_changed(self, *_args) -> None:
        if self._loading:
            return
        self._update_url_preview()

    def _update_url_preview(self) -> None:
        raw = self._url_edit.text().strip()
        if not raw:
            self._url_preview.setText("请求地址：尚未填写")
            self._url_preview.setStyleSheet("color: #74819A; padding-left: 2px;")
            return
        try:
            normalized = normalize_chat_url(raw)
        except LLMError:
            self._url_preview.setText("请求地址：请填写以 http:// 或 https:// 开头的有效地址")
            self._url_preview.setStyleSheet(f"color: {DANGER}; padding-left: 2px;")
            return
        self._url_preview.setText(f"实际请求：POST {normalized}")
        self._url_preview.setStyleSheet("color: #74819A; padding-left: 2px;")

    def _on_toggle_key_visibility(self, shown: bool) -> None:
        self._key_edit.setEchoMode(QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password)
        self._eye_action.setIcon(icons.icon("eye-off" if shown else "eye", "#A9B5CC" if shown else "#8E9AB2", 16))

    def _reset_test_ui(self) -> None:
        self._test_gen += 1
        self._test_running = False
        self._test_btn.setEnabled(True)
        self._test_btn.setText("测试连接")
        self._test_btn.setIcon(icons.icon("zap", "#9DB1FF", 15))
        self._test_spinner.hide()
        self._test_status.hide()
        self._test_status.setText("")

    def _show_test_status(self, text: str, color: str) -> None:
        self._test_status.setText(text)
        self._test_status.setStyleSheet(f"font-size: 12px; color: {color};")
        self._test_status.show()

    def _start_test(self) -> None:
        if self._test_running:
            return
        base_url = self._url_edit.text().strip()
        model = self._model_edit.text().strip()
        if not base_url:
            self._show_test_status("请先填写 API 地址。", DANGER)
            return
        if not model:
            self._show_test_status("请先填写模型名称。", DANGER)
            return
        try:
            normalize_chat_url(base_url)
        except LLMError as exc:
            self._show_test_status(exc.message, DANGER)
            return
        api = ApiConfig(
            base_url=base_url,
            api_key=self._key_edit.text().strip(),
            model=model,
            timeout=int(self._timeout_spin.value()),
        )
        self._test_gen += 1
        gen = self._test_gen
        self._test_running = True
        self._test_btn.setEnabled(False)
        self._test_btn.setText("测试中…")
        self._test_btn.setIcon(icons.icon("zap", "#66728C", 15))
        self._test_spinner.show()
        self._show_test_status("正在发送测试请求…", "#8B97AF")

        emitter = _TestEmitter()
        emitter.finished.connect(self._on_test_finished)
        self._test_emitter = emitter

        def work() -> None:
            try:
                ok, message = test_connection(api, timeout=min(16, max(6, api.timeout)))
            except Exception as exc:  # 防御：后台线程绝不静默崩溃
                ok, message = False, f"测试过程出现异常：{exc}"
            try:
                emitter.finished.emit(gen, ok, message)
            except RuntimeError:
                pass

        thread = threading.Thread(target=work, name="SelectGo-TestAPI", daemon=True)
        self._test_thread = thread
        thread.start()

    def _on_test_finished(self, gen: int, ok: bool, message: str) -> None:
        if gen != self._test_gen:
            return
        self._test_running = False
        self._test_btn.setEnabled(True)
        self._test_btn.setText("测试连接")
        self._test_btn.setIcon(icons.icon("zap", "#9DB1FF", 15))
        self._test_spinner.hide()
        if ok:
            self._show_test_status("✓ " + message, "#63DBA8")
        else:
            self._show_test_status("✗ " + message, "#FF8896")
        self._test_emitter = None

    # ------------------------------------------------------------------ 提示词
    def _on_prompt_changed(self, spec: FeatureSpec) -> None:
        edit = self._prompts[spec.id]
        label = self._prompt_counts[spec.id]
        label.setText(f"{len(edit.toPlainText())} 字")
        self._mark_dirty()

    def _update_prompt_counts(self) -> None:
        for spec in FEATURES:
            edit = self._prompts[spec.id]
            self._prompt_counts[spec.id].setText(f"{len(edit.toPlainText())} 字")

    def _reset_prompt(self, spec: FeatureSpec) -> None:
        edit = self._prompts[spec.id]
        if edit.toPlainText().strip() == spec.default_prompt.strip():
            return
        edit.setPlainText(spec.default_prompt)

    # ------------------------------------------------------------------ 规则交互
    def _find_rule(self, rule_id: str) -> RuleConfig | None:
        for rule in self._rules:
            if rule.id == rule_id:
                return rule
        return None

    def _rebuild_rule_rows(self) -> None:
        while self._rules_layout.count():
            item = self._rules_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._rule_rows.clear()

        if not self._rules:
            empty = QFrame(self._rules_host)
            empty.setObjectName("softPanel")
            el = QHBoxLayout(empty)
            el.setContentsMargins(14, 14, 14, 14)
            msg = QLabel("还没有不翻译规则。点击下方「添加规则」，用正则表达式保护不想被翻译的词。", empty)
            msg.setObjectName("rowDesc")
            msg.setWordWrap(True)
            el.addWidget(msg)
            self._rules_layout.addWidget(empty)
        else:
            for rule in self._rules:
                self._rules_layout.addWidget(self._build_rule_row(rule))
        self._update_rule_preview()

    def _build_rule_row(self, rule: RuleConfig) -> QWidget:
        row = QFrame(self._rules_host)
        row.setObjectName("ruleRow")
        outer = QVBoxLayout(row)
        outer.setContentsMargins(10, 8, 8, 7)
        outer.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(8)
        sw = ToggleSwitch(rule.enabled)
        sw.setToolTip("启用 / 停用这条规则")
        sw.toggled.connect(lambda checked, rid=rule.id: self._on_rule_enabled(rid, checked))
        top.addWidget(sw)

        name_edit = QLineEdit(rule.name, row)
        name_edit.setPlaceholderText("规则名称（可选）")
        name_edit.setFixedWidth(186)
        name_edit.setToolTip("只是便于识别的名称，不参与匹配")
        name_edit.textEdited.connect(lambda text, rid=rule.id: self._on_rule_name(rid, text))
        name_edit.setCursorPosition(0)
        top.addWidget(name_edit)

        pattern_edit = QLineEdit(rule.pattern, row)
        pattern_edit.setObjectName("monoEdit")
        pattern_edit.setPlaceholderText(r"正则表达式，例如：OpenAI|GPT-\d+")
        pattern_edit.setFont(ui_font(12, 400, mono=True))
        pattern_edit.setClearButtonEnabled(False)
        pattern_edit.textEdited.connect(lambda text, rid=rule.id: self._on_rule_pattern(rid, text))
        pattern_edit.setCursorPosition(0)
        top.addWidget(pattern_edit, 1)

        del_btn = QPushButton(row)
        del_btn.setObjectName("dangerIconButton")
        del_btn.setIcon(icons.icon("trash", "#93A0B8", 16))
        del_btn.setIconSize(QSize(16, 16))
        del_btn.setFixedSize(30, 30)
        del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_btn.setToolTip("删除这条规则")
        del_btn.clicked.connect(lambda _checked=False, rid=rule.id: self._delete_rule(rid))
        top.addWidget(del_btn)
        outer.addLayout(top)

        status = QLabel("", row)
        status.setObjectName("ruleStatus")
        status.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        outer.addWidget(status)

        self._rule_rows[rule.id] = {
            "row": row,
            "switch": sw,
            "name": name_edit,
            "pattern": pattern_edit,
            "status": status,
        }
        return row

    def _preview_mask_rules(self) -> list[MaskRule]:
        return [MaskRule(pattern=r.pattern, name=r.name, enabled=r.enabled, id=r.id) for r in self._rules]

    def _current_protection(self) -> ProtectionConfig:
        method = (
            self._method_control.value()
            if hasattr(self, "_method_control")
            else METHOD_MASK
        )
        return ProtectionConfig(
            uppercase_non_sentence_start=self._smart_upper_switch.isChecked(),
            hyphenated=self._smart_hyphen_switch.isChecked(),
            glossary_enabled=self._glossary_switch.isChecked(),
            glossary=parse_glossary_text(self._glossary_edit.toPlainText()),
            glossary_inflections=self._glossary_inflect_switch.isChecked(),
            method=normalize_protection_method(method),
        )

    def _preview_mask_options(self):
        return mask_options_from_config(self._current_protection())

    def _current_protection_method(self) -> str:
        if not hasattr(self, "_method_control"):
            return METHOD_MASK
        return normalize_protection_method(self._method_control.value())

    def _update_method_hint(self) -> None:
        if not hasattr(self, "_method_control"):
            return
        method = self._current_protection_method()
        hint = PROTECTION_METHOD_HINTS.get(method, "")
        note = PROTECTION_METHOD_NOTES.get(method, "")
        if hasattr(self, "_method_info"):
            self._method_info.setToolTip(hint + ("\n\n" + note if note else ""))
        self._method_control.setToolTip(
            "当前：" + ("标注法（方括号 + 提示词规则）" if method == METHOD_ANNOTATE else "屏蔽词方法（占位符）")
            + "；点击另一项即可切换"
        )

    def _on_protection_method_changed(self, method: str) -> None:
        self._update_method_hint()
        self._update_rule_preview()
        self._mark_dirty()
        label = "标注法" if method == METHOD_ANNOTATE else "屏蔽词方法"
        self._set_footer_status(f"已切换为「{label}」，保存并应用后对后续划词生效。", "hint")

    def _on_protection_toggled(self, *_args) -> None:
        self._update_rule_preview()
        self._mark_dirty()

    def _update_glossary_enabled(self) -> None:
        enabled = self._glossary_switch.isChecked()
        self._glossary_edit.setEnabled(enabled)
        self._glossary_inflect_switch.setEnabled(enabled)
        self._reset_glossary_btn.setEnabled(enabled)
        self._glossary_inflect_switch.setToolTip("兼容常见词形变化" if enabled else "先启用固定术语表")

    def _on_glossary_toggled(self, *_args) -> None:
        self._update_glossary_enabled()
        self._update_rule_preview()
        self._mark_dirty()

    def _on_glossary_changed(self, *_args) -> None:
        self._glossary_count.setText(f"{len(parse_glossary_text(self._glossary_edit.toPlainText()))} 个词")
        self._update_rule_preview()
        self._mark_dirty()

    def _reset_glossary(self) -> None:
        self._glossary_inflect_switch.setChecked(True)
        self._glossary_edit.setPlainText(", ".join(DEFAULT_GLOSSARY))

    def _update_rule_preview(self, *_args) -> None:
        if not hasattr(self, "_preview_edit"):
            return
        sample = self._sample_edit.text() if hasattr(self, "_sample_edit") else ""
        rules = self._preview_mask_rules()
        method = self._current_protection_method()
        annotated = method == METHOD_ANNOTATE
        if sample:
            options = self._preview_mask_options()
            if annotated:
                result = annotate_text(sample, rules, options=options)
            else:
                result = mask_text(sample, rules, options=options)
            self._preview_edit.setPlainText(result.masked)
            if result.errors:
                extra = f"（另有 {len(result.errors) - 1} 条）" if len(result.errors) > 1 else ""
                self._preview_caption.setText("有自定义规则未生效：" + result.errors[0] + extra)
                self._preview_caption.setStyleSheet(f"color: {DANGER}; font-size: 12px;")
            elif result.occurrences:
                builtin_hits = sum(
                    1 for occ in result.occurrences
                    if any(tag in occ.source for tag in ("uppercase", "hyphen", "glossary"))
                )
                regex_hits = sum(1 for occ in result.occurrences if "regex" in occ.source)
                if annotated:
                    self._preview_caption.setText(
                        f"已标注 {result.replaced_count} 处（含内置规则 {builtin_hits} 处、自定义正则 {regex_hits} 处），"
                        f"共 {len(result.unique_terms)} 个词；发送时会把“方括号里的词不翻译”的系统提示词追加到提示词，"
                        "模型返回译文后自动去掉标注方括号（重叠命中会合并）。"
                    )
                else:
                    self._preview_caption.setText(
                        f"命中 {result.replaced_count} 处（含内置规则 {builtin_hits} 处、自定义正则 {regex_hits} 处），"
                        f"共 {len(result.unique_terms)} 个词，使用 {len(result.token_map)} 个占位符；"
                        "模型返回译文后会自动还原为原词（相同词语复用同一个占位符，重叠命中会合并）。"
                    )
                self._preview_caption.setStyleSheet("color: #7FD6AF; font-size: 12px;")
            else:
                self._preview_caption.setText("当前示例未被任何已启用的保护规则命中。")
                self._preview_caption.setStyleSheet("color: #7F8BA3; font-size: 12px;")
        else:
            self._preview_edit.setPlainText("")
            self._preview_caption.setText("输入示例文本，即可预览当前保护方式处理后的请求内容。")
            self._preview_caption.setStyleSheet("color: #7F8BA3; font-size: 12px;")
        self._refresh_all_rule_rows(sample)

    def _refresh_all_rule_rows(self, sample: str) -> None:
        for rule in self._rules:
            widgets = self._rule_rows.get(rule.id)
            if not widgets:
                continue
            status: QLabel = widgets["status"]
            row: QFrame = widgets["row"]
            pattern_edit: QLineEdit = widgets["pattern"]
            invalid = False
            if not rule.enabled:
                text, color = "已停用 · 不参与保护与预览", "#68748C"
            elif not rule.pattern:
                text, color = "尚未填写表达式，这条规则不会生效", WARNING
            else:
                compiled, error = compile_pattern(rule.pattern)
                if error:
                    text, color = "✗ " + error, DANGER
                    invalid = True
                else:
                    hits = 0
                    if sample and compiled is not None:
                        hits = sum(1 for m in compiled.finditer(sample) if m.end() > m.start())
                    if hits:
                        text, color = f"✓ 正则有效 · 当前示例命中 {hits} 处", SUCCESS
                    else:
                        text, color = "✓ 正则有效 · 当前示例未命中", "#8B95AB"
            status.setText(text)
            status.setStyleSheet(f"color: {color}; padding-left: 50px; font-size: 11.5px;")
            _set_invalid(row, invalid)
            _set_invalid(pattern_edit, invalid)

    def _on_rule_enabled(self, rule_id: str, checked: bool) -> None:
        rule = self._find_rule(rule_id)
        if rule is None:
            return
        rule.enabled = bool(checked)
        self._update_rule_preview()
        self._mark_dirty()

    def _on_rule_name(self, rule_id: str, text: str) -> None:
        rule = self._find_rule(rule_id)
        if rule is None:
            return
        rule.name = text
        self._mark_dirty()

    def _on_rule_pattern(self, rule_id: str, text: str) -> None:
        rule = self._find_rule(rule_id)
        if rule is None:
            return
        rule.pattern = text
        self._update_rule_preview()
        self._mark_dirty()

    def _add_rule(self) -> None:
        rule = RuleConfig(id=new_rule_id(), name="", pattern="", enabled=True)
        self._rules.append(rule)
        self._rebuild_rule_rows()
        self._mark_dirty()
        self._go_page(PAGE_RULES)

        def focus_new() -> None:
            widgets = self._rule_rows.get(rule.id)
            if not widgets:
                return
            self._scrolls[PAGE_RULES].ensureWidgetVisible(widgets["row"], 20, 40)
            widgets["pattern"].setFocus(Qt.FocusReason.OtherFocusReason)

        QTimer.singleShot(30, focus_new)

    def _delete_rule(self, rule_id: str) -> None:
        self._rules = [r for r in self._rules if r.id != rule_id]
        self._rebuild_rule_rows()
        self._mark_dirty()

    # ================================================================== 保存 / 关闭
    def _collect_config(self) -> AppConfig:
        self._sync_editor_to_profile()
        target = self._target_combo.currentText().strip() or DEFAULT_TARGET_LANGUAGE
        features = {}
        for spec in FEATURES:
            prompt = self._prompts[spec.id].toPlainText().strip() or spec.default_prompt
            features[spec.id] = FeatureConfig(
                enabled=self._feature_switches[spec.id].isChecked(),
                prompt=prompt,
            )
        profiles = [ApiProfile.from_dict(p.to_dict(), fallback_id=p.id) for p in self._api_profiles]
        return AppConfig(
            api_profiles=profiles,
            active_api_id=self._active_api_id,
            role_api_ids={
                ROLE_TRANSLATE: self._role_api_ids.get(ROLE_TRANSLATE, ""),
                ROLE_CHAT: self._role_api_ids.get(ROLE_CHAT, ""),
            },
            selection=SelectionConfig(
                enabled=self._selection_switch.isChecked(),
                max_chars=int(self._max_chars_spin.value()),
                toolbar_timeout=int(self._toolbar_timeout_spin.value()),
            ),
            protection=self._current_protection(),
            display=DisplayConfig(
                paragraphs=self._fmt_paragraphs_switch.isChecked(),
                bold_keywords=self._fmt_bold_switch.isChecked(),
            ),
            target_language=target,
            features=features,
            rules=[replace(r) for r in self._rules],
            autostart=self._autostart_switch.isChecked(),
            auto_update=self._auto_update_switch.isChecked(),
            context_count=int(self._context_spin.value()),
        )

    def _save(self) -> bool:
        # 1) 至少启用一个功能
        if not any(sw.isChecked() for sw in self._feature_switches.values()):
            self._go_page(PAGE_GENERAL)
            self._set_footer_status("至少启用一个功能后才能保存（学术翻译 或 问一问）。", "error")
            return False

        # 2) 启用的规则必须是合法正则
        for rule in self._rules:
            if rule.enabled and rule.pattern:
                _compiled, error = compile_pattern(rule.pattern)
                if error:
                    self._go_page(PAGE_RULES)
                    widgets = self._rule_rows.get(rule.id)
                    name = rule.name.strip() or "未命名规则"
                    self._set_footer_status(f"规则「{name}」正则无效，请修正后再保存。", "error")
                    if widgets:
                        self._scrolls[PAGE_RULES].ensureWidgetVisible(widgets["row"], 20, 40)
                        widgets["pattern"].setFocus(Qt.FocusReason.OtherFocusReason)
                        widgets["pattern"].selectAll()
                    return False

        cfg = self._collect_config()

        # 3) 所有已填写的 API 地址必须合法（允许暂时留空，但保存时提示补全）
        for profile in cfg.api_profiles:
            if not profile.base_url:
                continue
            try:
                normalize_chat_url(profile.base_url)
            except LLMError as exc:
                self._open_api_editor(profile.id)
                self._go_page(PAGE_API)
                self._scroll_to_api_editor()
                self._url_edit.setFocus(Qt.FocusReason.OtherFocusReason)
                self._url_edit.selectAll()
                label = f"配置「{profile.name}」" if len(cfg.api_profiles) > 1 else ""
                self._set_footer_status(f"{label}{exc.message}", "error")
                return False

        # 4) 开机自启（仅状态变化时写注册表；首次启动由程序入口负责登记）
        auto_error = ""
        previous_auto = bool(self._saved_config.autostart)
        if cfg.autostart != previous_auto:
            ok, err = set_autostart(cfg.autostart, silent=True)
            if not ok:
                auto_error = err or "未知错误"
                cfg.autostart = previous_auto
                with QSignalBlocker(self._autostart_switch):
                    self._autostart_switch.setChecked(previous_auto)

        # 5) 写入配置
        try:
            self._store.save(cfg)
        except OSError as exc:
            self._set_footer_status("保存失败：无法写入配置文件。", "error")
            QMessageBox.warning(self, "保存失败", f"无法写入配置文件：\n{self._store.path}\n\n{exc}")
            return False

        self._saved_config = cfg.clone()
        self._dirty = False
        self._update_dirty_ui()
        self._update_sidebar_status()

        active = cfg.active_profile()
        missing_url = not active.base_url.strip()
        missing_model = not active.model.strip()
        missing_key = not active.api_key.strip() and not is_local_url(active.base_url)
        if auto_error:
            self._set_footer_status(f"已保存，但开机自启设置失败：{auto_error}", "error")
        elif missing_url or missing_model or missing_key:
            tip = "API 地址" if missing_url else ("模型名称" if missing_model else "API Key")
            self._set_footer_status(f"已保存并生效 · 还差一步：请为「{active.name}」补全 {tip}", "warning")
        else:
            self._set_footer_status("已保存并生效", "success")
        self.config_saved.emit(cfg.clone())
        return True

    def _discard_changes(self) -> None:
        if not self._dirty:
            return
        self._populate(self._saved_config)
        self._set_footer_status("已撤销未保存的修改", "hint")

    def _confirm_close(self) -> bool:
        if not self._dirty:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("保存修改")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText("设置还有未保存的修改，要保存并应用吗？")
        save_btn = box.addButton("保存并应用", QMessageBox.ButtonRole.AcceptRole)
        discard_btn = box.addButton("放弃修改", QMessageBox.ButtonRole.DestructiveRole)
        cancel_btn = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save_btn:
            return self._save()
        if clicked is discard_btn:
            self._dirty = False
            self._update_dirty_ui()
            return True
        return False

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._confirm_close():
            event.accept()
        else:
            event.ignore()

    def set_update_status(self, text: str, kind: str = "hint") -> None:
        """在“关于”页显示检查/下载更新的状态文字。"""
        colors = {
            "success": SUCCESS,
            "warning": WARNING,
            "error": DANGER,
            "hint": "#7F8BA3",
        }
        self._update_status.setStyleSheet(f"color: {colors.get(kind, colors['hint'])}; font-size: 12px;")
        self._update_status.setText(text)
        self._update_status.setVisible(bool(text))

    def _open_config_dir(self) -> None:
        directory = self._store.directory
        try:
            directory.mkdir(parents=True, exist_ok=True)
            os.startfile(str(directory))  # type: ignore[attr-defined]
        except Exception as exc:
            QMessageBox.information(self, "配置目录", f"无法打开目录：{exc}\n\n配置路径：\n{self._store.path}")
