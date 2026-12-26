"""生成 README 用的界面截图（开发/文档辅助脚本）。"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("SELECTGO_CONFIG_DIR", tempfile.mkdtemp(prefix="selectgo_shot_"))

from PySide6.QtCore import QEventLoop, QPoint, QRectF, QTimer, Qt  # noqa: E402
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from selectgo.config import (  # noqa: E402
    ROLE_CHAT,
    ApiProfile,
    ConfigStore,
    default_config,
)
from selectgo.features import FEATURES  # noqa: E402
from selectgo.masking import MaskRule, RestoreResult, mask_options_from_config, mask_text  # noqa: E402
from selectgo.ui.result_window import ResultWindow  # noqa: E402
from selectgo.ui.settings_window import SettingsWindow  # noqa: E402
from selectgo.ui.theme import apply_app_theme  # noqa: E402
from selectgo.ui.toolbar import SelectionToolbar  # noqa: E402

OUT = ROOT / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)


def pump(ms: int = 120) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def backdrop(w: int, h: int, *, top: str = "#252D40", bottom: str = "#1A2030") -> tuple[QPixmap, QPainter]:
    pm = QPixmap(w, h)
    pm.fill(QColor(bottom))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    grad = QLinearGradient(0, 0, w, h)
    grad.setColorAt(0, QColor(top))
    grad.setColorAt(1, QColor(bottom))
    p.fillRect(0, 0, w, h, grad)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(109, 139, 255, 26))
    p.drawEllipse(QRectF(w * 0.55, -h * 0.3, w * 0.7, h * 0.9))
    p.setBrush(QColor(155, 123, 255, 18))
    p.drawEllipse(QRectF(-w * 0.15, h * 0.55, w * 0.6, h * 0.8))
    return pm, p


def draw_window(p: QPainter, shot: QPixmap, x: int, y: int, scale: float = 1.0) -> QRectF:
    w = shot.width() / shot.devicePixelRatio() * scale
    h = shot.height() / shot.devicePixelRatio() * scale
    p.drawPixmap(QRectF(x, y, w, h), shot, QRectF(shot.rect()))
    return QRectF(x, y, w, h)


def main() -> int:
    app = QApplication([sys.argv[0]])
    apply_app_theme(app)

    # ---------------- 设置窗口（带两套示例配置 + 功能分配）
    cfg = default_config()
    cfg.api_profiles.append(
        ApiProfile(
            id="kimi",
            name="Kimi 问答",
            base_url="https://api.moonshot.cn/v1",
            api_key="",
            model="kimi-k2",
            timeout=45,
        )
    )
    cfg.role_api_ids[ROLE_CHAT] = "kimi"
    store = ConfigStore(Path(os.environ["SELECTGO_CONFIG_DIR"]) / "config.json")
    store.save(cfg)
    win = SettingsWindow(store, store.load())
    win.show()
    pump(280)
    pages = {
        0: "settings-general.png",
        1: "settings-api.png",
        2: "settings-prompts.png",
        3: "settings-rules.png",
        4: "settings-about.png",
    }
    for index, name in pages.items():
        win._go_page(index)
        pump(140)
        win.grab().save(str(OUT / name))

    # 通用页下半部分：已启用功能 + 译文显示
    win._go_page(0)
    pump(100)
    bar = win._scrolls[0].verticalScrollBar()
    bar.setValue(bar.maximum())
    pump(160)
    win.grab().save(str(OUT / "settings-display.png"))

    # API 页底部：功能使用的配置
    win._go_page(1)
    pump(100)
    bar = win._scrolls[1].verticalScrollBar()
    bar.setValue(bar.maximum())
    pump(160)
    win.grab().save(str(OUT / "settings-api-roles.png"))

    # 不翻译词页底部：即时预览
    win._go_page(3)
    pump(100)
    bar = win._scrolls[3].verticalScrollBar()
    bar.setValue(bar.maximum())
    pump(160)
    win.grab().save(str(OUT / "settings-rules-preview.png"))

    # 不翻译词页：切换到“标注法”后的顶部与标注预览
    win._scrolls[3].verticalScrollBar().setValue(0)
    win._method_control.button("annotate").click()
    pump(160)
    win.grab().save(str(OUT / "settings-rules-annotate.png"))
    bar = win._scrolls[3].verticalScrollBar()
    bar.setValue(bar.maximum())
    pump(160)
    win.grab().save(str(OUT / "settings-rules-annotate-preview.png"))
    win._method_control.button("mask").click()
    pump(60)
    win._dirty = False
    win.close()

    # ---------------- 悬浮按钮条（放在模拟桌面背景上，半透明）
    tb = SelectionToolbar()
    tb.set_features(list(FEATURES))
    tb.popup_at(640, 360)
    pump(260)
    tb_shot = tb.grab()
    tb.dismiss()
    pm, p = backdrop(760, 200)
    draw_window(p, tb_shot, 110, 54, 0.9)
    p.end()
    pm.save(str(OUT / "toolbar.png"))

    # ---------------- 结果浮窗：加载 / 完成 / 追问 / 错误
    source = (
        "Modern processors on Intel platforms use out-of-order execution and fine-grained scheduling to improve "
        "instruction-level parallelism. In addition, LLM inference relies on token-level prefill and decode; with "
        "long contexts, KV Cache capacity and bandwidth become major bottlenecks. Meanwhile, a hypervisor must give "
        "each guest enclave an isolated address space and schedule it on the host. Therefore, CXL-3.0 interconnect "
        "and RISC-V co-design matter."
    )
    mask = mask_text(
        source,
        [MaskRule("KV Cache|RISC-V|CXL-3.0")],
        options=mask_options_from_config(cfg.protection),
    )
    translated = (
        "现代处理器在 Intel 平台上采用 out-of-order 执行与 fine-grained 调度，通过乱序发射和寄存器重命名提升指令级并行度。"
        "此外，LLM 推理依赖 token 级 prefill 与 decode 阶段；在长上下文场景下，KV Cache 的容量与带宽成为主要瓶颈。"
        "与此同时，Hypervisor 需要为每个 guest enclave 维护独立的地址空间，并在 host 侧完成调度与隔离。"
        "因此，CXL-3.0 互连与 RISC-V 架构的协同设计变得尤为重要。"
    )
    protected = mask.replaced_count
    restore = RestoreResult(text=translated, restored=protected, expected=protected, missing=[])

    rw = ResultWindow()
    rw.configure_display(cfg.display, cfg.protection)
    rw.show_loading(FEATURES[0], "deepseek-chat", QPoint(520, 120), source_text=source)
    pump(240)
    loading_shot = rw.grab()
    for i in range(0, len(mask.masked), 18):
        rw.append_delta(mask.masked[i : i + 18])
        pump(12)
    # 演示状态：模拟模型返回了还原后的译文
    rw.finish(translated, restore, protected, len(mask.token_map))
    pump(280)
    # 演示左侧原文栏：悬浮译文第一句，显示对应原文句并给对应单词加下划线
    try:
        from PySide6.QtGui import QTextCursor
        block = rw._browser.document().findBlockByNumber(0)
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + 8)
        rw._handle_browser_hover(rw._browser.cursorRect(cursor).center())
        pump(40)
    except Exception:
        pass
    done_shot = rw.grab()

    # 多轮追问（使用不同模型配置）
    rw.begin_followup("为什么把 out-of-order 和 token 保留原文？", "kimi-k2")
    pump(120)
    answer = (
        "因为 out-of-order、token 等术语已在术语表中被保护，保留英文能避免歧义；"
        "此外，LLM 与计算机体系结构领域的读者更熟悉这些写法，直接保留原文更准确。"
    )
    for i in range(0, len(answer), 8):
        rw.append_followup_delta(answer[i : i + 8])
        pump(12)
    rw.finish_followup(answer)
    pump(280)
    qa_shot = rw.grab()
    rw.dismiss()

    rw2 = ResultWindow()
    rw2.show_loading(FEATURES[0], "deepseek-chat", QPoint(520, 120))
    pump(200)
    rw2.fail("API Key 无效或没有访问权限，请在设置中检查密钥。")
    pump(220)
    error_shot = rw2.grab()
    rw2.dismiss()

    # 组合图：加载 / 完成（含原文栏与悬浮态） / 错误
    pm, p = backdrop(2120, 800)
    draw_window(p, loading_shot, 40, 60, 0.78)
    draw_window(p, done_shot, 650, 150, 0.88)
    draw_window(p, error_shot, 1360, 60, 0.82)
    p.end()
    pm.save(str(OUT / "result-states.png"))

    # 单张完成态（左侧原文栏 + 悬浮句子与下划线单词）
    pm, p = backdrop(980, 720)
    draw_window(p, done_shot, 78, 42, 1.05)
    p.end()
    pm.save(str(OUT / "result.png"))

    # 单张多轮追问态
    pm, p = backdrop(980, 820)
    draw_window(p, qa_shot, 78, 42, 1.05)
    p.end()
    pm.save(str(OUT / "result-qa.png"))

    print("screenshots written to", OUT)
    for f in sorted(OUT.glob("*.png")):
        print(" -", f.name, f.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
