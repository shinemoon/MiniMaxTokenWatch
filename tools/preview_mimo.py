"""生成 MiMo 年度条「绿 / 黄」两态对照预览图。

用于人工确认底部长条几何与配色：
    python tools/preview_mimo.py
产物：preview/mimo_banner.png
"""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig  # noqa: E402
from mmwatch.deepseek_api import BalanceInfo, balance_to_usage  # noqa: E402
from mmwatch.mimo_api import (mimo_to_usage, parse_mimo_payload,  # noqa: E402
                              progress_text, year_progress)
from mmwatch.ui.banner import BannerWindow  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "preview", "mimo_banner.png")


def make_banner(used: int, now: datetime) -> tuple[BannerWindow, object, object]:
    cfg = AppConfig(scale=1.0, bar_width=170, bar_height=12, hit_pad=10)
    win = BannerWindow(cfg)
    ts = int(time.time() * 1000)
    win.update_usage(UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 19.0, 81.0, False,
                             ts + int(2.1 * 3600_000)),
        weekly=WindowUsage("7d", "每周窗口", 29.0, 71.0, False,
                           ts + int(3.2 * 24 * 3600_000)),
    ))
    win.update_deepseek(balance_to_usage(BalanceInfo(balance=110.0)))
    win.set_onair(True)
    info = parse_mimo_payload({
        "plan_code": "pro",
        "period": {"start_at": "2026-01-01 00:00:00",
                   "end_at": "2027-01-01 00:00:00"},
        "quota": {"total_credits": 365000000, "used_credits": used,
                  "remaining_credits": 365000000 - used},
    })
    prog = year_progress(info, now)
    win.update_mimo(mimo_to_usage(info, prog), prog.ahead)
    win.repaint()
    return win, info, prog


def main() -> int:
    app = QApplication(sys.argv)
    W, H = 900, 400
    img = QImage(W, H, QImage.Format.Format_ARGB32)
    img.fill(QColor("#1c1c1e"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    title_font = QFont("Microsoft YaHei UI", 13)
    title_font.setBold(True)
    body_font = QFont("Segoe UI", 10)

    now = datetime(2026, 4, 11, tzinfo=timezone.utc)  # 年度第 100 天
    cases = [
        ("绿色：节奏健康（已用 10% < 时间进度 27.4%）", 36500000),
        ("黄色：超前消耗（已用 50% > 时间进度 27.4%）", 182500000),
    ]
    y = 40
    for label, used in cases:
        win, _info, prog = make_banner(used, now)
        bar = QImage(win.width(), win.height(), QImage.Format.Format_ARGB32)
        bar.fill(Qt.GlobalColor.transparent)
        bp = QPainter(bar)
        win.render(bp, QPoint(0, 0))
        bp.end()

        p.setFont(title_font)
        p.setPen(QColor("#FFFFFF"))
        p.drawText(40, y, label)
        p.drawImage(40, y + 14, bar)

        lines = win.toolTip().splitlines()
        p.setFont(body_font)
        p.setPen(QColor("#B9B9C0"))
        tx = 40 + win.width() + 24
        ty = y + 30
        for ln in lines:
            p.drawText(tx, ty, ln)
            ty += 20
        p.setPen(QColor("#FFD28A"))
        p.drawText(tx, ty + 6, f"年均速度外推：{progress_text(prog)}")
        y += 180

    p.setFont(body_font)
    p.setPen(QColor("#8A8A92"))
    p.drawText(40, H - 16,
               "底部长条 = 上方单条宽度 × 3（默认，即三条之和）；"
               "悬停提示第 4 行显示 MiMo 与天数差")
    p.end()
    img.save(OUT)
    print(f"已生成 {OUT}  ({img.width()}x{img.height()})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
