"""小米 MiMo Token Plan 年度额度客户端。

官方接口（2026-11-03「账务查询 OpenAPI」上线）::

    GET https://token-plan-cn.xiaomimimo.com/v1/platform/token_plan
    Authorization: Bearer $MIMO_API_KEY     # 或 api-key: $MIMO_API_KEY

返回（节选）::

    {
      "object": "token_plan", "plan_code": "pro",
      "period": {"start_at": "2026-09-21 23:59:59",
                 "end_at": "2027-09-21 23:59:59"},   # UTC
      "quota": {"total_credits": 10000000,
                "used_credits": 1500000,
                "remaining_credits": 8500000},
      "auto_renew": false, "claw_enabled": false
    }

口径说明：

1. 字段是 **Credits（积分）**，不是原始 token 数；语言模型按 token 折算
   扣除 Credits，因此 ``used_credits / total_credits`` 就是「年度额度消耗比例」，
   与按 token 计的比例同源，可用来做年度进度比较。
2. 年包的 ``period`` 是一整年；本模块不假定固定 365 天，直接用
   ``start_at`` / ``end_at`` 算年度总天数，兼容闰年与具体订阅时刻。
3. 集群与购买时一致：cn / sgp / ams，对应不同域名。
4. 只调用**只读余量接口**，不产生任何推理/计费调用。

年度节奏判据（用户定义）::

    已用比例 > 已过天数 / 年度总天数  -> 黄（超前消耗）
    否则                              -> 绿（节奏健康）

天数差估算走「实际平均速度 vs 年度匀速预算」的线性口径::

    预算速度 = total_credits / 年度总天数       # 匀速用完一年的每天额度
    实际速度 = used_credits / 已过天数
    进度天数差 = (实际速度 / 预算速度 - 1) × 已过天数
               = 已用比例 × 年度总天数 - 已过天数

即「当前用量相当于匀速用到年度第几天」减去「实际已过天数」：
正数为「超出预期 N 天」、负数为「省 N 天」，与黄绿判据严格同号。

注意不能用「剩余额度还能撑多少天 − 距年底天数」：该式等于
``已过天数/已用比例 − 年度总天数``，与已用比例成**倒数**关系，
额度只用了 1% 时会放大出几百天的假数值。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

import requests

from .api import ApiError, WindowUsage

#: 集群 -> Token Plan 网关域名
CLUSTERS = {
    "cn": "https://token-plan-cn.xiaomimimo.com",
    "sgp": "https://token-plan-sgp.xiaomimimo.com",
    "ams": "https://token-plan-ams.xiaomimimo.com",
}
CLUSTER_LABELS = {
    "cn": "中国集群（token-plan-cn）",
    "sgp": "新加坡集群（token-plan-sgp）",
    "ams": "欧洲集群（token-plan-ams）",
}
MIMO_PATH = "/v1/platform/token_plan"

#: 年度条状态色
MIMO_OK_COLOR = "#30A46C"     # 绿：消耗比例未超过时间进度
MIMO_AHEAD_COLOR = "#F5A524"  # 黄：超前消耗

_SECONDS_PER_DAY = 86400.0


@dataclass
class MimoPlanInfo:
    """一次套餐余量查询的解析结果。"""

    plan_code: str = ""
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    total_credits: Decimal = Decimal(0)
    used_credits: Decimal = Decimal(0)
    remaining_credits: Decimal = Decimal(0)
    auto_renew: bool = False
    claw_enabled: bool = False
    fetched_at: float = 0.0

    @property
    def has_period(self) -> bool:
        return self.start_at is not None and self.end_at is not None \
            and self.end_at > self.start_at

    @property
    def has_quota(self) -> bool:
        return self.total_credits > 0


@dataclass
class MimoSnapshot:
    info: Optional[MimoPlanInfo] = None
    error: Optional[str] = None
    error_kind: str = ""

    @property
    def ok(self) -> bool:
        return self.error is None and self.info is not None


@dataclass
class YearProgress:
    """年度节奏评估结果。

    ``lead_days`` 是提示面板显示的**进度天数差**：当前已用量按年度匀速
    预算折算相当于年度第几天，减去实际已过天数。正值 = 超前（超出预期），
    负值 = 落后（省），与 ``ahead`` 严格同号。
    ``speed_per_day`` / ``budget_per_day`` 分别是实际平均速度与年度匀速
    预算（Credits/天），两者之比减 1 再乘已过天数即 ``lead_days``。
    """

    elapsed_days: float
    total_days: float
    used_ratio: Decimal
    expected_ratio: Decimal
    ahead: bool
    lead_days: float
    speed_per_day: Decimal
    budget_per_day: Decimal


# ---------------- 解析工具 ----------------

def _to_decimal(value: Any) -> Optional[Decimal]:
    """宽松解析整数/字符串金额，全程 Decimal 不丢精度。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, str):
        s = value.strip().replace(",", "")
        if not s:
            return None
        try:
            return Decimal(s)
        except InvalidOperation:
            return None
    return None


