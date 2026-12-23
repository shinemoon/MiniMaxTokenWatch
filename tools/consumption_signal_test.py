"""「已消耗量」信号解析与 ONAIR 判定的专项验证。

背景：两家平台都没有公开的「已耗费 token 数」接口，因此三条各用
可获得的**最细粒度消耗口径**（MiniMax 额度计数 / 已用百分比，
DeepSeek 已消耗金额）作为 ONAIR 判据；显示口径完全不变。

覆盖：
1. 额度计数被解析成 consumed（remaining / used 两种字段语义）
2. 计数单位级消耗能点亮灯，而整数百分比毫无变化
3. 计数不可用时回退到 used_percent / remaining_percent
4. DeepSeek 已消耗金额用 Decimal 无损计算
5. Controller 走完整轮次聚合时的灯状态
"""

from __future__ import annotations

import os
import sys
import tempfile
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import MiniMaxUsageClient, UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import ConfigStore  # noqa: E402
from mmwatch.controller import Controller  # noqa: E402
from mmwatch.deepseek_api import (BalanceInfo, DeepSeekSnapshot,  # noqa: E402
                                 balance_to_consumed, balance_to_usage)

FAILED: list[str] = []


def check(cond: bool, label: str, detail: str = "") -> None:
    tag = "OK" if cond else "FAIL"
    print(f"  [{tag}] {label}" + (f"  ({detail})" if detail else ""))
    if not cond:
        FAILED.append(label)


def payload(total, usage, remaining_pct=None, used_pct=None):
    row = {
        "model_name": "general",
        "current_interval_total_count": total,
        "current_interval_usage_count": usage,
        "current_weekly_total_count": total,
        "current_weekly_usage_count": usage,
    }
    if remaining_pct is not None:
        row["current_interval_remaining_percent"] = remaining_pct
        row["current_weekly_remaining_percent"] = remaining_pct
    if used_pct is not None:
        row["current_interval_used_percent"] = used_pct
        row["current_weekly_used_percent"] = used_pct
    return {"model_remains": [row], "base_resp": {"status_code": 0}}


def parse(data, history=None):
    c = MiniMaxUsageClient("sk-test", history=history if history is not None else {})
    return c._parse_payload(data)


def main() -> int:
    print("消耗量信号与 ONAIR 判定测试")
    has = Controller._has_consumption
    D = Decimal

    # ================= 1. 计数口径解析 =================
    print("\n=== 额度计数 -> consumed ===")
    snap = parse(payload(1000, 950, remaining_pct=95))
    u = snap.interval
    check(u.consumed == D("50") and u.consumed_unit == "count",
          "计数表示剩余时 consumed = total - usage_count",
          f"{u.consumed} {u.consumed_unit}")
    check(u.remaining_percent == 95.0 and u.used_percent == 5.0,
          "显示口径不受影响（剩余 95%）",
          f"remaining={u.remaining_percent}, used={u.used_percent}")

    snap_used = parse(payload(1000, 50, remaining_pct=50))
    u = snap_used.interval
    check(u.consumed == D("50") and u.consumed_unit == "count",
          "计数表示已用时 consumed = usage_count",
          f"{u.consumed} {u.consumed_unit}")

    # ================= 2. 细粒度消耗点亮 =================
    print("\n=== 计数单位级消耗 ===")
    prev = {"interval": (snap.interval.consumed, "count"),
            "weekly": (snap.weekly.consumed, "count")}
    # usage_count 950 -> 949：只消耗 1 个额度点数，
    # remaining_percent 仍为整数 95，显示完全不变
    snap2 = parse(payload(1000, 949, remaining_pct=95))
    cur = {"interval": (snap2.interval.consumed, "count"),
           "weekly": (snap2.weekly.consumed, "count")}
    check(snap2.interval.remaining_percent == 95.0,
          "消耗 1 点后显示百分比仍是 95%", str(snap2.interval.remaining_percent))
    check(cur["interval"][0] - prev["interval"][0] == D("1"),
          "consumed 精确增加 1", str(cur["interval"][0]))
    check(has(prev, cur), "1 个额度点数的消耗即点亮 ONAIR")
    check(not has(cur, cur), "下一轮无新增消耗即熄灭")

    # ================= 3. 回退口径 =================
    print("\n=== 计数不可用时的回退 ===")
    no_count = parse(payload(0, 0, used_pct="8%"))
    u = no_count.interval
    check(u.consumed == D("8") and u.consumed_unit == "percent",
          "total_count=0 时回退到官方 used_percent",
          f"{u.consumed} {u.consumed_unit}")
    check(u.remaining_percent == 92.0, "显示仍按剩余 92%", str(u.remaining_percent))

    rem_only = parse({
        "model_remains": [{
            "model_name": "general",
            "current_interval_remaining_percent": "83.5",
            "current_weekly_remaining_percent": "83.5",
        }],
        "base_resp": {"status_code": 0},
    })
    u = rem_only.interval
    check(u.consumed == D("16.5") and u.consumed_unit == "percent",
          "只有 remaining_percent 时反推已用 16.5%",
          f"{u.consumed} {u.consumed_unit}")

    empty = parse({"model_remains": [{"model_name": "general"}],
                   "base_resp": {"status_code": 0}})
    check(empty.interval.consumed is None and not empty.interval.consumed_unit,
          "无任何用量字段时不产出消耗信号（该条不参与判定）")

    # ================= 4. DeepSeek 已消耗金额 =================
    print("\n=== DeepSeek 已消耗金额 ===")
    info = BalanceInfo(balance_dec=D("109.876543"), balance_raw="109.876543")
    consumed = balance_to_consumed(info, 200.0)
    check(consumed == D("90.123457"), "200 - 109.876543 = 90.123457（无损）",
          str(consumed))
    check(info.exact_balance == D("109.876543"), "原样余额未被 float 改写")
    check(has({"deepseek": (D("90.123457"), "amount")},
              {"deepseek": (balance_to_consumed(
                  BalanceInfo(balance_dec=D("109.876542")), 200.0), "amount")}),
          "小数点后 6 位的金额消耗也能点亮")
    check(not has({"deepseek": (D("90"), "amount")},
                  {"deepseek": (D("80"), "amount")}),
          "充值导致的已消耗金额下降不算消耗")

    # ================= 5. Controller 完整轮次 =================
    print("\n=== Controller 轮次聚合 ===")
    app = QApplication.instance() or QApplication(sys.argv)
    tmp = tempfile.mkdtemp(prefix="mmwatch_consumed_")
    ctrl = Controller(app, ConfigStore(os.path.join(tmp, "config.json")))
    ctrl.refresh = lambda: None
    w = ctrl.banners.window

    def round_result(rid, mm_snap, ds_balance):
        ctrl._round_id = rid
        ctrl._round = {"minimax": None, "deepseek": None,
                       "mm_done": False, "ds_done": False}
        ctrl._on_mm_result(mm_snap, rid)
        ds_info = BalanceInfo(balance_dec=D(ds_balance), balance_raw=ds_balance)
        ctrl._on_ds_result(DeepSeekSnapshot(
            info=ds_info, usage=balance_to_usage(ds_info, 200.0)), rid)

    def mm_with_count(count):
        return UsageSnapshot(
            interval=WindowUsage("5h", "5 小时窗口", 5.0, 95.0, False, None,
                                consumed=D(count), consumed_unit="count"),
            weekly=WindowUsage("7d", "每周窗口", 5.0, 95.0, False, None,
                              consumed=D(count), consumed_unit="count"))

    round_result(1, mm_with_count(50), "110.00")
    check(w._onair is False, "首轮不亮")
    check(ctrl._prev_consumed.get("interval") == (D("50"), "count"),
          "首轮已记录额度计数基准")

    round_result(2, mm_with_count(51), "110.00")
    check(w._onair is True, "计数 +1 且显示百分比不变时灯仍点亮")
    check("5H: 95%" in w.toolTip(), "显示百分比不受判据改动影响",
          w.toolTip().splitlines()[0])

    round_result(3, mm_with_count(51), "110.00")
    check(w._onair is False, "无新增消耗灯熄灭")

    round_result(4, mm_with_count(51), "109.999")
    check(w._onair is True, "0.001 元金额消耗点亮")

    round_result(5, mm_with_count(51), "109.999")
    check(w._onair is False, "金额不变即熄灭")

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
