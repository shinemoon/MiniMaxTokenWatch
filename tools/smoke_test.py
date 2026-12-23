"""离屏冒烟测试：验证进度条窗口能实际构造、渲染出正确像素。

形态：单一窗口承载左侧 ONAIR 灯 + 三条进度条，无底板、无常驻文字。
"""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig  # noqa: E402
from mmwatch.ui.banner import BannerWindow  # noqa: E402


def make_snapshot(used_interval, used_weekly):
    return UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", used_interval, 100 - used_interval,
                             False, 1793900204091),
        weekly=WindowUsage("7d", "每周窗口", used_weekly, 100 - used_weekly,
                           False, 1794388698054),
    )


def render_and_check(win: BannerWindow, label: str,
                      expect_color: str | None = None):
    """渲染到图像并校验像素构成。"""
    img = QImage(win.width(), win.height(), QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    win.render(p, QPoint(0, 0))
    p.end()

    opaque = 0
    colored = 0
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            if c.alpha() > 10:
                opaque += 1
            mx = max(c.red(), c.green(), c.blue())
            mn = min(c.red(), c.green(), c.blue())
            if c.alpha() > 200 and (mx - mn) > 60:
                colored += 1

    total = img.width() * img.height()
    print(f"  [{label}] 尺寸={win.width()}x{win.height()} "
          f"非透明={opaque}/{total} 彩色={colored}")

    assert opaque > 20, f"{label}: 渲染内容过少"
    if expect_color:
        got = win._usage_color("interval").name()
        assert got == expect_color, f"{label}: 颜色应为 {expect_color}，实际 {got}"
    return img


def main():
    app = QApplication(sys.argv)
    cfg = AppConfig.from_dict({"api_key": "sk-test", "font_size": 12})

    print("冒烟测试：进度条渲染")

    # --- 正常状态：三条条都参与布局 ---
    win = BannerWindow(cfg)
    win.update_usage(make_snapshot(30.0, 12.0))
    img = render_and_check(win, "正常")
    assert len(win._visible_kinds) == 3
    print("  [OK] 三条布局正常渲染")

    # --- 校验进度条各自占用不同行区间 ---
    # 只在进度条列区间内扫描，避免把左侧 ONAIR 灯算进来
    bars_x0 = win._bar_rects[win._visible_kinds[0]][0]
    rows = {}
    for y in range(img.height()):
        for x in range(bars_x0, img.width()):
            c = img.pixelColor(x, y)
            mx = max(c.red(), c.green(), c.blue())
            mn = min(c.red(), c.green(), c.blue())
            if c.alpha() > 200 and (mx - mn) > 60:
                rows.setdefault(y, 0)
                rows[y] += 1
    assert len(rows) >= 2, f"应有两条独立填充，实际彩色行区间 {len(rows)}"
    print(f"  [OK] 进度条独立成行（彩色行数 {len(rows)}）")

    # --- 告警配色 ---
    win_warn = BannerWindow(cfg)
    win_warn.update_usage(make_snapshot(85.0, 60.0))
    render_and_check(win_warn, "警告", expect_color="#f5a524")
    print("  [OK] 剩余 15% -> 黄色警告")

    win_crit = BannerWindow(cfg)
    win_crit.update_usage(make_snapshot(97.0, 88.0))
    render_and_check(win_crit, "严重", expect_color="#e5484d")
    print("  [OK] 剩余 3% -> 红色严重告警")

    # --- 错误状态 ---
    win_err = BannerWindow(cfg)
    win_err.update_error("API Key 无效或无权访问", "auth")
    render_and_check(win_err, "错误", expect_color="#e5484d")
    print("  [OK] 错误状态渲染")

    # --- 无限额 ---
    snap = UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 0.0, 100.0, True, None),
        weekly=WindowUsage("7d", "每周窗口", 0.0, 100.0, False, None),
    )
    win_unl = BannerWindow(cfg)
    win_unl.update_usage(snap)
    render_and_check(win_unl, "无限额", expect_color="#30a46c")
    print("  [OK] 无限额窗口渲染")

    # --- 用量未知 ---
    snap2 = UsageSnapshot(
        interval=None,
        weekly=WindowUsage("7d", "每周窗口", None, None, False, 1794388698054),
    )
    win_unk = BannerWindow(cfg)
    win_unk.update_usage(snap2)
    render_and_check(win_unk, "用量未知")
    print("  [OK] 用量未知状态渲染")

    # --- 无底板校验：角落像素必须完全透明 ---
    win2 = BannerWindow(cfg)
    win2.update_usage(make_snapshot(30.0, 12.0))
    img2 = QImage(win2.width(), win2.height(), QImage.Format.Format_ARGB32)
    img2.fill(Qt.GlobalColor.transparent)
    p = QPainter(img2)
    win2.render(p, QPoint(0, 0))
    p.end()
    corner_alpha = img2.pixelColor(0, 0).alpha()
    assert corner_alpha == 0, f"左上角应完全透明，实际 alpha={corner_alpha}"
    print(f"  [OK] 无底板：角落像素完全透明 (alpha={corner_alpha})")

    # --- 条形不能过细：过细会看起来像"两个空条"且难以命中 ---
    assert win2._bar_h >= 8, f"条高 {win2._bar_h}px 过细，应 >= 8px"
    print(f"  [OK] 条高 {win2._bar_h}px（不小于 8px，视觉可辨识）")

    # --- 命中热区必须显著大于内容面积 ---
    hit_area = win2.width() * win2.height()
    content_area = (win2._bar_w * win2._bar_h * 3
                    + win2._lamp_size * win2._lamp_size)
    assert hit_area > content_area, \
        f"命中区域 {hit_area} 应大于内容面积 {content_area}"
    print(f"  [OK] 命中区域 {hit_area} > 内容面积 {content_area}，易于选中")

    # --- 常驻界面不含文字：窗口内不应有纯白文字像素 ---
    white = 0
    for y in range(img2.height()):
        for x in range(img2.width()):
            c = img2.pixelColor(x, y)
            if c.alpha() > 200 and c.red() > 235 and c.green() > 235 and c.blue() > 235:
                white += 1
    assert white < 10, f"常驻界面不应包含文字，实测白色像素 {white}"
    print(f"  [OK] 常驻界面无文字（白色像素 {white}）")

    print("冒烟测试全部通过 ✔")


if __name__ == "__main__":
    main()
