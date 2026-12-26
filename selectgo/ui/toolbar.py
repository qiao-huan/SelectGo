"""划词后出现的悬浮按钮条：半透明、不抢焦点，并把“学术翻译”按钮放在鼠标松开处。"""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QWidget,
)

from ..features import FeatureSpec
from ..win import winutil
from . import icons

PANEL_QSS = """
QFrame#toolbarPanel {
    background-color: rgba(21, 25, 36, 0.88);
    border: 1px solid rgba(92, 110, 148, 0.55);
    border-radius: 14px;
}
QPushButton#featureBtn, QPushButton#featureBtnAccent {
    background: transparent;
    color: #D3DBEB;
    border: none;
    border-radius: 9px;
    padding: 6px 11px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 13px;
    font-weight: 600;
}
QPushButton#featureBtn:hover {
    background: rgba(46, 57, 82, 0.78);
    color: #FFFFFF;
}
QPushButton#featureBtn:pressed {
    background: rgba(58, 72, 104, 0.86);
}
QPushButton#featureBtnAccent {
    background: rgba(109, 139, 255, 0.24);
    color: #EDF1FF;
}
QPushButton#featureBtnAccent:hover {
    background: rgba(109, 139, 255, 0.38);
    color: #FFFFFF;
}
QPushButton#featureBtnAccent:pressed {
    background: rgba(109, 139, 255, 0.48);
}
"""


