"""API 解析层单元测试：验证字段语义归一化的正确性。

重点覆盖：
- remaining_percent 语义（剩余而非已用）
- 中国区/国际版 usage_count 语义反转
- 无限量窗口 status == 3
- 字符串百分比 "19%"
- 多层 data 包裹
- 业务错误码 2062
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from mmwatch.api import (  # noqa: E402
    ApiError,
    MiniMaxUsageClient,
    WindowUsage,
    _build_window,
    _parse_percent,
    _select_model,
)


def test_parse_percent():
    assert _parse_percent(83) == 83.0
    assert _parse_percent("83%") == 83.0
    assert _parse_percent(" 83.5 % ") == 83.5
    assert _parse_percent(None) is None
    assert _parse_percent("") is None
    assert _parse_percent("abc") is None
    print("  [OK] _parse_percent")


def test_remaining_semantics():
    """remaining=20 应解析为已用 80%，不是已用 20%。"""
    entry = {"current_interval_remaining_percent": 20}
    w = _build_window(entry, "interval", "5h", "5 小时窗口")
    assert w is not None
    assert w.remaining_percent == 20.0, w.remaining_percent
    assert w.used_percent == 80.0, w.used_percent
    print("  [OK] remaining_percent 语义（剩余 20% -> 已用 80%）")


def test_used_percent_field():
    """有 current_interval_used_percent 时应直接反推。"""
    entry = {"current_interval_used_percent": "29%"}
    w = _build_window(entry, "interval", "5h", "5 小时窗口")
    assert w is not None
    assert w.used_percent == 29.0, w.used_percent
    assert w.remaining_percent == 71.0
    print("  [OK] used_percent 字段反推")


def test_unlimited_status():
    """status == 3 表示无限额，不应显示 0%。"""
    entry = {"current_weekly_status": 3}
    w = _build_window(entry, "weekly", "7d", "每周窗口")
    assert w is not None
    assert w.unlimited is True
    assert w.used_percent == 0.0, w.used_percent
    print("  [OK] unlimited 窗口识别")


def test_count_fallback_used_semantics():
    """无百分比时默认按"已用"解释计数（保守：高报消耗）。"""
    entry = {
        "current_interval_total_count": 1500,
        "current_interval_usage_count": 1245,
    }
    w = _build_window(entry, "interval", "5h", "5 小时窗口", count_semantics="used")
    assert w is not None
    assert abs(w.used_percent - 83.0) < 0.01, w.used_percent
    assert abs(w.remaining_percent - 17.0) < 0.01
    print("  [OK] 计数字段降级估算（默认按已用解释）")


def test_count_fallback_remaining_semantics():
    entry = {
        "current_interval_total_count": 1500,
        "current_interval_usage_count": 1245,
    }
    w = _build_window(entry, "interval", "5h", "5 小时窗口", count_semantics="remaining")
    assert w is not None
    assert abs(w.remaining_percent - 83.0) < 0.01, w.remaining_percent
    assert abs(w.used_percent - 17.0) < 0.01
    print("  [OK] 计数字段降级估算（按剩余解释）")


def test_infer_semantics_by_cross_check():
    """交叉校验：计数值/总值 与 remaining_percent 一致 -> 判为 remaining。"""
    from mmwatch.api import _infer_count_semantics
    entry = {
        "current_interval_total_count": 1500,
        "current_interval_usage_count": 1245,   # 83%
        "current_interval_remaining_percent": 83,  # 与 ratio 一致 -> remaining
    }
    sem = _infer_count_semantics(entry)
    assert sem["interval"] == "remaining", sem
    print("  [OK] 计数字段语义交叉校验推断")


def test_infer_semantics_cross_check_used():
    """交叉校验：与 remaining_percent 互补 -> 判为 used。"""
    from mmwatch.api import _infer_count_semantics
    entry = {
        "current_weekly_total_count": 10000,
        "current_weekly_usage_count": 8000,      # 80%
        "current_weekly_remaining_percent": 20,   # 100-80=20 一致 -> used
    }
    sem = _infer_count_semantics(entry)
    assert sem["weekly"] == "used", sem
    print("  [OK] 计数字段语义交叉校验（判为已用）")


def test_infer_semantics_by_monotonicity():
    """无百分比时，靠跨次采样的单调性判断。"""
    from mmwatch.api import _infer_count_semantics
    entry = {"current_interval_total_count": 1000, "current_interval_usage_count": 300}
    # 上次 20%，本次 30% 上升 -> 已用递增
    sem = _infer_count_semantics(entry, {"interval": 20.0})
    assert sem["interval"] == "used", sem
    # 上次 40%，本次 30% 下降 -> 剩余递减
    sem2 = _infer_count_semantics(entry, {"interval": 40.0})
    assert sem2["interval"] == "remaining", sem2
    print("  [OK] 计数字段语义单调性推断")


def test_infer_semantics_default_used():
    """无任何佐证时，缺省按已用解释（保守）。"""
    from mmwatch.api import _infer_count_semantics
    entry = {"current_interval_total_count": 1000, "current_interval_usage_count": 300}
    sem = _infer_count_semantics(entry)
    assert sem["interval"] == "used", sem
    print("  [OK] 计数字段语义缺省保守策略")


def test_time_window():
    entry = {
        "start_time": 1793882204091,
        "end_time": 1793900204091,
    }
    w = _build_window(entry, "interval", "5h", "5 小时窗口")
    assert w is not None
    assert w.reset_at == 1793900204091
    span = (w.window_end - w.window_start) / 3_600_000
    assert abs(span - 5.0) < 0.01, span
    print("  [OK] 窗口时间跨度解析")


def test_select_model():
    entries = [
        {"model_name": "video", "current_interval_remaining_percent": 66},
        {"model_name": "general", "current_interval_remaining_percent": 99},
    ]
    picked = _select_model(entries)
    assert picked["model_name"] == "general"
    print("  [OK] 模型条目选择优先级")


def test_full_payload_cn():
    """模拟中国区完整响应。"""
    client = MiniMaxUsageClient(api_key="sk-test", region="cn")
    payload = {
        "model_remains": [
            {
                "model_name": "general",
                "start_time": 1793882204091,
                "end_time": 1793900204091,
                "current_interval_used_percent": "19%",
                "weekly_start_time": 1793783898054,
                "weekly_end_time": 1794388698054,
                "current_weekly_used_percent": "29%",
            }
        ],
        "base_resp": {"status_code": 0, "status_msg": "success"},
    }
    snap = client._parse_payload(payload)
    assert snap.interval.used_percent == 19.0
    assert snap.weekly.used_percent == 29.0
    assert snap.ok
    print("  [OK] 完整响应解析（中国区 used_percent 形式）")


def test_full_payload_global_wrapped():
    """模拟国际版完整响应（data 包裹 + remaining_percent）。"""
    client = MiniMaxUsageClient(api_key="sk-test", region="global")
    payload = {
        "data": {
            "model_remains": [
                {
                    "model_name": "MiniMax-M2.5",
                    "end_time": 1760018000000,
                    "current_interval_total_count": 1500,
                    "current_interval_usage_count": 1245,
                    "current_interval_remaining_percent": 83,
                    "weekly_end_time": 1760604800000,
                    "current_weekly_total_count": 10000,
                    "current_weekly_usage_count": 8000,
                    "current_weekly_remaining_percent": 80,
                }
            ]
        },
        "base_resp": {"status_code": 0, "status_msg": "success"},
    }
    snap = client._parse_payload(payload)
    assert snap.interval.used_percent == 17.0, snap.interval.used_percent
    assert snap.weekly.used_percent == 20.0, snap.weekly.used_percent
    assert snap.model_name == "MiniMax-M2.5"
    print("  [OK] 完整响应解析（国际版 data 包裹 + remaining_percent）")


def test_error_code_2062():
    client = MiniMaxUsageClient(api_key="sk-test", region="cn")
    payload = {
        "base_resp": {"status_code": 2062, "status_msg": "no active token plan subscription"},
        "model_remains": [],
    }
    try:
        client._parse_payload(payload)
        raise AssertionError("应当抛出 ApiError")
    except ApiError as e:
        assert e.kind == "nosub", e.kind
        assert "无有效" in e.message
    print("  [OK] 错误码 2062（无订阅）识别为正常状态")


def test_error_code_auth():
    client = MiniMaxUsageClient(api_key="sk-test", region="cn")
    payload = {"base_resp": {"status_code": 1004, "status_msg": "login fail"}}
    try:
        client._parse_payload(payload)
        raise AssertionError("应当抛出 ApiError")
    except ApiError as e:
        assert e.kind == "auth", e.kind
        assert "API Key" in e.message, e.message
    print("  [OK] 错误码 1004（Key 无效）归类为 auth")


def test_error_code_1002_auth():
    client = MiniMaxUsageClient(api_key="sk-test", region="cn")
    payload = {"base_resp": {"status_code": 1002, "status_msg": "invalid api key"}}
    try:
        client._parse_payload(payload)
        raise AssertionError("应当抛出 ApiError")
    except ApiError as e:
        assert e.kind == "auth", e.kind
    print("  [OK] 错误码 1002 归类为 auth")


def test_reset_text():
    """重置倒计时文案：分钟级 / 小时级 / 天级。"""
    import time
    now = int(time.time() * 1000)
    cases = [
        (now + 5 * 3600_000, "5.0 小时后重置"),
        (now + 12 * 60_000, "12 分钟后重置"),
        (now + 3 * 24 * 3600_000, "3.0 天后重置"),
    ]
    for ts, expect in cases:
        w = WindowUsage("5h", "5 小时窗口", 10.0, 90.0, False, ts)
        assert w.reset_text == expect, f"{w.reset_text!r} != {expect!r}"
    # 即将重置的边界
    w = WindowUsage("5h", "5 小时窗口", 10.0, 90.0, False, now + 10_000)
    assert w.reset_text == "即将重置", w.reset_text
    # 无重置时间
    w = WindowUsage("5h", "5 小时窗口", 10.0, 90.0, False, None)
    assert w.reset_text == "", repr(w.reset_text)
    print("  [OK] 重置倒计时文案")


def main():
    print("运行 API 解析层测试")
    test_parse_percent()
    test_remaining_semantics()
    test_used_percent_field()
    test_unlimited_status()
    test_count_fallback_used_semantics()
    test_count_fallback_remaining_semantics()
    test_infer_semantics_by_cross_check()
    test_infer_semantics_cross_check_used()
    test_infer_semantics_by_monotonicity()
    test_infer_semantics_default_used()
    test_time_window()
    test_reset_text()
    test_select_model()
    test_full_payload_cn()
    test_full_payload_global_wrapped()
    test_error_code_2062()
    test_error_code_auth()
    test_error_code_1002_auth()
    print("全部通过 ✔")


if __name__ == "__main__":
    main()
