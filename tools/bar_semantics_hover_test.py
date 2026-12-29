"""进度条语义与悬停宽松度测试（第 10 轮）。

覆盖两项新需求：
1. 进度条改为「满格 = 额度充足」，从右向左消耗
   - 剩余 100% -> 整条填满（绿色）
   - 剩余 0%   -> 完全为空
   - 填充块右对齐
2. 悬停判定更宽松 + 提示面板三行
   - 提示形如 ``5H: 81%, 2.1h`` / ``DS: 55%, ¥110``
   - 指针移出窗口一定距离后提示仍保留（悬停宽限）
"""

from __future__ import annotations

import os
import sys
import time
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig  # noqa: E402
from mmwatch.ui.banner import (HOVER_MARGIN, BannerWindow)  # noqa: E402

FAILED: list[str] = []


def check(cond: bool, label: str, detail: str = "") -> None:
    tag = "PASS" if cond else "FAIL"
    print(f"  [{tag}] {label}" + (f"  ({detail})" if detail else ""))
    if not cond:
        FAILED.append(label)


def render(win: BannerWindow) -> QImage:
    img = QImage(win.width(), win.height(), QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    win.render(p, QPoint(0, 0))
    p.end()
    return img


def color_span(img: QImage, y: int) -> tuple[int, int]:
    """返回该行彩色填充块的左右边界。"""
    first, last = -1, -1
    for x in range(img.width()):
        c = img.pixelColor(x, y)
        if c.alpha() < 60:
            continue
        if c.green() - c.blue() > 25 or c.red() - c.blue() > 25:
            if first < 0:
                first = x
            last = x
    return first, last


def make_usage(remaining: float, hours: float = 2.5) -> WindowUsage:
    now = int(time.time() * 1000)
    return WindowUsage(
        label="5h", title="5 小时窗口",
        used_percent=100.0 - remaining, remaining_percent=remaining,
        unlimited=False, reset_at=now + int(hours * 3600_000))


def main() -> int:
    app = QApplication(sys.argv)

    print("进度条语义与悬停宽松度测试")

    # ================= 1. 进度条语义 =================
    print("\n=== 满格=额度充足，从右向左消耗 ===")

    # 两条都显示，才能验证「两行提示」与逐条渲染
    cfg = AppConfig(scale=1.0, bar_width=100, bar_height=8, hit_pad=0,
                    show_interval_bar=True, show_weekly_bar=True)
    win = BannerWindow(cfg)
    x0 = win._bar_rects["interval"][0]
    right_edge = x0 + win._bar_w - 1

    # --- 满格 ---
    win.update_usage(UsageSnapshot(interval=make_usage(100.0), weekly=None))
    win.repaint()
    img = render(win)
    y = win._bar_rects["interval"][1] + win._bar_h // 2
    fl, fr = color_span(img, y)
    print(f"  剩余 100% -> 彩色区间 [{fl}, {fr}] (条形 [{x0}, {right_edge}])")
    check(fl == x0, "剩余 100% 时整条填满（左端对齐）", str(fl))
    check(fr == right_edge, "剩余 100% 时填到条的右端", str(fr))

    # --- 半满 ---
    win.update_usage(UsageSnapshot(interval=make_usage(50.0), weekly=None))
    win.repaint()
    img = render(win)
    fl, fr = color_span(img, y)
    print(f"  剩余  50% -> 彩色区间 [{fl}, {fr}]")
    check(abs(fr - right_edge) <= 2, "填充块右端贴住条的右端", str(fr))
    check(fl > x0 + 10, "填充块左端向内收缩（从右向左消耗）", str(fl))

    # --- 空 ---
    win.update_usage(UsageSnapshot(interval=make_usage(0.0), weekly=None))
    win.repaint()
    img = render(win)
    fl, fr = color_span(img, y)
    print(f"  剩余   0% -> 彩色区间 [{fl}, {fr}] (条形 [{x0}, {right_edge}])")
    check(fl < 0 or (right_edge - fl) <= 3,
          "剩余 0% 时基本为空（无彩色填充）",
          f"残留宽度 {0 if fl < 0 else right_edge - fl + 1}px")

    # --- 颜色：充足为绿、告急为红 ---
    win.update_usage(UsageSnapshot(interval=make_usage(90.0), weekly=None))
    win.repaint()
    img = render(win)
    c = img.pixelColor(right_edge, y)
    print(f"  剩余 90% 颜色: #{c.red():02X}{c.green():02X}{c.blue():02X}")
    check(c.green() > c.blue(), "额度充足时为绿色", f"#{c.red():02X}{c.green():02X}{c.blue():02X}")

    win.update_usage(UsageSnapshot(interval=make_usage(2.0), weekly=None))
    win.repaint()
    img = render(win)
    c = img.pixelColor(right_edge, y)
    print(f"  剩余  2% 颜色: #{c.red():02X}{c.green():02X}{c.blue():02X}")
    check(c.red() > c.blue(), "额度告急时转为红色", f"#{c.red():02X}{c.green():02X}{c.blue():02X}")

    # ================= 2. 提示格式 =================
    print("\n=== 提示格式：四行短文本 ===")
    now = int(time.time() * 1000)
    snap = UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 19.0, 81.0, False,
                             now + int(2.1 * 3600_000)),
        weekly=WindowUsage("7d", "每周窗口", 29.0, 71.0, False,
                           now + int(3.2 * 24 * 3600_000)),
    )
    win.update_usage(snap)
    from mmwatch.deepseek_api import BalanceInfo, balance_to_usage
    win.update_deepseek(balance_to_usage(BalanceInfo(balance=110.0)))
    tip = win.toolTip()
    lines = [ln for ln in tip.splitlines() if ln.strip()]
    print(f"  提示内容: {lines}")
    check(len(lines) == 4, "提示恰为四行", str(len(lines)))
    check(lines[0] == "DS: 55%, ¥110", "第一行（DeepSeek）格式正确", lines[0])
    check(lines[1] == "5H: 81%, 2.1h", "第二行格式正确", lines[1])
    check(lines[2] == "1W: 71%, 3.2d", "第三行格式正确", lines[2])
    check(lines[3].startswith("MIMO:"), "第四行（MiMo 年度）格式正确", lines[3])
    check("已用" not in tip and "剩余" not in tip,
          "提示不再包含冗余的已用/剩余文字")

    # 单位随量级切换
    win.update_usage(UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 50.0, 50.0, False,
                             now + int(30 * 60_000)),
        weekly=WindowUsage("7d", "每周窗口", 50.0, 50.0, False,
                           now + int(45 * 60_000)),
    ))
    lines = [ln for ln in win.toolTip().splitlines() if ln.strip()]
    print(f"  分钟级: {lines}")
    check(lines[1].endswith("m"), "不足 1 小时用分钟单位", lines[1])

    # ================= 3. 悬停判定 =================
    print("\n=== 悬停判定：进入宽松、离开收紧 ===")
    check(8 <= HOVER_MARGIN <= 32, "离开容差收紧（弹窗不会赖着不走）",
          f"{HOVER_MARGIN}px")

    # 指针在窗口内 -> 判定为悬停区
    win.move(100, 100)
    win2 = BannerWindow(cfg)
    win2.move(100, 100)
    rect = win2.frameGeometry()
    inside = QPoint(rect.left() + 5, rect.top() + 5)
    check(win2._in_hover_zone(inside), "窗口内的点属于悬停区")

    # 指针稍微移到窗口外 -> 仍在宽松区内
    near_outside = QPoint(rect.right() + 10, rect.center().y())
    check(win2._in_hover_zone(near_outside),
          "窗口外 10px 仍在悬停区（更宽松）")

    # 指针移得很远 -> 不在悬停区
    far = QPoint(rect.right() + HOVER_MARGIN + 50, rect.center().y())
    check(not win2._in_hover_zone(far),
          "远离窗口后不再是悬停区")

    # 面板存在性：模拟指针停留在窗口内
    hover_pos = rect.center()
    with patch("mmwatch.ui.banner.QCursor.pos", return_value=hover_pos):
        win2._show_tip_panel()
    check(win2._tip_panel is not None, "自定义提示面板已创建")
    check(win2._tip_panel.isVisible(), "提示面板可见")
    check(len(win2._tip_labels) == 4, "面板含四个标签", str(len(win2._tip_labels)))
    lbl_texts = [l.text() for l in win2._tip_labels if not l.isHidden()]
    print(f"  面板文本: {lbl_texts}")
    check(len(lbl_texts) == 4, "面板显示四行内容")
    check(all(t.startswith(("DS:", "5H:", "1W:", "MIMO:")) for t in lbl_texts),
          "面板内容为短格式", str(lbl_texts))
    # 面板不抢鼠标
    check(win2._tip_panel.testAttribute(
        Qt.WidgetAttribute.WA_TransparentForMouseEvents),
        "提示面板不拦截鼠标事件")

    # ================= 3b. 回归：弹窗不跟随鼠标、hover out 即消失 =========
    print("\n=== 回归：面板锚定窗口 / 移出即收起 ===")
    panel = win2._tip_panel
    anchored = panel.pos()
    with patch("mmwatch.ui.banner.QCursor.pos",
               return_value=QPoint(rect.left() + 20, rect.top() + 20)):
        win2._position_tip_panel()
    check(panel.pos() == anchored, "面板锚定窗口，光标移动时不重定位")
    br = win2.frameGeometry()
    check(abs(panel.x() - br.left()) <= 40,
          "面板与窗口左对齐锚定", f"{panel.x()} vs {br.left()}")
    check(panel.y() <= br.top() + 40,
          "面板位于窗口上方或紧邻下方", f"y={panel.y()} top={br.top()}")

    # 面板是鼠标穿透的，指针落在它上面不应算作仍在悬停
    inside_panel = QPoint(panel.x() + panel.width() // 2,
                          panel.y() + panel.height() // 2)
    check(not win2._in_hover_zone(inside_panel),
          "面板矩形不属于悬停区（面板鼠标穿透）")
    with patch("mmwatch.ui.banner.QCursor.pos", return_value=inside_panel):
        win2._check_hover_grace()
    check(not panel.isVisible(), "指针落在面板上也不会让弹窗赖着不走")

    # 正常 hover out：指针远离悬停区，轮询应立刻收起
    with patch("mmwatch.ui.banner.QCursor.pos", return_value=hover_pos):
        win2._show_tip_panel()
    check(panel.isVisible(), "重新悬停可再次弹出")
    check(win2._hover_grace.isActive(),
          "面板可见期间持续轮询（不依赖 leaveEvent 送达）")
    far_pos = QPoint(rect.right() + HOVER_MARGIN + 20, rect.center().y())
    with patch("mmwatch.ui.banner.QCursor.pos", return_value=far_pos):
        win2._check_hover_grace()
    check(not panel.isVisible(), "hover out 后面板立即消失")
    check(not win2._hover_grace.isActive(), "宽限轮询已停止")
    check(not win2._tip_tick.isActive(), "倒计时刷新已停止")

    win2._hide_tip_panel()
    check(not win2._tip_panel.isVisible(), "提示面板可隐藏")

    # ================= 4. 悬停延时 =================
    print("\n=== 悬停延时 ===")
    check(win2._tip_timer.isSingleShot(), "延时定时器为单次触发")
    check(win2._tip_timer.interval() >= 100,
          "延时时间合理（避免扫过时闪烁）",
          f"{win2._tip_timer.interval()}ms")

    print(f"\n{'=' * 52}")
    if FAILED:
        print(f"失败 {len(FAILED)} 项：")
        for f in FAILED:
            print("   -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
