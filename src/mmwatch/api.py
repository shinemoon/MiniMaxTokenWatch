"""MiniMax Token Plan 用量查询客户端。

本模块的字段语义经过多来源交叉验证（官方文档 + 社区实测），核心结论：

1. ``current_interval_remaining_percent`` / ``current_weekly_remaining_percent``
   表示 **剩余** 百分比，不是已用。因此 ``已用% = 100 - remaining%``。

2. ``current_interval_usage_count`` / ``current_weekly_usage_count`` 的语义
   **随区域而变**：国际版表示"剩余"，中国区表示"已用"。字段名带 usage 但含义
   相反，因此**不能**用它直接当已用量。仅在没有百分比字段时才用它做降级估算，
   且降级估算优先按"剩余"解释（宁可高估余量，也不谎报接近耗尽）。

3. ``current_interval_status`` / ``current_weekly_status`` == 3 表示该窗口
   **无限额**（unlimited）。此时不应显示为 0%，而应显示"无限"。

4. 百分比字段可能以 int 或 ``"19%"`` 字符串形式返回，两种都要能解析。

5. 部分响应把 model_remains 包在 ``data`` 字段下，需要向下兼容。

6. 端点在中国区与国际区不同，且历史上存在多个路径，需按序回退。

7. 业务错误码：2062 = 无有效 Token 方案订阅（属于正常状态，非网络故障）。

8. **没有已耗费 token 数的官方接口**。``/v1/token_plan/remains`` 只给额度
   百分比与 ``*_count`` 计数（计费点数/次数，非原始 token 数）；官方
   ``/backend/account/token_plan/remains_percent`` 给的是 ``*_used_percent``
   （已用百分比）。推理响应里的 ``usage.total_tokens`` 属于单次调用，
   服务端不留存、也不提供历史查询；按量付费 Admin Billing
   ``/v1/admin/billing/costs`` 是 T+1 账单且明确排除 Token Plan 用量。
   因此本模块额外产出 ``WindowUsage.consumed`` —— 从响应里能拿到的
   **最细粒度的已消耗量**（优先计数字段，其次已用百分比），
   专供 ONAIR 的「消耗增加」判定，不参与任何界面显示。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

import requests

# ---------------- 端点候选（按优先级回退） ----------------

ENDPOINTS: Dict[str, List[str]] = {
    # 中国大陆区。官方域名优先，第三方兼容端点放在最后（实测可能走代理超时）。
    "cn": [
        "https://api.minimaxi.com/v1/token_plan/remains",
        "https://www.minimaxi.com/v1/token_plan/remains",
        "https://api.minimax.com/v1/api/openplatform/coding_plan/remains",
    ],
    # 国际版
    "global": [
        "https://api.minimax.io/v1/token_plan/remains",
        "https://www.minimax.io/v1/token_plan/remains",
        "https://api.minimax.io/v1/api/openplatform/coding_plan/remains",
    ],
}

# 业务错误码 -> 友好提示
ERR_NO_SUBSCRIPTION = 2062
ERR_AUTH = 1004
ERR_MESSAGES: Dict[int, str] = {
    ERR_NO_SUBSCRIPTION: "无有效 Token 方案订阅",
    ERR_AUTH: "API Key 无效或不是 Token 方案订阅密钥",
    1002: "API Key 无效",
    1008: "请求过于频繁，已被限流",
    1027: "订阅密钥不匹配当前账户",
}


class ApiError(Exception):
    """API 调用失败。kind 区分失败性质，便于 UI 呈现不同状态。"""

    def __init__(self, message: str, kind: str = "network", code: Optional[int] = None) -> None:
        super().__init__(message)
        self.message = message
        self.kind = kind      # network | auth | business | parse | nosub
        self.code = code

    def __str__(self) -> str:  # pragma: no cover - 简单转发
        return self.message


@dataclass
class WindowUsage:
    """单个额度窗口（5 小时 / 每周）的用量快照。"""

    label: str                       # "5h" / "7d"
    title: str                      # "5 小时窗口" / "每周窗口"
    used_percent: Optional[float] = None      # 已用百分比 0-100；None 表示未知
    remaining_percent: Optional[float] = None  # 剩余百分比 0-100；None 表示未知
    unlimited: bool = False         # 是否为无限额窗口
    reset_at: Optional[int] = None  # 窗口结束时间（毫秒时间戳）
    window_start: Optional[int] = None
    window_end: Optional[int] = None
    #: 提示面板的附加列文本。有重置倒计时的窗口由 UI 自行格式化；
    #: 没有窗口概念的额度（如 DeepSeek 余额）用它直接给出金额。
    detail: Optional[str] = None
    #: 本窗口「已消耗量」，仅用于 ONAIR 判定，绝不参与界面显示。
    #: 优先取响应中的额度计数（点数/次数），没有计数时退化为已用百分比。
    #: 用 Decimal 保存，避免浮点噪声造成「无消耗却点亮」。
    consumed: Optional[Decimal] = None
    #: ``consumed`` 的口径："count"（额度点数）或 "percent"（已用百分比）。
    #: 只有同一条的前后两轮口径相同才可比，避免端点回退导致数值跳变误判。
    consumed_unit: str = ""

    @property
    def has_usage(self) -> bool:
        """是否拿到了可用的用量数据。"""
        return self.used_percent is not None

    @property
    def hours_until_reset(self) -> Optional[float]:
        if not self.reset_at:
            return None
        return max(0.0, (self.reset_at - int(time.time() * 1000)) / 3_600_000)

    @property
    def reset_text(self) -> str:
        h = self.hours_until_reset
        if h is None:
            return ""
        if h < 1 / 60:
            # 不足 1 分钟
            return "即将重置"
        if h < 1:
            return f"{max(1, round(h * 60))} 分钟后重置"
        if h < 24:
            return f"{h:.1f} 小时后重置"
        return f"{h / 24:.1f} 天后重置"

    @property
    def status_text(self) -> str:
        """用量状态文本，供 banner 直接展示。"""
        if self.unlimited:
            return "无限额"
        if not self.has_usage:
            return "未知"
        return f"已用 {self.used_percent:.0f}%"


@dataclass
class UsageSnapshot:
    """一次查询的完整结果。"""

    interval: Optional[WindowUsage] = None
    weekly: Optional[WindowUsage] = None
    fetched_at: float = 0.0
    model_name: str = ""
    endpoint: str = ""
    error: Optional[str] = None
    error_kind: str = ""

    @property
    def ok(self) -> bool:
        return self.error is None


# ---------------- 解析工具 ----------------

def _to_int(value: Any) -> Optional[int]:
    """宽松地把各种时间/计数字段转成 int。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            return int(float(s))
        except ValueError:
            return None
    return None


