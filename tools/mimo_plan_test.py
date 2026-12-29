"""MiMo 年度额度条专项验证。

覆盖：
1. 官方 ``/v1/platform/token_plan`` 响应解析（含错误与字段降级）
2. 年度节奏判据（已用比例 vs 时间进度）与黄/绿切换
3. 基于平均速度的线性外推天数差（超出预期 / 省 / 持平 / 未消耗）
4. banner 几何（底部、左对齐灯左边/右对齐三条右缘、灯边长不变）与两态颜色
5. 悬停提示第四行、设置对话框配置项
6. Controller 三路轮次聚合 + ONAIR 纳入 MiMo 消耗
"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timezone
from decimal import Decimal

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "src"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from mmwatch.api import ApiError, UsageSnapshot, WindowUsage  # noqa: E402
from mmwatch.config import AppConfig, ConfigStore  # noqa: E402
from mmwatch.controller import Controller  # noqa: E402
from mmwatch.mimo_api import (MIMO_AHEAD_COLOR, MIMO_OK_COLOR, MimoSnapshot,  # noqa: E402
                             mimo_to_usage, parse_mimo_payload, progress_text,
                             year_progress)
from mmwatch.ui.banner import BannerWindow  # noqa: E402
from mmwatch.ui.settings_dialog import SettingsDialog  # noqa: E402

FAILED: list[str] = []


def check(cond: bool, label: str, detail: str = "") -> None:
    tag = "OK" if cond else "FAIL"
    print(f"  [{tag}] {label}" + (f"  ({detail})" if detail else ""))
    if not cond:
        FAILED.append(label)


def payload(total=365000000, used=36500000, remaining=None,
            start="2026-01-01 00:00:00", end="2027-01-01 00:00:00"):
    q = {"total_credits": total, "used_credits": used}
    if remaining is not None:
        q["remaining_credits"] = remaining
    return {"object": "token_plan", "plan_code": "pro",
            "period": {"start_at": start, "end_at": end},
            "quota": q, "auto_renew": False, "claw_enabled": False}


def at(day_offset: float) -> datetime:
    """以 UTC 2026-01-01 为年度起点的时间点。"""
    from datetime import timedelta
    return datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=day_offset)


def render(win) -> QImage:
    img = QImage(win.width(), win.height(), QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    win.render(p, QPoint(0, 0))
    p.end()
    return img


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    print("MiMo 年度额度条测试")

    # ================= 1. 响应解析 =================
    print("\n=== 官方响应解析 ===")
    info = parse_mimo_payload(payload())
    check(info.plan_code == "pro", "解析 plan_code")
    check(info.start_at is not None and info.start_at.year == 2026,
          "解析 UTC 周期起点", str(info.start_at))
    check(info.total_credits == Decimal(365000000)
          and info.used_credits == Decimal(36500000),
          "Credits 用 Decimal 无损解析")
    check(info.remaining_credits == Decimal(328500000),
          "缺 remaining_credits 时由总额度-已用补齐",
          str(info.remaining_credits))
    check(info.has_period and info.has_quota, "周期与额度可用")

    str_info = parse_mimo_payload({
        "quota": {"total_credits": "10000000", "used_credits": "1500000",
                  "remaining_credits": "8500000"},
        "period": {"start_at": "2026-09-21 23:59:59",
                   "end_at": "2027-09-21 23:59:59"},
    })
    check(str_info.total_credits == Decimal("10000000"),
          "字符串金额也能解析")
    check(str_info.start_at is not None and str_info.start_at.tzinfo is not None,
          "UTC 时间带时区信息")

    try:
        parse_mimo_payload({"error": {"message": "invalid api key",
                                      "type": "authentication_error"}})
        check(False, "错误响应抛出 ApiError")
    except ApiError as e:
        check(e.kind == "auth", "鉴权错误归类为 auth", e.kind)
    try:
        parse_mimo_payload({"quota": {}})
        check(False, "缺字段时抛出 ApiError")
    except ApiError as e:
        check(e.kind == "parse", "结构异常归类为 parse", e.kind)

    # ================= 2. 年度节奏判据 =================
    print("\n=== 年度节奏：已用比例 vs 时间进度 ===")
    # 年度 365 天，now = 第 100 天，时间进度 = 100/365 ≈ 0.27397
    green = year_progress(parse_mimo_payload(payload(used=36500000)), at(100))
    check(abs(green.total_days - 365.0) < 1e-6,
          "年度总天数按 period 计算", f"{green.total_days:.2f}")
    check(abs(green.elapsed_days - 100.0) < 1e-6,
          "已过天数按 UTC 计算", f"{green.elapsed_days:.2f}")
    check(green.used_ratio == Decimal("0.1"), "已用比例 = used/total",
          str(green.used_ratio))
    check(green.ahead is False, "10% 已用 < 27.4% 时间进度 -> 绿")
    check(green.used_ratio < green.expected_ratio, "绿：已用 < 预期")

    yellow = year_progress(parse_mimo_payload(payload(used=182500000)), at(100))
    check(yellow.ahead is True, "50% 已用 > 27.4% 时间进度 -> 黄")
    check(yellow.used_ratio > yellow.expected_ratio, "黄：已用 > 预期")

    exact_used = int(Decimal(365000000) * Decimal(100) / Decimal(365))
    equal = year_progress(parse_mimo_payload(payload(used=exact_used)), at(100))
    check(equal.ahead is False, "恰好相等不算超前（严格大于才黄）")

    leap = year_progress(parse_mimo_payload(payload(
        start="2024-01-01 00:00:00", end="2025-01-01 00:00:00")),
        datetime(2024, 6, 1, tzinfo=timezone.utc))
    check(365 < leap.total_days < 367 and abs(leap.total_days - 366) < 0.01,
          "闰年按实际秒数算 366 天，不写死 365",
          f"{leap.total_days:.2f}")

    # ================= 3. 线性速度口径的进度天数差 =================
    print("\n=== 实际平均速度 vs 年度匀速预算 ===")
    # 绿例：已用 10% -> 相当于匀速用到第 36.5 天，落后 63.5 天
    check(abs(green.lead_days + 63.5) < 0.01,
          "省下的天数 = 已过天数 - 已用比例×年度天数",
          f"{green.lead_days:.2f}")
    check(progress_text(green) == "省 63.5 天", "提示文本：省 N 天",
          progress_text(green))
    # 黄例：已用 50% -> 相当于第 182.5 天，超前 82.5 天
    check(abs(yellow.lead_days - 82.5) < 0.01,
          "超前天数 = 已用比例×年度天数 - 已过天数",
          f"{yellow.lead_days:.2f}")
    check(progress_text(yellow) == "超出预期 82.5 天",
          "提示文本：超出预期 N 天", progress_text(yellow))
    check(abs(equal.lead_days) < 0.01, "持平用例进度差接近 0",
          f"{equal.lead_days:.4f}")
    check(progress_text(equal) == "与预期持平", "提示文本：与预期持平",
          progress_text(equal))
    zero = year_progress(parse_mimo_payload(payload(used=0)), at(100))
    check(progress_text(zero) == "省 100.0 天",
          "尚未消耗时进度落后全部已过天数", progress_text(zero))
    check(abs(float(green.speed_per_day / green.budget_per_day - 1)
              * green.elapsed_days - green.lead_days) < 0.01,
          "速度比×已过天数 与进度天数差一致")

    # ---- 回归：低用量时不得出现「倒数放大」的几百天假数值 ----
    # 用户实机数据 448,280,516 / 49,200,000,000 ≈ 0.911%，年度第 0.784 天。
    # 旧口径 remaining/speed - days_left 会算成「超出预期 279 天」，
    # 正确的线性口径应为「超出预期 2.5 天」。
    real = year_progress(parse_mimo_payload(payload(
        total=49_200_000_000, used=448_280_516)), at(0.784))
    check(real is not None and 2.0 < real.lead_days < 3.0,
          "低用量时天数差仅 2~3 天，不被倒数放大",
          f"{real.lead_days:.2f}" if real else "None")
    check(real is not None and progress_text(real) == "超出预期 2.5 天",
          "真实数据提示文本正确",
          progress_text(real) if real else "None")
    check(real is not None and real.ahead is True and real.lead_days > 0,
          "天数差符号与黄灯判据严格一致")

    u = mimo_to_usage(green_info := parse_mimo_payload(payload(used=36500000)),
                      green)
    check(abs(u.remaining_percent - 90.0) < 1e-9,
          "进度条仍按「满格=剩余100%」", str(u.remaining_percent))
    check(u.detail == "省 63.5 天", "detail 承载天数差文本", str(u.detail))
    check(u.consumed == Decimal(36500000) and u.consumed_unit == "credits",
          "消耗量信号供 ONAIR 使用", str(u.consumed))
    check(u.reset_at is not None, "年度结束时间可作为重置时间")

    # ================= 4. banner 几何与颜色 =================
    print("\n=== banner 几何与黄绿两色 ===")
    cfg = AppConfig()
    win = BannerWindow(cfg)
    r = win._mimo_rect
    check(r is not None, "默认显示底部年度条")
    lx, ly, ls, _ = win._lamp_rect
    expected_w = ls + win._lamp_gap + win._bar_w
    check(r[2] == expected_w,
          "年度条长度 = 灯宽 + 灯间距 + 单条宽度",
          f"{r[2]} vs {expected_w}")
    check(r[1] > ly + ls, "年度条位于 ONAIR 灯与三条的下方",
          f"y={r[1]}, 灯底={ly+ls}")
    check(ls == win._visual_h, "灯边长仍等于上方三条的视觉总高度",
          f"{ls} vs {win._visual_h}")
    check(r[0] == lx, "年度条左端与灯左对齐")
    bars_right = win._bar_rects["weekly"][0] + win._bar_rects["weekly"][2]
    check(r[0] + r[2] == bars_right,
          "年度条右端与上方三条右缘对齐",
          f"{r[0]+r[2]} vs {bars_right}")
    check(r[2] < 3 * win._bar_w, "不再拉长到三条宽度之和",
          f"{r[2]} vs {3*win._bar_w}")
    check(win.width() == (win._hit_pad * 2 + win._margin * 2
                          + ls + win._lamp_gap + win._bar_w),
          "年度条不撑宽窗口（窗口宽仍等于上方区域）", str(win.width()))

    win.update_mimo(u, green.ahead)
    img = render(win)
    px = img.pixelColor(r[0] + r[2] - 5, r[1] + win._bar_h // 2)
    got = f"#{px.red():02x}{px.green():02x}{px.blue():02x}"
    check(got.lower() == MIMO_OK_COLOR.lower(),
          "节奏健康时年度条为绿色", got)
    win.update_mimo(mimo_to_usage(green_info, yellow), yellow.ahead)
    img = render(win)
    px = img.pixelColor(r[0] + r[2] - 5, r[1] + win._bar_h // 2)
    got = f"#{px.red():02x}{px.green():02x}{px.blue():02x}"
    check(got.lower() == MIMO_AHEAD_COLOR.lower(),
          "超前消耗时年度条为黄色", got)
    check("MIMO:" in win.toolTip() and "超出预期 82.5 天" in win.toolTip(),
          "hover 第四行显示 MiMo 与天数差", win.toolTip().splitlines()[-1])

    hidden = BannerWindow(AppConfig.from_dict({"show_mimo_bar": False}))
    check(hidden._mimo_rect is None and hidden.height() < win.height(),
          "关闭年度条后窗口变矮")
    check("MIMO:" not in hidden.toolTip(), "关闭后提示不含 MiMo 行")

    narrower = BannerWindow(AppConfig.from_dict({"bar_width": 90}))
    nr = narrower._mimo_rect
    check(nr[2] == narrower._lamp_size + narrower._lamp_gap + narrower._bar_w
          and nr[0] + nr[2] == (narrower._bar_rects["weekly"][0]
                                + narrower._bar_rects["weekly"][2]),
          "改变条宽后仍两端对齐（长度不依赖倍数配置）", str(nr))
    check(not hasattr(AppConfig(), "mimo_bar_span"),
          "配置模型已移除长度倍数项")

    # ================= 5. 设置对话框 =================
    print("\n=== 设置配置项 ===")
    tmp = tempfile.mkdtemp(prefix="mmwatch_mimo_")
    store = ConfigStore(os.path.join(tmp, "config.json"))
    dlg = SettingsDialog(store.cfg, store)
    dlg.ed_mimo_key.setText("tp-test-key")
    dlg.cb_mimo_cluster.setCurrentIndex(1)
    dlg.ck_mimo.setChecked(False)
    vals = dlg.collect_values()
    check(vals["mimo_api_key"] == "tp-test-key", "收集 MiMo API Key")
    check(vals["mimo_cluster"] == "sgp", "收集集群", vals["mimo_cluster"])
    check(vals["show_mimo_bar"] is False, "收集显隐开关")
    check("mimo_bar_span" not in vals, "不再收集长度倍数")
    dlg._on_apply()
    check(store.cfg.mimo_api_key == "tp-test-key"
          and store.cfg.mimo_cluster == "sgp"
          and "mimo_bar_span" not in store._data,
          "Apply 后写入配置且不残留长度倍数")
    dlg.load_from_config()
    check(dlg.ed_mimo_key.text() == "tp-test-key"
          and dlg.cb_mimo_cluster.currentData() == "sgp",
          "重新载入配置回填控件")

    # ================= 6. Controller 三路聚合 =================
    print("\n=== Controller 三路轮次与 ONAIR ===")
    store2 = ConfigStore(os.path.join(tmp, "config2.json"))
    ctrl = Controller(app, store2)
    ctrl.refresh = lambda: None
    w = ctrl.banners.window
    mm = UsageSnapshot(
        interval=WindowUsage("5h", "5 小时窗口", 19.0, 81.0, False, None),
        weekly=WindowUsage("7d", "每周窗口", 29.0, 71.0, False, None))

    def finish(rid, mo_info):
        ctrl._round_id = rid
        ctrl._round = {"minimax": None, "deepseek": None, "mimo": None,
                       "mm_done": False, "ds_done": False, "mimo_done": False}
        ctrl._on_mm_result(mm, rid)
        ctrl._on_ds_result(None, rid, "未配置 DeepSeek Key", "auth")
        ctrl._on_mimo_result(MimoSnapshot(info=mo_info), rid)

    finish(1, parse_mimo_payload(payload(used=36500000)))
    check(w._onair is False, "首轮不亮")
    check(ctrl._prev_consumed.get("mimo") == (Decimal(36500000), "credits"),
          "MiMo 已用积分进入消耗量基准")
    check("MIMO: 90%" in w.toolTip(), "MiMo 已进入悬停提示",
          w.toolTip().splitlines()[-1])
    finish(2, parse_mimo_payload(payload(used=36500001)))
    check(w._onair is True, "MiMo 增加 1 Credit 也点亮 ONAIR")
    finish(3, parse_mimo_payload(payload(used=36500001)))
    check(w._onair is False, "无新增消耗后熄灭")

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
