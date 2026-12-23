"""几何量化检查：验证进度条布局正确、不溢出、不重叠。

方法：
1. 渲染到透明画布，扫描实际绘制内容的包围盒，确认未超出控件尺寸。
2. 按行统计彩色像素，识别出两条条各自的行区间，确认：
   - 两条区间不重叠
   - 每条高度等于配置值
   - 条间距符合预期
3. 横向扫描，确认条宽等于配置值（满载时）。
4. 统计高饱和色像素的主色，验证告警配色正确。
"""

import os
import sys
from collections import Counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig  # noqa: E402
from mmwatch.ui.banner import BannerWindow  # noqa: E402


def render(win):
    img = QImage(win.width(), win.height(), QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    win.render(p, QPoint(0, 0))
    p.end()
    return img


def analyze(win, label, expect_color=None):
    img = render(win)
    w, h = img.width(), img.height()
    # 只在进度条列区间内统计，排除左侧 ONAIR 灯（亮起时是橙色，
    # 会被误判成第三条进度条的彩色填充）
    x0 = win._bar_rects[win._visible_kinds[0]][0]

    colored = []   # 高饱和 = 条形填充
    bright = []    # 高亮度低饱和 = 轨道描边
    for y in range(h):
        for x in range(x0, w):
            c = img.pixelColor(x, y)
            if c.alpha() < 30:
                continue
            mx, mn = max(c.red(), c.green(), c.blue()), min(c.red(), c.green(), c.blue())
            if mx - mn > 60:
                colored.append((x, y, c))
            elif mx > 150:
                bright.append((x, y))

    # ---- 1) 溢出检查 ----
    all_pts = [(x, y) for x, y, _ in colored] + bright
    assert all_pts, f"{label}: 未渲染出任何内容"
    min_x = min(p[0] for p in all_pts)
    max_x = max(p[0] for p in all_pts)
    min_y = min(p[1] for p in all_pts)
    max_y = max(p[1] for p in all_pts)
    print(f"  [{label}] 包围盒 x[{min_x},{max_x}] y[{min_y},{max_y}] / 窗口 {w}x{h}")
    assert min_x >= 0 and min_y >= 0, f"{label}: 内容溢出左上边界"
    assert max_x <= w - 1, f"{label}: 内容溢出右边界 ({max_x} > {w-1})"
    assert max_y <= h - 1, f"{label}: 内容溢出下边界 ({max_y} > {h-1})"

    # ---- 2) 识别两条条的行区间 ----
    row_counts = Counter(y for _, y, _ in colored)
    rows = sorted(row_counts)
    # 归并连续行为区间
    spans = []
    for y in rows:
        if spans and y == spans[-1][1] + 1:
            spans[-1][1] = y
        else:
            spans.append([y, y])
    print(f"      条形行区间: {spans}")

    # 有可用数据且剩余>0 的条才会有彩色填充
    expected_spans = sum(
        1 for k in win._visible_kinds
        if (win.usages.get(k) and win.usages[k].has_usage
            and not win.usages[k].unlimited and not win.errors.get(k)
            and (win.usages[k].remaining_percent or 0) > 0))
    assert len(spans) == expected_spans, \
        f"{label}: 期望 {expected_spans} 条，实际 {len(spans)} -> {spans}"

    # 每条高度应等于配置的条高（描边会多 1px，取容差）
    for i, (a, b) in enumerate(spans):
        bar_h = b - a + 1
        assert abs(bar_h - win._bar_h) <= 2, \
            f"{label}: 第{i+1}条高度 {bar_h} 与配置 {win._bar_h} 不符"

    # 两条之间必须有间距（不重叠）
    if len(spans) >= 2:
        gap = spans[1][0] - spans[0][1] - 1
        print(f"      实际条间距 = {gap}px (配置 {win._gap})")
        assert gap >= 1, f"{label}: 两条之间无间距（重叠）"

    # ---- 3) 横向宽度 ----
    if colored:
        bar_xs = [x for x, _, _ in colored]
        print(f"      条形列范围 [{min(bar_xs)},{max(bar_xs)}]")
        assert max(bar_xs) <= w - 1

    # ---- 4) 主色 ----
    if colored:
        counter = Counter(c.name() for _, _, c in colored)
        top = counter.most_common(3)
        print(f"      主要色彩: {top}")
        if expect_color:
            assert expect_color in [n for n, _ in top], \
                f"{label}: 主色应包含 {expect_color}，实际 {top}"
    return img


def main():
    app = QApplication(sys.argv)
    cfg = AppConfig.from_dict({"api_key": "sk-test", "font_size": 12})

    print("几何量化检查")

    snap = UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 30.0, 70.0, False, 1793900204091),
        weekly=WindowUsage("7d", "每周窗口", 12.0, 88.0, False, 1794388698054),
    )

    # 正常
    win = BannerWindow(cfg)
    win.update_usage(snap)
    analyze(win, "正常", expect_color="#30a46c")
    print("  [OK] 正常状态几何正确")

    # 额度充足：条应填满（满格=绿色=额度充足）
    snap_full = UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 0.0, 100.0, False, 1793900204091),
        weekly=WindowUsage("7d", "每周窗口", 0.0, 100.0, False, 1794388698054),
    )
    win = BannerWindow(cfg)
    win.update_usage(snap_full)
    img = analyze(win, "额度充足", expect_color="#30a46c")
    # 额度充足时填充应从左端一直延伸到右端
    xs = [x for y in range(img.height())
          for x in range(win._bar_rects[win._visible_kinds[0]][0], img.width())
          if (lambda c: c.alpha() > 200 and max(c.red(), c.green(), c.blue())
              - min(c.red(), c.green(), c.blue()) > 60)(img.pixelColor(x, y))]
    # 条形右端 = 左边距 + 条宽（热区内缩后的实际位置）
    bx, by, bw, bh = win._bar_rects[win._visible_kinds[0]]
    assert max(xs) >= bx + bw - 2, \
        f"额度充足时条形未延伸到右端 (max={max(xs)}, 期望>={bx+bw-2})"
    assert min(xs) <= bx + 2, \
        f"额度充足时条形未从左端填满 (min={min(xs)}, 期望<={bx+2})"
    print(f"  [OK] 额度充足时整条填满 (x=[{min(xs)}, {max(xs)}], "
          f"条形范围=[{bx}, {bx+bw-1}])")

    # 额度耗尽：条应完全为空（空=0%）
    snap_empty = UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 100.0, 0.0, False, 1793900204091),
        weekly=WindowUsage("7d", "每周窗口", 100.0, 0.0, False, 1794388698054),
    )
    win_e = BannerWindow(cfg)
    win_e.update_usage(snap_empty)
    win_e.repaint()
    img_e = render(win_e)
    colored_e = [x for y in range(img_e.height())
                 for x in range(win_e._bar_rects[win_e._visible_kinds[0]][0],
                                img_e.width())
                 if (lambda c: c.alpha() > 200 and max(c.red(), c.green(), c.blue())
                     - min(c.red(), c.green(), c.blue()) > 60)(img_e.pixelColor(x, y))]
    assert not colored_e, \
        f"额度耗尽时条应为空，但仍有 {len(colored_e)} 个彩色像素"
    print("  [OK] 额度耗尽时条完全为空（空=0%）")

    # 只显示一条
    cfg_one = AppConfig.from_dict({"api_key": "k", "show_deepseek_bar": False,
                                   "show_weekly_bar": False})
    win = BannerWindow(cfg_one)
    win.update_usage(snap)
    analyze(win, "单条")
    print("  [OK] 单条模式几何正确")

    # 大缩放
    cfg_big = AppConfig.from_dict({"api_key": "k", "scale": 1.8, "bar_height": 10})
    win = BannerWindow(cfg_big)
    win.update_usage(snap)
    analyze(win, "大缩放")
    print("  [OK] 大缩放几何正确")

    # 细条
    cfg_thin = AppConfig.from_dict({"api_key": "k", "bar_height": 3, "scale": 1.0})
    win = BannerWindow(cfg_thin)
    win.update_usage(snap)
    analyze(win, "细条")
    print("  [OK] 细条几何正确")

    print("几何检查全部通过 ✔")


if __name__ == "__main__":
    main()