def _parse_percent(value: Any) -> Optional[float]:
    """解析百分比字段：支持 83、83.5、"83%"、"83.5%"。

    返回值是"剩余百分比"（即该字段本身的语义）。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        s = value.strip().rstrip("%").strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _pick(d: Dict[str, Any], *names: str) -> Any:
    """按顺序从字典中取第一个存在且非 None 的键值。"""
    for n in names:
        if n in d and d[n] is not None:
            return d[n]
    return None


def _extract_model_remains(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从响应中取出 model_remains 数组，兼容多种包裹形式。"""
    candidates: List[Any] = [
        payload.get("model_remains"),
        payload.get("modelRemains"),
    ]
    data = payload.get("data")
    if isinstance(data, dict):
        candidates += [data.get("model_remains"), data.get("modelRemains")]
        # data 也可能再嵌套一层
        inner = data.get("data")
        if isinstance(inner, dict):
            candidates += [inner.get("model_remains"), inner.get("modelRemains")]

    for c in candidates:
        if isinstance(c, list) and c:
            return [x for x in c if isinstance(x, dict)]
    return []


def _select_model(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """挑选用于展示的模型条目。

    统一额度池下各条目数值通常一致；这里优先选择 general / 文本类条目，
    找不到则取第一个有效条目。
    """
    if not entries:
        return {}
    for e in entries:
        name = str(e.get("model_name") or e.get("modelName") or "").lower()
        if name in ("general", "text", "chat", "code"):
            return e
    for e in entries:
        name = str(e.get("model_name") or e.get("modelName") or "").lower()
        if "m2" in name or "m3" in name or "text" in name:
            return e
    return entries[0]


def _status_is_unlimited(entry: Dict[str, Any], prefix: str) -> bool:
    """判断窗口是否无限额。status == 3 表示 unlimited。"""
    st = _to_int(_pick(entry, f"current_{prefix}_status", f"{prefix}_status", f"current_{prefix}_Status"))
    return st == 3


def _pct_remaining(entry: Dict[str, Any], prefix: str) -> Optional[float]:
    """仅从百分比字段推算剩余百分比（不含计数降级路径）。"""
    r = _parse_percent(
        _pick(entry,
              f"current_{prefix}_remaining_percent",
              f"current_{prefix}_RemainingPercent",
              f"{prefix}_remaining_percent",
              f"current_{prefix}_remaining")
    )
    if r is not None:
        return max(0.0, min(100.0, r))
    used = _parse_percent(
        _pick(entry,
              f"current_{prefix}_used_percent",
              f"current_{prefix}_UsedPercent",
              f"{prefix}_used_percent")
    )
    if used is not None:
        return max(0.0, 100.0 - used)
    return None


def _count_ratio(entry: Dict[str, Any], prefix: str) -> Optional[float]:
    """返回 计数值/总额值 的比例（0-100），无数据时返回 None。"""
    total = _to_int(_pick(entry, f"current_{prefix}_total_count", f"{prefix}_total_count"))
    cnt = _to_int(_pick(entry, f"current_{prefix}_usage_count", f"{prefix}_usage_count"))
    if total and cnt is not None and total > 0:
        return max(0.0, min(100.0, cnt / total * 100.0))
    return None


def _infer_count_semantics(entry: Dict[str, Any],
                            history: Optional[Dict[str, float]] = None) -> Dict[str, str]:
    """推断计数字段的语义，返回 {prefix: "used" | "remaining"}。

    依据两条证据：

    1. **交叉校验**：若同一窗口同时存在百分比字段和计数字段，
       直接比对哪种解释与百分比一致。
    2. **单调性**：用量随时间单调变化——"已用"计数单调递增，
       "剩余"计数单调递减。与上一次采样比较即可判定。

    两条证据都不可用时，缺省按 "used"（已用）解释：宁可高报消耗，
    也不谎报余量充足。
    """
    result: Dict[str, str] = {}
    for prefix in ("interval", "weekly"):
        ratio = _count_ratio(entry, prefix)
        if ratio is None:
            continue

        pct = _pct_remaining(entry, prefix)
        decided = None

        if pct is not None:
            # 证据 1：与百分比交叉校验
            if abs(ratio - pct) <= 1.5:
                decided = "remaining"
            elif abs((100.0 - ratio) - pct) <= 1.5:
                decided = "used"

        if decided is None and history:
            # 证据 2：单调性
            prev = history.get(prefix)
            if prev is not None:
                if ratio > prev + 0.05:
                    decided = "used"
                elif ratio < prev - 0.05:
                    decided = "remaining"

        result[prefix] = decided or "used"
    return result


def _to_decimal(value: Any) -> Optional[Decimal]:
    """把计数字段无损转成 Decimal（float 先经 str，避免二进制尾数）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, str):
        s = value.strip().rstrip("%").strip()
        if not s:
            return None
        try:
            return Decimal(s)
        except InvalidOperation:
            return None
    return None


def _consumed_value(entry: Dict[str, Any], prefix: str,
                     count_semantics: str) -> tuple[Optional[Decimal], str]:
    """从响应提取本窗口的「已消耗量」及口径，供 ONAIR 判定使用。

    这是接口能给出的**最细粒度消耗信号**，优先级：

    1. ``*_total_count`` + ``*_usage_count``：额度计数（计费点数/次数，
       **不是**原始 token 数）。按 :func:`_infer_count_semantics` 推断出的
       语义换算：计数表示"剩余"时 ``已消耗 = total - cnt``，
       表示"已用"时直接取 ``cnt``。粒度通常是 1 个计数单位，
       比整数百分比灵敏得多。
    2. ``*_used_percent``：官方 ``remains_percent`` 端点的**已用百分比**。
    3. ``100 - *_remaining_percent``：现有 ``remains`` 端点的百分比口径。

    ``total_count=0``（实测 general 池常见）视为计数不可用，自动降级。
    返回 ``(值, "count"|"percent")``；无可用量时返回 ``(None, "")``。
    """
    total = _to_decimal(_pick(entry, f"current_{prefix}_total_count",
                              f"{prefix}_total_count"))
    cnt = _to_decimal(_pick(entry, f"current_{prefix}_usage_count",
                            f"{prefix}_usage_count"))
    if total is not None and cnt is not None and total > 0:
        used = total - cnt if count_semantics == "remaining" else cnt
        if used >= 0:
            return used, "count"

    used_pct = _to_decimal(
        _pick(entry,
              f"current_{prefix}_used_percent",
              f"current_{prefix}_UsedPercent",
              f"{prefix}_used_percent")
    )
    if used_pct is not None:
        return max(Decimal(0), min(Decimal(100), used_pct)), "percent"

    rem = _parse_percent(
        _pick(entry,
              f"current_{prefix}_remaining_percent",
              f"current_{prefix}_RemainingPercent",
              f"{prefix}_remaining_percent",
              f"current_{prefix}_remaining")
    )
    if rem is not None:
        return max(Decimal(0), min(Decimal(100),
                                  Decimal(100) - Decimal(str(rem)))), "percent"
    return None, ""


def _build_window(entry: Dict[str, Any], prefix: str, label: str, title: str,
                  count_semantics: str = "used") -> Optional[WindowUsage]:
    """构建单个窗口的用量。

    prefix 为 "interval" 或 "weekly"。
    count_semantics 控制计数字段的解释方式："used" 或 "remaining"。
    """
    unlimited = _status_is_unlimited(entry, prefix)

    # ---- 百分比（首选）----
    remaining = _parse_percent(
        _pick(
            entry,
            f"current_{prefix}_remaining_percent",
            f"current_{prefix}_RemainingPercent",
            f"{prefix}_remaining_percent",
            f"current_{prefix}_remaining",
        )
    )

    if remaining is None:
        # 回退：用已用百分比字段
        used_pct = _parse_percent(
            _pick(
                entry,
                f"current_{prefix}_used_percent",
                f"current_{prefix}_UsedPercent",
                f"{prefix}_used_percent",
            )
        )
        if used_pct is not None:
            remaining = max(0.0, 100.0 - used_pct)

    if remaining is None:
        # 再回退：计数字段。
        #
        # 注意：``*_usage_count`` 的语义在不同区域/端点下实测结论互相冲突
        # （社区样本中国区记为"已用"、国际版记为"剩余"），因此无法静态写死。
        # 这里按调用方推断出的 count_semantics 解释；无法推断时按"已用"
        # 解释——这是更保守的选择，宁可显示消耗偏高也不要谎报余量充足。
        total = _to_int(_pick(entry, f"current_{prefix}_total_count", f"{prefix}_total_count"))
        cnt = _to_int(_pick(entry, f"current_{prefix}_usage_count", f"{prefix}_usage_count"))
        if total and cnt is not None and total > 0:
            ratio = max(0.0, min(100.0, cnt / total * 100.0))
            if count_semantics == "remaining":
                remaining = ratio
            else:
                remaining = max(0.0, 100.0 - ratio)

    if remaining is None:
        if not unlimited:
            # 用量未知，但窗口时间信息仍然可用——保留窗口，
            # 由上层以"未知"状态呈现，避免 banner 直接消失一条。
            remaining = None
        else:
            remaining = 100.0

    # ---- 时间窗口 ----
    start = _to_int(_pick(entry, f"{prefix}_start_time", f"current_{prefix}_start_time", "start_time"))
    end = _to_int(_pick(entry, f"{prefix}_end_time", f"current_{prefix}_end_time", "end_time"))

    # 部分响应用 remains_time 表示距重置的毫秒数
    if end is None:
        rt = _to_int(_pick(entry, "remains_time", "remainsTime"))
        if rt is not None and rt > 0:
            end = int(time.time() * 1000) + rt
        elif start is not None:
            # 5 小时窗口 / 7 天窗口
            span = 5 * 3600_000 if prefix == "interval" else 7 * 24 * 3600_000
            end = start + span

    used_pct = None if remaining is None else round(100.0 - remaining, 1)
    rem_pct = None if remaining is None else round(remaining, 1)

    # 显示口径（上面的百分比）保持不变；consumed 是独立的判定信号，
    # 优先取未量化的额度计数，因此不受这里 round 到 0.1% 的影响。
    consumed, consumed_unit = _consumed_value(entry, prefix, count_semantics)

    return WindowUsage(
        label=label,
        title=title,
        used_percent=used_pct,
        remaining_percent=rem_pct,
        unlimited=unlimited,
        reset_at=end,
        window_start=start,
        window_end=end,
        consumed=consumed,
        consumed_unit=consumed_unit,
    )


# ---------------- 客户端 ----------------

class MiniMaxUsageClient:
    """Token Plan 用量查询客户端。"""

    def __init__(self, api_key: str = "", region: str = "cn",
                 group_id: str = "", timeout: int = 15,
                 history: Optional[Dict[str, float]] = None) -> None:
        self.api_key = (api_key or "").strip()
        self.region = region if region in ENDPOINTS else "cn"
        self.group_id = (group_id or "").strip()
        self.timeout = max(3, int(timeout or 15))
        self._session = requests.Session()
        # 记录计数值/总值比例，用于跨次采样的单调性推断。
        # 可传入外部字典，使该状态能跨客户端实例（乃至跨线程）保持。
        self._history: Dict[str, float] = history if history is not None else {}
        self._session.headers.update({
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "MiniMaxTokenWatch/1.0",
        })

    # ---------- 内部 ----------

    def _build_url(self, base: str) -> str:
        if self.group_id:
            sep = "&" if "?" in base else "?"
            return f"{base}{sep}GroupId={self.group_id}"
        return base

    def _parse_payload(self, payload: Dict[str, Any]) -> UsageSnapshot:
        # ---- 业务错误码 ----
        base = payload.get("base_resp")
        code = None
        status_msg = ""
        if isinstance(base, dict):
            code = _to_int(base.get("status_code"))
            status_msg = str(base.get("status_msg") or "")
        if code is None:
            code = _to_int(payload.get("code"))
            status_msg = str(payload.get("msg") or payload.get("message") or "")
        if code is not None and code != 0:
            if code == ERR_NO_SUBSCRIPTION:
                raise ApiError("无有效 Token 方案订阅", kind="nosub", code=code)
            msg = ERR_MESSAGES.get(code) or status_msg or f"服务端返回错误 {code}"
            kind = "auth" if code in (ERR_AUTH, 1002, 1027) else "business"
            raise ApiError(msg, kind=kind, code=code)

        entries = _extract_model_remains(payload)
        if not entries:
            raise ApiError("响应中没有 model_remains 数据", kind="parse")

        entry = _select_model(entries)

        # 先推断计数字段语义（需跨窗口交叉校验 + 历史单调性）
        semantics = _infer_count_semantics(entry, self._history)
        # 记录本次计数比例，供下次单调性判定
        for prefix in ("interval", "weekly"):
            r = _count_ratio(entry, prefix)
            if r is not None:
                self._history[prefix] = r

        interval = _build_window(entry, "interval", "5h", "5 小时窗口",
                                 count_semantics=semantics.get("interval", "used"))
        weekly = _build_window(entry, "weekly", "7d", "每周窗口",
                               count_semantics=semantics.get("weekly", "used"))

        # 选中的条目缺周期数据时，从其他条目回补
        if (interval is None or weekly is None) and len(entries) > 1:
            for other in entries:
                if interval is None:
                    interval = _build_window(other, "interval", "5h", "5 小时窗口",
                                             count_semantics=semantics.get("interval", "used"))
                if weekly is None:
                    weekly = _build_window(other, "weekly", "7d", "每周窗口",
                                           count_semantics=semantics.get("weekly", "used"))
                if interval and weekly:
                    break

        model_name = str(entry.get("model_name") or entry.get("modelName") or "")

        return UsageSnapshot(
            interval=interval,
            weekly=weekly,
            fetched_at=time.time(),
            model_name=model_name,
        )

    # ---------- 对外 ----------

    def fetch(self) -> UsageSnapshot:
        """查询用量。多端点按序回退，任一成功即返回。"""
        if not self.api_key:
            raise ApiError("未配置 API Key", kind="auth")

        last_err: Optional[ApiError] = None
        auth_err: Optional[ApiError] = None
        tried = 0
        for base in ENDPOINTS[self.region]:
            tried += 1
            url = self._build_url(base)
            try:
                resp = self._session.get(url, timeout=self.timeout)
            except requests.Timeout:
                last_err = ApiError(f"请求超时（{base}）", kind="network")
                continue
            except requests.RequestException as e:
                last_err = ApiError(f"网络错误：{e}", kind="network")
                continue

            if resp.status_code == 401 or resp.status_code == 403:
                last_err = ApiError(f"API Key 无效或无权访问（HTTP {resp.status_code}）", kind="auth")
                continue
            if resp.status_code == 429:
                last_err = ApiError("请求过于频繁（HTTP 429），已限流", kind="network")
                continue
            if resp.status_code >= 500:
                last_err = ApiError(f"服务端异常（HTTP {resp.status_code}）", kind="network")
                continue
            if resp.status_code >= 400:
                last_err = ApiError(f"请求失败（HTTP {resp.status_code}）", kind="business")
                continue

            try:
                payload = resp.json()
            except (ValueError, json.JSONDecodeError):
                last_err = ApiError("响应不是合法 JSON", kind="parse")
                continue

            if not isinstance(payload, dict):
                last_err = ApiError("响应结构异常", kind="parse")
                continue

            try:
                snap = self._parse_payload(payload)
            except ApiError as e:
                # 无订阅是账户状态，与端点无关，直接上抛
                if e.kind == "nosub":
                    raise
                # 认证类错误（Key 无效）：不同端点接受的密钥类型可能不同
                # （标准 API Key vs Token 方案订阅密钥），继续尝试下一个端点。
                # 但若所有端点都失败，最终应报认证错误而非网络错误。
                if e.kind == "auth":
                    auth_err = e
                    last_err = e
                    continue
                last_err = e
                continue

            snap.endpoint = base
            return snap

        # 全部端点失败：认证错误比网络错误更有指导意义，优先上报
        if auth_err is not None:
            raise auth_err
        if last_err is not None:
            raise last_err
        raise ApiError(f"所有端点均不可用（已尝试 {tried} 个）", kind="network")

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass
