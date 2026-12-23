"""ONAIR 灯与「两次检测之间有消耗」判定的验证。

覆盖：
1. 灯为正方形，边长 = 三条进度条的视觉总高度
2. 圆角深灰边线、ON/AIR 两行居中、Arial 黑色粗体
3. 灭灯浅灰 / 亮灯亮橙
4. Controller._has_consumption 的判定语义（首轮、消耗、重置、缺数据）
5. 两路查询按轮次聚合后统一提交
"""

from __future__ import annotations

import os
import sys
import tempfile
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig, ConfigStore  # noqa: E402
from mmwatch.controller import Controller  # noqa: E402
from mmwatch.deepseek_api import (BalanceInfo, DeepSeekSnapshot,  # noqa: E402
                                 balance_to_usage)
from mmwatch.ui.banner import (KINDS, ONAIR_BORDER, ONAIR_OFF_BG,  # noqa: E402
                               ONAIR_ON_BG, BannerWindow)

FAILED: list[str] = []


def check(cond: bool, label: str, detail: str = "") -> None:
    tag = "PASS" if cond else "FAIL"
    print(f"  [{tag}] {label}" + (f"  ({detail})" if detail else ""))
    if not cond:
        FAILED.append(label)


def render(win) -> QImage:
    img = QImage(win.width(), win.height(), QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    win.render(p, QPoint(0, 0))
    p.end()
    return img


def main() -> int:
    app = QApplication(sys.argv)
    print("ONAIR 灯与消耗判定测试")

    # ================= 1. 几何 =================
    print("\n=== 灯的几何 ===")
    cfg = AppConfig()
    win = BannerWindow(cfg)
    x, y, s, h = win._lamp_rect
    print(f"  灯: ({x},{y}) {s}x{h}  视觉总高 {win._visual_h}  "
          f"窗口 {win.width()}x{win.height()}")
    check(s == h, "灯是正方形", f"{s}x{h}")
    check(s == win._visual_h, "边长等于三条 banner 的视觉总高度",
          f"{s} vs {win._visual_h}")
    bars_x = win._bar_rects[KINDS[0]][0]
    check(x < bars_x, "灯位于进度条左侧", f"灯 x={x}, 条 x={bars_x}")
    ys = [win._bar_rects[k][1] for k in KINDS]
    check(ys == sorted(ys) and ys[0] < ys[1] < ys[2],
          "DeepSeek 条位于最上方，三条自上而下排列", str(ys))
    check(KINDS == ("deepseek", "interval", "weekly"), "KINDS 顺序正确")

    # 灯与条的 x 对齐关系
    check(win._lamp_gap > 0 and
          bars_x == x + s + win._lamp_gap,
          "灯与条之间有水平留白", f"gap={win._lamp_gap}")

    # ================= 2. 两态外观 =================
    print("\n=== 灭灯 / 亮灯 ===")
    for active, expect_hex in ((False, ONAIR_OFF_BG[1:]), (True, ONAIR_ON_BG[1:])):
        win.set_onair(active)
        img = render(win)
        center = img.pixelColor(x + s // 2, y + 6)
        border = img.pixelColor(x, y + s // 2)
        got = f"{center.red():02x}{center.green():02x}{center.blue():02x}"
        print(f"  active={active}: 背景 #{got}, 边线 {border.name()}")
        check(got.lower() == expect_hex.lower(),
              f"{'亮灯为亮橙' if active else '灭灯为浅灰'}", f"#{got}")
        check(border.name().lower() == ONAIR_BORDER.lower(),
              "圆角边线为深灰色", border.name())
        # 两行文字：上下半区都应出现黑色像素
        def is_dark(i, j):
            c = img.pixelColor(i, j)
            return c.red() < 80 and c.green() < 80 and c.blue() < 80

        dark_top = sum(1 for j in range(y, y + s // 2, 2)
                       for i in range(x, x + s, 2) if is_dark(i, j))
        dark_bottom = sum(1 for j in range(y + s // 2, y + s, 2)
                          for i in range(x, x + s, 2) if is_dark(i, j))
        check(dark_top > 0 and dark_bottom > 0,
              "ON / AIR 两行各有黑色文字像素",
              f"上 {dark_top}, 下 {dark_bottom}")

    # 圆角：四角应为透明（灯区域外的窗口背景）
    win.set_onair(False)
    img = render(win)
    corner = img.pixelColor(x, y)
    check(corner.alpha() == 0 or corner.red() < 100,
          "灯为圆角（角落不填充背景色）", str(corner.name()))

    # ================= 3. 消耗判定（已消耗量增加）=================
    print("\n=== 两次检测之间的消耗判定（消耗量口径）===")
    has = Controller._has_consumption
    D = Decimal
    # {kind: (已消耗量, 口径)}，口径 count / percent / amount
    p0 = {"deepseek": (D("90.000"), "amount"),
          "interval": (D("19"), "percent"),
          "weekly": (D("29"), "percent")}
    check(not has({}, p0), "首次检测无比较基准，灯不亮")
    check(not has(p0, dict(p0)), "三条消耗量都无变化，灯不亮")
    check(has(p0, {**p0, "deepseek": (D("90.001"), "amount")}),
          "DeepSeek 余额下降 -> 灯亮")
    check(has(p0, {**p0, "interval": (D("19.5"), "percent")}),
          "5 小时窗口消耗 -> 灯亮")
    check(has({"weekly": (D("29"), "percent")},
             {"weekly": (D("29.1"), "percent")}),
          "每周窗口消耗 -> 灯亮")
    check(has({"interval": (D("120"), "count")},
              {"interval": (D("121"), "count")}),
          "额度计数增加 1 个点数即点亮（百分比里看不出来）")
    check(not has({"interval": (D("80"), "percent")},
                  {"interval": (D("2"), "percent")}),
          "窗口重置（消耗量回落）不算消耗")
    check(has({"interval": (D("2"), "percent")},
              {"interval": (D("5"), "percent")}),
          "重置后再次发生消耗仍会点亮")
    check(not has(p0, {}), "本轮缺数据时不误判")
    check(not has(p0, {**p0, "deepseek": (D("89.999"), "amount")}),
          "充值/消耗量下降不误判")
    check(not has({"interval": (D("19"), "percent")},
                  {"interval": (D("20"), "count")}),
          "前后口径不一致时不比较，避免端点回退误判")
    check(has({"interval": (D("19"), "percent")},
              {"interval": (D("19.000000001"), "percent")}),
          "无阈值：任意幅度的消耗增量都算")

    # ---- 原样精度：用 Decimal 余额兜底判定，不受百分比量化约束 ----
    print("\n=== 原样余额精度驱动的消耗判定 ===")
    flat = {"deepseek": (D("90.000"), "amount")}
    check(has(flat, flat, Decimal("110.000"), Decimal("109.999")),
          "0.001 元消耗即可点亮（百分比量化后看不出来）")
    check(has(flat, flat, Decimal("109.876543"), Decimal("109.876542")),
          "小数点后 6 位的微小消耗也能点亮")
    check(not has(flat, flat, Decimal("110.000"), Decimal("110.000")),
          "余额完全相同则不点亮")
    check(not has(flat, flat, Decimal("110.000"), Decimal("120.000")),
          "充值/额度上升不算消耗")
    check(not has(flat, flat, Decimal("110.000"), None),
          "本轮 DeepSeek 缺数据时不参与判定")
    check(not has({}, {}, None, Decimal("109.999")),
          "首轮无基准不点亮")
    # 提示文本应原样带出接口精度
    precise = balance_to_usage(BalanceInfo(
        balance_dec=Decimal("109.876543"), balance_raw="109.876543"))
    check(precise.detail == "¥109.876543",
          "提示携带原样余额文本", str(precise.detail))

    # ================= 4. 轮次聚合 =================
    print("\n=== 两路结果按轮次聚合 ===")
    tmp = tempfile.mkdtemp(prefix="mmwatch_onair_")
    store = ConfigStore(os.path.join(tmp, "config.json"))
    ctrl = Controller(app, store)
    ctrl.refresh = lambda: None    # 禁用后台真实请求
    w = ctrl.banners.window

    mm = UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 19.0, 81.0, False, None),
        weekly=WindowUsage("7d", "每周窗口", 29.0, 71.0, False, None))
    ds = DeepSeekSnapshot(info=BalanceInfo(balance=110.0),
                          usage=balance_to_usage(BalanceInfo(balance=110.0)))

    # 第一轮：两路都返回
    ctrl._round_id = 1
    ctrl._round = {"minimax": None, "deepseek": None,
                   "mm_done": False, "ds_done": False}
    ctrl._on_mm_result(mm, 1)
    check(ctrl._round["mm_done"] is True, "MiniMax 结果已登记")
    check(w._onair is False, "仅一路返回时灯尚未更新")
    ctrl._on_ds_result(ds, 1)
    check(w.toolTip().startswith("DS: 55%, ¥110"),
          "DeepSeek 数据已进入提示", w.toolTip().splitlines()[0])
    check(w._onair is False, "首次完整轮次后灯不亮")
    check(ctrl._prev_remaining.get("deepseek") == 55.0,
          "首轮基准已记录")

    # 第二轮：DeepSeek 余额下降 -> 灯亮
    ctrl._round_id = 2
    ctrl._round = {"minimax": None, "deepseek": None,
                   "mm_done": False, "ds_done": False}
    ds2 = DeepSeekSnapshot(info=BalanceInfo(balance=100.0),
                           usage=balance_to_usage(BalanceInfo(balance=100.0)))
    ctrl._on_mm_result(mm, 2)
    ctrl._on_ds_result(ds2, 2)
    check(w._onair is True, "第二轮检测到消耗后灯亮起")
    check("DS: 50%" in w.toolTip(), "提示同步更新为 50%",
          w.toolTip().splitlines()[0])

    # 第三轮：无变化 -> 灯灭
    ctrl._round_id = 3
    ctrl._round = {"minimax": None, "deepseek": None,
                   "mm_done": False, "ds_done": False}
    ctrl._on_mm_result(mm, 3)
    ctrl._on_ds_result(ds2, 3)
    check(w._onair is False, "第三轮无消耗后灯熄灭")

    # 第四轮：余额只降 0.001 元（百分比从 50% -> 49.9995%，
    # 旧实现 round 到 0.1% 后完全看不出），仍应判定为有消耗
    ctrl._round_id = 4
    ctrl._round = {"minimax": None, "deepseek": None,
                   "mm_done": False, "ds_done": False}
    ds3 = DeepSeekSnapshot(info=BalanceInfo(balance=99.999),
                           usage=balance_to_usage(BalanceInfo(balance=99.999)))
    ctrl._on_mm_result(mm, 4)
    ctrl._on_ds_result(ds3, 4)
    check(w._onair is True, "集成：0.001 元的小额消耗也点亮 ONAIR")
    check(ctrl._prev_balance_dec == Decimal("99.999"),
          "上一轮原始余额已按 Decimal 记录", str(ctrl._prev_balance_dec))
    check("¥99.999" in ctrl.tray.toolTip(),
          "托盘提示带出原样余额精度", ctrl.tray.toolTip())

    # 过期轮次被丢弃
    ctrl._on_mm_result(mm, 99)
    check(ctrl._round["minimax"] == mm, "过期轮次结果不会覆盖当前轮次")

    ctrl.quit()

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
