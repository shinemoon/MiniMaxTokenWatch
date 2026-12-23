"""生成提示面板与进度条的视觉预览图（深色/浅色背景各一张）。

用于人工确认外观是否符合预期。
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig  # noqa: E402
from mmwatch.deepseek_api import BalanceInfo, balance_to_usage  # noqa: E402
from mmwatch.ui.banner import BannerWindow  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "preview")


def draw_scene(bg: str, path: str, onair: bool = False) -> None:
    """画一张「桌面背景 + banner（含 ONAIR 灯）+ 提示面板」的合成图。"""
    W, H = 560, 260
    img = QImage(W, H, QImage.Format.Format_ARGB32)
    img.fill(QColor(bg))

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # 模拟一点桌面纹理（浅色背景用纯色即可）
    if bg != "#1c1c1e":
        p.setPen(QColor(0, 0, 0, 18))
        for x in range(0, W, 40):
            p.drawLine(x, 0, x, H)

    # ---- banner ----
    cfg = AppConfig(scale=1.0, bar_width=170, bar_height=12, hit_pad=10,
                    show_interval_bar=True, show_weekly_bar=True)
    win = BannerWindow(cfg)
    now = int(time.time() * 1000)
    win.update_usage(UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 19.0, 81.0, False,
                             now + int(2.1 * 3600_000)),
        weekly=WindowUsage("7d", "每周窗口", 29.0, 71.0, False,
                           now + int(3.2 * 24 * 3600_000)),
    ))
    win.update_deepseek(balance_to_usage(BalanceInfo(balance=110.0)))
    win.set_onair(onair)
    win.repaint()
    bar_img = QImage(win.width(), win.height(), QImage.Format.Format_ARGB32)
    bar_img.fill(Qt.GlobalColor.transparent)
    bp = QPainter(bar_img)
    win.render(bp, QPoint(0, 0))
    bp.end()

    bx, by = 60, 150
    p.drawImage(bx, by, bar_img)

    # ---- 提示面板 ----
    win._show_tip_panel()
    win._position_tip_panel(QPoint(bx + 150, by))
    app = QApplication.instance()
    app.processEvents()
    panel = win._tip_panel
    panel.adjustSize()
    panel_img = QImage(panel.width(), panel.height(),
                       QImage.Format.Format_ARGB32)
    panel_img.fill(Qt.GlobalColor.transparent)
    pp = QPainter(panel_img)
    panel.render(pp, QPoint(0, 0))
    pp.end()

    px, py = bx + 40, by - panel.height() - 14
    # 离屏预览没有 Windows 系统合成器，主动补一层卡片底来模拟
    # 真实运行时的亚克力毛玻璃（深色半透明 + 细描边 + 圆角）
    card_path = QPainterPath()
    card_path.addRoundedRect(
        QRectF(px, py, panel_img.width(), panel_img.height()), 10, 10)
    p.fillPath(card_path, QColor(28, 28, 32, 205))
    p.setPen(QPen(QColor(255, 255, 255, 28), 1))
    p.drawPath(card_path)
    p.drawImage(px, py, panel_img)

    # 标注
    f = QFont("Microsoft YaHei UI", 9)
    p.setFont(f)
    p.setPen(QColor(150, 150, 155))
    p.drawText(QPoint(bx, by + bar_img.height() + 18),
               "满格 = 额度充足 · 从右向左消耗 · 左侧 ONAIR 灯")
    p.drawText(QPoint(px, py + panel_img.height() + 16),
               "悬停提示（三行短格式）")

    p.end()
    os.makedirs(OUT, exist_ok=True)
    img.save(path)
    print(f"  已保存 {path}  ({W}x{H})")


def main() -> int:
    QApplication(sys.argv)
    print("生成预览图")
    draw_scene("#1c1c1e", os.path.join(OUT, "tip_dark.png"))
    draw_scene("#f2f2f5", os.path.join(OUT, "tip_light.png"))
    draw_scene("#1c1c1e", os.path.join(OUT, "onair_on.png"), onair=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