def _parse_utc(value: Any) -> Optional[datetime]:
    """解析 ``YYYY-MM-DD HH:mm:ss``（UTC），兼容 ISO 8601 带时区写法。"""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_mimo_payload(payload: Any) -> MimoPlanInfo:
    """解析套餐余量响应；结构异常时抛 ``ApiError(kind="parse")``。"""
    if not isinstance(payload, dict):
        raise ApiError("MiMo 响应结构异常", kind="parse")

    err = payload.get("error")
    if isinstance(err, dict):
        msg = str(err.get("message") or "接口返回错误")
        etype = str(err.get("type") or err.get("code") or "").lower()
        kind = "auth" if ("auth" in etype or "invalid" in etype
                         or "key" in etype or "401" in etype) else "business"
        raise ApiError(msg, kind=kind)
    if isinstance(payload.get("message"), str) and payload.get("code") not in (None, 0):
        raise ApiError(str(payload["message"]), kind="business")

    quota = payload.get("quota")
    if quota is None:
        quota = payload.get("quota_info")
    if not isinstance(quota, dict):
        raise ApiError("MiMo 响应中没有 quota 数据", kind="parse")

    total = _to_decimal(quota.get("total_credits"))
    used = _to_decimal(quota.get("used_credits"))
    if total is None or used is None or total <= 0:
        raise ApiError("MiMo 额度字段无法解析", kind="parse")
    remaining = _to_decimal(quota.get("remaining_credits"))
    if remaining is None:
        remaining = max(Decimal(0), total - used)
    remaining = max(Decimal(0), remaining)

    period = payload.get("period") if isinstance(payload.get("period"), dict) else {}
    return MimoPlanInfo(
        plan_code=str(payload.get("plan_code") or ""),
        start_at=_parse_utc(period.get("start_at")),
        end_at=_parse_utc(period.get("end_at")),
        total_credits=total,
        used_credits=max(Decimal(0), used),
        remaining_credits=remaining,
        auto_renew=bool(payload.get("auto_renew")),
        claw_enabled=bool(payload.get("claw_enabled")),
        fetched_at=time.time(),
    )


def year_progress(info: MimoPlanInfo,
                  now: Optional[datetime] = None) -> Optional[YearProgress]:
    """计算年度节奏；缺周期或总额度时返回 None。"""
    if not info.has_period or not info.has_quota:
        return None
    assert info.start_at is not None and info.end_at is not None
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    total_days = (info.end_at - info.start_at).total_seconds() / _SECONDS_PER_DAY
    if total_days <= 0:
        return None
    elapsed = (now - info.start_at).total_seconds() / _SECONDS_PER_DAY
    elapsed_days = max(0.0, min(total_days, elapsed))

    used_ratio = min(Decimal(1), max(Decimal(0),
                                    info.used_credits / info.total_credits))
    expected_ratio = Decimal(str(max(0.0, min(1.0, elapsed_days / total_days))))
    # 两边用同一 float 口径比较：期望比例由 float 天数除法派生，若直接拿
    # 高精度 Decimal 的 used_ratio 与它比，边界上会因 ~1e-16 的截断误差
    # 把「恰好持平」误判成超前。
    ahead = float(used_ratio) > elapsed_days / total_days

    # 年度匀速预算与实际平均速度（Credits/天）
    budget_per_day = info.total_credits / Decimal(str(total_days))
    speed = (info.used_credits / Decimal(str(elapsed_days))
             if elapsed_days > 0 else Decimal(0))

    # 进度天数差 = (实际速度/预算速度 - 1) × 已过天数
    #            = 已用比例 × 年度总天数 - 已过天数
    # 后一种写法与 used_ratio 同源、无除法放大，且和 ahead 的判据严格同号：
    #   lead_days > 0  <=>  used_ratio > elapsed/total_days  <=>  黄
    lead_days = float(used_ratio) * total_days - elapsed_days

    return YearProgress(
        elapsed_days=elapsed_days,
        total_days=total_days,
        used_ratio=used_ratio,
        expected_ratio=expected_ratio,
        ahead=ahead,
        lead_days=lead_days,
        speed_per_day=speed,
        budget_per_day=budget_per_day,
    )


def progress_text(prog: Optional[YearProgress]) -> str:
    """提示面板尾部的天数差文本。

    ``lead_days > 0`` -> 「超出预期 N 天」（消耗进度超前 N 天）；
    ``lead_days < 0`` -> 「省 N 天」（进度落后 N 天，相当于省下 N 天用量）。
    保留一位小数；±0.05 天（约 1.2 小时）内视作持平。
    """
    if prog is None:
        return "--"
    days = prog.lead_days
    if days > 0.05:
        return f"超出预期 {days:.1f} 天"
    if days < -0.05:
        return f"省 {abs(days):.1f} 天"
    return "与预期持平"


def mimo_to_usage(info: MimoPlanInfo,
                  prog: Optional[YearProgress] = None) -> WindowUsage:
    """换算成进度条用的 :class:`WindowUsage`。

    与其余三条保持一致的语义：**满格 = 剩余 100%**，消耗时从右向左变短。
    ``detail`` 承载年度节奏的天数差文本，供悬停提示第二列显示。
    """
    rem_ratio = min(Decimal(1), max(Decimal(0),
                    info.remaining_credits / info.total_credits))
    rem = float(rem_ratio * Decimal(100))
    return WindowUsage(
        label="mimo",
        title="MiMo 年度额度",
        used_percent=100.0 - rem,
        remaining_percent=rem,
        unlimited=False,
        reset_at=(int(info.end_at.timestamp() * 1000)
                  if info.end_at is not None else None),
        detail=progress_text(prog),
        consumed=info.used_credits,
        consumed_unit="credits",
    )


# ---------------- 客户端 ----------------

class MimoPlanClient:
    """Token Plan 套餐余量查询客户端。"""

    def __init__(self, api_key: str = "", cluster: str = "cn",
                 timeout: int = 15, url: str = "") -> None:
        self.api_key = (api_key or "").strip()
        self.cluster = cluster if cluster in CLUSTERS else "cn"
        self.timeout = max(3, int(timeout or 15))
        self.url = url or (CLUSTERS[self.cluster] + MIMO_PATH)
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {self.api_key}",
            "api-key": self.api_key,
            "Accept": "application/json",
            "User-Agent": "MiniMaxTokenWatch/1.0",
        })

    def fetch(self) -> MimoSnapshot:
        if not self.api_key:
            raise ApiError("未配置 MiMo API Key", kind="auth")
        try:
            resp = self._session.get(self.url, timeout=self.timeout)
        except requests.Timeout:
            raise ApiError("MiMo 额度查询超时", kind="network")
        except requests.RequestException as e:
            raise ApiError(f"MiMo 网络错误：{e}", kind="network")

        if resp.status_code in (401, 403):
            raise ApiError("MiMo API Key 无效或不是 Token Plan 专属 Key", kind="auth")
        if resp.status_code == 429:
            raise ApiError("MiMo 请求过于频繁（HTTP 429）", kind="network")
        if resp.status_code >= 500:
            raise ApiError(f"MiMo 服务端异常（HTTP {resp.status_code}）", kind="network")
        if resp.status_code >= 400:
            raise ApiError(f"MiMo 请求失败（HTTP {resp.status_code}）", kind="business")

        try:
            payload = resp.json()
        except (ValueError, json.JSONDecodeError):
            raise ApiError("MiMo 响应不是合法 JSON", kind="parse")
        return MimoSnapshot(info=parse_mimo_payload(payload))

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass
