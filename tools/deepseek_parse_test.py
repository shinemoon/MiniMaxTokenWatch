"""DeepSeek 余额解析与换算的离线测试。

覆盖：官方文档示例、金额字符串容错、CNY 优先、USD 回退、
错误响应、总额不得重复累加、满格基准（200 元 = 100%）。
"""

from __future__ import annotations

import os
import sys
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from mmwatch.api import ApiError  # noqa: E402
from mmwatch.deepseek_api import (BalanceInfo, balance_to_usage,  # noqa: E402
                                 parse_balance_payload)

FAILED: list[str] = []


def check(cond: bool, label: str, detail: str = "") -> None:
    tag = "PASS" if cond else "FAIL"
    print(f"  [{tag}] {label}" + (f"  ({detail})" if detail else ""))
    if not cond:
        FAILED.append(label)


def main() -> int:
    print("DeepSeek 余额解析测试")

    # ---- 1. 官方文档示例 ----
    payload = {
        "is_available": True,
        "balance_infos": [{
            "currency": "CNY",
            "total_balance": "110.00",
            "granted_balance": "10.00",
            "topped_up_balance": "100.00",
        }],
    }
    info = parse_balance_payload(payload)
    print(f"  解析结果: {info}")
    check(info.balance == 110.0, "total_balance 正确解析", str(info.balance))
    check(info.currency == "CNY", "币种为 CNY", info.currency)
    check(info.is_available is True, "is_available 正确解析")
    # total_balance 已含赠金+充值，不能相加成 220
    u = balance_to_usage(info)
    print(f"  换算结果: {u.remaining_percent}%  detail={u.detail}")
    check(u.remaining_percent == 55.0,
          "110 元 / 200 元 = 55%", str(u.remaining_percent))
    check(u.used_percent == 45.0, "已用 45%", str(u.used_percent))
    check(u.detail == "¥110.00", "提示文本原样保留接口精度", str(u.detail))
    check(info.balance_raw == "110.00", "原始金额文本已保存",
          str(info.balance_raw))
    check(info.balance_dec == Decimal("110.00"), "精确十进制值已保存",
          str(info.balance_dec))
    check(u.reset_at is None, "余额没有窗口重置时间")

    # ---- 2. 满格基准与钳制 ----
    cases = [(0, 0), (50, 25), (100, 50), (200, 100), (350, 100)]
    ok = True
    for bal, expect in cases:
        got = balance_to_usage(BalanceInfo(balance=float(bal))).remaining_percent
        print(f"    {bal:>3} 元 -> {got}% (期望 {expect}%)")
        if got != expect:
            ok = False
    check(ok, "200 元及以上为 100%，下方按比例")

    # 自定义满格基准
    got = balance_to_usage(BalanceInfo(balance=50.0), full_balance=100.0)
    check(got.remaining_percent == 50.0,
          "满格基准可配置（100 元基准下 50 元 = 50%）",
          str(got.remaining_percent))

    # ---- 3. 金额字符串容错 ----
    tolerant = [
        ("110.00", 110.0), ("110", 110.0), ("1,234.50", 1234.5),
        (110.0, 110.0), (0, 0.0),
    ]
    ok = True
    for raw, expect in tolerant:
        got = parse_balance_payload(
            {"balance_infos": [{"currency": "CNY", "total_balance": raw}]})
        parsed = got.balance if got.balance is not None else -1
        if abs(parsed - expect) > 0.001:
            ok = False
            print(f"    解析失败: {raw!r} -> {got.balance}")
    check(ok, "金额字符串/数值/千分位均可解析")

    # ---- 4. 只有分项时降级相加 ----
    no_total = parse_balance_payload({"balance_infos": [{
        "currency": "CNY", "granted_balance": "10.00",
        "topped_up_balance": "25.00"}]})
    check(no_total.balance == 35.0, "缺 total_balance 时按分项之和降级",
          str(no_total.balance))

    # ---- 5. CNY 优先 / USD 回退 ----
    multi = parse_balance_payload({"balance_infos": [
        {"currency": "USD", "total_balance": "99.00"},
        {"currency": "CNY", "total_balance": "120.00"}]})
    check(multi.currency == "CNY" and multi.balance == 120.0,
          "多币种时优先取 CNY", f"{multi.currency} {multi.balance}")
    usd = balance_to_usage(BalanceInfo(balance=42.5, currency="USD"))
    check(usd.detail == "$42.5", "USD 用 $ 标注且不丢小数", str(usd.detail))

    # ---- 5b. 小数点后两位甚至更多：原样获取 ----
    print("\n=== 高精度余额原样保留 ===")
    for raw, expect_pct in [
        ("109.876543", 54.9382715),
        ("109.876543210987654321", 54.938271605493824),
        ("9.0050", 4.5025),
    ]:
        hi = parse_balance_payload(
            {"balance_infos": [{"currency": "CNY", "total_balance": raw}]})
        hu = balance_to_usage(hi)
        print(f"    {raw} -> dec={hi.balance_dec} detail={hu.detail} "
              f"pct={hu.remaining_percent}")
        check(hi.balance_dec == Decimal(raw), f"{raw[:12]}… 精确值无损",
              str(hi.balance_dec))
        check(hi.balance_raw == raw, f"{raw[:12]}… 原始文本原样",
              str(hi.balance_raw))
        check(hu.detail == f"¥{raw}", f"{raw[:12]}… 提示文本不截断小数位",
              str(hu.detail))
        check(abs(hu.remaining_percent - expect_pct) < 1e-9,
              f"{raw[:12]}… 百分比未量化到 0.1%",
              str(hu.remaining_percent))

    # 极小消耗必须在换算后的百分比上留下差异
    p1 = balance_to_usage(parse_balance_payload(
        {"balance_infos": [{"total_balance": "110.000"}]}))
    p2 = balance_to_usage(parse_balance_payload(
        {"balance_infos": [{"total_balance": "109.999"}]}))
    diff = p1.remaining_percent - p2.remaining_percent
    check(0.0004 < diff < 0.0006,
          "0.001 元消耗在百分比上仍可辨识（未被 round 吃掉）",
          f"差={diff}")

    # ---- 6. 错误与异常结构 ----
    try:
        parse_balance_payload({"error": {"message": "Authentication Fails",
                                        "type": "authentication_error"}})
        check(False, "认证错误应抛 ApiError")
    except ApiError as e:
        check(e.kind == "auth", "认证错误归类为 auth", e.kind)
    for bad in ([], {"balance_infos": []}, {"balance_infos": [{}]}):
        try:
            parse_balance_payload(bad)
            check(False, f"异常结构应抛 ApiError: {bad!r}")
        except ApiError as e:
            check(e.kind == "parse", "结构异常归类为 parse", str(e))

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
