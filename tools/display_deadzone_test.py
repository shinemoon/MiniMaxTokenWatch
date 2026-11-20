"""显示配置死区诊断（第 8 轮）。

复现用户场景：scale=0.6 + bar_width=80（都处于控件下限）时，
在设置里改宽度/高度，实际渲染尺寸是否发生变化。

关键问题：
1. 有效宽度 = max(60, int(bar_width * scale))，存在「改了但不变」的死区；
2. 完整 Apply -> 关闭 -> 重开流程中，配置文件与对话框显示是否一致。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from PySide6.QtCore import Qt, QPoint  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.config import ConfigStore  # noqa: E402
from mmwatch.controller import Controller  # noqa: E402

# 用户真实配置的关键字段
USER_SCALE = 0.6
USER_BAR_W = 80
USER_BAR_H = 10

FAILED: list[str] = []


def check(cond: bool, label: str, detail: str = "") -> None:
    tag = "PASS" if cond else "FAIL"
    print(f"  [{tag}] {label}" + (f"  ({detail})" if detail else ""))
    if not cond:
        FAILED.append(label)


def make_config(tmp: str) -> str:
    p = os.path.join(tmp, "config.json")
    data = {
        "api_key": "sk-cp-test",
        "region": "cn",
        "group_id": "",
        "refresh_interval": 60,
        "timeout": 15,
        "show_interval_bar": True,
        "show_weekly_bar": True,
        "scale": USER_SCALE,
        "bar_width": USER_BAR_W,
        "bar_height": USER_BAR_H,
        "hit_pad": 16,
        "warn_percent": 20,
        "crit_percent": 5,
        "pos_bars": [1650, 901],
        "always_on_top": True,
        "start_with_system": False,
        "start_minimized": False,
        "close_to_tray": True,
        "click_through": False,
        "notify_on_reset": False,
    }
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return p


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="mmw_deadzone_")
    cfg_path = make_config(tmp)
    app = QApplication(sys.argv)
    store = ConfigStore(cfg_path)
    ctrl = Controller(app, store)

    win = ctrl.banners.window
    base_w, base_h = win.width(), win.height()
    print(f"\n=== 初始状态（用户真实配置）===")
    print(f"  scale={store.cfg.scale}  bar_width={store.cfg.bar_width}  "
          f"bar_height={store.cfg.bar_height}")
    print(f"  有效: bar_w={win._bar_w}px  bar_h={win._bar_h}px")
    print(f"  窗口: {base_w}x{base_h}")

    # ---------- 1. 死区探测 ----------
    print(f"\n=== 死区探测：改宽度时窗口是否真的变化 ===")
    ctrl.open_settings()
    dlg = ctrl._dialog

    # 用户典型操作：把宽度从 80 往上调一点（100）
    dlg.sp_bar_w.setValue(100)
    dlg.sp_bar_h.setValue(11)
    eff_text = dlg.lbl_effective.text()
    print(f"  生效提示: {eff_text!r}")
    ctrl.on_settings_changed(dlg.collect_values())
    w2, h2 = win.width(), win.height()
    print(f"  宽度 80->100, 高度 10->11  =>  窗口 {base_w}x{base_h} -> {w2}x{h2}")

    # 缩放 0.6 下 80~100 都落在下限钳制区，窗口不变是数学上正确的；
    # 关键在于界面必须明确告知用户「为什么没变」。
    check("钳" in eff_text,
          "落在钳制死区时界面明确给出提示",
          eff_text.replace("\n", " / "))
    check("60" in eff_text and "6 px" in eff_text,
          "生效提示显示实际尺寸（宽 60 / 高 6）")

    # 越过死区后，窗口必须真的变化
    dlg.sp_bar_w.setValue(160)
    dlg._on_apply()
    w3 = win.width()
    print(f"  宽度 100->160  =>  窗口宽 {w2} -> {w3}")
    check(w3 > w2, "越过死区后窗口宽度确实变宽",
          f"{w2} -> {w3}")

    # 死区提示：仍在钳制区间时，界面必须给出明确警告
    ctrl.open_settings()
    dlg = ctrl._dialog
    dlg.sp_bar_w.setValue(90)
    dlg.sp_bar_h.setValue(10)
    eff_text = dlg.lbl_effective.text()
    print(f"  生效提示: {eff_text!r}")
    check("钳" in eff_text, "触及下限时界面给出钳制警告")
    check("60" in eff_text, "生效提示显示实际宽度 60")

    # ---------- 1b. 条高迁移不再吃掉用户设置 ----------
    print(f"\n=== 条高迁移：用户设成 6 后重启不被改回 ===")
    store.update({"bar_height": 6})
    store.save()
    from mmwatch.config import ConfigStore as _CS
    store2 = _CS(cfg_path)
    check(store2.cfg.bar_height == 6, "重启后条高保持 6",
          str(store2.cfg.bar_height))

    # 恢复到用户配置
    store.update({"scale": USER_SCALE, "bar_width": USER_BAR_W,
                  "bar_height": USER_BAR_H})
    ctrl.cfg = store.cfg
    ctrl.banners.cfg = ctrl.cfg
    ctrl.banners.apply_config()

    # ---------- 2. 完整 Apply -> 关闭 -> 重开 ----------
    print(f"\n=== 完整流程：Apply -> 关闭 -> 重新打开 ===")
    ctrl.open_settings()
    dlg = ctrl._dialog
    dlg.sp_bar_w.setValue(300)
    dlg.sp_bar_h.setValue(24)
    dlg.sp_scale.setValue(1.0)

    btns = dlg.findChild(type(dlg).__mro__[0], "x")  # placeholder, unused
    from PySide6.QtWidgets import QDialogButtonBox
    box = dlg.findChild(QDialogButtonBox)
    box.button(QDialogButtonBox.StandardButton.Apply).click()

    on_disk = json.load(open(cfg_path, encoding="utf-8"))
    print(f"  落盘: bar_width={on_disk['bar_width']} "
          f"bar_height={on_disk['bar_height']} scale={on_disk['scale']}")
    check(on_disk["bar_width"] == 300, "Apply 后宽度已落盘",
          str(on_disk["bar_width"]))
    check(on_disk["bar_height"] == 24, "Apply 后高度已落盘",
          str(on_disk["bar_height"]))

    # 关闭
    dlg.close()
    check(not dlg.isVisible(), "对话框已关闭")

    # 重开
    ctrl.open_settings()
    dlg2 = ctrl._dialog
    print(f"  重开后控件值: 宽={dlg2.sp_bar_w.value()} "
          f"高={dlg2.sp_bar_h.value()} 缩放={dlg2.sp_scale.value()}")
    check(dlg2.sp_bar_w.value() == 300, "重开后宽度显示为新值",
          str(dlg2.sp_bar_w.value()))
    check(dlg2.sp_bar_h.value() == 24, "重开后高度显示为新值",
          str(dlg2.sp_bar_h.value()))

    # ---------- 3. OK 流程 ----------
    print(f"\n=== 完整流程：OK -> 关闭 -> 重新打开 ===")
    dlg2.sp_bar_w.setValue(150)
    from PySide6.QtWidgets import QDialogButtonBox as _B
    box2 = dlg2.findChild(_B)
    box2.button(_B.StandardButton.Ok).click()
    on_disk = json.load(open(cfg_path, encoding="utf-8"))
    check(on_disk["bar_width"] == 150, "OK 后宽度已落盘", str(on_disk["bar_width"]))
    ctrl.open_settings()
    check(ctrl._dialog.sp_bar_w.value() == 150, "OK 后重开显示新值",
          str(ctrl._dialog.sp_bar_w.value()))

    ctrl.quit()
    shutil.rmtree(tmp, ignore_errors=True)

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
