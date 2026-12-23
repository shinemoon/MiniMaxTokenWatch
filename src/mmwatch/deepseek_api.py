"""DeepSeek 账户余额查询客户端。

官方文档：https://api-docs.deepseek.com/zh-cn/api/get-user-balance

接口 ``GET https://api.deepseek.com/user/balance`` 返回：

    {
      "is_available": true,
      "balance_infos": [
        {"currency": "CNY", "total_balance": "110.00",
         "granted_balance": "10.00", "topped_up_balance": "100.00"}
      ]
    }

设计要点：

1. ``total_balance`` **已包含**赠金与充值余额，不能再把 granted/topped_up
   相加，否则会重复计算（社区实现里常见的错误）。
2. 金额是**字符串**（避免浮点误差），需宽松解析，容忍 ``"110.00"``、
   ``110``、``"1,234.50"`` 等形态。
3. 本工具的进度条语义是「满格 = 额度充足」。
   ``full_balance``（默认 200 元）为满格基准：
   ``remaining_percent = clamp(balance / full_balance × 100, 0, 100)``。
   余额 ≥ 200 元即 100%，消耗时条从右向左变短，与 MiniMax 两条一致。
4. 优先取 CNY 条目；账户只返回 USD 时退而取第一条，并在提示文本中
   用对应货币符号标注，避免把美元数值误标成人民币。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

import requests

from .api import ApiError, WindowUsage

DEEPSEEK_BALANCE_URL = "https://api.deepseek.com/user/balance"

#: 满格基准：余额达到该金额（含）即为 100%
DEFAULT_FULL_BALANCE = 200.0

#: 币种 -> 提示文本前缀
CURRENCY_SYMBOLS = {"CNY": "¥", "USD": "$"}


@dataclass
class BalanceInfo:
    """一次余额查询的解析结果。"""

    balance: Optional[float] = None
    currency: str = "CNY"
    is_available: Optional[bool] = None
    fetched_at: float = 0.0

    @property
    def has_balance(self) -> bool:
        return self.balance is not None

    @property
    def symbol(self) -> str:
        return CURRENCY_SYMBOLS.get(self.currency, "")

    def detail_text(self) -> str:
        """提示面板第二列显示的金额文本，形如 ``¥110``。"""
        if self.balance is None:
            return "--"
        symbol = self.symbol
        value = f"{self.balance:.0f}" if self.balance >= 10 \
            else f"{self.balance:.2f}".rstrip("0").rstrip(".")
        return f"{symbol}{value}{'' if symbol else ' ' + self.currency}"


@dataclass
class DeepSeekSnapshot:
    """一次余额查询的完整结果。"""

    info: BalanceInfo
    usage: Optional[WindowUsage] = None
    error: Optional[str] = None
    error_kind: str = ""

    @property
    def ok(self) -> bool:
        return self.error is None


# ---------------- 解析工具 ----------------

def _to_float(value: Any) -> Optional[float]:
    """宽松地把金额字段转成 float。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        s = value.strip().replace(",", "").rstrip("%").strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _pick_currency_entry(infos: Any) -> Dict[str, Any]:
    """从 balance_infos 中挑一个条目：优先 CNY，否则第一个有效条目。"""
    if not isinstance(infos, list):
        return {}
    rows = [x for x in infos if isinstance(x, dict)]
    for row in rows:
        if str(row.get("currency") or "").upper() == "CNY":
            return row
    return rows[0] if rows else {}


