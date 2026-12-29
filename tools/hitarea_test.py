"""命中区域测试：验证鼠标在条形之外（热区内）也能触发交互。

这是"鼠标不好选中"问题的直接验证：
- 悬停在热区（条形上下留白）应能触发 tooltip
- 悬停在热区应能触发拖动
- 命中区域应显著大于条形本身
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig  # noqa: E402
from mmwatch.ui.banner import BannerWindow  # noqa: E402


def make_event(kind, widget, local_pos, global_pos, button=Qt.MouseButton.LeftButton):
    if kind == "press":
        return QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(local_pos),
                           QPointF(global_pos), button, button,
                           Qt.KeyboardModifier.NoModifier)
    if kind == "release":
        return QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(local_pos),
                           QPointF(global_pos), button, Qt.MouseButton.NoButton,
                           Qt.KeyboardModifier.NoModifier)
    return QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(local_pos),
                       QPointF(global_pos), Qt.MouseButton.NoButton,
                       Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)


def main():
    app = QApplication(sys.argv)
    cfg = AppConfig.from_dict({"api_key": "k"})
    win = BannerWindow(cfg)
    win.update_usage(UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 19.0, 81.0, False, 1793900204091),
        weekly=WindowUsage("7d", "每周窗口", 29.0, 71.0, False, 1794388698054),
    ))
    win.show()

    print("命中区域测试")

    bx, by, bw, bh = win._bar_rects["interval"]
    print(f"  窗口 {win.width()}x{win.height()}  条形位于 y={by}..{by+bh}")

    # --- 1) 命中区域显著大于条形 ---
    hit_area = win.width() * win.height()
    bar_area = bw * bh * 3
    print(f"  命中区域 {hit_area}px² vs 条形 {bar_area}px² -> {hit_area/bar_area:.1f} 倍")
    assert hit_area > bar_area * 2
    print("  [OK] 命中区域显著大于条形")

    # --- 2) 在条形正上方的热区按下，应能开始拖动 ---
    hot_y = by - max(2, win._hit_pad // 2)      # 条形上方的热区
    assert 0 <= hot_y < by, (hot_y, by)
    moved = []
    win.moved.connect(lambda x, y: moved.append((x, y)))

    gx, gy = 500, 400
    win.move(gx, gy)
    local = QPoint(bx + 50, hot_y)

    win.mousePressEvent(make_event("press", win, local, QPoint(gx + local.x(), gy + local.y())))
    assert win._dragging, "热区按下未进入拖动状态"
    print(f"  [OK] 条形上方热区(y={hot_y})按下可进入拖动")

    # 移动后窗口应跟随
    before = win.x()
    win.mouseMoveEvent(make_event("move", win, QPoint(local.x() + 60, local.y()),
                                  QPoint(gx + local.x() + 60, gy + local.y())))
    assert win.x() == before + 60, f"拖动未生效: {before} -> {win.x()}"
    print(f"  [OK] 热区拖动生效 (x: {before} -> {win.x()})")

    win.mouseReleaseEvent(make_event("release", win, QPoint(local.x() + 60, local.y()),
                                     QPoint(gx + local.x() + 60, gy + local.y())))
    assert not win._dragging, "释放后仍在拖动状态"
    assert moved, "释放后未发出 moved 信号"
    print("  [OK] 释放后发出 moved 信号")

    # --- 3) 条形下方的热区同样可用 ---
    win2 = BannerWindow(cfg)
    win2.update_usage(UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 19.0, 81.0, False, 1793900204091),
        weekly=WindowUsage("7d", "每周窗口", 29.0, 71.0, False, 1794388698054),
    ))
    bx2, by2, bw2, bh2 = win2._bar_rects["weekly"]
    hot_y2 = by2 + bh2 + max(2, win2._hit_pad // 2)   # 第二条下方热区
    win2.mousePressEvent(make_event("press", win2, QPoint(bx2 + 50, hot_y2),
                                     QPoint(500 + bx2 + 50, 400 + hot_y2)))
    assert win2._dragging, "下方热区按下未进入拖动状态"
    win2.mouseReleaseEvent(make_event("release", win2, QPoint(bx2 + 50, hot_y2),
                                       QPoint(500 + bx2 + 50, 400 + hot_y2)))
    print(f"  [OK] 条形下方热区(y={hot_y2})同样可拖动")

    # --- 4) tooltip 四行短格式：DS / 5H / 1W / MIMO ---
    tip = win.toolTip()
    lines = [ln for ln in tip.splitlines() if ln.strip()]
    assert len(lines) == 4, f"提示应为四行: {tip!r}"
    assert lines[0].startswith("DS:"), lines[0]
    assert lines[1].startswith("5H:"), lines[1]
    assert lines[2].startswith("1W:"), lines[2]
    assert lines[3].startswith("MIMO:"), lines[3]
    assert "%" in lines[1] and "%" in lines[2], tip
    print("  [OK] 悬停提示为四行短格式")
    print(f"       {'  |  '.join(lines)}")

    # --- 5) 命中区域随条高自适应：细条也有足够热区 ---
    cfg_thin = AppConfig.from_dict({"api_key": "k", "bar_height": 4, "hit_pad": 0})
    win3 = BannerWindow(cfg_thin)
    assert win3._hit_pad >= 8, f"自动热区过小: {win3._hit_pad}"
    print(f"  [OK] 细条(4px)自动热区 {win3._hit_pad}px")

    print("命中区域测试全部通过 ✔")


if __name__ == "__main__":
    main()
