"""翻译 / 问一问结果悬浮窗：可拖动、流式输出、多轮追问、语义分段与关键词加粗。"""

from __future__ import annotations

import html
import math

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..config import DEFAULT_GLOSSARY
from ..features import FeatureSpec
from ..formatting import (
    map_sentence_index,
    normalize_text,
    pick_word_span,
    render_rich_text,
    split_sentence_spans,
    split_sentences,
)
from ..masking import RestoreResult
from ..win import winutil
from . import icons
from .theme import DANGER, MUTED, SUCCESS, WARNING, reading_font, ui_font
from .widgets import Spinner

RESULT_QSS = """
QFrame#resultPanel {
    background-color: #141822;
    border: 1px solid #303A4F;
    border-radius: 15px;
}
QLabel#resultTitle {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 14px;
    font-weight: 700;
    color: #F3F6FC;
}
QLabel#modelBadge {
    background: #1B2130;
    color: #8C99B2;
    border-radius: 6px;
    padding: 2px 7px;
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI";
    font-size: 11px;
}
QFrame#featureBadge {
    background: #1D2740;
    border: 1px solid #2E3D61;
    border-radius: 8px;
}
QPushButton#headerIconBtn {
    background: transparent;
    border: none;
    border-radius: 7px;
    padding: 5px;
}
QPushButton#headerIconBtn:hover {
    background: #222A3B;
}
QPushButton#headerIconBtn:pressed {
    background: #2B364C;
}
QPushButton#headerIconBtn:checked {
    background: #26365F;
    border: 1px solid #3D5292;
}
QPushButton#headerIconBtn:checked:hover {
    background: #2E416F;
}
QTextBrowser#resultText {
    background: transparent;
    border: none;
    color: #E9EDF6;
    font-family: "Times New Roman", "Microsoft YaHei", "Segoe UI";
    font-size: 16px;
    padding: 0px 3px 2px 10px;
    selection-background-color: #4C63D9;
    selection-color: #FFFFFF;
}
QFrame#sourcePanel {
    background-color: #10141D;
    border: none;
    border-right: 1px solid #232C3E;
}
QLabel#sourceTitle {
    color: #8FA3D9;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 12px;
    font-weight: 700;
}
QLabel#sourceCaption {
    color: #64718A;
    font-family: "Cascadia Mono", "Consolas", "Microsoft YaHei UI";
    font-size: 11px;
}
QLabel#sourceText {
    color: #C3CDE0;
    font-family: "Times New Roman", "Microsoft YaHei", "Segoe UI";
    font-size: 14px;
}
QTextBrowser#resultText QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 0;
}
QTextBrowser#resultText QScrollBar::handle:vertical {
    background: #303A50;
    border-radius: 4px;
    min-height: 24px;
}
QTextBrowser#resultText QScrollBar::handle:vertical:hover {
    background: #404D68;
}
QTextBrowser#resultText QScrollBar::add-line:vertical, QTextBrowser#resultText QScrollBar::sub-line:vertical {
    height: 0;
}
QFrame#chatBar {
    background: #1A2130;
    border: 1px solid #2C3850;
    border-radius: 11px;
}
QFrame#chatBar[focused="true"] {
    border: 1px solid #5F7BE8;
    background: #1B2335;
}
QLineEdit#chatInput {
    background: transparent;
    border: none;
    color: #EEF2FA;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 13px;
    padding: 5px 6px 5px 8px;
    selection-background-color: #4C63D9;
    selection-color: #FFFFFF;
}
QPushButton#sendBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6C8AFF, stop:1 #8A78FF);
    color: #0A0D15;
    border: none;
    border-radius: 8px;
    padding: 5px 12px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 12.5px;
    font-weight: 700;
    min-height: 20px;
}
QPushButton#sendBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #83A1FF, stop:1 #A08FFF);
}
QPushButton#sendBtn:pressed {
    background: #5B78EC;
}
QPushButton#sendBtn:disabled {
    background: #273049;
    color: #6B7791;
}
QFrame#resultFooter {
    background: transparent;
    border: none;
    border-top: 1px solid #1F2635;
}
QLabel#loadingTitle {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 14px;
    font-weight: 600;
    color: #EEF2FA;
}
QLabel#loadingSub {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 12px;
    color: #8490A8;
}
QLabel#statusLabel {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 11.5px;
    color: #7F8BA3;
}
QLabel#errorTitle {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 14px;
    font-weight: 600;
    color: #F3F6FC;
}
QLabel#errorDetail {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 12.5px;
    color: #B9A7AF;
}
QPushButton#copyBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6C8AFF, stop:1 #8A78FF);
    color: #0A0D15;
    border: none;
    border-radius: 8px;
    padding: 6px 12px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 12.5px;
    font-weight: 700;
}
QPushButton#copyBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #83A1FF, stop:1 #A08FFF);
}
QPushButton#copyBtn:pressed {
    background: #5B78EC;
}
QPushButton#copyBtn:disabled {
    background: #252D40;
    color: #6B7791;
}
QPushButton#footerBtn {
    background: transparent;
    color: #A9B5CC;
    border: 1px solid #2C364B;
    border-radius: 8px;
    padding: 6px 10px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 12.5px;
    font-weight: 500;
}
QPushButton#footerBtn:hover {
    background: #1F2635;
    border-color: #3B4863;
    color: #FFFFFF;
}
QPushButton#footerBtn:disabled {
    color: #566078;
    border-color: #222A39;
}
QPushButton#errorPrimaryBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6C8AFF, stop:1 #8A78FF);
    color: #0A0D15;
    border: none;
    border-radius: 8px;
    padding: 7px 14px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 12.5px;
    font-weight: 700;
}
QPushButton#errorPrimaryBtn:hover {
    background: #8CA4FF;
}
QPushButton#errorGhostBtn {
    background: transparent;
    color: #B7C3D9;
    border: 1px solid #313C53;
    border-radius: 8px;
    padding: 7px 14px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 12.5px;
    font-weight: 500;
}
QPushButton#errorGhostBtn:hover {
    background: #1E2534;
    color: #FFFFFF;
}
"""

# QTextDocument 支持的富文本样式（内联样式为主，这里补充各元素的显示细节）
BROWSER_DOC_CSS = """
p { margin-top: 0px; margin-bottom: 10px; }
hr { color: #273149; background-color: #273149; height: 1px; border: none; }
"""


