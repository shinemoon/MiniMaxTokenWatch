"""尺寸变更后立即生效并保持在屏幕内的验证。

复现并守护「修改宽度后似乎不是马上生效」的缺陷。

根因：
1. `apply_config()` 改变窗口尺寸后**没有重新钳制位置**，
   窗口变宽会超出屏幕右边界，用户只看到没变化的一小截，
   误以为"宽度没生效"。
2. `restore_position()` 的钳制公式本身过于宽松
   （`geo.right() - 40`、`geo.left() - width//2`），
   允许窗口大部分跑到屏幕外。

验证要点：
- 改宽度后窗口宽度立即变化（无需重启）
- 改宽度后条形绘制宽度同步变化（像素级验证）
- 无论窗口原本在屏幕哪个位置，变宽后都完整可见
- 缩小宽度后位置不会被推离屏幕
"""

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import ConfigStore  # noqa: E402
from mmwatch.controller import Controller  # noqa: E402


def fill_width(w) -> int:
    """量出绘制出来的填充块长度（像素级）。

    只在进度条的列区间内扫描 —— 左侧 ONAIR 灯是独立控件，
    从 x=0 起扫会把它当成填充块的起点。
    """
    img = QImage(w.width(), w.height(), QImage.Format.Format_ARGB32)
    img.fill(QColor("#F0F0F0"))
    p = QPainter(img)
    w.render(p, QPoint(0, 0))
    p.end()
    bx, by, bw, bh = w._bar_rects["interval"]
    y = by + bh // 2
    run = None
    last = bx
    for x in range(bx, bx + bw):
        c = img.pixelColor(x, y)
        r, g, b = c.red(), c.green(), c.blue()
        # 只认彩色填充块，灰色轨道与描边不算
        filled = (g - b > 25) or (r - b > 25)
        if filled and run is None:
            run = x
        if filled:
            last = x
        if not filled and run is not None:
            break
    return (last - run + 1) if run is not None else 0


def main():
    app = QApplication(sys.argv)
    tmp = tempfile.mkdtemp(prefix="mmwatch_resize_")
    store = ConfigStore(os.path.join(tmp, "config.json"))
    # 刻意不配置任何 API Key：本测试只验证尺寸与位置，
    # 不应发起真实网络请求（后台线程的网络异常会干扰断言输出）
    store.update({"refresh_interval": 15})

    ctrl = Controller(app, store)
    # 禁用后台刷新：Apply 会触发一次重查，但本测试只关心尺寸与几何，
    # 让查询把用量数据清掉反而会污染像素级测量
    ctrl.refresh = lambda: None
    w = ctrl.banners.window
    snap = UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 50.0, 50.0, False, None),
        weekly=WindowUsage("7d", "每周窗口", 50.0, 50.0, False, None),
    )
    w.update_usage(snap)

    print("尺寸变更即时生效验证")
    screen = QApplication.primaryScreen().availableGeometry()
    print(f"  屏幕可用区域: {screen.x()},{screen.y()} "
          f"{screen.width()}x{screen.height()}")

    # --- 1) 改宽度后窗口宽度立即变化 ---
    ctrl.open_settings()
    dlg = ctrl._dialog
    old_w = w.width()
    dlg.sp_bar_w.setValue(400)
    dlg._on_apply()
    app.processEvents()
    assert w.width() > old_w, f"窗口宽度未变化: {old_w} -> {w.width()}"
    assert w._bar_w == 400, f"_bar_w 未更新: {w._bar_w}"
    print(f"  [OK] 改宽度后窗口立即变化 ({old_w} -> {w.width()})")

    # --- 2) 条形绘制宽度同步变化（像素级）---
    fw = fill_width(w)
    expected = w._bar_w * 0.5
    assert abs(fw - expected) < 12, \
        f"绘制宽度未同步: 实测 {fw}px，期望约 {expected:.0f}px"
    print(f"  [OK] 条形绘制同步变宽（填充 {fw}px ≈ 期望 {expected:.0f}px）")

    # --- 3) 关键回归：变宽后必须完整可见，不能超出屏幕 ---
    # 把窗口放到屏幕最右边缘，这是最容易越界的场景
    w.move(screen.right() - 30, screen.top() + 50)
    app.processEvents()
    dlg.sp_bar_w.setValue(600)
    dlg._on_apply()
    app.processEvents()
    right = w.x() + w.width()
    assert right <= screen.right() + 2, (
        f"变宽后超出屏幕右边界: 窗口右缘 {right} > 屏幕右缘 {screen.right()}"
        f"（宽度 {w.width()}，x={w.x()}）")
    print(f"  [OK] 变宽后自动保持在屏幕内 "
          f"(右缘 {right} ≤ 屏幕 {screen.right()})")

    # --- 4) 缩小宽度后位置仍合法 ---
    dlg.sp_bar_w.setValue(120)
    dlg._on_apply()
    app.processEvents()
    assert w.x() >= screen.left() - 2, f"左缘越界: {w.x()}"
    assert w.x() + w.width() <= screen.right() + 2, "右缘越界"
    print(f"  [OK] 缩小宽度后位置仍合法 (x={w.x()}, w={w.width()})")

    # --- 5) 极端场景：屏幕右下角 + 最大宽度 ---
    dlg.sp_bar_w.setValue(600)
    dlg._on_apply()
    app.processEvents()
    w.move(screen.right() - 20, screen.bottom() - 20)
    dlg.sp_bar_h.setValue(30)
    dlg.sp_hit_pad.setValue(40)
    dlg._on_apply()
    app.processEvents()
    assert w.y() + w.height() <= screen.bottom() + 2, "极端场景下缘越界"
    # 窗口可能比屏幕还宽（灯的边长随条高增大），此时语义退化为
    # 「左上角在屏内」，不要求右缘也完整可见
    if w.width() >= screen.width():
        assert w.x() >= screen.left() - 2, "超宽窗口左上角应留在屏内"
    else:
        assert w.x() + w.width() <= screen.right() + 2, "极端场景右缘越界"
    print(f"  [OK] 极端场景（600px 宽 + 30px 高 + 40px 热区）仍在屏内")

    # --- 6) 改高度同样应立即生效 ---
    before_h = w.height()
    dlg.sp_bar_h.setValue(24)
    dlg._on_apply()
    app.processEvents()
    assert w._bar_h == 24, f"条高未更新: {w._bar_h}"
    assert w.height() != before_h, "窗口高度未变化"
    print(f"  [OK] 改高度立即生效 (条高 24px，窗口高 {w.height()})")

    ctrl.quit()
    print("尺寸变更即时生效验证全部通过 ✔")


if __name__ == "__main__":
    main()
