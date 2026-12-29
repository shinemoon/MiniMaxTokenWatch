"""真实 Windows 平台下的悬停提示面板验证。

与离屏测试不同，这里跑在真实平台插件上，用 ctypes 枚举桌面顶层窗口，
确认提示面板确实作为独立窗口出现，并检查它的外观与位置。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig  # noqa: E402
from mmwatch.ui.banner import BannerWindow  # noqa: E402

FAILED: list[str] = []


def check(cond: bool, label: str, detail: str = "") -> None:
    tag = "PASS" if cond else "FAIL"
    print(f"  [{tag}] {label}" + (f"  ({detail})" if detail else ""))
    if not cond:
        FAILED.append(label)


# ---- Win32 枚举顶层窗口 ----
user32 = ctypes.windll.user32

EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def _get_cls_id(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(wt.HWND(hwnd), buf, 256)
    return buf.value


def _get_title(hwnd):
    n = user32.GetWindowTextLengthW(wt.HWND(hwnd))
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(wt.HWND(hwnd), buf, n + 1)
    return buf.value


def _get_rect(hwnd):
    r = wt.RECT()
    user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r))
    return r


def list_windows():
    """返回 (hwnd, class, title, rect) 列表。"""
    out = []

    def proc(hwnd, _lparam):
        out.append((int(hwnd), _get_cls_id(hwnd), _get_title(hwnd),
                    _get_rect(hwnd)))
        return True

    user32.EnumWindows(EnumWindowsProc(proc), 0)
    return out


def main() -> int:
    app = QApplication(sys.argv)

    print("真实平台悬停提示面板验证")
    print(f"  平台插件: {app.platformName()}")

    cfg = AppConfig(scale=1.0, bar_width=160, bar_height=10, hit_pad=12,
                    show_interval_bar=True, show_weekly_bar=True)
    win = BannerWindow(cfg)
    win.move(120, 120)
    win.show()

    # 真实地把光标移到 banner 上（测试结束后恢复），让悬停判定走真实路径
    original_cursor = QCursor.pos()
    QCursor.setPos(win.frameGeometry().center())

    now = int(time.time() * 1000)
    win.update_usage(UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 19.0, 81.0, False,
                             now + int(2.1 * 3600_000)),
        weekly=WindowUsage("7d", "每周窗口", 29.0, 71.0, False,
                           now + int(3.2 * 24 * 3600_000)),
    ))
    win.repaint()
    app.processEvents()

    # 触发悬停
    win._show_tip_panel()
    app.processEvents()
    time.sleep(0.3)
    app.processEvents()

    panel = win._tip_panel
    check(panel is not None, "提示面板已创建")
    check(panel.isVisible(), "提示面板可见")

    # 面板应作为独立顶层窗口出现在桌面上
    hwnd = int(panel.winId())
    wins = list_windows()
    found = [w for w in wins if w[0] == hwnd]
    check(bool(found), "面板是桌面上的独立顶层窗口")
    if found:
        _, cls, title, rect = found[0]
        print(f"       类名={cls} 标题={title!r}")
        print(f"       位置=({rect.left}, {rect.top}) "
              f"尺寸={rect.right - rect.left}x{rect.bottom - rect.top}")
        check(rect.right > rect.left and rect.bottom > rect.top,
              "面板有实际尺寸")

    # 面板文本（三条 + 底部 MiMo 年度条）
    from PySide6.QtWidgets import QLabel
    texts = [l.text() for l in panel.findChildren(QLabel)]
    print(f"       面板文本: {texts}")
    check(texts == ["DS: --", "5H: 81%, 2.1h", "1W: 71%, 3.2d", "MIMO: --"],
          "面板显示四行短格式", str(texts))

    # 面板样式（原生亚克力 + 干净深色卡片）
    style = panel.styleSheet()
    check("rgba(" in style, "面板使用半透明深色底")
    check("border-radius" in style, "面板有圆角")
    lbl_style = texts and panel.findChildren(QLabel)[0].styleSheet() or ""
    check("12px" in lbl_style, "文字 12px", lbl_style[:60])
    # 原生亚克力不应再有抓屏底图控件
    check(win._tip_bg_label is None if hasattr(win, "_tip_bg_label") else True,
          "无抓屏底图残留")

    # 面板锚定在 banner 附近；anchor 只用来选屏幕，不再决定位置
    anchor = QPoint(win.x() + 30, win.y() + 5)
    win._position_tip_panel(anchor)
    app.processEvents()
    time.sleep(0.2)
    app.processEvents()
    found = [w for w in list_windows() if w[0] == hwnd]
    if found:
        _, _, _, pr = found[0]
        br = win.frameGeometry()
        dist = max(abs(pr.left - br.left()), abs(pr.top - br.top()))
        print(f"       面板与 banner 的最大坐标差: {dist}px")
        check(dist < 160, "面板出现在 banner 附近", f"{dist}px")
        check(abs(pr.left - br.left()) <= 4,
              "面板与窗口左对齐锚定", f"{pr.left} vs {br.left()}")
        check(pr.bottom <= br.top() + 4 or pr.top >= br.bottom() - 4,
              "面板位于窗口上方或下方且不重叠")

    # 回归：光标在 banner 内移动时，面板不得跟着乱跑
    QCursor.setPos(QPoint(win.x() + 60, win.y() + 20))
    app.processEvents()
    time.sleep(0.2)
    app.processEvents()
    found_move = [w for w in list_windows() if w[0] == hwnd]
    if found and found_move:
        before = (found[0][3].left, found[0][3].top)
        after = (found_move[0][3].left, found_move[0][3].top)
        check(before == after,
              "光标移动后面板保持锚定，不跟随乱跑",
              f"{before} -> {after}")

    # 回归：hover out 后面板必须自动消失
    QCursor.setPos(QPoint(10, 10))
    app.processEvents()
    time.sleep(0.35)
    app.processEvents()
    check(not panel.isVisible(), "真实平台：hover out 后面板自动消失")
    check(not win._hover_grace.isActive(), "宽限轮询已停止")

    # 面板样式（深色半透明底）
    style = panel.styleSheet()
    check("rgba(" in style, "面板使用半透明深色底")
    check("border-radius" in style, "面板有圆角")

    # 不抢焦点
    check(panel.testAttribute(
        Qt.WidgetAttribute.WA_TransparentForMouseEvents),
        "面板不拦截鼠标")

    # 隐藏（幂等）
    win._hide_tip_panel()
    app.processEvents()
    check(not panel.isVisible(), "面板可隐藏")

    QCursor.setPos(original_cursor)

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
