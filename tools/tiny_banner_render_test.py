"""极小 banner 的渲染验证：细条在真实绘制下是否还看得见。

验证要点：
1. 2px 细条仍能渲染出可见的轨道与填充（描边不能把条糊死）
2. 不同宽度下填充块宽度随比例变化
3. 极细条不会把整个条形填满（填充宽度不超过条宽）
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig, ConfigStore  # noqa: E402
from mmwatch.ui.banner import BannerWindow  # noqa: E402

FAILED: list[str] = []


def check(cond: bool, label: str, detail: str = "") -> None:
    tag = "PASS" if cond else "FAIL"
    print(f"  [{tag}] {label}" + (f"  ({detail})" if detail else ""))
    if not cond:
        FAILED.append(label)


def render(win: BannerWindow, w: int, h: int) -> QImage:
    """把窗口渲染到 QImage（透明背景）。"""
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    win.render(p, QPoint(0, 0))
    p.end()
    return img


def count_opaque_rows(img: QImage, x0: int, x1: int,
                     y1: int | None = None) -> int:
    """统计指定列区间内有内容的行数；y1 可限定只扫描上方三条区域。"""
    rows = 0
    for y in range(min(img.height(), y1) if y1 else img.height()):
        for x in range(x0, x1):
            if img.pixelColor(x, y).alpha() > 20:
                rows += 1
                break
    return rows


def measure_fill_span(img: QImage, y: int, x0: int = 0) -> tuple[int, int]:
    """测量某一行中**彩色填充块**的左右边界。

    不能用「不透明即算」：灰色轨道本身也是不透明的，且永远满宽，
    那样测出来恒等于条宽，看不出用量的变化。
    这里只认彩色像素（绿/黄/红），与灰白轨道区分开。

    返回 (左边界, 右边界)；找不到返回 (-1, -1)。
    """
    first, last = -1, -1
    for x in range(x0, img.width()):
        c = img.pixelColor(x, y)
        if c.alpha() < 60:
            continue
        r, g, b = c.red(), c.green(), c.blue()
        # 彩色填充：绿通道明显高于蓝通道（绿 #30A46C / 黄 #F5A524 / 红 #E5484D）
        if g - b > 25 or r - b > 25:
            if first < 0:
                first = x
            last = x
    return first, last


def measure_fill_width(img: QImage, y: int, x0: int = 0) -> int:
    """彩色填充块的宽度。"""
    a, b = measure_fill_span(img, y, x0)
    return 0 if a < 0 else (b - a + 1)


def main() -> int:
    app = QApplication(sys.argv)

    print("极小 banner 渲染验证")

    # ---- 1. 2px 细条 ----
    cfg = AppConfig(scale=1.0, bar_width=80, bar_height=2, hit_pad=0,
                    show_interval_bar=True, show_weekly_bar=False,
                    show_deepseek_bar=False)
    win = BannerWindow(cfg)
    win.update_usage(UsageSnapshot(
        interval=WindowUsage(label="5h", title="5 小时窗口", used_percent=50.0,
                             remaining_percent=50.0),
        weekly=None))
    win.repaint()

    img = render(win, win.width(), win.height())
    print(f"\n=== 2px 细条 ===")
    print(f"  窗口尺寸: {win.width()}x{win.height()}")
    print(f"  条形: w={win._bar_w} h={win._bar_h}")

    # 条形区域（排除热区）应有内容
    x0 = win._bar_rects[win._visible_kinds[0]][0]
    x1 = x0 + win._bar_w
    y0 = win._bar_rects["interval"][1]
    rows = count_opaque_rows(img, x0, x1,
                             win._hit_pad + win._visual_h)
    check(rows >= 2, "2px 细条能渲染出可见像素",
          f"{rows} 行有内容")
    check(rows <= len(win._visible_kinds) * (win._bar_h + 4),
          "细条高度没有被描边撑大",
          f"{rows} 行 vs {len(win._visible_kinds)} 条 × 条高 {win._bar_h}")

    # 填充块应约占一半宽度
    mid_y = y0 + win._bar_h // 2
    fill_w = measure_fill_width(img, mid_y, x0)
    fl, fr = measure_fill_span(img, mid_y, x0)
    print(f"  填充块: 宽 {fill_w}, 区间 [{fl}, {fr}]  (条形区间 "
          f"[{x0}, {x0 + win._bar_w - 1}])")
    check(0 < fill_w <= win._bar_w,
          "填充宽度不超过条宽", f"{fill_w} <= {win._bar_w}")
    check(fill_w > win._bar_w * 0.2,
          "50% 余量时填充块可见", f"{fill_w}/{win._bar_w}")
    # 右对齐：填充块右端应贴住条的右端（从右向左消耗）
    check(abs(fr - (x0 + win._bar_w - 1)) <= 2,
          "填充块右对齐，贴着条的右端",
          f"填充右端 {fr} vs 条右端 {x0 + win._bar_w - 1}")

    # ---- 2. 1px 级细条 ----
    print(f"\n=== 1px 级细条 ===")
    cfg2 = AppConfig(scale=1.0, bar_width=60, bar_height=1, hit_pad=0,
                     show_interval_bar=True, show_weekly_bar=False,
                    show_deepseek_bar=False)
    win2 = BannerWindow(cfg2)
    win2.update_usage(UsageSnapshot(
        interval=WindowUsage(label="5h", title="5 小时窗口", used_percent=80.0,
                             remaining_percent=20.0),
        weekly=None))
    win2.repaint()
    img2 = render(win2, win2.width(), win2.height())
    x02 = win2._bar_rects[win2._visible_kinds[0]][0]
    rows2 = count_opaque_rows(img2, x02, x02 + win2._bar_w)
    print(f"  窗口: {win2.width()}x{win2.height()}  条形 h={win2._bar_h}")
    check(rows2 >= 1, "1px 细条仍可见", f"{rows2} 行有内容")

    # ---- 3. 不同用量下的填充宽度递增 ----
    print(f"\n=== 用量与填充宽度 ===")
    widths = []
    for pct in (10, 50, 90):
        c = AppConfig(scale=1.0, bar_width=100, bar_height=3, hit_pad=0,
                      show_interval_bar=True, show_weekly_bar=False,
                    show_deepseek_bar=False)
        w = BannerWindow(c)
        # pct 表示「剩余百分比」—— 新的条形语义是满格=额度充足
        w.update_usage(UsageSnapshot(
            interval=WindowUsage(label="t", title="t",
                                 used_percent=100 - float(pct),
                                 remaining_percent=float(pct)),
            weekly=None))
        w.repaint()
        im = render(w, w.width(), w.height())
        xx = w._bar_rects[w._visible_kinds[0]][0]
        yy = w._bar_rects["interval"][1] + w._bar_h // 2
        fw = measure_fill_width(im, yy, xx)
        widths.append(fw)
        print(f"  剩余 {pct:>3}% -> 填充 {fw} px")
    # 语义已改为「剩余额度」：剩余越多，条填得越满
    check(widths[0] < widths[1] < widths[2],
          "填充宽度随剩余量递增", str(widths))

    # ---- 4. 极小尺寸不破坏窗口几何 ----
    print(f"\n=== 极小尺寸几何 ===")
    c = AppConfig(scale=0.2, bar_width=20, bar_height=1, hit_pad=0,
                  show_interval_bar=True, show_weekly_bar=False,
                    show_deepseek_bar=False)
    w = BannerWindow(c)
    print(f"  最小配置窗口: {w.width()}x{w.height()}")
    check(w.width() > 0 and w.height() > 0, "窗口尺寸仍为正")
    check(w._bar_w >= 20, "条宽达硬下限", str(w._bar_w))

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
