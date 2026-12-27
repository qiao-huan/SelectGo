"""界面主题：色板、字体、全局与设置窗口样式。"""

from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

# 色板 —— 深色、克制、带一点蓝紫光感
BG = "#0E1016"
SIDEBAR = "#12151D"
SURFACE = "#151922"
SURFACE_2 = "#1A1F2B"
SURFACE_3 = "#202636"
INPUT_BG = "#11141C"
BORDER = "#232A39"
BORDER_STRONG = "#303A50"
TEXT = "#EDF1F8"
TEXT_2 = "#C8D1E2"
MUTED = "#8B95AB"
FAINT = "#677187"
ACCENT = "#6D8BFF"
ACCENT_HOVER = "#84A0FF"
ACCENT_PRESSED = "#5875EE"
ACCENT_SOFT = "#C7D3FF"
VIOLET = "#9B7BFF"
SUCCESS = "#45DDA0"
SUCCESS_BG = "#13261F"
WARNING = "#FFB45C"
WARNING_BG = "#2A2118"
DANGER = "#FF7383"
DANGER_BG = "#2A171D"

FONT_FAMILY = "Microsoft YaHei UI"
FONT_FALLBACKS = ["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "PingFang SC"]
MONO_FAMILY = "Cascadia Mono"


def _pick_font_family() -> str:
    try:
        families = set(QFontDatabase.families())
        for name in FONT_FALLBACKS:
            if name in families:
                return name
    except Exception:
        pass
    return FONT_FAMILY


def ui_font(px: int = 13, weight: int = 400, *, mono: bool = False) -> QFont:
    family = _pick_font_family()
    if mono:
        try:
            if MONO_FAMILY in set(QFontDatabase.families()):
                family = MONO_FAMILY
            else:
                family = "Consolas"
        except Exception:
            family = "Consolas"
    font = QFont(family)
    font.setPixelSize(px)
    try:
        font.setWeight(QFont.Weight(weight))
    except Exception:
        font.setBold(weight >= 600)
    return font


READING_FONT_FAMILIES = ["Times New Roman", "Microsoft YaHei", "Segoe UI"]


def reading_font(px: int = 16, weight: int = 400) -> QFont:
    """结果窗阅读字体：西文优先 Times New Roman，中文回退微软雅黑。"""
    font = QFont()
    try:
        font.setFamilies(list(READING_FONT_FAMILIES))
    except Exception:
        font = QFont("Times New Roman")
    font.setPixelSize(px)
    try:
        font.setWeight(QFont.Weight(weight))
    except Exception:
        font.setBold(weight >= 600)
    return font


def rgba(hex_color: str, alpha: int) -> QColor:
    color = QColor(hex_color)
    color.setAlpha(max(0, min(255, alpha)))
    return color


APP_QSS = f"""
QToolTip {{
    background-color: #171C27;
    color: #E8ECF5;
    border: 1px solid #2E374C;
    border-radius: 5px;
    padding: 5px 8px;
    font-family: "{FONT_FAMILY}", "Segoe UI";
    font-size: 12px;
}}
QMenu {{
    background-color: #161A24;
    color: #E8ECF5;
    border: 1px solid #2A3244;
    border-radius: 8px;
    padding: 6px;
    font-family: "{FONT_FAMILY}", "Segoe UI";
    font-size: 13px;
}}
QMenu::item {{
    padding: 7px 26px 7px 12px;
    border-radius: 5px;
    background: transparent;
}}
QMenu::item:selected {{
    background-color: #252D40;
    color: #FFFFFF;
}}
QMenu::item:disabled {{
    color: #6B758B;
}}
QMenu::separator {{
    height: 1px;
    background: #2A3244;
    margin: 5px 8px;
}}
QMessageBox {{
    background-color: #141821;
    color: #E8ECF5;
    font-family: "{FONT_FAMILY}", "Segoe UI";
    font-size: 13px;
}}
QMessageBox QLabel {{
    color: #E8ECF5;
    background: transparent;
}}
QMessageBox QPushButton {{
    background-color: #202736;
    color: #E8ECF5;
    border: 1px solid #333D52;
    border-radius: 7px;
    padding: 7px 18px;
    min-width: 64px;
    font-weight: 600;
}}
QMessageBox QPushButton:hover {{
    background-color: #2A3347;
}}
QMessageBox QPushButton:default {{
    background-color: #6D8BFF;
    color: #0B0E16;
    border-color: #6D8BFF;
}}
"""


def apply_app_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setFont(ui_font(13))
    app.setStyleSheet(APP_QSS)


def settings_qss() -> str:
    return f"""
* {{
    font-family: "{FONT_FAMILY}", "Microsoft YaHei", "Segoe UI";
    color: {TEXT};
    font-size: 13px;
    outline: none;
}}
QWidget#settingsRoot {{
    background: {BG};
}}
QWidget#sidebar {{
    background: {SIDEBAR};
    border-right: 1px solid #1C2230;
}}
QWidget#contentArea, QWidget#pageBody, QScrollArea, QScrollArea > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QFrame#footer {{
    background: #0C0F15;
    border-top: 1px solid #1C2230;
}}
QFrame#card {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QFrame#ruleRow {{
    background: #121620;
    border: 1px solid #222A3A;
    border-radius: 10px;
}}
QFrame#apiRow {{
    background: #121620;
    border: 1px solid #222A3A;
    border-radius: 10px;
}}
QFrame#apiRow[selected="true"] {{
    background: #141C2E;
    border: 1px solid #4A61B8;
}}
QFrame#apiRow[active="true"] {{
    background: #111C1B;
    border: 1px solid #2A5A4B;
}}
QFrame#apiRow[active="true"][selected="true"] {{
    background: #121F24;
    border: 1px solid #3D7B69;
}}
QLabel#activeBadge {{
    background: rgba(69, 221, 160, 0.14);
    color: #79E3B8;
    border: 1px solid rgba(69, 221, 160, 0.28);
    border-radius: 6px;
    padding: 1px 6px;
    font-size: 10.5px;
    font-weight: 600;
}}
QLabel#roleBadge {{
    background: rgba(109, 139, 255, 0.14);
    color: #AEBBFF;
    border: 1px solid rgba(109, 139, 255, 0.26);
    border-radius: 6px;
    padding: 1px 6px;
    font-size: 10.5px;
    font-weight: 600;
}}
QLabel#roleHint {{
    background: #0F141E;
    color: #9FB1D6;
    border: 1px solid #1F2A40;
    border-radius: 8px;
    padding: 8px 10px;
    font-size: 12px;
}}
QPushButton#activePill {{
    background: rgba(69, 221, 160, 0.10);
    color: #6BCBA4;
    border: 1px solid rgba(69, 221, 160, 0.22);
    border-radius: 8px;
    padding: 5px 11px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#activePill:disabled {{
    color: #62B595;
    background: rgba(69, 221, 160, 0.08);
    border-color: rgba(69, 221, 160, 0.18);
}}
QPushButton#enableBtn {{
    background: #1B2438;
    color: #B8C8FF;
    border: 1px solid #35446B;
    border-radius: 8px;
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#enableBtn:hover {{
    background: #24304C;
    border-color: #6D8BFF;
    color: #FFFFFF;
}}
QFrame#ruleRow[invalid="true"] {{
    border: 1px solid #7A3140;
    background: #1A1219;
}}
QFrame#softPanel {{
    background: #11151E;
    border: 1px solid #1F2736;
    border-radius: 10px;
}}
QLabel {{
    background: transparent;
    border: none;
}}
QLabel#pageTitle {{
    font-size: 24px;
    font-weight: 700;
    color: #F4F7FD;
}}
QLabel#pageSubtitle {{
    font-size: 13px;
    color: {MUTED};
}}
QLabel#cardTitle {{
    font-size: 14px;
    font-weight: 600;
    color: #EEF2F9;
}}
QLabel#cardDesc {{
    font-size: 12px;
    color: {MUTED};
}}
QLabel#fieldLabel {{
    font-size: 12px;
    font-weight: 600;
    color: {TEXT_2};
}}
QLabel#hint {{
    font-size: 12px;
    color: {FAINT};
}}
QLabel#infoBadge {{
    background: #1B2231;
    color: #9DB1FF;
    border: 1px solid #32405C;
    border-radius: 8px;
    font-size: 11px;
    font-weight: 700;
}}
QLabel#muted {{
    color: {MUTED};
}}
QLabel#errorText {{
    font-size: 12px;
    color: {DANGER};
}}
QLabel#successText {{
    font-size: 12px;
    color: {SUCCESS};
}}
QLabel#mono {{
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
}}
QLabel#brandName {{
    font-size: 18px;
    font-weight: 700;
    color: #F5F8FE;
    letter-spacing: 1px;
}}
QLabel#versionPill {{
    background: #1B2130;
    color: {MUTED};
    border: 1px solid #2A3245;
    border-radius: 8px;
    padding: 2px 7px;
    font-size: 11px;
}}
QLineEdit, QPlainTextEdit, QSpinBox, QComboBox {{
    background: {INPUT_BG};
    color: {TEXT};
    border: 1px solid {BORDER_STRONG};
    border-radius: 8px;
    padding: 8px 11px;
    selection-background-color: #4C63D9;
    selection-color: #FFFFFF;
}}
QLineEdit {{
    min-height: 20px;
}}
QLineEdit:hover, QPlainTextEdit:hover, QSpinBox:hover, QComboBox:hover {{
    border-color: #3B4761;
}}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus {{
    border: 1px solid {ACCENT};
    background: #121724;
}}
QLineEdit:disabled, QPlainTextEdit:disabled {{
    color: #5F6A80;
    background: #0E1118;
}}
QLineEdit[invalid="true"], QPlainTextEdit[invalid="true"] {{
    border: 1px solid {DANGER};
}}
QLineEdit#searchless {{
    padding-right: 10px;
}}
QPlainTextEdit#promptEdit {{
    padding: 10px 12px;
    line-height: 150%;
}}
QPlainTextEdit#glossaryEdit {{
    padding: 9px 11px;
    line-height: 148%;
}}
QComboBox {{
    padding-right: 28px;
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 28px;
    border: none;
    background: transparent;
}}
QComboBox::down-arrow {{
    image: none;
    width: 0;
    height: 0;
    border: none;
}}
QComboBox QAbstractItemView {{
    background: #171C27;
    color: {TEXT};
    border: 1px solid #2D364B;
    border-radius: 6px;
    selection-background-color: #273049;
    selection-color: #FFFFFF;
    outline: none;
    padding: 4px;
}}
QSpinBox {{
    padding-left: 10px;
    padding-right: 10px;
}}
QPushButton#stepBtn {{
    background: #171C27;
    border: 1px solid #2E374B;
    border-radius: 8px;
    padding: 0;
}}
QPushButton#stepBtn:hover {{
    background: #222A3C;
    border-color: #404D68;
}}
QPushButton#stepBtn:pressed {{
    background: #131823;
}}
QPushButton#stepBtn:disabled {{
    background: #12161F;
    border-color: #1F2634;
}}
QPushButton#primaryButton {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6C8AFF, stop:1 #8A78FF);
    color: #0A0D15;
    border: none;
    border-radius: 8px;
    padding: 9px 20px;
    font-size: 13px;
    font-weight: 700;
    min-height: 18px;
}}
QPushButton#primaryButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #82A0FF, stop:1 #A08FFF);
}}
QPushButton#primaryButton:pressed {{
    background: #5B78EC;
}}
QPushButton#primaryButton:disabled {{
    background: #2A3247;
    color: #7480A0;
}}
QPushButton#ghostButton {{
    background: #171C27;
    color: {TEXT_2};
    border: 1px solid #2E374B;
    border-radius: 8px;
    padding: 8px 14px;
    font-weight: 600;
}}
QPushButton#ghostButton:hover {{
    background: #1F2635;
    border-color: #414D67;
    color: #FFFFFF;
}}
QPushButton#ghostButton:pressed {{
    background: #141924;
}}
QPushButton#ghostButton:disabled {{
    color: #5D6880;
    border-color: #232A39;
    background: #141821;
}}
QPushButton#linkButton {{
    background: transparent;
    border: none;
    color: #93A8FF;
    padding: 4px 6px;
    font-weight: 500;
}}
QPushButton#linkButton:hover {{
    color: #BDCBFF;
}}
QPushButton#linkButton:disabled {{
    color: #5B6680;
}}
QPushButton#iconButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px;
}}
QPushButton#iconButton:hover {{
    background: #222939;
    border-color: #313B52;
}}
QPushButton#iconButton:pressed {{
    background: #1A2030;
}}
QPushButton#dangerIconButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px;
}}
QPushButton#dangerIconButton:hover {{
    background: #2B1A21;
    border-color: #5A2A37;
}}
QPushButton#addRuleButton {{
    background: transparent;
    color: #9EB0FF;
    border: 1px dashed #3A4663;
    border-radius: 9px;
    padding: 9px 14px;
    font-weight: 600;
}}
QPushButton#addRuleButton:hover {{
    background: #151B2A;
    border-color: #6D8BFF;
    color: #C5D1FF;
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px 1px 2px 0;
}}
QScrollBar::handle:vertical {{
    background: #2B3346;
    min-height: 32px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical:hover {{
    background: #3A4560;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    height: 0;
}}
QLabel#heroTitle {{
    font-size: 17px;
    font-weight: 700;
    color: #F5F8FE;
}}
QLabel#heroDesc {{
    font-size: 12.5px;
    color: #96A3BA;
}}
QLabel#rowTitle {{
    font-size: 13.5px;
    font-weight: 600;
    color: #EDF1F8;
}}
QLabel#rowDesc {{
    font-size: 12px;
    color: {MUTED};
}}
QLabel#infoText {{
    font-size: 12px;
    color: #9DADCB;
}}
QLabel#stepText {{
    font-size: 12px;
    color: #A9B6CE;
    font-weight: 500;
}}
QLabel#stepArrow {{
    font-size: 12px;
    color: #4F5D77;
}}
QLabel#countLabel {{
    font-size: 11.5px;
    color: #68748C;
}}
QLabel#ruleStatus {{
    font-size: 11.5px;
    padding-left: 50px;
}}
QFrame#rowSep {{
    background: #1E2534;
    border: none;
    max-height: 1px;
    min-height: 1px;
}}
QFrame#iconBadge {{
    background: #1C2740;
    border: 1px solid #2C3B5C;
    border-radius: 8px;
}}
QFrame#iconBadgeNeutral {{
    background: #1B2130;
    border: 1px solid #2B3448;
    border-radius: 8px;
}}
QPlainTextEdit#previewEdit {{
    background: #0F131B;
    border: 1px solid #222B3C;
    border-radius: 8px;
    padding: 7px 10px;
    color: #C9D5EA;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12.5px;
}}
QLineEdit#monoEdit {{
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
}}
QPushButton#linkButton {{
    background: transparent;
    border: none;
    color: #93A8FF;
    padding: 4px 6px;
    font-weight: 500;
}}
QPushButton#linkButton:hover {{
    color: #BDCBFF;
}}
QPushButton#addRuleButton {{
    min-height: 20px;
}}
"""
