"""自绘基础控件：开关、侧边导航、加载动画。"""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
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
    QIcon,
    QLinearGradient,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractSpinBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QWidget,
)

from . import icons
from .theme import ACCENT_SOFT, MUTED, TEXT, TEXT_2, ui_font


def _mix(c1: QColor, c2: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * t)),
        int(round(c1.green() + (c2.green() - c1.green()) * t)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * t)),
        int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * t)),
    )


class ToggleSwitch(QAbstractButton):
    """带滑动动画的胶囊开关。"""

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(42, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._progress = 1.0 if checked else 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(130)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        self.toggled.connect(self._on_toggled)

    def _on_anim(self, value) -> None:
        self._progress = float(value)
        self.update()

    def _on_toggled(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        self._anim.stop()
        if not self.isVisible():
            self._progress = target
            self.update()
            return
        self._anim.setStartValue(self._progress)
        self._anim.setEndValue(target)
        self._anim.start()

    def setChecked(self, checked: bool) -> None:  # noqa: N802 (Qt 命名)
        super().setChecked(checked)
        if not self.isVisible():
            self._progress = 1.0 if checked else 0.0
            self.update()

    def sizeHint(self) -> QSize:
        return QSize(42, 24)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        radius = rect.height() / 2.0
        off = QColor("#2B3345")
        on = QColor("#6D8BFF")
        track = _mix(off, on, self._progress)
        if not self.isEnabled():
            track.setAlpha(90)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(rect, radius, radius)

        # 打开时带一点渐变高光
        if self._progress > 0.01:
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            c1 = QColor("#7B95FF")
            c1.setAlpha(int(90 * self._progress))
            c2 = QColor("#A27BFF")
            c2.setAlpha(int(110 * self._progress))
            grad.setColorAt(0.0, c1)
            grad.setColorAt(1.0, c2)
            p.setBrush(grad)
            p.drawRoundedRect(rect, radius, radius)

        knob = 18.0
        margin = 3.0
        x = margin + (self.width() - knob - margin * 2) * self._progress
        knob_rect = QRectF(x, margin, knob, knob)
        # 轻微阴影
        p.setBrush(QColor(0, 0, 0, 55))
        p.drawEllipse(knob_rect.translated(0, 1.0))
        p.setBrush(QColor("#FFFFFF") if self.isEnabled() else QColor("#B8C0D0"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(knob_rect)

        if self.hasFocus():
            p.setPen(QPen(QColor(140, 164, 255, 160), 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(0.8, 0.8, self.width() - 1.6, self.height() - 1.6), radius, radius)
        p.end()


class NavButton(QAbstractButton):
    """设置窗口左侧的导航项。"""

    def __init__(self, icon_name: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self.setText(text)
        self.setCheckable(True)
        self.setFixedHeight(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._hover = False
        self._apply_icon()
        self.toggled.connect(self._apply_icon)

    def _apply_icon(self, *_args) -> None:
        color = ACCENT_SOFT if self.isChecked() else MUTED
        self.setIcon(icons.icon(self._icon_name, color, 18))
        self.setIconSize(QSize(18, 18))
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(180, 40)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0, 0, self.width(), self.height())
        checked = self.isChecked()

        if checked:
            grad = QLinearGradient(rect.topLeft(), rect.topRight())
            grad.setColorAt(0.0, QColor("#232D48"))
            grad.setColorAt(1.0, QColor("#1A2133"))
            p.setPen(QPen(QColor(109, 139, 255, 70), 1.0))
            p.setBrush(grad)
            p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 9, 9)
            # 左侧高亮指示条
            bar = QRectF(0.0, 10.0, 3.0, self.height() - 20.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#7F9BFF"))
            p.drawRoundedRect(bar, 1.5, 1.5)
        elif self._hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#171C28"))
            p.drawRoundedRect(rect, 9, 9)

        if self.hasFocus() and not self.isChecked():
            p.setPen(QPen(QColor(109, 139, 255, 90), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 9, 9)

        icon_size = 18
        icon_rect = QRectF(13, (self.height() - icon_size) / 2.0, icon_size, icon_size)
        self.icon().paint(
            p,
            icon_rect.toRect(),
            Qt.AlignmentFlag.AlignCenter,
            QIcon.Mode.Normal,
            QIcon.State.Off,
        )

        font = ui_font(13, 600 if checked else 500)
        p.setFont(font)
        p.setPen(QColor("#F2F6FF") if checked else QColor("#AAB5CA"))
        text_rect = QRectF(42, 0, self.width() - 50, self.height())
        p.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self.text())
        p.end()


class Spinner(QWidget):
    """圆环加载动画。仅在可见时驱动定时器。"""

    def __init__(self, size: int = 26, color: str = "#7F9BFF", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._size = size
        self._color = QColor(color)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.setFixedSize(size, size)

    def _tick(self) -> None:
        self._angle = (self._angle + 7) % 360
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
        width = max(2.2, self._size * 0.11)
        rect = QRectF(width / 2.0 + 1.0, width / 2.0 + 1.0, self._size - width - 2.0, self._size - width - 2.0)
        pen = QPen(QColor(255, 255, 255, 22), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawEllipse(rect)
        pen.setColor(self._color)
        p.setPen(pen)
        # Qt 角度单位为 1/16 度，逆时针为正；负号让它顺时针旋转
        p.drawArc(rect, int(-self._angle * 16), int(-100 * 16))
        p.end()


class ElidedLabel(QWidget):
    """单行省略标签，避免模型名太长撑破布局。"""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._text = text
        self._color = QColor("#9AA6BE")
        self._font = ui_font(12, 500)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)
        self.setFixedHeight(22)

    def setText(self, text: str) -> None:  # noqa: N802
        self._text = text
        self.update()

    def setColor(self, color: str | QColor) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setFont(self._font)
        fm = QFontMetrics(self._font)
        elided = fm.elidedText(self._text, Qt.TextElideMode.ElideRight, max(10, self.width() - 4))
        p.setPen(self._color)
        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), elided)
        p.end()


class SoftComboBox(QComboBox):
    """去掉原生三角箭头，统一绘制 Lucide 风格的细线箭头；完全忽略滚轮事件。

    默认 QComboBox 会在鼠标滚轮经过时直接切换选项（服务预设、目标语言、模型分配等），
    容易误改配置；这里一律 ignore，让滚轮事件继续交给父级滚动区域处理。
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._chevron = icons.icon("chevron-down", "#96A3BC", 14)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._chevron.paint(p, QRect(self.width() - 25, (self.height() - 14) // 2, 14, 14))
        p.end()


class NumberStepper(QWidget):
    """数值步进器：[−] [ 数值 + 单位 ] [+]。比原生 QSpinBox 箭头更清晰。"""

    valueChanged = Signal(int)

    def __init__(
        self,
        minimum: int = 0,
        maximum: int = 100,
        step: int = 1,
        suffix: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._step = max(1, int(step))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self._spin = QSpinBox(self)
        self._spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self._spin.setRange(int(minimum), int(maximum))
        self._spin.setSingleStep(self._step)
        if suffix:
            self._spin.setSuffix(suffix)
        self._spin.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._spin.setFixedWidth(86)
        self._spin.setToolTip("可直接输入数值")
        self._spin.valueChanged.connect(self.valueChanged.emit)

        self._minus = self._make_button("minus", "减少")
        self._plus = self._make_button("plus", "增加")
        self._minus.clicked.connect(lambda: self._nudge(-1))
        self._plus.clicked.connect(lambda: self._nudge(1))
        self._spin.valueChanged.connect(self._sync_buttons)

        layout.addWidget(self._minus)
        layout.addWidget(self._spin)
        layout.addWidget(self._plus)
        self._sync_buttons(self._spin.value())

    def _make_button(self, icon_name: str, tip: str) -> QPushButton:
        btn = QPushButton(self)
        btn.setObjectName("stepBtn")
        btn.setIcon(icons.icon(icon_name, "#B3C0D8", 14, stroke=2.2))
        btn.setIconSize(QSize(14, 14))
        btn.setFixedSize(28, 36)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tip)
        btn.setAutoRepeat(True)
        btn.setAutoRepeatDelay(350)
        btn.setAutoRepeatInterval(70)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return btn

    def _nudge(self, direction: int) -> None:
        self._spin.setValue(self._spin.value() + direction * self._step)

    def _sync_buttons(self, value: int) -> None:
        self._minus.setEnabled(value > self._spin.minimum())
        self._plus.setEnabled(value < self._spin.maximum())

    def value(self) -> int:
        return int(self._spin.value())

    def setValue(self, value: int) -> None:  # noqa: N802
        self._spin.setValue(int(value))

    def setRange(self, minimum: int, maximum: int) -> None:  # noqa: N802
        self._spin.setRange(int(minimum), int(maximum))

    def setSingleStep(self, step: int) -> None:  # noqa: N802
        self._step = max(1, int(step))
        self._spin.setSingleStep(self._step)

    def setSuffix(self, suffix: str) -> None:  # noqa: N802
        self._spin.setSuffix(suffix)

    def spinbox(self) -> QSpinBox:
        return self._spin


SEGMENTED_QSS = """
QFrame#segmentedControl {
    background: #10141D;
    border: 1px solid #2A3448;
    border-radius: 10px;
}
QPushButton#segmentButton {
    background: transparent;
    color: #93A1BA;
    border: none;
    border-radius: 8px;
    padding: 7px 15px;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: 12.5px;
    font-weight: 600;
    min-height: 18px;
}
QPushButton#segmentButton:hover {
    color: #E7ECF7;
    background-color: rgba(52, 64, 92, 130);
}
QPushButton#segmentButton[selected="true"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6C8AFF, stop:1 #8A78FF);
    color: #0A0D15;
}
QPushButton#segmentButton[selected="true"]:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #83A1FF, stop:1 #A08FFF);
}
"""


class SegmentedControl(QFrame):
    """分段切换控件：一组互斥的胶囊按钮，用于在两种处理方式之间切换。"""

    changed = Signal(str)

    def __init__(
        self,
        options: list[tuple[str, str]],
        current: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("segmentedControl")
        self.setStyleSheet(SEGMENTED_QSS)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self._buttons: dict[str, QPushButton] = {}
        self._labels: dict[str, str] = {}
        self._value = ""
        for value, label in options:
            btn = QPushButton(label, self)
            btn.setObjectName("segmentButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            btn.setToolTip(f"切换到「{label}」")
            btn.clicked.connect(lambda _checked=False, v=value: self._on_clicked(v))
            layout.addWidget(btn)
            self._buttons[value] = btn
            self._labels[value] = label
        initial = current if current in self._buttons else (next(iter(self._buttons), ""))
        self._apply(initial)

    def _apply(self, value: str) -> None:
        self._value = value
        for key, btn in self._buttons.items():
            selected = key == value
            btn.setChecked(selected)
            if btn.property("selected") != ("true" if selected else "false"):
                btn.setProperty("selected", "true" if selected else "false")
                btn.style().unpolish(btn)
                btn.style().polish(btn)
            btn.update()

    def _on_clicked(self, value: str) -> None:
        if value == self._value:
            # 点当前已选中的按钮时保持选中，不让 checkable 把它反选掉
            self._apply(value)
            return
        self._apply(value)
        self.changed.emit(value)

    def value(self) -> str:
        return self._value

    def setValue(self, value: str, *, emit: bool = False) -> None:  # noqa: N802
        if value not in self._buttons:
            return
        if value == self._value:
            self._apply(value)
            return
        self._apply(value)
        if emit:
            self.changed.emit(value)

    def options(self) -> list[tuple[str, str]]:
        return [(key, self._labels[key]) for key in self._buttons]

    def button(self, value: str) -> QPushButton | None:
        return self._buttons.get(value)
