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

    # 面板文本
    # 注意：毛玻璃底图本身也是一个 QLabel（内容为空），需排除掉
    from PySide6.QtWidgets import QLabel
    texts = [l.text() for l in panel.findChildren(QLabel)
             if l is not win._tip_bg_label]
    print(f"       面板文本: {texts}")
    check(texts == ["5H: 81%, 2.1h", "1W: 71%, 3.2d"],
          "面板显示两行短格式", str(texts))

    # 毛玻璃底图
    check(win._tip_bg_label is not None, "毛玻璃底图已创建")
    if win._tip_bg_label is not None:
        bg_pm = win._tip_bg_label.pixmap()
        print(f"       底图尺寸: {bg_pm.width()}x{bg_pm.height()}")
        check(bg_pm.width() == panel.width() and bg_pm.height() == panel.height(),
              "底图铺满面板", f"{bg_pm.width()}x{bg_pm.height()} vs "
              f"{panel.width()}x{panel.height()}")
        # 圆角裁切后，角落应为透明
        corner = bg_pm.toImage().pixelColor(0, 0)
        print(f"       底图角落像素 alpha={corner.alpha()}")
        check(corner.alpha() < 40, "底图按圆角裁切（角落透明）",
              f"alpha={corner.alpha()}")
        # 面板底色应为半透明（毛玻璃的关键）
        check("rgba(" in panel.styleSheet(), "面板使用半透明底色")

    # 面板应出现在 banner 附近 —— 用 banner 内的锚点定位来验证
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
        check(dist < 120, "面板出现在 banner 附近", f"{dist}px")
        # 面板应在 banner 的右下侧（默认偏移 +14/+18）
        check(pr.left >= br.left() - 40 and pr.top >= br.top() - 40,
              "面板定位在 banner 附近且不偏离太远")

    # 面板样式（深色半透明底）
    style = panel.styleSheet()
    check("rgba(" in style, "面板使用半透明深色底")
    check("border-radius" in style, "面板有圆角")

    # 不抢焦点
    check(panel.testAttribute(
        Qt.WidgetAttribute.WA_TransparentForMouseEvents),
        "面板不拦截鼠标")

    # 隐藏
    win._hide_tip_panel()
    app.processEvents()
    check(not panel.isVisible(), "面板可隐藏")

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
