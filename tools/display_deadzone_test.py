"""显示配置死区诊断（第 8 轮）+ 极小尺寸支持（第 9 轮）。

复现用户场景：scale=0.6 + bar_width=80（都处于控件下限）时，
在设置里改宽度/高度，实际渲染尺寸是否发生变化。

关键问题：
1. 有效宽度 = max(下限, int(bar_width * scale))，存在「改了但不变」的死区；
2. 完整 Apply -> 关闭 -> 重开流程中，配置文件与对话框显示是否一致；
3. **极小尺寸**：下限放宽后，能否做出很小的 banner（细条 + 窄条）。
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
from PySide6.QtWidgets import QApplication, QDialogButtonBox  # noqa: E402

from mmwatch.config import (MIN_BAR_HEIGHT, MIN_BAR_WIDTH, MIN_SCALE,
                            ConfigStore, effective_size)  # noqa: E402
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
        "config_version": 2,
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
    dlg._on_apply()
    w2, h2 = win.width(), win.height()
    print(f"  宽度 80->100, 高度 10->11  =>  窗口 {base_w}x{base_h} -> {w2}x{h2}")

    # 下限放宽后，80→100 不再落在钳制区（48 与 60 均 > 新下限 20），
    # 窗口必须真的变宽。
    check(w2 != base_w,
          "下限放宽后小幅度修改即生效",
          f"{base_w} -> {w2}")
    check(str(win._bar_w) in eff_text,
          "生效提示显示实际宽度", f"实际 {win._bar_w}")

    # ---------- 1b. 真正触及下限时必须给出警告 ----------
    print(f"\n=== 触及硬下限时界面给出警告 ===")
    ctrl.open_settings()
    dlg = ctrl._dialog
    dlg.sp_scale.setValue(MIN_SCALE)
    dlg.sp_bar_w.setValue(MIN_BAR_WIDTH)
    dlg.sp_bar_h.setValue(1)
    eff_text = dlg.lbl_effective.text()
    print(f"  生效提示: {eff_text!r}")
    check("钳" in eff_text, "触及下限时界面给出钳制警告")
    check(str(MIN_BAR_WIDTH) in eff_text,
          "生效提示显示实际宽度", str(MIN_BAR_WIDTH))

    # ---------- 2. 极小尺寸支持（第 9 轮核心） ----------
    print(f"\n=== 极小尺寸：能否做出很小的 banner ===")
    ctrl.open_settings()
    dlg = ctrl._dialog

    # 目标：一条 60x2 的极细条
    dlg.sp_scale.setValue(1.0)
    dlg.sp_bar_w.setValue(60)
    dlg.sp_bar_h.setValue(2)
    dlg.sp_hit_pad.setValue(6)
    dlg._on_apply()
    print(f"  有效: bar_w={win._bar_w} bar_h={win._bar_h}  "
          f"hit_pad={win._hit_pad}  窗口={win.width()}x{win.height()}")
    check(win._bar_w == 60, "可做出 60px 宽的条", str(win._bar_w))
    check(win._bar_h == 2, "可做出 2px 高的细条", str(win._bar_h))
    check(win._bar_h >= MIN_BAR_HEIGHT, "细条不低于硬下限")
    check(win._hit_pad == 6, "细条仍可保留可点击热区", str(win._hit_pad))
    check(win.height() < 40, "整个 banner 变得很矮", f"{win.height()}px")

    # 最小可达尺寸：缩放下限 + 基础值下限
    dlg.sp_scale.setValue(MIN_SCALE)
    dlg.sp_bar_w.setValue(MIN_BAR_WIDTH)
    dlg.sp_bar_h.setValue(1)
    dlg._on_apply()
    print(f"  极小: bar_w={win._bar_w} bar_h={win._bar_h}  "
          f"窗口={win.width()}x{win.height()}")
    check(win._bar_w == MIN_BAR_WIDTH, "缩放下限下宽度仍达硬下限",
          str(win._bar_w))
    check(win._bar_h == MIN_BAR_HEIGHT, "缩放下限下高度仍达硬下限",
          str(win._bar_h))

    # 细条必须仍然能被鼠标命中（热区独立于条形）
    check(win._hit_pad >= 6, "极细条的热区仍可命中", str(win._hit_pad))

    # 细条也要能正常绘制（描边不能把条糊死）
    dlg.sp_scale.setValue(1.0)
    dlg.sp_bar_w.setValue(80)
    dlg.sp_bar_h.setValue(2)
    dlg._on_apply()
    win.repaint()
    check(True, "极细条绘制未抛异常")

    # ---------- 3. 条高迁移不再吃掉用户设置 ----------
    print(f"\n=== 条高迁移：用户设成细条后重启不被改回 ===")
    store.update({"bar_height": 2})
    store.save()
    store2 = ConfigStore(cfg_path)
    check(store2.cfg.bar_height == 2, "重启后细条高保持 2",
          str(store2.cfg.bar_height))

    # 恢复到用户配置
    store.update({"scale": USER_SCALE, "bar_width": USER_BAR_W,
                  "bar_height": USER_BAR_H})
    ctrl.cfg = store.cfg
    ctrl.banners.cfg = ctrl.cfg
    ctrl.banners.apply_config()

    # ---------- 4. 完整 Apply -> 关闭 -> 重开 ----------
    print(f"\n=== 完整流程：Apply -> 关闭 -> 重新打开 ===")
    ctrl.open_settings()
    dlg = ctrl._dialog
    dlg.sp_bar_w.setValue(300)
    dlg.sp_bar_h.setValue(24)
    dlg.sp_scale.setValue(1.0)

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

    # ---------- 5. OK 流程 ----------
    print(f"\n=== 完整流程：OK -> 关闭 -> 重新打开 ===")
    dlg2.sp_bar_w.setValue(150)
    box2 = dlg2.findChild(QDialogButtonBox)
    box2.button(QDialogButtonBox.StandardButton.Ok).click()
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