class ShimmerBlock(QWidget):
    """加载中的骨架占位条，带缓慢移动的柔光。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self.setFixedHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def _tick(self) -> None:
        self._phase = (self._phase + 0.018) % 1.4
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        widths = (0.93, 1.0, 0.58)
        heights = (8, 8, 8)
        y = 2.0
        base = QColor("#1C2332")
        for ratio, h in zip(widths, heights):
            w = max(24.0, self.width() * ratio)
            rect = QRectF(0.0, y, w, h)
            path = QPainterPath()
            path.addRoundedRect(rect, h / 2.0, h / 2.0)
            p.fillPath(path, base)
            center = (-120.0 + (self.width() + 240.0) * self._phase)
            grad = QLinearGradient(center - 80.0, 0.0, center + 80.0, 0.0)
            grad.setColorAt(0.0, QColor(109, 139, 255, 0))
            grad.setColorAt(0.5, QColor(139, 158, 255, 95))
            grad.setColorAt(1.0, QColor(109, 139, 255, 0))
            p.fillPath(path, grad)
            y += h + 10.0
        p.end()


class _DragHeader(QWidget):
    """标题栏：按住即可拖动整个结果窗。"""

    def __init__(self, owner: "ResultWindow", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._owner = owner
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setToolTip("按住标题栏可拖动窗口")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._owner._begin_drag(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._owner._dragging:
            self._owner._drag_to(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._owner._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._owner._end_drag()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        event.accept()


class _BodyStack(QStackedWidget):
    """让 StackedWidget 的 sizeHint 由固定高度决定，避免切页时窗口乱跳。"""


class ResultWindow(QWidget):
    retry_requested = Signal()
    settings_requested = Signal()
    followup_requested = Signal(str)

    SHADOW_X = 18
    SHADOW_TOP = 16
    SHADOW_BOTTOM = 22
    PANEL_W = 468
    SOURCE_W = 228         # 左侧“原文栏”宽度（仅学术翻译且有原文时展开）
    LOADING_BODY_H = 112
    ERROR_BODY_H = 152
    MIN_BODY_H = 76
    MAX_BODY_H = 404
    CHAT_BAR_H = 42
    CHAT_GAP = 8
    FADE_MS = 140          # 消失时的淡出时长
    GROW_ANIM_MS = 150     # 流式增长时每次重定向的动画时长
    GROW_FINAL_MS = 180    # 结果完成后落定的动画时长
    PIN_WATCH_MS = 450     # 钉住后周期性地重新置顶

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # 不再使用 Qt.WindowDoesNotAcceptFocus：显示时仍以 WS_EX_NOACTIVATE 弹出，
        # 只有用户点击追问输入框时才临时清掉 NOACTIVATE 以获取键盘焦点。
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("选即结果")
        self.setStyleSheet(RESULT_QSS)

        self._panel_w = self.PANEL_W
        self._outer_w = self.PANEL_W + self.SHADOW_X * 2
        self.setFixedWidth(self._outer_w)

        self._feature: FeatureSpec | None = None
        self._anchor = QPoint(0, 0)
        self._body_h = self.LOADING_BODY_H
        self._place_above = False
        self._final_text = ""
        self._stream_buffer = ""
        self._anim: QParallelAnimationGroup | None = None
        self._grow_anim: QPropertyAnimation | None = None
        self._grow_target_rect = QRect()
        self._fade_anim: QPropertyAnimation | None = None
        self._no_activate_applied = False
        self._keyboard_enabled = False
        self._pinned = False
        self._pin_timer = QTimer(self)
        self._pin_timer.setInterval(self.PIN_WATCH_MS)
        self._pin_timer.timeout.connect(self._enforce_pinned_topmost)
        self._grow_timer = QTimer(self)
        self._grow_timer.setSingleShot(True)
        self._grow_timer.setInterval(55)
        self._grow_timer.timeout.connect(self._grow_to_fit)

        # 多轮追问状态
        self._qa_rounds: list[dict] = []
        self._chat_pending = False
        self._chat_enabled = False
        self._stream_started = False
        self._stream_cursor: QTextCursor | None = None
        self._stream_fmt: QTextCharFormat | None = None

        # 拖动状态
        self._dragging = False
        self._drag_offset = QPoint(0, 0)
        self._pinned_pos: QPoint | None = None

        # 排版选项
        self._fmt_paragraphs = True
        self._fmt_bold = True
        self._kw_terms: list[str] = list(DEFAULT_GLOSSARY)
        self._kw_inflections = True

        # 左侧原文栏与句级悬浮对齐
        self._source_text = ""
        self._source_sentences: list[str] = []
        self._result_block_count = 0
        self._block_sentence_spans: list[list] = []
        self._source_hover_key: tuple | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(self.SHADOW_X, self.SHADOW_TOP, self.SHADOW_X, self.SHADOW_BOTTOM)
        outer.setSpacing(0)
        # 高度由几何动画逐帧控制；禁止布局自动改动顶层窗口尺寸（否则增长动画会被夹回）
        outer.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)

        panel = QFrame(self)
        panel.setObjectName("resultPanel")
        shadow = QGraphicsDropShadowEffect(panel)
        shadow.setBlurRadius(42)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 185))
        panel.setGraphicsEffect(shadow)
        outer.addWidget(panel)

        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)

        # ---------------- 头部（可拖动，不显示“→ 简体中文”）
        header = _DragHeader(self, panel)
        self._header = header
        header.setObjectName("resultHeader")
        header.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(15, 12, 10, 9)
        header_layout.setSpacing(8)

        self._badge = QFrame(header)
        self._badge.setObjectName("featureBadge")
        self._badge.setFixedSize(28, 28)
        badge_layout = QHBoxLayout(self._badge)
        badge_layout.setContentsMargins(0, 0, 0, 0)
        self._badge_icon = QLabel(self._badge)
        self._badge_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge_layout.addWidget(self._badge_icon)
        header_layout.addWidget(self._badge)

        self._title = QLabel("学术翻译", header)
        self._title.setObjectName("resultTitle")
        header_layout.addWidget(self._title)

        header_layout.addStretch(1)

        self._model_badge = QLabel("", header)
        self._model_badge.setObjectName("modelBadge")
        self._model_badge.setMaximumWidth(170)
        header_layout.addWidget(self._model_badge)

        # 右上角只保留“钉住”按钮（原关闭按钮已移除；未钉住时点击窗外即消失）
        self._pin_btn = QPushButton(header)
        self._pin_btn.setObjectName("headerIconBtn")
        self._pin_btn.setCheckable(True)
        self._pin_btn.setIcon(icons.icon("pin", "#9DA9C0", 16, active_color="#C3D2FF"))
        self._pin_btn.setIconSize(QSize(16, 16))
        self._pin_btn.setFixedSize(30, 30)
        self._pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pin_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._pin_btn.setToolTip("钉住窗口：保持置顶，点击外部不关闭")
        self._pin_btn.toggled.connect(self._on_pin_toggled)
        header_layout.addWidget(self._pin_btn)
        panel_layout.addWidget(header)

        # 让头部里的装饰元素不拦截鼠标，按住任意位置都能拖动
        for passive in (self._badge, self._badge_icon, self._title, self._model_badge):
            passive.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        # ---------------- 主体
        self._stack = _BodyStack(panel)
        self._stack.setFixedHeight(self._body_h)
        panel_layout.addWidget(self._stack)

        # 加载页
        self._loading_page = QWidget(self._stack)
        loading_layout = QVBoxLayout(self._loading_page)
        loading_layout.setContentsMargins(18, 14, 18, 10)
        loading_layout.setSpacing(11)
        loading_top = QHBoxLayout()
        loading_top.setSpacing(11)
        self._spinner = Spinner(24, "#839DFF", self._loading_page)
        loading_top.addWidget(self._spinner, 0, Qt.AlignmentFlag.AlignTop)
        loading_texts = QVBoxLayout()
        loading_texts.setSpacing(3)
        self._loading_title = QLabel("正在处理…", self._loading_page)
        self._loading_title.setObjectName("loadingTitle")
        self._loading_sub = QLabel("正在连接模型", self._loading_page)
        self._loading_sub.setObjectName("loadingSub")
        loading_texts.addWidget(self._loading_title)
        loading_texts.addWidget(self._loading_sub)
        loading_top.addLayout(loading_texts, 1)
        loading_layout.addLayout(loading_top)
        self._shimmer = ShimmerBlock(self._loading_page)
        loading_layout.addWidget(self._shimmer)
        loading_layout.addStretch(1)
        self._stack.addWidget(self._loading_page)

        # 内容页：左侧原文栏 + 右侧结果文本 + 底部追问输入框
        self._content_page = QWidget(self._stack)
        content_layout = QVBoxLayout(self._content_page)
        content_layout.setContentsMargins(0, 4, 10, 8)
        content_layout.setSpacing(self.CHAT_GAP)
        self._browser = QTextBrowser(self._content_page)
        self._browser.setObjectName("resultText")
        self._browser.setFrameShape(QFrame.Shape.NoFrame)
        self._browser.setReadOnly(True)
        self._browser.setOpenExternalLinks(False)
        self._browser.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._browser.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._browser.setFont(reading_font(16, 400))
        self._browser.document().setDefaultFont(reading_font(16, 400))
        self._browser.document().setDocumentMargin(2.0)
        self._browser.document().setDefaultStyleSheet(BROWSER_DOC_CSS)
        self._browser.verticalScrollBar().setStyleSheet(
            "QScrollBar:vertical { background: transparent; width: 8px; margin: 0; }"
            "QScrollBar::handle:vertical { background: #303A50; border-radius: 4px; min-height: 24px; }"
            "QScrollBar::handle:vertical:hover { background: #404D68; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
        )
        self._browser.setMouseTracking(True)
        self._browser.viewport().setMouseTracking(True)
        self._browser.viewport().installEventFilter(self)

        # 左侧原文栏：悬浮译文某一句时显示对应原文句，并给对应单词加下划线
        self._source_panel = QFrame(self._content_page)
        self._source_panel.setObjectName("sourcePanel")
        self._source_panel.setFixedWidth(self.SOURCE_W)
        source_layout = QVBoxLayout(self._source_panel)
        source_layout.setContentsMargins(13, 8, 12, 8)
        source_layout.setSpacing(6)
        source_head = QHBoxLayout()
        source_head.setContentsMargins(0, 0, 0, 0)
        source_head.setSpacing(6)
        self._source_title = QLabel("原文", self._source_panel)
        self._source_title.setObjectName("sourceTitle")
        source_head.addWidget(self._source_title)
        source_head.addStretch(1)
        self._source_caption = QLabel("", self._source_panel)
        self._source_caption.setObjectName("sourceCaption")
        source_head.addWidget(self._source_caption)
        source_layout.addLayout(source_head)
        self._source_label = QLabel(self._source_panel)
        self._source_label.setObjectName("sourceText")
        self._source_label.setTextFormat(Qt.TextFormat.RichText)
        self._source_label.setWordWrap(True)
        self._source_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._source_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self._source_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        source_layout.addWidget(self._source_label)
        self._source_panel.hide()

        body_row = QHBoxLayout()
        body_row.setContentsMargins(0, 0, 0, 0)
        body_row.setSpacing(0)
        body_row.addWidget(self._source_panel)
        body_row.addWidget(self._browser, 1)
        content_layout.addLayout(body_row, 1)

        self._chat_bar = QFrame(self._content_page)
        self._chat_bar.setObjectName("chatBar")
        self._chat_bar.setFixedHeight(self.CHAT_BAR_H)
        chat_layout = QHBoxLayout(self._chat_bar)
        chat_layout.setContentsMargins(6, 4, 5, 4)
        chat_layout.setSpacing(4)
        self._chat_edit = QLineEdit(self._chat_bar)
        self._chat_edit.setObjectName("chatInput")
        self._chat_edit.setPlaceholderText("针对这段翻译继续提问…")
        self._chat_edit.setClearButtonEnabled(False)
        self._chat_edit.returnPressed.connect(self._on_send_clicked)
        self._chat_edit.installEventFilter(self)
        palette = self._chat_edit.palette()
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#6F7C95"))
        palette.setColor(QPalette.ColorRole.Text, QColor("#EEF2FA"))
        self._chat_edit.setPalette(palette)
        chat_layout.addWidget(self._chat_edit, 1)
        self._send_btn = QPushButton("发送", self._chat_bar)
        self._send_btn.setObjectName("sendBtn")
        self._send_btn.setIcon(icons.icon("send", "#0A0D15", 14))
        self._send_btn.setIconSize(QSize(14, 14))
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._send_btn.setToolTip("发送追问（Enter）")
        self._send_btn.clicked.connect(self._on_send_clicked)
        chat_layout.addWidget(self._send_btn)
        self._chat_bar.hide()
        content_layout.addWidget(self._chat_bar)
        self._stack.addWidget(self._content_page)

        # 错误页
        self._error_page = QWidget(self._stack)
        error_layout = QVBoxLayout(self._error_page)
        error_layout.setContentsMargins(18, 10, 18, 12)
        error_layout.setSpacing(9)
        error_head = QHBoxLayout()
        error_head.setSpacing(9)
        err_icon_wrap = QFrame(self._error_page)
        err_icon_wrap.setFixedSize(28, 28)
        err_icon_wrap.setStyleSheet("QFrame { background: #2A181F; border: 1px solid #4A2833; border-radius: 8px; }")
        err_icon_layout = QHBoxLayout(err_icon_wrap)
        err_icon_layout.setContentsMargins(0, 0, 0, 0)
        err_icon = QLabel(err_icon_wrap)
        err_icon.setPixmap(icons.pixmap("alert", "#FF8292", 16))
        err_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        err_icon_layout.addWidget(err_icon)
        error_head.addWidget(err_icon_wrap, 0, Qt.AlignmentFlag.AlignTop)
        self._error_title = QLabel("翻译失败", self._error_page)
        self._error_title.setObjectName("errorTitle")
        error_head.addWidget(self._error_title, 0, Qt.AlignmentFlag.AlignVCenter)
        error_head.addStretch(1)
        error_layout.addLayout(error_head)
        self._error_detail = QLabel("", self._error_page)
        self._error_detail.setObjectName("errorDetail")
        self._error_detail.setWordWrap(True)
        self._error_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._error_detail.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        error_layout.addWidget(self._error_detail)
        error_buttons = QHBoxLayout()
        error_buttons.setSpacing(8)
        self._error_settings_btn = QPushButton("检查设置", self._error_page)
        self._error_settings_btn.setObjectName("errorPrimaryBtn")
        self._error_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._error_settings_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._error_settings_btn.clicked.connect(self._on_error_settings)
        self._error_retry_btn = QPushButton("重试", self._error_page)
        self._error_retry_btn.setObjectName("errorGhostBtn")
        self._error_retry_btn.setIcon(icons.icon("refresh", "#B7C3D9", 14))
        self._error_retry_btn.setIconSize(QSize(14, 14))
        self._error_retry_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._error_retry_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._error_retry_btn.clicked.connect(self.retry_requested.emit)
        error_buttons.addWidget(self._error_settings_btn)
        error_buttons.addWidget(self._error_retry_btn)
        error_buttons.addStretch(1)
        error_layout.addLayout(error_buttons)
        error_layout.addStretch(1)
        self._stack.addWidget(self._error_page)
        self._stack.setCurrentWidget(self._loading_page)

        # ---------------- 底部栏
        self._footer = QFrame(panel)
        self._footer.setObjectName("resultFooter")
        self._footer.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        footer_layout = QHBoxLayout(self._footer)
        footer_layout.setContentsMargins(15, 8, 11, 10)
        footer_layout.setSpacing(8)

        self._status_icon = QLabel(self._footer)
        self._status_icon.setFixedSize(15, 15)
        self._status_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        footer_layout.addWidget(self._status_icon)

        self._status_label = QLabel("", self._footer)
        self._status_label.setObjectName("statusLabel")
        self._status_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        footer_layout.addWidget(self._status_label)
        footer_layout.addStretch(1)

        panel_layout.addWidget(self._footer)

        self._status_icon.hide()
        self._status_label.hide()
        self._footer.hide()

    # ------------------------------------------------------------------ 对外接口
    @property
    def final_text(self) -> str:
        return self._final_text

    @property
    def qa_rounds(self) -> list[dict]:
        return self._qa_rounds

    # ------------------------------------------------------------------ 钉住 / 置顶
    def is_pinned(self) -> bool:
        return self._pinned

    def set_pinned(self, pinned: bool) -> None:
        """点亮“钉住”后：点击外部不关闭，并周期性把窗口重新置顶。"""
        pinned = bool(pinned) and self.isVisible()
        self._pinned = pinned
        if self._pin_btn.isChecked() != pinned:
            self._pin_btn.blockSignals(True)
            self._pin_btn.setChecked(pinned)
            self._pin_btn.blockSignals(False)
        self._pin_btn.setToolTip(
            "已钉住：保持置顶，点击外部不关闭；再次点击取消"
            if pinned
            else "钉住窗口：保持置顶，点击外部不关闭"
        )
        self._pin_btn.update()
        if pinned:
            self._enforce_pinned_topmost()
            self._pin_timer.start()
        else:
            self._pin_timer.stop()

    def _on_pin_toggled(self, checked: bool) -> None:
        self.set_pinned(bool(checked))

    def _enforce_pinned_topmost(self) -> bool:
        if not (self._pinned and self.isVisible()):
            return False
        try:
            winutil.keep_topmost_no_activate(int(self.winId()))
            return True
        except Exception:
            return False

    def configure_display(self, display, protection=None) -> None:
        """应用“按语义分段 / 关键词加粗”等展示选项（不改变原始结果）。"""
        self._fmt_paragraphs = bool(getattr(display, "paragraphs", True))
        self._fmt_bold = bool(getattr(display, "bold_keywords", True))
        if protection is not None:
            enabled = bool(getattr(protection, "glossary_enabled", True))
            raw_terms = getattr(protection, "glossary", []) or []
            self._kw_terms = [str(t) for t in raw_terms] if enabled else []
            self._kw_inflections = bool(getattr(protection, "glossary_inflections", True))
        if (
            self._final_text
            and not self._chat_pending
            and self._stream_cursor is None
            and self._stack.currentWidget() is self._content_page
        ):
            self._render_conversation()
            self._grow_to_fit(final=True)

    def set_model_badge(self, model: str) -> None:
        text = model.strip() or "未配置模型"
        self._model_badge.setText(text)
        self._model_badge.setToolTip(f"当前使用的模型：{text}")

    def show_loading(
        self,
        feature: FeatureSpec,
        model: str,
        anchor: QPoint,
        target_language: str = "",
        source_text: str = "",
    ) -> None:
        self._grow_timer.stop()
        self._stop_anim()
        self._stop_fade(finish_hide=False)
        self._finish_grow_now()
        self.set_pinned(False)
        self._feature = feature
        self._anchor = QPoint(int(anchor.x()), int(anchor.y()))
        self._source_text = (
            normalize_text(source_text) if feature.id == "translate" and source_text else ""
        )
        self._source_sentences = split_sentences(self._source_text) if self._source_text else []
        self._result_block_count = 0
        self._block_sentence_spans = []
        self._source_hover_key = None
        self._apply_source_panel_state()
        self._final_text = ""
        self._stream_buffer = ""
        self._pinned_pos = None
        self._dragging = False
        self._keyboard_enabled = False
        self._qa_rounds = []
        self._chat_pending = False
        self._chat_enabled = False
        self._stream_started = False
        self._stream_cursor = None
        self._chat_edit.clear()
        self._chat_bar.hide()

        self._title.setText(feature.name)
        self._badge_icon.setPixmap(icons.pixmap(feature.icon, "#B4C4FF", 17))
        self.set_model_badge(model)

        self._loading_title.setText(f"{feature.loading_text}…")
        self._loading_sub.setText(f"正在连接 {model.strip() or '模型服务'}")
        self._browser.clear()
        self._stack.setCurrentWidget(self._loading_page)
        self._body_h = self.LOADING_BODY_H
        self._clear_status()
        self._error_detail.setText("")

        # 预先决定向上还是向下展开，避免流式输出时窗口来回翻转
        screen = QGuiApplication.screenAt(self._anchor) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
        tallest_panel = 54 + self.MAX_BODY_H + 48
        if area is not None:
            self._place_above = self._anchor.y() + 14 + tallest_panel > area.bottom() - 4
        else:
            self._place_above = False

        self._relayout_for_body(self.LOADING_BODY_H)
        self._show_with_animation()

    def append_delta(self, piece: str) -> None:
        if not piece:
            return
        if not self._final_text and self._stack.currentWidget() is not self._content_page:
            self._stream_buffer = ""
            self._chat_bar.hide()
        self._final_text = ""  # 流式过程中 final_text 只在完成后有效
        self._stream_buffer += piece
        if self._stack.currentWidget() is not self._content_page:
            self._browser.clear()
            self._stack.setCurrentWidget(self._content_page)
            self._clear_status()
        cursor = self._browser.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(piece)
        self._browser.setTextCursor(cursor)
        self._scroll_to_bottom()
        if not self._grow_timer.isActive():
            self._grow_timer.start()

    def finish(self, text: str, restore: RestoreResult | None, protected_count: int, unique_terms: int) -> None:
        self._grow_timer.stop()
        self._final_text = text
        self._stream_buffer = ""
        self._qa_rounds = []
        self._chat_pending = False
        self._stream_cursor = None
        if self._stack.currentWidget() is not self._content_page:
            self._stack.setCurrentWidget(self._content_page)
        self._render_conversation()
        self._browser.moveCursor(QTextCursor.MoveOperation.Start)
        self._browser.verticalScrollBar().setValue(0)
        # 结果下方出现追问输入框（加载/流式阶段保持隐藏）
        self._chat_edit.setPlaceholderText(
            "针对这段翻译继续提问…"
            if (self._feature is None or self._feature.id == "translate")
            else "继续追问这段内容…"
        )
        self._chat_edit.clear()
        self._chat_bar.show()
        self._set_chat_enabled(True)

        # 不翻译词/占位符相关的“已保护 X 处”状态提示已按要求移除，不再显示在结果窗底部；
        # 受保护词仍会在 controller 中正常还原，只是不再展示统计标注。
        if self._feature is not None and self._feature.id == "explain":
            self._set_status("info", "内容由 AI 生成，请核实关键信息", "#7F8BA3")
        else:
            self._clear_status()
        self._grow_to_fit(final=True)

    def fail(self, message: str) -> None:
        self._grow_timer.stop()
        self._final_text = ""
        self._stream_buffer = ""
        self._chat_pending = False
        self._stream_cursor = None
        self._qa_rounds = []
        self._chat_bar.hide()
        name = self._feature.name if self._feature is not None else "处理"
        self._error_title.setText(f"{name}失败")
        self._error_detail.setText(message.strip() or "发生了未知错误，请稍后重试。")
        self._stack.setCurrentWidget(self._error_page)
        self._clear_status()
        # 按错误文案行数动态决定高度，避免长错误被截断或短错误留白过多
        detail_text = self._error_detail.text()
        metrics = QFontMetrics(ui_font(13))
        text_rect = metrics.boundingRect(
            QRect(0, 0, self._panel_w - 36, 2000),
            int(Qt.TextFlag.TextWordWrap),
            detail_text,
        )
        detail_h = max(18, int(text_rect.height()) + 2)
        body_h = max(124, min(258, 102 + detail_h))
        self._relayout_for_body(body_h)

    # ------------------------------------------------------------------ 多轮追问
    def begin_followup(self, question: str, model: str = "") -> None:
        """发出追问：在结果下方追加“问/答”区块，并进入流式回答状态。"""
        self._chat_pending = True
        self._set_chat_enabled(False)
        if model:
            self.set_model_badge(model)
        self._qa_rounds.append({"question": question, "answer": "", "error": "", "pending": True})
        self._stream_started = False
        self._stream_cursor = None
        self._render_conversation(show_pending=True)
        self._scroll_to_bottom()
        QTimer.singleShot(0, self._scroll_to_bottom)
        self._grow_to_fit(final=True)

    def append_followup_delta(self, piece: str) -> None:
        if not piece or not self._qa_rounds:
            return
        round_ = self._qa_rounds[-1]
        if not round_.get("pending"):
            return
        if not self._stream_started:
            self._stream_started = True
            round_["answer"] += piece
            # 先渲染出空的回答区块，再把流式文本逐段插入文档末尾
            self._render_conversation(show_pending=False, blank_pending_answer=True)
            self._stream_cursor = QTextCursor(self._browser.document())
            self._stream_cursor.movePosition(QTextCursor.MoveOperation.End)
            fmt = QTextCharFormat()
            fmt.setForeground(QColor("#E9EDF6"))
            fmt.setFont(reading_font(16, 400))
            self._stream_fmt = fmt
            self._stream_cursor.insertText(piece, fmt)
        else:
            round_["answer"] += piece
            if self._stream_cursor is not None:
                self._stream_cursor.insertText(piece, self._stream_fmt)
        self._scroll_to_bottom()
        if not self._grow_timer.isActive():
            self._grow_timer.start()

    def finish_followup(self, content: str) -> None:
        if not self._qa_rounds:
            return
        round_ = self._qa_rounds[-1]
        round_["answer"] = content
        round_["error"] = ""
        round_["pending"] = False
        self._chat_pending = False
        self._stream_started = False
        self._stream_cursor = None
        self._render_conversation()
        self._scroll_to_bottom()
        QTimer.singleShot(0, self._scroll_to_bottom)
        self._set_chat_enabled(True)
        self._grow_to_fit(final=True)
        if self._keyboard_enabled:
            QTimer.singleShot(0, self._focus_chat_edit)

    def fail_followup(self, message: str) -> None:
        if not self._qa_rounds:
            return
        round_ = self._qa_rounds[-1]
        round_["answer"] = ""
        round_["error"] = message.strip() or "追问失败，请稍后重试。"
        round_["pending"] = False
        self._chat_pending = False
        self._stream_started = False
        self._stream_cursor = None
        self._render_conversation()
        self._scroll_to_bottom()
        self._set_chat_enabled(True)
        self._grow_to_fit(final=True)
        if self._keyboard_enabled:
            QTimer.singleShot(0, self._focus_chat_edit)

    def dismiss(self, *, immediate: bool = False) -> None:
        """收起结果窗：默认先淡出再隐藏；immediate=True 用于退出时立即隐藏。"""
        self._stop_anim()
        self._grow_timer.stop()
        self._dragging = False
        self._chat_pending = False
        self._stream_cursor = None
        # 增长动画进行中被关闭时冻结在当前高度淡出，避免关闭前瞬间跳到最终高度
        self._stop_grow_anim(apply_target=False)
        self._pin_timer.stop()
        if not self.isVisible():
            self._stop_fade(finish_hide=False)
            self._finish_hide()
            return
        if immediate:
            self._stop_fade(finish_hide=False)
            self._finish_hide()
            return
        if self._fade_anim is not None:
            return  # 正在淡出
        self._grow_timer.stop()
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(self.FADE_MS)
        anim.setStartValue(float(self.windowOpacity()))
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(self._on_fade_finished)
        self._fade_anim = anim
        anim.start()

    def _on_fade_finished(self) -> None:
        anim = self._fade_anim
        self._fade_anim = None
        if anim is not None:
            try:
                anim.deleteLater()
            except RuntimeError:
                pass
        self._finish_hide()

    def _stop_fade(self, *, finish_hide: bool = False) -> None:
        anim = self._fade_anim
        self._fade_anim = None
        if anim is not None:
            try:
                anim.stop()
                anim.deleteLater()
            except RuntimeError:
                pass
        if finish_hide:
            self._finish_hide()

    def _finish_hide(self) -> None:
        self._pin_timer.stop()
        if self._pinned or self._pin_btn.isChecked():
            self.set_pinned(False)
        self._keyboard_enabled = False
        self.setWindowOpacity(1.0)
        if self.isVisible():
            self.hide()

    def is_busy(self) -> bool:
        return self.isVisible() and (
            self._stack.currentWidget() is self._loading_page or self._chat_pending
        )

    # ------------------------------------------------------------------ 富文本渲染
    def _render_conversation(self, *, show_pending: bool = False, blank_pending_answer: bool = False) -> None:
        if not self._final_text:
            return
        result_html = render_rich_text(
            self._final_text,
            keywords=self._kw_terms,
            inflections=self._kw_inflections,
            paragraphs=self._fmt_paragraphs,
            bold_keywords=self._fmt_bold,
        )
        parts: list[str] = [result_html]
        last_index = len(self._qa_rounds) - 1
        for index, round_ in enumerate(self._qa_rounds):
            blank_last = blank_pending_answer and round_.get("pending") and index == last_index
            parts.append(
                '<hr style="height:1px; border:none; background-color:#273149; color:#273149; '
                'margin-top:10px; margin-bottom:10px;">'
            )
            question_html = html.escape(normalize_text(round_.get("question", ""))).replace("\n", "<br>")
            parts.append(
                '<p style="color:#A9BEFF; font-weight:600; margin-top:2px; margin-bottom:6px;">'
                f"问：{question_html}</p>"
            )
            error = round_.get("error", "")
            answer = round_.get("answer", "")
            if error:
                err_html = html.escape(error).replace("\n", "<br>")
                parts.append(
                    '<p style="color:#FF8D9B; margin-top:0px; margin-bottom:8px;">'
                    f"追问失败：{err_html}</p>"
                )
            elif round_.get("pending") and (not answer or blank_last):
                if show_pending:
                    parts.append(
                        '<p style="color:#7E8CA8; margin-top:0px; margin-bottom:8px;">正在思考…</p>'
                    )
                else:
                    parts.append('<p style="margin-top:0px; margin-bottom:8px;"></p>')
            elif answer:
                parts.append(
                    render_rich_text(
                        answer,
                        keywords=self._kw_terms,
                        inflections=self._kw_inflections,
                        paragraphs=self._fmt_paragraphs,
                        bold_keywords=self._fmt_bold,
                    )
                )
            else:
                parts.append('<p style="margin-top:0px; margin-bottom:8px;"></p>')
        self._browser.setHtml("".join(parts))
        self._apply_reading_format()
        self._refresh_hover_index(result_html)

    def _refresh_hover_index(self, result_html: str) -> None:
        """记录初始译文各段落/句子的文档区间，供鼠标悬浮时定位译文句子。"""
        self._source_hover_key = None
        self._block_sentence_spans = []
        if not self._source_sentences:
            self._result_block_count = 0
            return
        self._result_block_count = max(0, result_html.count("<p "))
        doc = self._browser.document()
        limit = min(self._result_block_count, doc.blockCount())
        for block_no in range(limit):
            block = doc.findBlockByNumber(block_no)
            text = block.text().replace("\u2028", "\n").replace("\u2029", "\n")
            self._block_sentence_spans.append(split_sentence_spans(text))
        self._result_block_count = len(self._block_sentence_spans)
        self._show_source_hint()

    # ------------------------------------------------------------------ 原文栏 / 句级悬浮
    def _apply_source_panel_state(self) -> None:
        has_source = bool(self._source_sentences)
        self._source_panel.setVisible(has_source)
        self._panel_w = self.PANEL_W + (self.SOURCE_W if has_source else 0)
        self._outer_w = self._panel_w + self.SHADOW_X * 2
        self.setFixedWidth(self._outer_w)
        if has_source:
            self._show_source_hint()

    def _show_source_hint(self) -> None:
        if not self._source_sentences:
            return
        self._source_caption.setText("")
        if self._final_text:
            text = "将鼠标悬浮在译文句子上，查看对应原文"
        else:
            text = "翻译完成后，悬浮译文句子查看对应原文"
        self._source_label.setText(f'<span style="color:#6E7B94;">{text}</span>')

    def _clear_source_hover(self) -> None:
        if self._source_hover_key is None:
            return
        self._source_hover_key = None
        self._show_source_hint()

    def _show_source_sentence(self, src_idx: int, sentence: str, word_span: tuple[int, int] | None) -> None:
        self._source_caption.setText(f"{src_idx + 1} / {len(self._source_sentences)}")
        if word_span is None:
            body = html.escape(sentence).replace("\n", "<br>")
        else:
            start, end = word_span
            before = html.escape(sentence[:start]).replace("\n", "<br>")
            word = html.escape(sentence[start:end])
            after = html.escape(sentence[end:]).replace("\n", "<br>")
            body = (
                f"{before}"
                '<span style="color:#FFFFFF; font-weight:700;"><u>'
                f"{word}</u></span>{after}"
            )
        self._source_label.setText(body)

    def _handle_browser_hover(self, pos: QPoint) -> None:
        if not self._source_sentences or self._feature is None or self._feature.id != "translate":
            return
        if not self._final_text or self._result_block_count <= 0:
            self._clear_source_hover()
            return
        cursor = self._browser.cursorForPosition(pos)
        block_no = cursor.blockNumber()
        if block_no < 0 or block_no >= self._result_block_count or block_no >= len(self._block_sentence_spans):
            self._clear_source_hover()
            return
        spans = self._block_sentence_spans[block_no]
        if not spans:
            self._clear_source_hover()
            return
        offset = max(0, int(cursor.positionInBlock()))
        chosen: int | None = None
        for index, span in enumerate(spans):
            if span.start <= offset < span.end:
                chosen = index
                break
        if chosen is None:
            chosen = min(
                range(len(spans)),
                key=lambda i: min(abs(offset - spans[i].start), abs(offset - spans[i].end)),
            )
        span = spans[chosen]
        base_index = sum(len(self._block_sentence_spans[i]) for i in range(block_no))
        trans_index = base_index + chosen
        total_trans = sum(len(item) for item in self._block_sentence_spans)
        src_idx = map_sentence_index(trans_index, total_trans, len(self._source_sentences))
        sentence = self._source_sentences[src_idx]
        span_len = max(1, span.end - span.start)
        local = max(0, min(span_len - 1, offset - span.start))
        ratio = (local + 0.5) / span_len
        word_span = pick_word_span(sentence, ratio)
        key = (src_idx, word_span)
        if key == self._source_hover_key:
            return
        self._source_hover_key = key
        self._show_source_sentence(src_idx, sentence, word_span)

    def _apply_reading_format(self) -> None:
        """统一设置行高，让大字号结果更易读。"""
        try:
            block_fmt = QTextBlockFormat()
            block_fmt.setLineHeight(158.0, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            cursor = QTextCursor(self._browser.document())
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.mergeBlockFormat(block_fmt)
        except Exception:
            pass

    def _scroll_to_bottom(self) -> None:
        scrollbar = self._browser.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    # ------------------------------------------------------------------ 追问输入
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._browser.viewport():
            etype = event.type()
            if etype == QEvent.Type.MouseMove:
                self._handle_browser_hover(event.position().toPoint())
            elif etype in (QEvent.Type.Leave, QEvent.Type.Wheel):
                self._clear_source_hover()
        if obj is self._chat_edit:
            etype = event.type()
            if etype == QEvent.Type.MouseButtonPress:
                self._enable_keyboard_input()
            elif etype == QEvent.Type.FocusIn:
                self._chat_bar.setProperty("focused", True)
                self._repolish(self._chat_bar)
            elif etype == QEvent.Type.FocusOut:
                self._chat_bar.setProperty("focused", False)
                self._repolish(self._chat_bar)
        return super().eventFilter(obj, event)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()

    def _enable_keyboard_input(self) -> None:
        """用户主动点击输入框时才允许激活窗口，从而正常键入中文与 Enter。"""
        self._stop_anim()
        self._finish_grow_now()
        self._stop_fade(finish_hide=False)
        self.move(self._final_pos)
        self.setWindowOpacity(1.0)
        self._keyboard_enabled = True
        try:
            winutil.clear_no_activate(int(self.winId()))
        except Exception:
            pass
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(0, self._focus_chat_edit)

    def _focus_chat_edit(self) -> None:
        if self._chat_edit.isVisible() and self._chat_edit.isEnabled():
            self._chat_edit.setFocus(Qt.FocusReason.MouseFocusReason)

    def _set_chat_enabled(self, enabled: bool) -> None:
        self._chat_enabled = bool(enabled)
        self._chat_edit.setEnabled(bool(enabled))
        self._send_btn.setEnabled(bool(enabled))
        self._send_btn.setIcon(
            icons.icon("send", "#0A0D15" if enabled else "#6B7791", 14)
        )

    def _on_send_clicked(self) -> None:
        if self._chat_pending or not self._chat_enabled:
            return
        question = self._chat_edit.text().strip()
        if not question:
            return
        self._chat_edit.clear()
        self.followup_requested.emit(question)

    # ------------------------------------------------------------------ 拖动
    def _begin_drag(self, global_pos: QPoint) -> None:
        self._stop_anim()
        self._finish_grow_now()
        self.setWindowOpacity(1.0)
        self.move(self._final_pos)
        self._dragging = True
        self._drag_offset = global_pos - self.frameGeometry().topLeft()
        self._pinned_pos = self.pos()

    def _drag_to(self, global_pos: QPoint) -> None:
        if not self._dragging:
            return
        new_pos = global_pos - self._drag_offset
        self.move(new_pos)
        self._pinned_pos = new_pos

    def _end_drag(self) -> None:
        self._dragging = False
        self._pinned_pos = self.pos()
        self._final_pos = self._pinned_pos

    # ------------------------------------------------------------------ 布局与动画
    def _status_widgets_visible(self, visible: bool) -> None:
        self._status_icon.setVisible(visible)
        self._status_label.setVisible(visible)

    def _clear_status(self) -> None:
        self._status_label.setText("")
        self._status_label.setToolTip("")
        self._status_icon.clear()
        self._status_widgets_visible(False)
        self._footer.hide()

    def _set_status(self, icon_name: str, text: str, color: str, tooltip: str = "") -> None:
        pix = icons.pixmap(icon_name, color, 14)
        self._status_icon.setPixmap(pix)
        self._status_label.setText(text)
        self._status_label.setStyleSheet(f"color: {color};")
        self._status_label.setToolTip(tooltip)
        self._footer.show()
        self._status_widgets_visible(True)

    def _chat_extra(self) -> int:
        if self._chat_bar.isVisible():
            return self.CHAT_BAR_H + self.CHAT_GAP + 2
        return 0

    def _text_body_height(self) -> int:
        extra = self._chat_extra()
        text_cap = max(84, self.MAX_BODY_H - extra)
        doc = self._browser.document()
        doc.setTextWidth(max(120.0, float(self._browser.viewport().width())))
        doc_height = doc.documentLayout().documentSize().height()
        text_h = int(min(text_cap, max(self.MIN_BODY_H, math.ceil(doc_height) + 20)))
        return text_h + extra

    def _grow_to_fit(self, final: bool = False) -> None:
        if not self.isVisible() or self._stack.currentWidget() is not self._content_page:
            return
        target = self._text_body_height()
        if final or abs(target - self._body_h) >= 4:
            self._relayout_for_body(
                target,
                keep_anchor=True,
                animate_grow=True,
                duration_ms=self.GROW_FINAL_MS if final else self.GROW_ANIM_MS,
            )

    def _outer_height_for_body(self, body_h: int) -> int:
        """按头部 + 主体 + 底部栏直接算出外层高度，避免依赖尚未刷新的布局缓存。"""
        header_h = int(self._header.sizeHint().height() or self._header.height() or 51)
        footer_h = (
            0
            if self._footer.isHidden()
            else int(self._footer.sizeHint().height() or self._footer.height() or 50)
        )
        # 面板 1px 边框上下各占 1px
        return max(
            self.SHADOW_TOP + self.SHADOW_BOTTOM + header_h + int(body_h) + footer_h + 2,
            self.SHADOW_TOP + self.SHADOW_BOTTOM + 60,
        )

    def _relayout_for_body(
        self,
        body_h: int,
        *,
        keep_anchor: bool = True,
        animate_grow: bool = False,
        duration_ms: int = 0,
    ) -> None:
        self._body_h = int(body_h)
        self._stack.setFixedHeight(self._body_h)
        self.layout().activate()
        height = self._outer_height_for_body(self._body_h)
        if self._pinned_pos is not None:
            target_pos = self._clamp_window_pos(self._pinned_pos, outer_h=height)
            self._pinned_pos = target_pos
        else:
            target_pos = self._desired_pos(outer_h=height)
        target_rect = QRect(int(target_pos.x()), int(target_pos.y()), int(self._outer_w), int(height))

        if not self.isVisible() or not keep_anchor:
            self._stop_grow_anim(apply_target=False)
            self._grow_target_rect = QRect(target_rect)
            self.setGeometry(target_rect)
            self._final_pos = target_pos
            return

        if animate_grow:
            self._start_grow_animation(target_rect, duration_ms or self.GROW_ANIM_MS)
        else:
            self._stop_grow_anim(apply_target=False)
            self._grow_target_rect = QRect(target_rect)
            self.setGeometry(target_rect)
            self._final_pos = target_pos

    def _start_grow_animation(self, target_rect: QRect, duration_ms: int) -> None:
        """把窗口几何从当前状态平滑过渡到目标矩形（高度、位置同时缓动）。"""
        if self._anim is not None:
            # 弹出动画尚未结束：先落定，避免两个位置动画互相拉扯造成抖动
            self._stop_anim()
            self.setWindowOpacity(1.0)
        current = self.geometry()
        self._stop_grow_anim(apply_target=False)
        self._grow_target_rect = QRect(target_rect)
        self._final_pos = target_rect.topLeft()
        if current == target_rect:
            if self.isVisible():
                self.setGeometry(target_rect)
            return
        anim = QPropertyAnimation(self, b"geometry", self)
        anim.setDuration(max(60, int(duration_ms)))
        anim.setStartValue(current)
        anim.setEndValue(target_rect)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(self._on_grow_finished)
        self._grow_anim = anim
        anim.start()

    def _on_grow_finished(self) -> None:
        anim = self._grow_anim
        self._grow_anim = None
        if anim is not None:
            try:
                anim.deleteLater()
            except RuntimeError:
                pass
        if self.isVisible() and not self._grow_target_rect.isNull():
            self.setGeometry(self._grow_target_rect)
            self._final_pos = self._grow_target_rect.topLeft()

    def _stop_grow_anim(self, *, apply_target: bool = True) -> None:
        anim = self._grow_anim
        self._grow_anim = None
        if anim is not None:
            try:
                anim.stop()
                anim.deleteLater()
            except RuntimeError:
                pass
        if apply_target and self.isVisible() and not self._grow_target_rect.isNull():
            self.setGeometry(self._grow_target_rect)
            self._final_pos = self._grow_target_rect.topLeft()

    def _finish_grow_now(self) -> None:
        if self._grow_anim is not None or not self._grow_target_rect.isNull():
            self._stop_grow_anim(apply_target=True)

    def _clamp_window_pos(self, pos: QPoint, *, outer_h: int | None = None) -> QPoint:
        outer_h = int(outer_h if outer_h is not None else (self.height() or self.sizeHint().height()))
        panel_h = outer_h - self.SHADOW_TOP - self.SHADOW_BOTTOM
        probe = QPoint(pos.x() + self._panel_w // 2, pos.y() + min(80, max(10, panel_h // 2)))
        screen = QGuiApplication.screenAt(probe) or QGuiApplication.primaryScreen()
        if screen is None:
            return QPoint(pos)
        area = screen.availableGeometry()
        left = max(area.left() + 4, min(pos.x() + self.SHADOW_X, area.right() - self._panel_w - 3))
        top = max(area.top() + 4, min(pos.y() + self.SHADOW_TOP, area.bottom() - panel_h - 3))
        return QPoint(left - self.SHADOW_X, top - self.SHADOW_TOP)

    def _desired_pos(self, *, outer_h: int | None = None) -> QPoint:
        outer_h = int(outer_h if outer_h is not None else (self.height() or self.sizeHint().height()))
        panel_h = outer_h - self.SHADOW_TOP - self.SHADOW_BOTTOM
        left = self._anchor.x() - 24
        if self._place_above:
            top = self._anchor.y() - panel_h - 12
        else:
            top = self._anchor.y() + 14
        screen = QGuiApplication.screenAt(self._anchor) or QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            left = max(area.left() + 4, min(left, area.right() - self._panel_w - 3))
            top = max(area.top() + 4, min(top, area.bottom() - panel_h - 3))
        return QPoint(left - self.SHADOW_X, top - self.SHADOW_TOP)

    def _show_with_animation(self) -> None:
        self.winId()
        self._keyboard_enabled = False
        winutil.set_no_activate(int(self.winId()))
        self._no_activate_applied = True
        final = self._final_pos
        if self.isVisible():
            self.setWindowOpacity(1.0)
            self.move(final)
            self.raise_()
            winutil.keep_topmost_no_activate(int(self.winId()))
            return
        self.setWindowOpacity(0.0)
        self.move(final.x(), final.y() + (4 if self._place_above else -4))
        self.show()
        self.raise_()
        winutil.set_no_activate(int(self.winId()))
        winutil.keep_topmost_no_activate(int(self.winId()))

        anim_pos = QPropertyAnimation(self, b"pos", self)
        anim_pos.setDuration(125)
        anim_pos.setStartValue(self.pos())
        anim_pos.setEndValue(final)
        anim_pos.setEasingCurve(QEasingCurve.Type.OutCubic)

        anim_opacity = QPropertyAnimation(self, b"windowOpacity", self)
        anim_opacity.setDuration(105)
        anim_opacity.setStartValue(0.0)
        anim_opacity.setEndValue(1.0)

        group = QParallelAnimationGroup(self)
        group.addAnimation(anim_pos)
        group.addAnimation(anim_opacity)
        group.finished.connect(self._on_anim_finished)
        self._anim = group
        group.start()

    def _on_anim_finished(self) -> None:
        self.setWindowOpacity(1.0)
        self.move(self._final_pos)
        self._anim = None

    def _stop_anim(self) -> None:
        if self._anim is not None:
            self._anim.stop()
            self._anim.deleteLater()
            self._anim = None

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._no_activate_applied and not self._keyboard_enabled:
            winutil.set_no_activate(int(self.winId()))
            self._no_activate_applied = True

    # ------------------------------------------------------------------ 点击判定
    def contains_global(self, x: int, y: int) -> bool:
        """屏幕坐标是否落在可见结果窗面板（不含透明阴影边距）内。"""
        if not self.isVisible():
            return False
        panel = self.findChild(QFrame, "resultPanel")
        if panel is None:
            return self.frameGeometry().contains(QPoint(int(x), int(y)))
        local = panel.mapFromGlobal(QPoint(int(x), int(y)))
        return panel.rect().contains(local)

    # ------------------------------------------------------------------ 错误
    def _on_error_settings(self) -> None:
        self.dismiss()
        self.settings_requested.emit()