def parse_balance_payload(payload: Any) -> BalanceInfo:
    """解析余额响应，返回 :class:`BalanceInfo`。

    这是纯函数，便于在不联网的情况下做单元测试。
    结构异常时抛出 ``ApiError(kind="parse")``。
    """
    if not isinstance(payload, dict):
        raise ApiError("响应结构异常", kind="parse")

    # DeepSeek 的错误响应形如 {"error": {"message": ..., "type": ...}}
    err = payload.get("error")
    if isinstance(err, dict):
        msg = str(err.get("message") or "接口返回错误")
        etype = str(err.get("type") or "").lower()
        kind = "auth" if "authentication" in etype or "invalid" in etype \
            else "business"
        raise ApiError(msg, kind=kind)

    infos = payload.get("balance_infos")
    if infos is None:
        infos = payload.get("balanceInfos")
    row = _pick_currency_entry(infos)
    if not row:
        raise ApiError("响应中没有 balance_infos 数据", kind="parse")

    balance = _to_float(row.get("total_balance"))
    if balance is None:
        # 极少数情况下只给了两个分项，此时相加是可接受的降级
        granted = _to_float(row.get("granted_balance"))
        topped = _to_float(row.get("topped_up_balance"))
        if granted is not None or topped is not None:
            balance = (granted or 0.0) + (topped or 0.0)
    if balance is None:
        raise ApiError("无法解析余额金额", kind="parse")

    available = payload.get("is_available")
    if not isinstance(available, bool):
        available = None

    return BalanceInfo(
        balance=max(0.0, balance),
        currency=str(row.get("currency") or "CNY").upper(),
        is_available=available,
        fetched_at=time.time(),
    )


def balance_to_usage(info: BalanceInfo,
                     full_balance: float = DEFAULT_FULL_BALANCE) -> WindowUsage:
    """把余额换算成进度条用的 :class:`WindowUsage`。

    余额没有「窗口重置时间」，因此 ``reset_at=None``；
    提示面板的附加列改用 ``detail`` 字段展示金额。
    """
    base = max(1.0, float(full_balance or DEFAULT_FULL_BALANCE))
    balance = info.balance or 0.0
    rem = max(0.0, min(100.0, balance / base * 100.0))
    return WindowUsage(
        label="ds",
        title="DeepSeek 余额",
        used_percent=round(100.0 - rem, 1),
        remaining_percent=round(rem, 1),
        unlimited=False,
        reset_at=None,
        detail=info.detail_text(),
    )


# ---------------- 客户端 ----------------

class DeepSeekBalanceClient:
    """DeepSeek 余额查询客户端。"""

    def __init__(self, api_key: str = "", timeout: int = 15,
                 full_balance: float = DEFAULT_FULL_BALANCE,
                 url: str = DEEPSEEK_BALANCE_URL) -> None:
        self.api_key = (api_key or "").strip()
        self.timeout = max(3, int(timeout or 15))
        self.full_balance = max(1.0, float(full_balance or DEFAULT_FULL_BALANCE))
        self.url = url
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "User-Agent": "MiniMaxTokenWatch/1.0",
        })

    def fetch(self) -> DeepSeekSnapshot:
        if not self.api_key:
            raise ApiError("未配置 DeepSeek API Key", kind="auth")
        try:
            resp = self._session.get(self.url, timeout=self.timeout)
        except requests.Timeout:
            raise ApiError("DeepSeek 余额查询超时", kind="network")
        except requests.RequestException as e:
            raise ApiError(f"DeepSeek 网络错误：{e}", kind="network")

        if resp.status_code in (401, 403):
            raise ApiError("DeepSeek API Key 无效或无权访问", kind="auth")
        if resp.status_code == 429:
            raise ApiError("DeepSeek 请求过于频繁（HTTP 429）", kind="network")
        if resp.status_code >= 500:
            raise ApiError(f"DeepSeek 服务端异常（HTTP {resp.status_code}）",
                           kind="network")
        if resp.status_code >= 400:
            raise ApiError(f"DeepSeek 请求失败（HTTP {resp.status_code}）",
                           kind="business")

        try:
            payload = resp.json()
        except (ValueError, json.JSONDecodeError):
            raise ApiError("DeepSeek 响应不是合法 JSON", kind="parse")

        info = parse_balance_payload(payload)
        return DeepSeekSnapshot(info=info,
                                usage=balance_to_usage(info, self.full_balance))

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass
