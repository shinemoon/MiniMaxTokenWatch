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
2. 金额是**字符串**（避免浮点误差），且接口可能给到小数点后两位甚至更多位，
   例如 ``"110.00"`` / ``"109.876543"``。因此用 ``Decimal`` **原样**解析，
   同时把清洗后的原始数字文本存进 ``BalanceInfo.balance_raw`` ——
   不做任何 float 转换、四舍五入或小数位截断。这份精确值既用于提示展示，
   也是 ONAIR 消耗判定的唯一依据。
   宽松解析容忍 ``"110.00"``、``110``、``"1,234.50"`` 等形态。
3. 本工具的进度条语义是「满格 = 额度充足」。
   ``full_balance``（默认 200 元）为满格基准：
   ``remaining_percent = clamp(balance / full_balance × 100, 0, 100)``。
   换算同样走 ``Decimal``，不再量化到 0.1% —— 否则 200 元基准下
   小于 0.2 元的消耗在百分比里会完全消失。
4. 优先取 CNY 条目；账户只返回 USD 时退而取第一条，并在提示文本中
   用对应货币符号标注，避免把美元数值误标成人民币。
5. **官方没有 token 用量查询 API**：``/user/balance`` 是唯一公开的账户
   端点，不含任何 token 数/请求数/时间维度字段；token 明细只存在于网页
   控制台的私有 ``/api/v0/usage/*``（需网页登录态 userToken，不是 API Key）。
   因此 ONAIR 判定用 ``满格基准 - 原样余额`` 作为该条的「已消耗金额」，
   与原样余额的下降严格等价，且能保留到接口给出的任意小数位。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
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
    """一次余额查询的解析结果。

    ``balance_dec`` 是**精确值**（判定与换算的权威依据），
    ``balance_raw`` 是接口返回的**原始数字文本**（展示时一个小数位都不丢）。
    ``balance`` 只是由前者派生的 float，供旧代码与渲染层取用。
    """

    balance: Optional[float] = None
    currency: str = "CNY"
    is_available: Optional[bool] = None
    fetched_at: float = 0.0
    balance_raw: Optional[str] = None
    balance_dec: Optional[Decimal] = None

    def __post_init__(self) -> None:
        # 允许测试/内部代码只给 balance=110.0 构造对象
        if self.balance_dec is None and self.balance is not None:
            self.balance_dec = Decimal(str(self.balance))
        if self.balance is None and self.balance_dec is not None:
            self.balance = float(self.balance_dec)

    @property
    def has_balance(self) -> bool:
        return self.balance_dec is not None or self.balance is not None

    @property
    def exact_balance(self) -> Optional[Decimal]:
        """用于跨轮次精确比较的余额值。"""
        if self.balance_dec is not None:
            return self.balance_dec
        return None if self.balance is None else Decimal(str(self.balance))

    @property
    def symbol(self) -> str:
        return CURRENCY_SYMBOLS.get(self.currency, "")

    def detail_text(self) -> str:
        """提示面板第二列显示的金额文本，**原样**保留接口精度。

        例：``"110.00"`` -> ``¥110.00``，``"109.876543"`` -> ``¥109.876543``。
        仅在值是内部构造/降级算出（没有原文）时才用紧凑格式。
        """
        exact = self.exact_balance
        if exact is None:
            return "--"
        value = self.balance_raw or _compact_decimal(exact)
        symbol = self.symbol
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

def _compact_decimal(d: Decimal) -> str:
    """内部构造/降级值的紧凑展示（无接口原文时使用）。"""
    s = format(d, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _parse_amount(value: Any) -> tuple[Optional[Decimal], Optional[str]]:
    """宽松解析金额，返回 ``(精确值, 原始数字文本)``。

    用 ``Decimal`` 而非 ``float``：接口给到小数点后两位甚至更多位时，
    float 转换会引入二进制误差并丢失原始小数位形态。
    ``"1,234.50"`` 只去千分位逗号，其余字符原样保留。
    """
    if value is None or isinstance(value, bool):
        return None, None
    if isinstance(value, (int, float)):
        s = str(value)
    elif isinstance(value, str):
        s = value.strip().replace(",", "").rstrip("%").strip()
    else:
        return None, None
    if not s:
        return None, None
    try:
        return Decimal(s), s
    except InvalidOperation:
        return None, None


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

    balance, raw_text = _parse_amount(row.get("total_balance"))
    if balance is None:
        # 极少数情况下只给了两个分项，此时相加是可接受的降级；
        # 该值是算出来的、并非接口原文，因此不写入 balance_raw。
        granted, _ = _parse_amount(row.get("granted_balance"))
        topped, _ = _parse_amount(row.get("topped_up_balance"))
        if granted is not None or topped is not None:
            balance = (granted or Decimal(0)) + (topped or Decimal(0))
            raw_text = None
    if balance is None:
        raise ApiError("无法解析余额金额", kind="parse")
    balance = max(Decimal(0), balance)

    available = payload.get("is_available")
    if not isinstance(available, bool):
        available = None

    return BalanceInfo(
        balance=float(balance),
        balance_dec=balance,
        balance_raw=raw_text,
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
    try:
        base = Decimal(str(full_balance))
    except (InvalidOperation, ValueError, TypeError):
        base = Decimal(str(DEFAULT_FULL_BALANCE))
    if base <= 0:
        base = Decimal(str(DEFAULT_FULL_BALANCE))
    balance = info.exact_balance or Decimal(0)
    # 全程 Decimal，不做 round —— 200 元基准下 0.001 元的消耗
    # 也应在百分比里留下可辨识的差异。
    rem = max(Decimal(0), min(Decimal(100), balance / base * Decimal(100)))
    rem_f = float(rem)
    return WindowUsage(
        label="ds",
        title="DeepSeek 余额",
        used_percent=100.0 - rem_f,
        remaining_percent=rem_f,
        unlimited=False,
        reset_at=None,
        detail=info.detail_text(),
    )


def balance_to_consumed(info: BalanceInfo,
                         full_balance: float = DEFAULT_FULL_BALANCE) -> Optional[Decimal]:
    """该条的「已消耗金额」= 满格基准 - 原样余额，用于 ONAIR 判定。

    与 ``cur_balance < prev_balance`` 完全等价（基准是配置常量，跨轮固定），
    但把三条统一成「消耗量增加」这一种判据。全程 ``Decimal``，
    因此 0.001 元甚至小数点后更多位的消耗都能检出。
    """
    exact = info.exact_balance
    if exact is None:
        return None
    try:
        base = Decimal(str(full_balance))
    except (InvalidOperation, ValueError, TypeError):
        base = Decimal(str(DEFAULT_FULL_BALANCE))
    if base <= 0:
        base = Decimal(str(DEFAULT_FULL_BALANCE))
    return max(Decimal(0), base - exact)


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