class SelectionToolbar(QWidget):
    feature_triggered = Signal(str)
    copy_requested = Signal()

    SHADOW_X = 14
    SHADOW_TOP = 12
    SHADOW_BOTTOM = 18
    # 静置透明度：比原来略透，仍保证文字清晰可读
    PANEL_OPACITY = 0.94
    FADE_MS = 160
    DEFAULT_AUTO_HIDE_MS = 3000

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setWindowTitle("选即快捷操作")
        self.setStyleSheet(PANEL_QSS)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(self.SHADOW_X, self.SHADOW_TOP, self.SHADOW_X, self.SHADOW_BOTTOM)
        outer.setSpacing(0)

        self._panel = QFrame(self)
        self._panel.setObjectName("toolbarPanel")
        shadow = QGraphicsDropShadowEffect(self._panel)
        shadow.setBlurRadius(30)
        shadow.setOffset(0, 7)
        shadow.setColor(QColor(0, 0, 0, 150))
        self._panel.setGraphicsEffect(shadow)
        outer.addWidget(self._panel)

        row = QHBoxLayout(self._panel)
        row.setContentsMargins(9, 6, 9, 6)
        row.setSpacing(2)

        brand = QLabel(self._panel)
        brand.setPixmap(icons.brand_pixmap(24))
        brand.setFixedSize(24, 24)
        brand.setScaledContents(True)
        brand.setCursor(Qt.CursorShape.SizeAllCursor)
        brand.setToolTip("按住“译”图标可拖动按钮条 · 选即 选中即用")
        brand.installEventFilter(self)
        self._brand = brand
        row.addWidget(brand)
        row.addSpacing(5)

        sep = QFrame(self._panel)
        sep.setFixedSize(1, 18)
        sep.setStyleSheet("background: rgba(80, 96, 130, 0.55); border: none;")
        row.addWidget(sep)
        row.addSpacing(4)

        self._features_host = QWidget(self._panel)
        self._features_layout = QHBoxLayout(self._features_host)
        self._features_layout.setContentsMargins(0, 0, 0, 0)
        self._features_layout.setSpacing(2)
        row.addWidget(self._features_host)

        # 最右侧独立的“复制”按钮：只复制当前选中的文字，不触发翻译/问答
        sep_copy = QFrame(self._panel)
        sep_copy.setFixedSize(1, 18)
        sep_copy.setStyleSheet("background: rgba(80, 96, 130, 0.55); border: none;")
        row.addSpacing(3)
        row.addWidget(sep_copy)
        row.addSpacing(2)
        self._copy_button = QPushButton("复制", self._panel)
        self._copy_button.setObjectName("featureBtn")
        self._copy_button.setIcon(icons.icon("copy", "#A3B1CC", 16))
        self._copy_button.setIconSize(QSize(16, 16))
        self._copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._copy_button.setToolTip("复制选中的文字到剪贴板")
        self._copy_button.clicked.connect(self._on_copy_clicked)
        row.addWidget(self._copy_button)

        self._feature_buttons: list[QPushButton] = []
        self._anim: QParallelAnimationGroup | None = None
        self._fade_anim: QPropertyAnimation | None = None
        self._anchor = QPoint(0, 0)
        self._final_pos = QPoint(0, 0)
        self._no_activate_applied = False
        self._dragging = False
        self._drag_offset = QPoint(0, 0)
        self._auto_hide_ms = self.DEFAULT_AUTO_HIDE_MS
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._on_auto_hide_timeout)

    # ------------------------------------------------------------------ 内容
    def set_features(self, specs: list[FeatureSpec]) -> None:
        while self._features_layout.count():
            item = self._features_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._feature_buttons.clear()
        for index, spec in enumerate(specs):
            btn = QPushButton(self._features_host)
            btn.setObjectName("featureBtnAccent" if index == 0 else "featureBtn")
            btn.setIcon(icons.icon(spec.icon, "#D5E0FF" if index == 0 else "#A3B1CC", 16))
            btn.setIconSize(QSize(16, 16))
            btn.setText(spec.name)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setToolTip(spec.description)
            btn.clicked.connect(lambda _checked=False, fid=spec.id: self._on_feature_clicked(fid))
            self._features_layout.addWidget(btn)
            self._feature_buttons.append(btn)
        self.adjustSize()

    def primary_button(self) -> QPushButton | None:
        return self._feature_buttons[0] if self._feature_buttons else None

    def primary_button_center(self) -> QPoint:
        """当前“学术翻译”按钮中心点的屏幕坐标（用于测试与定位校验）。"""
        btn = self.primary_button()
        if btn is None:
            return QPoint()
        return btn.mapToGlobal(btn.rect().center())

    # ------------------------------------------------------------------ 拖动 / 自动消失
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._brand:
            etype = event.type()
            if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._begin_drag(event.globalPosition().toPoint())
                return True
            if etype == QEvent.Type.MouseMove and self._dragging:
                self._drag_to(event.globalPosition().toPoint())
                return True
            if (
                etype == QEvent.Type.MouseButtonRelease
                and self._dragging
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._end_drag()
                return True
        return super().eventFilter(obj, event)

    def _begin_drag(self, global_pos: QPoint) -> None:
        self._stop_anim()
        self._stop_fade()
        self._hide_timer.stop()
        self._dragging = True
        self.setWindowOpacity(self.PANEL_OPACITY)
        self._drag_offset = QPoint(global_pos) - self.frameGeometry().topLeft()

    def _drag_to(self, global_pos: QPoint) -> None:
        target = QPoint(global_pos) - self._drag_offset
        screen = QGuiApplication.screenAt(QPoint(global_pos)) or QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            panel_w = max(1, self.width() - self.SHADOW_X * 2)
            panel_h = max(1, self.height() - self.SHADOW_TOP - self.SHADOW_BOTTOM)
            min_x = area.left() - self.SHADOW_X
            max_x = area.right() + 1 - panel_w - self.SHADOW_X
            min_y = area.top() - self.SHADOW_TOP
            max_y = area.bottom() + 1 - panel_h - self.SHADOW_TOP
            target.setX(max(min_x, min(target.x(), max_x)))
            target.setY(max(min_y, min(target.y(), max_y)))
        self.move(target)
        self._final_pos = QPoint(target)

    def _end_drag(self) -> None:
        self._dragging = False
        self._final_pos = self.pos()
        self._sync_anchor_to_button()
        self._restart_hide_timer()

    def _sync_anchor_to_button(self) -> None:
        btn = self.primary_button()
        if btn is not None:
            self._anchor = btn.mapToGlobal(btn.rect().center())

    def set_auto_hide_seconds(self, seconds: float) -> None:
        try:
            ms = int(round(float(seconds) * 1000))
        except (TypeError, ValueError):
            ms = self.DEFAULT_AUTO_HIDE_MS
        self._auto_hide_ms = max(0, ms)
        if self.isVisible() and not self._dragging:
            self._restart_hide_timer()

    def auto_hide_seconds(self) -> float:
        return self._auto_hide_ms / 1000.0

    def is_dragging(self) -> bool:
        return self._dragging

    def _restart_hide_timer(self) -> None:
        self._hide_timer.stop()
        if self.isVisible() and self._auto_hide_ms > 0 and not self._dragging:
            self._hide_timer.start(self._auto_hide_ms)

    def _on_auto_hide_timeout(self) -> None:
        if self.isVisible() and not self._dragging:
            self.dismiss(animate=True)

    # ------------------------------------------------------------------ 显示/隐藏
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._no_activate_applied:
            winutil.set_no_activate(int(self.winId()))
            self._no_activate_applied = True
        winutil.keep_topmost_no_activate(int(self.winId()))

    def _apply_no_activate_every_time(self) -> None:
        # 某些情况下 Qt 重新创建原生窗口后会丢失扩展样式，重新设置一次成本极低
        winutil.set_no_activate(int(self.winId()))
        self._no_activate_applied = True

    def _compute_final_pos(self, x: int, y: int) -> QPoint:
        """让首个功能按钮（学术翻译）的中心正好落在鼠标松开的位置 (x, y)。"""
        # 必须在窗口已显示、布局已生效后调用，否则隐藏窗口的子控件几何尚未确定
        self.layout().activate()
        self._panel.layout().activate()
        self._features_layout.activate()
        outer_w = self.width()
        outer_h = self.height()

        btn = self.primary_button()
        if btn is not None:
            center = btn.mapTo(self, btn.rect().center())
        else:
            center = self._panel.mapTo(self, self._panel.rect().center())

        panel_w = outer_w - self.SHADOW_X * 2
        panel_h = outer_h - self.SHADOW_TOP - self.SHADOW_BOTTOM
        panel_left = int(x) - center.x() + self.SHADOW_X
        panel_top = int(y) - center.y() + self.SHADOW_TOP

        screen = QGuiApplication.screenAt(QPoint(int(x), int(y))) or QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            panel_left = max(area.left() + 4, min(panel_left, area.right() - panel_w - 3))
            panel_top = max(area.top() + 4, min(panel_top, area.bottom() - panel_h - 3))
        return QPoint(panel_left - self.SHADOW_X, panel_top - self.SHADOW_TOP)

    def popup_at(self, x: int, y: int) -> None:
        """在屏幕坐标 (x, y)（鼠标松开的位置）弹出，并让“学术翻译”按钮位于指针正下方。"""
        self._anchor = QPoint(int(x), int(y))
        self._stop_anim()
        self._stop_fade()
        self._dragging = False
        was_visible = self.isVisible()

        if not was_visible:
            # 先以透明度 0 在指针附近显示，让 Qt 完成真实布局，再精确对齐按钮中心
            hint = self.sizeHint()
            outer_w = max(hint.width(), 200)
            outer_h = max(hint.height(), 66)
            self.resize(outer_w, outer_h)
            self.winId()
            self._apply_no_activate_every_time()
            self.setWindowOpacity(0.0)
            self.move(int(x) - outer_w // 2, int(y) - 20)
            self.show()
            self.raise_()
            self._apply_no_activate_every_time()

        final = self._compute_final_pos(int(x), int(y))
        self._final_pos = final
        winutil.keep_topmost_no_activate(int(self.winId()))

        if was_visible:
            self.setWindowOpacity(self.PANEL_OPACITY)
            self.move(final)
            self._restart_hide_timer()
            return

        self.setWindowOpacity(0.0)
        self.move(final.x(), final.y() + 5)

        anim_pos = QPropertyAnimation(self, b"pos", self)
        anim_pos.setDuration(115)
        anim_pos.setStartValue(QPoint(final.x(), final.y() + 5))
        anim_pos.setEndValue(final)
        anim_pos.setEasingCurve(QEasingCurve.Type.OutCubic)

        anim_opacity = QPropertyAnimation(self, b"windowOpacity", self)
        anim_opacity.setDuration(100)
        anim_opacity.setStartValue(0.0)
        anim_opacity.setEndValue(self.PANEL_OPACITY)

        group = QParallelAnimationGroup(self)
        group.addAnimation(anim_pos)
        group.addAnimation(anim_opacity)
        group.finished.connect(self._on_anim_finished)
        self._anim = group
        group.start()
        self._anchor = QPoint(int(x), int(y))
        self._restart_hide_timer()

    def _on_anim_finished(self) -> None:
        self.setWindowOpacity(self.PANEL_OPACITY)
        self.move(self._final_pos)
        self._anim = None

    def _stop_anim(self) -> None:
        if self._anim is not None:
            self._anim.stop()
            self._anim.deleteLater()
            self._anim = None

    def _stop_fade(self) -> None:
        if self._fade_anim is not None:
            try:
                self._fade_anim.stop()
            except RuntimeError:
                pass
            self._fade_anim.deleteLater()
            self._fade_anim = None

    def dismiss(self, *, animate: bool = False) -> None:
        self._hide_timer.stop()
        self._stop_anim()
        self._dragging = False
        if not self.isVisible():
            self._stop_fade()
            return
        if not animate:
            self._stop_fade()
            self.setWindowOpacity(1.0)
            self.hide()
            return
        self._stop_fade()
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(self.FADE_MS)
        anim.setStartValue(self.windowOpacity())
        anim.setEndValue(0.0)
        anim.finished.connect(self._finish_fade)
        self._fade_anim = anim
        anim.start()

    def _finish_fade(self) -> None:
        anim, self._fade_anim = self._fade_anim, None
        if anim is not None:
            anim.deleteLater()
        if self._dragging:
            return
        self.hide()
        self.setWindowOpacity(1.0)

    def anchor(self) -> QPoint:
        return QPoint(self._anchor)

    def contains_global(self, x: int, y: int) -> bool:
        """屏幕坐标是否落在可见面板（不含透明阴影边距）内。"""
        if not self.isVisible():
            return False
        local = self._panel.mapFromGlobal(QPoint(int(x), int(y)))
        return self._panel.rect().contains(local)

    # ------------------------------------------------------------------ 交互
    def _on_copy_clicked(self) -> None:
        anchor = QPoint(self._anchor)
        self.dismiss()
        self._anchor = anchor
        self.copy_requested.emit()

    def _on_feature_clicked(self, feature_id: str) -> None:
        self._sync_anchor_to_button()
        anchor = QPoint(self._anchor)
        self.dismiss()
        # 记录锚点不变；控制器使用 anchor() 定位结果窗
        self._anchor = anchor
        self.feature_triggered.emit(feature_id)
