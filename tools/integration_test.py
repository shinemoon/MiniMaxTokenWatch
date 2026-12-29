"""集成测试：验证控制器组装、窗口独立性与配置持久化。

针对单窗口三条进度条 + ONAIR 灯结构：
- 一个顶层窗口承载三条进度条与左侧灯
- 拖动时整体一起移动
- 悬停提示包含窗口名 / 已用 / 剩余 / 重置时间
"""

import os
import time
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import ConfigStore  # noqa: E402
from mmwatch.controller import Controller  # noqa: E402


def main():
    app = QApplication(sys.argv)

    tmpdir = tempfile.mkdtemp(prefix="mmwatch_test_")
    cfg_file = os.path.join(tmpdir, "config.json")

    store = ConfigStore(cfg_file)
    # 刻意不配置 API Key，避免后台线程发真实网络请求污染测试输出
    store.update({"refresh_interval": 15})

    ctrl = Controller(app, store)

    print("集成测试：控制器组装")

    # 1) 进度条窗口已创建
    w = ctrl.banners.window
    assert w is not None, "进度条窗口未创建"
    print("  [OK] 进度条窗口已创建")

    # 2) 必须是独立顶层窗口
    assert w.parent() is None, "banner 不应有 Qt 父对象（否则会被裁剪）"
    assert w.isWindow(), "banner 应为顶层窗口"
    assert w.isVisible(), "banner 应可见"
    print("  [OK] 进度条窗口为独立顶层窗口")

    # 3) 窗口标志：无边框 + 始终置顶 + 透明背景
    flags = w.windowFlags()
    assert flags & Qt.WindowType.FramelessWindowHint, "缺少无边框标志"
    assert flags & Qt.WindowType.WindowStaysOnTopHint, "缺少置顶标志"
    assert flags & Qt.WindowType.Tool, "缺少 Tool 标志"
    assert w.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground), \
        "缺少透明背景属性"
    print("  [OK] 窗口标志正确（无边框/置顶/透明背景）")

    # 4) 三条进度条同处一个窗口 —— 天然一起移动
    assert len(w._visible_kinds) == 3, w._visible_kinds
    assert w._visible_kinds == ["deepseek", "interval", "weekly"], w._visible_kinds
    h_three = w.height()

    w.move(321, 234)
    ctrl.banners.on_moved(321, 234)
    reloaded = ConfigStore(cfg_file)
    assert reloaded.get("pos_bars") == [321, 234], reloaded.get("pos_bars")
    print("  [OK] 三条进度条与灯位于同一窗口，位置整体持久化")

    # 5) 位置恢复
    w.restore_position([100, 120])
    # 位置会被 _clamp_to_screen 按当前窗口宽度钳制（宽度由上方区域决定），
    # 因此断言「钳制后的合法位置」而非硬编码坐标。
    expect_x, expect_y = w._clamp_to_screen(100, 120)
    assert (w.x(), w.y()) == (expect_x, expect_y), (w.x(), w.y())
    print("  [OK] 位置恢复")

    # 6) 隐藏其中一条后，窗口高度应减小（只剩两条）
    store.update({"show_weekly_bar": False})
    ctrl.on_settings_changed(store.cfg.to_dict())
    assert len(w._visible_kinds) == 2, w._visible_kinds
    assert w.height() < h_three, (w.height(), h_three)
    print(f"  [OK] 隐藏一条后窗口高度自适应 ({h_three} -> {w.height()})")

    # 7) 恢复三条
    store.update({"show_weekly_bar": True})
    ctrl.on_settings_changed(store.cfg.to_dict())
    assert len(w._visible_kinds) == 3
    assert w.height() == h_three, (w.height(), h_three)
    print("  [OK] 恢复三条后高度复原")

    # 8) 悬停提示内容
    # reset_at 用「相对当前时间」构造，避免固定时间戳过期导致
    # 倒计时退化成 "<1m" 而测不到单位格式
    now_ms = int(time.time() * 1000)
    snap = UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 19.0, 81.0, False,
                             now_ms + int(2.1 * 3600_000)),
        weekly=WindowUsage("7d", "每周窗口", 29.0, 71.0, False,
                           now_ms + int(3.2 * 24 * 3600_000)),
    )
    ctrl.banners.update_usage(snap)
    tip = w.toolTip()
    # 提示四行短格式：DS / 5H / 1W / MIMO
    lines = [ln for ln in tip.splitlines() if ln.strip()]
    assert len(lines) == 4, f"提示应为四行: {tip!r}"
    assert lines[1].startswith("5H:"), lines[1]
    assert lines[2].startswith("1W:"), lines[2]
    assert lines[3].startswith("MIMO:"), lines[3]
    assert "81%" in lines[1], lines[1]
    assert "71%" in lines[2], lines[2]
    # 时间单位：5 小时窗口用 h，每周窗口用 d
    assert lines[1].endswith("h") or lines[1].endswith("m"), lines[1]
    assert lines[2].endswith("d") or lines[2].endswith("h"), lines[2]
    print("  [OK] 悬停提示为四行短格式 (DS/5H/1W/MIMO + 百分比 + 倒计时)")
    print(f"       {lines[0]}  |  {lines[1]}  |  {lines[2]}  |  {lines[3]}")

    # 9) 常驻界面不含文字：窗口 = 上方视觉层 + 底部年度条 + 上下热区
    if w._mimo_visible:
        expect_h = (w._mimo_rect[1] + w._bar_h + w._margin + w._hit_pad)
    else:
        expect_h = w._visual_h + w._hit_pad * 2
    assert w.height() == expect_h, (w.height(), expect_h)
    print(f"  [OK] 窗口高度 = 上方视觉层({w._visual_h}px) + 年度条 + "
          f"热区({w._hit_pad}*2) = {w.height()}px")

    # 9b) 命中热区应显著大于条形本身 —— 这正是"好选中"的关键
    bar_area = w._bar_w * w._bar_h * 3
    if w._mimo_visible:
        bar_area += w._mimo_rect[2] * w._bar_h
    hit_area = w.width() * w.height()
    assert hit_area > bar_area * 2, \
        f"命中区域({hit_area}px²) 应显著大于条形面积({bar_area}px²)"
    print(f"  [OK] 命中区域 {hit_area}px² vs 条形面积 {bar_area}px² "
          f"(放大 {hit_area/bar_area:.1f} 倍)")

    # 9c) 热区必须完全透明（不能因扩大命中范围而出现可见面板）
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtCore import QPoint
    img = QImage(w.width(), w.height(), QImage.Format.Format_ARGB32)
    img.fill(QColor("#F0F0F0"))
    p = QPainter(img)
    w.render(p, QPoint(0, 0))
    p.end()
    assert img.pixelColor(1, 1).name() == "#f0f0f0", \
        "热区角落应完全透明"
    assert img.pixelColor(w.width() - 2, w.height() - 2).name() == "#f0f0f0", \
        "热区角落应完全透明"
    print("  [OK] 命中热区完全透明，无可见面板")

    # 10) 托盘菜单完整
    actions = [a.text() for a in ctrl._menu.actions() if a.text()]
    for expect in ("立即刷新", "设置…", "开机自启动", "退出"):
        assert expect in actions, f"托盘菜单缺少「{expect}」，实际：{actions}"
    print("  [OK] 托盘菜单动作完整")

    # 11) 未配置 Key 时应给出提示
    store.update({"api_key": ""})
    ctrl.on_settings_changed(store.cfg.to_dict())
    assert "未配置 API Key" in w.toolTip(), w.toolTip()
    print("  [OK] 未配置 Key 时提示正确")

    ctrl.quit()
    print("集成测试全部通过 ✔")


if __name__ == "__main__":
    main()
