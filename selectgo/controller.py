"""应用控制器：串联划词监听、取词、悬浮按钮条、结果窗、多轮追问、设置与托盘。"""

from __future__ import annotations

import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QObject, QPoint, QSignalBlocker, QTimer, Signal
from PySide6.QtGui import QCursor
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import APP_NAME, __version__, updater
from .config import (
    MAX_CONTEXT_COUNT,
    ROLE_CHAT,
    ROLE_TRANSLATE,
    AppConfig,
    ApiConfig,
    ConfigStore,
    normalize_context_count,
)
from .features import (
    FEATURES,
    PreparedRequest,
    build_followup_messages,
    enabled_features,
    prepare_request,
)
from .llm import LLMError, RequestCancelled, chat_completion
from .masking import RestoreResult
from .ui import icons
from .ui.result_window import ResultWindow
from .ui.settings_window import SettingsWindow
from .ui.theme import apply_app_theme
from .ui.toolbar import SelectionToolbar
from .win import uia, winutil
from .win.clipboard import write_clipboard_text
from .win.extractor import ExtractResult, SelectionExtractor
from .win.mouse_hook import MouseHookListener

def instance_suffix() -> str:
    """测试/多开时可用 SELECTGO_INSTANCE_SUFFIX 隔离单实例命名管道与互斥体。"""
    raw = os.environ.get("SELECTGO_INSTANCE_SUFFIX", "").strip()
    return "".join(ch for ch in raw if ch.isalnum() or ch in "-_")[:32]


SINGLE_INSTANCE_NAME = "SelectGo-SingleInstance-1" + (
    f"-{instance_suffix()}" if instance_suffix() else ""
)


class _ChatEmitter(QObject):
    delta = Signal(int, str)
    finished = Signal(int, str)
    failed = Signal(int, str)
    closed = Signal(int)


class _UpdateEmitter(QObject):
    checked = Signal(bool, object)     # manual, UpdateInfo | None
    downloaded = Signal(object)        # (UpdateInfo, Path)
    failed = Signal(bool, str)         # manual, message


@dataclass
class _Job:
    job_id: int
    kind: str  # "initial"（学术翻译 / 问一问首轮）或 "followup"（多轮追问）
    messages: list[dict[str, str]]
    cancel_event: threading.Event
    emitter: _ChatEmitter
    prepared: Optional[PreparedRequest] = None
    question: str = ""
    thread: Optional[threading.Thread] = None


