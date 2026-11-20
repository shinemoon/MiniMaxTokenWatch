"""真实窗口环境下验证设置对话框可重复打开。

与 dialog_reopen_test.py 的区别：
- dialog_reopen_test 用 QT_QPA_PLATFORM=offscreen，验证逻辑链路
- 本脚本在**真实 Windows 平台插件**下运行，验证真实窗口行为
  （这是用户实际遇到的场景：点开设置 → 关闭 → 再点开 → 没反应）

同时验证真实窗口确实出现在桌面上（枚举顶层窗口），
而不是仅仅 isVisible() 返回 True。

用法：
    python tools/live_dialog_test.py
"""

import os
import sys
import tempfile
import time

# 注意：这里**不**设置 offscreen，使用真实平台插件
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.config import ConfigStore  # noqa: E402
from mmwatch.controller import Controller  # noqa: E402


def count_top_windows(title: str) -> int:
    """枚举真实桌面上的顶层窗口数量。"""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, lparam):
        n = user32.GetWindowTextLengthW(hwnd)
        if n > 0:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if title in buf.value:
                found.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return len(found)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("MiniMaxTokenWatchLiveTest")

    tmpdir = tempfile.mkdtemp(prefix="mmwatch_live_")
    store = ConfigStore(os.path.join(tmpdir, "config.json"))
    store.update({"api_key": "sk-dummy", "refresh_interval": 15})

    ctrl = Controller(app, store)

    print("真实窗口环境 — 设置对话框重复打开测试")
    print(f"平台插件: {app.platformName()}")

    ok = True
    try:
        # --- 第一次打开 ---
        ctrl.open_settings()
        app.processEvents()
        time.sleep(0.4)
        app.processEvents()
        dlg = ctrl._dialog
        assert dlg is not None, "第一次打开未创建对话框"
        assert dlg.isVisible(), "第一次打开后对话框不可见"
        win_count = count_top_windows("设置")
        assert win_count >= 1, "桌面上未找到设置窗口"
        print(f"  [OK] 第一次打开：可见，桌面上找到 {win_count} 个设置窗口")

        # --- 关闭后重开（用户报的核心 bug）---
        dlg.close()
        app.processEvents()
        time.sleep(0.4)
        app.processEvents()
        assert not dlg.isVisible(), "关闭后对话框仍可见"
        print("  [OK] 关闭后隐藏")

        ctrl.open_settings()
        app.processEvents()
        time.sleep(0.4)
        app.processEvents()
        dlg2 = ctrl._dialog
        assert dlg2 is not None, "再次打开时对话框引用丢失"
        assert dlg2.isVisible(), \
            f"再次打开后不可见 (visible={dlg2.isVisible()}, hidden={dlg2.isHidden()})"
        win_count = count_top_windows("设置")
        assert win_count >= 1, "桌面上未找到重新打开的设置窗口"
        print(f"  [OK] 关闭后再次打开：可见，桌面上找到 {win_count} 个设置窗口")

        # --- 真实点击 OK 关闭后再开 ---
        dlg2._on_accept()
        app.processEvents()
        time.sleep(0.3)
        app.processEvents()
        ctrl.open_settings()
        app.processEvents()
        time.sleep(0.4)
        app.processEvents()
        assert ctrl._dialog.isVisible(), "点 OK 后无法再次打开"
        print("  [OK] 点 OK 关闭后可再次打开")

        # --- 真实点击 Cancel 关闭后再开 ---
        ctrl._dialog.reject()
        app.processEvents()
        time.sleep(0.3)
        app.processEvents()
        ctrl.open_settings()
        app.processEvents()
        time.sleep(0.4)
        app.processEvents()
        assert ctrl._dialog.isVisible(), "点 Cancel 后无法再次打开"
        print("  [OK] 点 Cancel 关闭后可再次打开")

        # --- Apply 真实生效 ---
        dlg3 = ctrl._dialog
        dlg3.sp_bar_h.setValue(28)
        dlg3._on_apply()
        app.processEvents()
        w = ctrl.banners.window
        assert w._bar_h == 28, f"条高未生效: {w._bar_h}"
        print("  [OK] Apply 后条高立即生效")

    except AssertionError as e:
        print(f"  [FAIL] {e}")
        ok = False
    finally:
        ctrl.quit()
        time.sleep(0.3)

    if ok:
        print("真实窗口环境测试全部通过 ✔")
        return 0
    print("真实窗口环境测试失败 ✘")
    return 1


if __name__ == "__main__":
    sys.exit(main())
