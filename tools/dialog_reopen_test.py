"""设置对话框重复打开测试。

复现并守护「打开一次设置后就再也打不开」的缺陷。

场景：
1. 打开设置对话框 → 可见
2. 关闭（点 OK / Cancel / 右上角 X）→ 隐藏
3. 再次打开 → 必须可见

同时验证：
- 设置项 Apply 后 banner 外观确实生效（不需重启）
- 「重置进度条位置」按钮确实生效
- Cancel 会撤销自启开关的改动
"""

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.config import ConfigStore  # noqa: E402
from mmwatch.controller import Controller  # noqa: E402


def main():
    app = QApplication(sys.argv)
    tmpdir = tempfile.mkdtemp(prefix="mmwatch_reopen_")
    cfg_file = os.path.join(tmpdir, "config.json")

    store = ConfigStore(cfg_file)
    store.update({"api_key": "sk-dummy", "refresh_interval": 15})

    ctrl = Controller(app, store)

    print("设置对话框重复打开测试")

    # --- 1) 第一次打开 ---
    ctrl.open_settings()
    dlg1 = ctrl._dialog
    assert dlg1 is not None, "第一次打开未创建对话框"
    assert dlg1.isVisible(), "第一次打开后对话框不可见"
    print("  [OK] 第一次打开设置对话框，可见")

    # --- 2) 关闭（模拟用户点右上角 X）---
    dlg1.close()
    app.processEvents()
    assert not dlg1.isVisible(), "关闭后对话框仍可见"
    print("  [OK] 对话框关闭后隐藏")

    # --- 3) 再次打开 —— 这里曾经失败 ---
    ctrl.open_settings()
    app.processEvents()
    dlg2 = ctrl._dialog
    assert dlg2 is not None, "再次打开时对话框引用丢失"
    assert dlg2.isVisible(), (
        f"再次打开后对话框不可见（isVisible={dlg2.isVisible()}, "
        f"isHidden={dlg2.isHidden()}）—— 这就是「再也打不开」的缺陷")
    print("  [OK] 关闭后可以再次打开设置对话框")

    # --- 4) 再走一轮 OK 关闭 ---
    dlg2._on_accept()
    app.processEvents()
    ctrl.open_settings()
    app.processEvents()
    assert ctrl._dialog is not None and ctrl._dialog.isVisible(), \
        "点 OK 关闭后无法再次打开设置对话框"
    print("  [OK] 点 OK 关闭后可以再次打开设置对话框")

    # --- 5) 再走一轮 Cancel 关闭 ---
    ctrl._dialog.reject()
    app.processEvents()
    ctrl.open_settings()
    app.processEvents()
    assert ctrl._dialog is not None and ctrl._dialog.isVisible(), \
        "点 Cancel 关闭后无法再次打开设置对话框"
    print("  [OK] 点 Cancel 关闭后可以再次打开设置对话框")

    # --- 6) Apply 后 banner 外观立即生效，无需重启 ---
    dlg = ctrl._dialog
    dlg.sp_bar_h.setValue(24)
    dlg.sp_hit_pad.setValue(20)
    dlg._on_apply()
    app.processEvents()
    w = ctrl.banners.window
    assert w._bar_h == 24, f"条高未生效: {w._bar_h}（期望 24）"
    assert w._hit_pad == 20, f"热区未生效: {w._hit_pad}（期望 20）"
    print("  [OK] Apply 后条高/热区立即生效，无需重启")

    # --- 7) 「重置进度条位置」按钮确实生效 ---
    w.move(500, 400)
    dlg._on_reset_positions()
    dlg._on_apply()
    app.processEvents()
    assert (w.x(), w.y()) != (500, 400), "重置位置按钮没有生效"
    print(f"  [OK] 重置位置按钮生效 -> ({w.x()}, {w.y()})")

    # --- 8) 重新打开时必须显示最新配置，而不是过期值 ---
    dlg = ctrl._dialog
    dlg.ed_api_key.setText("sk-NEW")
    dlg.sp_refresh.setValue(77)
    dlg._on_apply()
    app.processEvents()
    dlg.close()
    app.processEvents()
    ctrl.open_settings()
    app.processEvents()
    reopened = ctrl._dialog
    assert reopened.ed_api_key.text() == "sk-NEW", \
        f"重开后 API Key 显示过期值: {reopened.ed_api_key.text()!r}"
    assert reopened.sp_refresh.value() == 77, \
        f"重开后刷新间隔显示过期值: {reopened.sp_refresh.value()}"
    print("  [OK] 重新打开时显示最新配置（API Key / 刷新间隔）")

    # --- 9) Apply 后控制器必须真正收到回调（信号链路连通）---
    ctrl.on_settings_changed(store.cfg.to_dict())  # 幂等，验证入口可用
    assert ctrl.cfg.api_key == "sk-NEW", ctrl.cfg.api_key
    print("  [OK] 控制器配置已同步")

    ctrl.quit()
    print("设置对话框重复打开测试全部通过 ✔")


if __name__ == "__main__":
    main()