class AppController(QObject):
    def __init__(self, store: ConfigStore, config: AppConfig, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.config = config.clone()
        self._settings: SettingsWindow | None = None
        self._server: QLocalServer | None = None

        self._current_text = ""
        self._current_anchor = QPoint(0, 0)
        self._toolbar_feature_key: tuple[str, ...] = ()

        self._jobs: dict[int, _Job] = {}
        self._next_job_id = 1
        self._active_job_id: int | None = None
        self._last_request: tuple[str, str, QPoint] | None = None
        self._chat_history: list[dict[str, str]] = []
        # 翻译上下文：最近成功完成的“学术翻译”记录（仅本次运行期间保存在内存）
        self._translation_history: list[dict[str, str]] = []

        self.last_extract: ExtractResult | None = None
        self.last_popup_latency_ms: int = 0
        self._pending_click_anchor = QPoint(0, 0)
        self._multi_click_timer = QTimer(self)
        self._multi_click_timer.setSingleShot(True)
        self._multi_click_timer.setInterval(self.MULTI_CLICK_DELAY_MS)
        self._multi_click_timer.timeout.connect(self._commit_multi_click)

        # 自动更新状态
        self._update_checking = False
        self._update_downloading = False
        self._pending_update: tuple | None = None
        self._update_emitter = _UpdateEmitter(self)
        self._update_emitter.checked.connect(self._on_update_checked)
        self._update_emitter.downloaded.connect(self._on_update_downloaded)
        self._update_emitter.failed.connect(self._on_update_failed)

        self.toolbar = SelectionToolbar()
        self.result = ResultWindow()
        self.extractor = SelectionExtractor(prefer_uia=True)
        self.hook = MouseHookListener(self)
        self.tray = self._build_tray()

        self.result.configure_display(self.config.display, self.config.protection)
        self.toolbar.set_auto_hide_seconds(self.config.selection.toolbar_timeout)
        self._wire_signals()

    # ================================================================== 构建
    def _build_tray(self) -> QSystemTrayIcon:
        tray = QSystemTrayIcon(icons.brand_icon(), self)
        tray.setToolTip(f"{APP_NAME} v{__version__} · 选中即用（右键打开设置）")

        menu = QMenu()
        self._act_settings = menu.addAction(icons.icon("settings", "#B7C3D9", 15), "打开设置")
        self._act_settings.triggered.connect(self.open_settings)
        self._act_check_update = menu.addAction(icons.icon("refresh", "#B7C3D9", 15), "检查更新")
        self._act_check_update.triggered.connect(lambda _checked=False: self.check_for_updates(manual=True))
        self._act_install_update = menu.addAction(icons.icon("download", "#7CE0B4", 15), "")
        self._act_install_update.setVisible(False)
        self._act_install_update.triggered.connect(self._on_install_update_triggered)
        self._act_toggle = menu.addAction("暂停划词")
        self._act_toggle.triggered.connect(self._on_tray_toggle_triggered)
        menu.addSeparator()
        quit_action = menu.addAction(icons.icon("close", "#B7C3D9", 15), "退出选即")
        quit_action.triggered.connect(self.quit_app)
        self._tray_menu = menu  # 防止菜单被 GC
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.messageClicked.connect(self._on_tray_message_clicked)
        self._sync_tray_toggle()
        tray.show()
        return tray

    MULTI_CLICK_DELAY_MS = 130

    def _wire_signals(self) -> None:
        self.hook.drag_finished.connect(self._on_drag_finished)
        self.hook.multi_click.connect(self._on_multi_click)
        self.hook.pointer_down.connect(self._on_pointer_down)
        self.hook.hook_failed.connect(self._on_hook_failed)

        self.toolbar.feature_triggered.connect(self._on_feature_triggered)
        self.toolbar.copy_requested.connect(self._on_copy_selection_requested)

        self.result.retry_requested.connect(self._on_retry_requested)
        self.result.settings_requested.connect(self._on_result_settings_requested)
        self.result.followup_requested.connect(self._on_followup_requested)

    def start(self) -> None:
        self._refresh_toolbar_features()
        try:
            uia.warm_up()
        except Exception:
            pass
        self.hook.start()
        if self.config.auto_update and not os.environ.get("SELECTGO_DISABLE_UPDATE_CHECK"):
            QTimer.singleShot(3000, lambda: self.check_for_updates(manual=False))

    # ================================================================== 自动更新
    def _set_update_status(self, text: str, kind: str = "hint") -> None:
        if self._settings is not None:
            try:
                self._settings.set_update_status(text, kind)
            except Exception:
                pass

    def check_for_updates(self, manual: bool = False) -> None:
        if os.environ.get("SELECTGO_DISABLE_UPDATE_CHECK"):
            return
        if self._update_checking or self._update_downloading:
            if manual:
                self._notify("检查更新", "正在检查或下载更新，请稍候…", msec=2500)
            return
        self._update_checking = True
        if manual:
            self._notify("检查更新", f"正在检查新版本（当前 v{__version__}）…", msec=2200)
            self._set_update_status("正在检查更新…")
        threading.Thread(
            target=self._run_update_check,
            args=(bool(manual),),
            name="SelectGo-Update-Check",
            daemon=True,
        ).start()

    def _run_update_check(self, manual: bool) -> None:
        try:
            info = updater.fetch_latest_release()
            newer = info if updater.is_newer(info.version, __version__) else None
        except Exception as exc:
            self._update_emitter.failed.emit(manual, str(exc))
            return
        self._update_emitter.checked.emit(manual, newer)

    def _on_update_checked(self, manual: bool, info) -> None:
        self._update_checking = False
        if info is None:
            if manual:
                self._notify("检查更新", f"已是最新版本 v{__version__}", msec=3000)
                self._set_update_status(f"已是最新版本 v{__version__}", "success")
            return
        if not getattr(sys, "frozen", False):
            if manual:
                msg = f"发现新版本 v{info.version}（当前为源码运行，不自动安装；请前往 GitHub Releases 下载）。"
                self._notify("发现新版本", msg, msec=6000)
                self._set_update_status(msg, "warning")
            return
        if info.asset is None:
            msg = f"发现新版本 v{info.version}，但该版本未提供安装包，请前往 GitHub Releases 手动下载。"
            if manual:
                self._notify("发现新版本", msg, msec=6000)
                self._set_update_status(msg, "warning")
            return
        self._set_update_status(f"发现新版本 v{info.version}，正在后台下载安装包…")
        self._notify("发现新版本", f"发现新版本 v{info.version}，正在后台下载安装包…", msec=3500)
        self._start_update_download(info)

    def _start_update_download(self, info) -> None:
        if self._update_downloading:
            return
        self._update_downloading = True
        threading.Thread(
            target=self._run_update_download,
            args=(info,),
            name="SelectGo-Update-Download",
            daemon=True,
        ).start()

    def _run_update_download(self, info) -> None:
        try:
            path = updater.download_update(info)
        except Exception as exc:
            self._update_emitter.failed.emit(False, str(exc))
            return
        self._update_emitter.downloaded.emit((info, path))

    def _on_update_downloaded(self, payload) -> None:
        self._update_downloading = False
        info, path = payload
        if path is None or not path.exists():
            return
        self._pending_update = (info, path)
        self._act_install_update.setText(f"安装更新 v{info.version} 并重启")
        self._act_install_update.setVisible(True)
        self._set_update_status(
            f"新版本 v{info.version} 已下载完成，点击托盘菜单「安装更新 v{info.version} 并重启」立即安装。",
            "success",
        )
        self._notify(
            "更新已准备好",
            f"新版本 v{info.version} 已下载完成，点击本通知或托盘菜单「安装更新 v{info.version} 并重启」立即更新。",
            msec=9000,
        )

    def _on_update_failed(self, manual: bool, message: str) -> None:
        if self._update_checking:
            self._update_checking = False
            text = f"检查更新失败：{message}"
            if manual:
                self._notify("检查更新失败", text, QSystemTrayIcon.MessageIcon.Warning, 4500)
                self._set_update_status(text, "error")
            return
        self._update_downloading = False
        text = f"下载更新失败：{message}"
        if manual:
            self._notify("更新失败", text, QSystemTrayIcon.MessageIcon.Warning, 4500)
            self._set_update_status(text, "error")

    def _on_tray_message_clicked(self) -> None:
        if self._pending_update is not None:
            self._install_pending_update()

    def _on_install_update_triggered(self, _checked: bool = False) -> None:
        self._install_pending_update()

    def _install_pending_update(self) -> None:
        if self._pending_update is None:
            return
        info, path = self._pending_update
        if not path.exists():
            self._pending_update = None
            self._act_install_update.setVisible(False)
            self._notify("更新失败", "安装包文件已不存在，请重新检查更新。", QSystemTrayIcon.MessageIcon.Warning, 4000)
            return
        if not getattr(sys, "frozen", False):
            self._notify("无法自动安装", "当前为源码运行模式，不执行安装包；请手动运行下载的安装程序。", QSystemTrayIcon.MessageIcon.Warning, 4500)
            return
        try:
            updater.launch_installer(path, current_exe=sys.executable)
        except Exception as exc:
            self._notify("安装更新失败", f"无法启动安装程序：{exc}", QSystemTrayIcon.MessageIcon.Warning, 4500)
            return
        self._notify("正在更新", f"正在安装 v{info.version}，完成后将自动重启选即…", msec=2000)
        self.shutdown()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    # ================================================================== 设置窗口
    @property
    def settings(self) -> SettingsWindow | None:
        return self._settings

    @property
    def translation_history(self) -> list[dict[str, str]]:
        return [dict(item) for item in self._translation_history]

    def _context_for_request(self, feature_id: str) -> list[dict[str, str]]:
        count = normalize_context_count(getattr(self.config, "context_count", 0))
        if feature_id != "translate" or count <= 0:
            return []
        return [dict(item) for item in self._translation_history[-count:]]

    def _record_translation(self, source: str, translation: str) -> None:
        src = (source or "").strip()
        dst = (translation or "").strip()
        if not src or not dst:
            return
        # 同一原文再次翻译成功时只保留最新一条，避免占用上下文名额
        self._translation_history = [
            item for item in self._translation_history if item.get("source") != src
        ]
        self._translation_history.append({"source": src, "translation": dst})
        if len(self._translation_history) > MAX_CONTEXT_COUNT:
            self._translation_history = self._translation_history[-MAX_CONTEXT_COUNT:]

    def open_settings(self) -> None:
        if self._settings is None:
            self._settings = SettingsWindow(self.store, self.config)
            self._settings.config_saved.connect(self._on_config_saved)
            self._settings.update_check_requested.connect(
                lambda: self.check_for_updates(manual=True)
            )
        self._settings.present(self.config)
        self._settings.raise_()
        self._settings.activateWindow()

    def _on_config_saved(self, cfg: AppConfig) -> None:
        self.config = cfg.clone()
        self._refresh_toolbar_features()
        self._sync_tray_toggle()
        self.toolbar.set_auto_hide_seconds(self.config.selection.toolbar_timeout)
        self.result.configure_display(self.config.display, self.config.protection)
        if not self.config.selection.enabled:
            self.toolbar.dismiss()
        if self.config.auto_update and not self._update_checking and not self._update_downloading and self._pending_update is None:
            if not os.environ.get("SELECTGO_DISABLE_UPDATE_CHECK"):
                QTimer.singleShot(800, lambda: self.check_for_updates(manual=False))

    def _refresh_toolbar_features(self) -> None:
        specs = enabled_features(self.config)
        key = tuple(spec.id for spec in specs)
        if key != self._toolbar_feature_key:
            self._toolbar_feature_key = key
            self.toolbar.set_features(specs)

    # ================================================================== 托盘
    def _sync_tray_toggle(self) -> None:
        enabled = self.config.selection.enabled
        self._act_toggle.setText("暂停划词" if enabled else "启用划词")
        self._act_toggle.setIcon(icons.icon("shield", "#63DBA8" if enabled else "#8B95AB", 15))
        self._act_toggle.setToolTip("开启或关闭拖动选中文字后的悬浮按钮条")

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        # 右键由 Qt 自动弹出托盘菜单（含“打开设置”）；左键也弹出菜单，双击直接打开设置。
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            try:
                self._tray_menu.popup(QCursor.pos())
            except Exception:
                pass
        elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.open_settings()

    def _notify(self, title: str, message: str, icon: QSystemTrayIcon.MessageIcon | None = None, msec: int = 3500) -> None:
        try:
            if self.tray.isVisible() and QSystemTrayIcon.isSystemTrayAvailable():
                self.tray.showMessage(title, message, icon or QSystemTrayIcon.MessageIcon.Information, msec)
        except Exception:
            pass

    def notify_startup(self, first_run: bool = False) -> None:
        """静默启动后的提示：不弹设置窗口，仅首次运行时在托盘气泡里说明。"""
        if first_run:
            self._notify(
                "选即已在系统托盘运行",
                "右键托盘图标可打开设置；拖动选中文字并松开鼠标即可翻译。",
                msec=5000,
            )

    def _on_tray_toggle_triggered(self, _checked: bool = False) -> None:
        self._set_listening_enabled(not self.config.selection.enabled)

    def _set_listening_enabled(self, enabled: bool) -> None:
        """托盘菜单切换“启用划词”：立即持久化并同步设置窗口。"""
        new_cfg = self.config.clone()
        new_cfg.selection.enabled = bool(enabled)
        try:
            self.store.save(new_cfg)
        except OSError as exc:
            self._notify("保存失败", f"无法写入配置文件：{exc}", QSystemTrayIcon.MessageIcon.Warning)
            return
        self.config = new_cfg
        self._sync_tray_toggle()
        if not enabled:
            self.toolbar.dismiss()
        if self._settings is not None:
            self._settings.sync_listen_state(bool(enabled))

    def _on_hook_failed(self, message: str) -> None:
        self._notify("划词监听启动失败", f"{message}。请尝试以管理员身份运行，或重新启动选即。", QSystemTrayIcon.MessageIcon.Warning, 6000)

    # ================================================================== 划词流程
    def _on_pointer_down(self, x: int, y: int) -> None:
        # 鼠标钩子给出的是物理像素；这里用 QCursor.pos() 取 Qt 逻辑坐标（自动适配高 DPI 与多屏）
        self._handle_pointer_down(QCursor.pos())

    def _handle_pointer_down(self, pos: QPoint) -> None:
        """处理一次全局鼠标按键按下（Qt 逻辑坐标，不含滚轮）：点到浮窗外就收起对应浮窗。"""
        if self.toolbar.isVisible() and not self.toolbar.contains_global(pos.x(), pos.y()):
            self.toolbar.dismiss()
        # 点击结果窗之外：未钉住时淡出消失（同时取消进行中的请求）；钉住时保持显示并重新置顶
        if self.result.isVisible() and not self.result.contains_global(pos.x(), pos.y()):
            if self.result.is_pinned():
                self.result._enforce_pinned_topmost()
            else:
                self._dismiss_result()

    def _dismiss_result(self) -> None:
        self._cancel_active_job()
        self._chat_history = []
        self.result.dismiss()

    def _on_drag_finished(self, sx: int, sy: int, ex: int, ey: int, duration_ms: int) -> None:
        if not self.config.selection.enabled:
            return
        if not enabled_features(self.config):
            return
        # 用钩子的物理坐标做 Win32 命中检测：在我们自己的窗口里拖动（选结果文本等）不触发
        try:
            if winutil.is_foreground_own_process():
                return
            if winutil.is_own_process_at(sx, sy) or winutil.is_own_process_at(ex, ey):
                return
            # 截图/录屏工具正在等待框选（如 Snipaste、PixPin、系统截图、QQ/微信截图浮层）：
            # 绝不能当成划词去取词，否则模拟 Ctrl+C 会让截图选区立即完成并消失。
            if winutil.is_screenshot_overlay_foreground():
                return
        except Exception:
            pass
        # 钩子坐标是物理像素，Qt 的窗口定位使用逻辑像素：用 QCursor.pos() 做高 DPI 安全换算
        anchor = QCursor.pos()
        # 等目标程序把选区/松开事件处理完，再取词。22ms 足以让浏览器与 Office 更新选区。
        QTimer.singleShot(22, lambda: self._extract_and_show(QPoint(anchor)))

    def _on_multi_click(self, x: int, y: int, count: int) -> None:
        """双击（选词）/三击（选段）后触发划词；同样必须避开截图工具浮层。"""
        if not self.config.selection.enabled:
            return
        if not enabled_features(self.config):
            return
        try:
            if winutil.is_foreground_own_process():
                return
            if winutil.is_own_process_at(x, y):
                return
            # 与拖选同样的截图浮层保护：绝不能在 Snipaste 等选区里模拟 Ctrl+C
            if winutil.is_screenshot_overlay_foreground():
                return
            if winutil.is_click_trigger_excluded_foreground():
                return
        except Exception:
            pass
        # 三击会连续触发第二次（count=2）与第三次（count=3）点击：短暂去抖，只处理最后一次
        self._pending_click_anchor = QCursor.pos()
        self._multi_click_timer.start()

    def _commit_multi_click(self) -> None:
        if not self.config.selection.enabled:
            return
        try:
            if winutil.is_foreground_own_process():
                return
            if winutil.is_screenshot_overlay_foreground():
                return
            if winutil.is_click_trigger_excluded_foreground():
                return
        except Exception:
            pass
        anchor = QPoint(self._pending_click_anchor)
        QTimer.singleShot(22, lambda: self._extract_and_show(QPoint(anchor)))

    def _extract_and_show(self, anchor: QPoint) -> None:
        if not self.config.selection.enabled:
            return
        features = enabled_features(self.config)
        if not features:
            return
        # 延迟 22ms 后再次确认前台不是截图浮层（防止取词瞬间用户恰好进入截图/框选）
        try:
            if winutil.is_screenshot_overlay_foreground():
                return
        except Exception:
            pass
        started = time.perf_counter()
        result = self.extractor.extract()
        self.last_extract = result
        text = result.text
        if not text:
            return
        max_chars = self.config.selection.max_chars
        if len(text) > max_chars:
            self.toolbar.dismiss()
            self._notify(
                "选区太长",
                f"选中的文本约 {len(text)} 字，超过上限 {max_chars} 字；请缩小选区，或在设置 → 通用中调大“最大选中长度”。",
                msec=3200,
            )
            return

        # 新的有效选区：收起旧结果并取消正在进行的请求，避免两个浮窗同时出现
        self._cancel_active_job()
        self._chat_history = []
        self._last_request = None
        self.result.dismiss()
        self._current_text = text
        self._current_anchor = QPoint(anchor)
        self._refresh_toolbar_features()
        self.toolbar.popup_at(anchor.x(), anchor.y())
        self.last_popup_latency_ms = int((time.perf_counter() - started) * 1000)

    def _on_feature_triggered(self, feature_id: str) -> None:
        if feature_id not in {spec.id for spec in FEATURES}:
            return
        text = self._current_text.strip()
        if not text:
            return
        self._start_request(feature_id, text, self.toolbar.anchor())

    def _on_copy_selection_requested(self) -> None:
        text = self._current_text.strip()
        if not text:
            return
        ok = False
        try:
            ok = write_clipboard_text(text)
        except Exception:
            ok = False
        if not ok:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(text)

    def _on_retry_requested(self) -> None:
        if self._last_request is None:
            return
        feature_id, raw_text, anchor = self._last_request
        self._start_request(feature_id, raw_text, QPoint(anchor))

    def _on_result_settings_requested(self) -> None:
        self._dismiss_result()
        self.open_settings()

    # ================================================================== 请求任务
    def _start_request(self, feature_id: str, raw_text: str, anchor: QPoint) -> None:
        try:
            prepared = prepare_request(
                self.config,
                feature_id,
                raw_text,
                context=self._context_for_request(feature_id),
            )
        except Exception:
            return
        self._last_request = (feature_id, raw_text, QPoint(anchor))
        self._cancel_active_job()
        self._chat_history = []

        job_id = self._next_job_id
        self._next_job_id += 1
        self._active_job_id = job_id

        # 角色路由：学术翻译走 translate 配置，问一问走 chat 配置（未单独分配时都用当前启用配置）
        role = ROLE_TRANSLATE if feature_id == "translate" else ROLE_CHAT
        api = self.config.api_for_role(role)
        model = (api.model or "").strip() or "未配置模型"
        self.result.configure_display(self.config.display, self.config.protection)
        source_text = prepared.original_text if feature_id == "translate" else ""
        self.result.show_loading(
            prepared.feature,
            model,
            QPoint(anchor),
            self.config.target_language,
            source_text=source_text,
        )

        emitter = _ChatEmitter()
        emitter.delta.connect(self._on_job_delta)
        emitter.finished.connect(self._on_job_finished)
        emitter.failed.connect(self._on_job_failed)
        emitter.closed.connect(self._on_job_closed)

        job = _Job(
            job_id=job_id,
            kind="initial",
            messages=prepared.messages,
            cancel_event=threading.Event(),
            emitter=emitter,
            prepared=prepared,
        )
        self._jobs[job_id] = job
        self._spawn_job(job, api)

    def _on_followup_requested(self, question: str) -> None:
        q = (question or "").strip()
        if not q or self._active_job_id is not None or self._last_request is None:
            return
        feature_id, raw_text, _anchor = self._last_request
        final_text = self.result.final_text
        if not final_text:
            return
        try:
            messages = build_followup_messages(
                self.config, feature_id, raw_text, final_text, self._chat_history, q
            )
        except Exception:
            return
        self._cancel_active_job()

        job_id = self._next_job_id
        self._next_job_id += 1
        self._active_job_id = job_id
        # 多轮追问统一使用“问一问 / 多轮问答”角色配置
        api = self.config.api_for_role(ROLE_CHAT)
        model = (api.model or "").strip() or "未配置模型"
        self.result.begin_followup(q, model)

        emitter = _ChatEmitter()
        emitter.delta.connect(self._on_job_delta)
        emitter.finished.connect(self._on_job_finished)
        emitter.failed.connect(self._on_job_failed)
        emitter.closed.connect(self._on_job_closed)

        job = _Job(
            job_id=job_id,
            kind="followup",
            messages=messages,
            cancel_event=threading.Event(),
            emitter=emitter,
            question=q,
        )
        self._jobs[job_id] = job
        self._spawn_job(job, api)

    def _spawn_job(self, job: _Job, api: ApiConfig) -> None:
        thread = threading.Thread(
            target=self._run_job,
            args=(job, api),
            name=f"SelectGo-Chat-{job.job_id}",
            daemon=True,
        )
        job.thread = thread
        thread.start()

    def _run_job(self, job: _Job, api: ApiConfig) -> None:
        try:
            content = chat_completion(
                api,
                job.messages,
                stream=True,
                cancel_event=job.cancel_event,
                on_delta=lambda piece, jid=job.job_id, emitter=job.emitter: emitter.delta.emit(jid, piece),
            )
            if not job.cancel_event.is_set():
                job.emitter.finished.emit(job.job_id, content)
        except RequestCancelled:
            pass
        except LLMError as exc:
            if not job.cancel_event.is_set():
                job.emitter.failed.emit(job.job_id, exc.message)
        except Exception as exc:  # 后台线程兜底，避免静默失败
            if not job.cancel_event.is_set():
                job.emitter.failed.emit(job.job_id, f"发生未预期的错误：{exc}")
        finally:
            try:
                job.emitter.closed.emit(job.job_id)
            except RuntimeError:
                pass

    def _on_job_delta(self, job_id: int, piece: str) -> None:
        if job_id != self._active_job_id:
            return
        job = self._jobs.get(job_id)
        if job is not None and job.kind == "followup":
            self.result.append_followup_delta(piece)
        else:
            self.result.append_delta(piece)

    def _on_job_finished(self, job_id: int, content: str) -> None:
        if job_id != self._active_job_id:
            return
        job = self._jobs.get(job_id)
        self._active_job_id = None
        if job is None:
            return
        if job.kind == "followup":
            self._chat_history.append({"role": "user", "content": job.question})
            self._chat_history.append({"role": "assistant", "content": content})
            self.result.finish_followup(content)
            return
        assert job.prepared is not None
        feature = job.prepared.feature
        mask = job.prepared.mask
        if feature.uses_protection:
            restore: RestoreResult = mask.restore(content)
            final_text = restore.text
            self.result.finish(final_text, restore, mask.replaced_count, len(mask.unique_terms))
        else:
            final_text = content
            self.result.finish(final_text, None, 0, 0)
        if feature.id == "translate" and job.prepared is not None:
            self._record_translation(job.prepared.original_text, final_text)

    def _on_job_failed(self, job_id: int, message: str) -> None:
        if job_id != self._active_job_id:
            return
        job = self._jobs.get(job_id)
        self._active_job_id = None
        if job is not None and job.kind == "followup":
            self.result.fail_followup(message)
        else:
            self.result.fail(message)

    def _on_job_closed(self, job_id: int) -> None:
        job = self._jobs.pop(job_id, None)
        if job is not None:
            try:
                job.emitter.deleteLater()
            except RuntimeError:
                pass

    def _cancel_active_job(self) -> None:
        job_id = self._active_job_id
        self._active_job_id = None
        if job_id is None:
            return
        job = self._jobs.get(job_id)
        if job is not None:
            job.cancel_event.set()

    # ================================================================== 单实例 / 退出
    def attach_server(self, server: QLocalServer) -> None:
        """接收来自第二实例的“打开设置”请求。"""
        self._server = server
        server.newConnection.connect(self._on_second_instance_connection)

    def _on_second_instance_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                break
            sock.waitForReadyRead(200)
            data = bytes(sock.readAll())
            sock.disconnectFromServer()
            sock.deleteLater()
            if b"show-settings" in data or not data:
                self.open_settings()

    def quit_app(self) -> None:
        if self._settings is not None and self._settings.isVisible():
            if not self._settings.close():  # 有未保存修改时由设置窗口询问用户
                return
        self.shutdown()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def shutdown(self) -> None:
        self._cancel_active_job()
        try:
            self._multi_click_timer.stop()
        except Exception:
            pass
        try:
            self.hook.stop()
        except Exception:
            pass
        try:
            self.toolbar.dismiss()
        except Exception:
            pass
        try:
            self.result.dismiss(immediate=True)
        except Exception:
            pass
        try:
            self.tray.hide()
        except Exception:
            pass
        if self._server is not None:
            try:
                self._server.close()
            except Exception:
                pass
            self._server = None
