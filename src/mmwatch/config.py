"""配置管理：读写 %APPDATA%\\MiniMaxTokenWatch\\config.json。

设计要点：
- 原子写入（临时文件 + os.replace），避免写入中断导致配置损坏。
- API Key 明文保存在本地配置中（与 MiniMax CLI / CC Switch 等工具一致的做法）。
- 对未知字段做保留，避免降级版本升级时丢失新字段。
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field, asdict, fields
from typing import Any, Dict


def appdata_dir() -> str:
    """返回配置目录：%APPDATA%/MiniMaxTokenWatch（Windows），其余平台用 ~/.config。"""
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~\\AppData\\Roaming")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "MiniMaxTokenWatch")


def config_path() -> str:
    return os.path.join(appdata_dir(), "config.json")


DEFAULTS: Dict[str, Any] = {
    # --- 接口 ---
    "api_key": "",
    "region": "cn",              # cn | global
    "group_id": "",              # 可选，兼容需要 GroupId 的旧版开放平台端点
    "refresh_interval": 60,      # 秒
    "timeout": 15,               # 单次请求超时（秒）

    # DeepSeek 余额查询（与 MiniMax 并行）
    "deepseek_api_key": "",
    "deepseek_full_balance": 200.0,  # 余额达到该金额即 100%（满格）

    # 小米 MiMo Token Plan 年度额度（与上面两路并行）
    "mimo_api_key": "",              # Token Plan 专属 Key：tp- / ttp-
    "mimo_cluster": "cn",             # cn | sgp | ams
    "mimo_bar_span": 3,               # 年度条长度 = 上方单条宽度 × 该倍数
                                      # 默认 3 = 其余三条宽度之和

    # --- 显示 ---
    "show_deepseek_bar": True,   # DeepSeek 余额（最上方）
    "show_interval_bar": True,   # 5 小时窗口
    "show_weekly_bar": True,     # 每周窗口
    "show_mimo_bar": True,       # MiMo 年度条（底部长条）
    "scale": 1.0,                # 整体缩放
    "bar_width": 220,            # 进度条像素宽度
    "bar_height": 10,            # 进度条像素高度
    "hit_pad": 16,               # 鼠标热区边距（透明，仅扩大可命中范围）

    # --- 阈值告警 ---
    "warn_percent": 20,          # 剩余低于该值变黄
    "crit_percent": 5,           # 剩余低于该值变红

    # --- 位置（两条进度条同窗，整体移动）---
    "pos_bars": [None, None],

    # --- 行为 ---
    "always_on_top": True,
    "start_with_system": False,
    "start_minimized": False,
    "close_to_tray": True,
    "click_through": False,      # 鼠标穿透
    "notify_on_reset": False,    # 窗口重置时通知

    # --- 内部 ---
    "window_geometry": {},       # 保留兼容字段

    # --- 配置格式版本 ---
    # 用于区分「旧版本写出的配置」与「用户明确设置过的值」。
    # 旧版本默认条高只有 6px，无底板形态下过细、几乎不可命中，
    # 因此对旧配置统一提升到 10；但新版本允许用户主动把条高调到 4~7，
    # 这时不能再改回去，否则用户设置会被悄悄吃掉。
    "config_version": 2,
}

#: 当前配置格式版本
CONFIG_VERSION = 2

#: 进度条渲染的硬下限：即使「基础值 × 缩放」小于此值，也会被钳制到此处。
#:
#: 这些下限刻意定得很低，让用户能做出一指宽的迷你条。
#: 真正妨碍细条使用的是**鼠标命中**，而那由独立的 hit_pad（热区边距）解决：
#: 条形可以画得极细，热区仍可撑开到好点击的大小，两者互不干扰。
MIN_BAR_WIDTH = 20
MIN_BAR_HEIGHT = 2

#: 整体缩放的取值范围。下限放到 0.2，配合上面的硬下限，
#: 最小可达 20×0.2=4 px 宽、2×0.2=0.4→2 px 高。
MIN_SCALE = 0.2
MAX_SCALE = 3.0

#: 设置界面里可输入的基础值范围
MIN_BASE_WIDTH = 20
MAX_BASE_WIDTH = 800
MIN_BASE_HEIGHT = 1
MAX_BASE_HEIGHT = 60

#: 已废弃的配置键。加载时清除，避免配置文件里堆积无效字段。
DEPRECATED_KEYS = (
    "show_labels",         # 文字改为 hover 提示
    "show_percent_text",   # 同上
    "show_reset_time",     # 同上
    "opacity",             # 底板已移除
    "font_family",         # 界面不再有文字
    "font_size",           # 同上
    "pos_interval",        # 两条进度条合并为一个窗口
    "pos_weekly",          # 同上
    "window_geometry",     # 未使用
)


@dataclass
class AppConfig:
    """强类型配置视图。字段默认值与 DEFAULTS 保持一致。"""

    api_key: str = ""
    region: str = "cn"
    group_id: str = ""
    refresh_interval: int = 60
    timeout: int = 15

    deepseek_api_key: str = ""
    deepseek_full_balance: float = 200.0

    mimo_api_key: str = ""
    mimo_cluster: str = "cn"
    mimo_bar_span: int = 3

    show_deepseek_bar: bool = True
    show_interval_bar: bool = True
    show_weekly_bar: bool = True
    show_mimo_bar: bool = True
    scale: float = 1.0
    bar_width: int = 220
    bar_height: int = 10
    hit_pad: int = 16

    warn_percent: int = 20
    crit_percent: int = 5

    pos_bars: list = field(default_factory=lambda: [None, None])

    always_on_top: bool = True
    start_with_system: bool = False
    start_minimized: bool = False
    close_to_tray: bool = True
    click_through: bool = False
    notify_on_reset: bool = False

    window_geometry: dict = field(default_factory=dict)

    # ---------- 序列化 ----------

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AppConfig":
        known = {f.name for f in fields(cls)}
        # 只接收已知字段，未知字段忽略但由 save 保留在原始字典中的策略在 ConfigStore 内处理
        return cls(**{k: v for k, v in data.items() if k in known})

    def merged_with_defaults(self) -> "AppConfig":
        """把缺失字段用 DEFAULTS 补齐，容忍旧配置文件。"""
        data = dict(DEFAULTS)
        data.update(self.to_dict())
        return AppConfig.from_dict(data)


def effective_size(cfg) -> tuple[int, int]:
    """计算进度条**实际生效**的宽高（像素）。

    界面上填写的是「基础值」，真正画出来的是：

        有效宽 = max(MIN_BAR_WIDTH,  int(bar_width  × scale))
        有效高 = max(MIN_BAR_HEIGHT, int(bar_height × scale))

    这层乘算与钳制如果不在界面上显式呈现，用户会遇到一个非常难自查的
    现象：把「进度条宽度」从 80 调到 100，界面数值明明变了，
    屏幕上的条却纹丝不动 —— 因为两者的乘积都被钳到了同一个下限。
    经验上这会被判定成「设置根本没保存」。

    所以渲染层与设置界面必须共用这一个函数，保证两边算式永远一致。

    返回 (有效宽, 有效高)。
    """
    scale = max(MIN_SCALE, float(getattr(cfg, "scale", 1.0) or 1.0))
    bar_w = max(MIN_BAR_WIDTH, int(int(getattr(cfg, "bar_width", 220)) * scale))
    bar_h = max(MIN_BAR_HEIGHT, int(int(getattr(cfg, "bar_height", 10)) * scale))
    return bar_w, bar_h


def effective_hit_pad(cfg, bar_h: int) -> int:
    """计算鼠标热区边距的实际生效值。

    热区为 0 时按条高自动推算，保证细条也有足够的可点区域。
    """
    configured = int(getattr(cfg, "hit_pad", 0) or 0)
    if configured > 0:
        return configured
    return max(8, int(round(bar_h * 1.6)))

class ConfigStore:
    """配置文件的加载 / 保存，带内存缓存与脏标记。"""

    def __init__(self, path: str | None = None) -> None:
        self._path = path or config_path()
        self._data: Dict[str, Any] = dict(DEFAULTS)
        self._cfg = AppConfig.from_dict(self._data)
        self.load()

    # ---------- 路径 ----------

    @property
    def path(self) -> str:
        return self._path

    # ---------- 读写 ----------

    def load(self) -> AppConfig:
        try:
            if os.path.exists(self._path):
                with open(self._path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    # 保留未知字段，避免版本回退丢数据
                    merged = dict(DEFAULTS)
                    merged.update(loaded)
                    self._data = merged
                    # 版本判定必须用**文件里的原始值**：DEFAULTS 自带
                    # config_version=2，合并后旧配置也会看起来像新版，
                    # 导致旧配置永远不走迁移。
                    self._migrate(loaded.get("config_version"))
        except (OSError, ValueError):
            # 配置损坏时回落到默认值，不让程序因配置问题无法启动
            self._data = dict(DEFAULTS)
        self._cfg = AppConfig.from_dict(self._data)
        return self._cfg

    def _migrate(self, raw_version=None) -> None:
        """迁移旧配置并清除已废弃字段。

        1. 旧版两条进度条各自有位置（pos_interval / pos_weekly），
           新版合并为一个窗口（pos_bars）——迁移时取 5 小时窗口的位置，
           让升级后进度条仍停留在用户熟悉的地方。
        2. 清除 DEPRECATED_KEYS 中列出的失效字段。
        3. **条高迁移**：早期版本默认条高只有 6px，无底板形态下过细、
           几乎不可命中，因此对旧配置统一提升到 10。

           注意：这条迁移**只能作用于旧版本写出的配置**。新版本允许用户
           主动把条高调到 4~7；若无条件提升，用户设成 6 后重启就被改回 10，
           表现为「改了不生效、再次打开仍是老值」。
           因此用 config_version 判定：只有配置里没有版本标记
           （即旧版本写出的）才做提升。
        """
        # --- 位置迁移 ---
        bars = self._data.get("pos_bars")
        if (not bars or bars == [None, None] or bars[0] is None):
            old = self._data.get("pos_interval")
            if old and len(old) == 2 and old[0] is not None:
                self._data["pos_bars"] = [old[0], old[1]]

        # --- 清除废弃字段 ---
        for k in DEPRECATED_KEYS:
            self._data.pop(k, None)

        # --- 条高迁移（仅对旧版本配置生效）---
        # 用文件里的原始版本号判定，而不是合并后的 self._data：
        # DEFAULTS 自带 config_version=2，合并后旧配置也会被视为新版。
        is_legacy = (not isinstance(raw_version, int)
                     or raw_version < CONFIG_VERSION)
        if is_legacy:
            bh = self._data.get("bar_height")
            if isinstance(bh, (int, float)) and bh < 8:
                self._data["bar_height"] = DEFAULTS["bar_height"]

        # 标记为当前版本，后续启动不再重复迁移
        self._data["config_version"] = CONFIG_VERSION

    def save(self) -> bool:
        """原子写入配置。返回是否成功。"""
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
            return True
        except OSError:
            return False

    # ---------- 访问 ----------

    @property
    def cfg(self) -> AppConfig:
        return self._cfg

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """更新单个键并持久化。"""
        self._data[key] = value
        known = {f.name for f in fields(AppConfig)}
        if key in known:
            setattr(self._cfg, key, value)
        self.save()

    def update(self, values: Dict[str, Any]) -> None:
        self._data.update(values)
        known = {f.name for f in fields(AppConfig)}
        for k, v in values.items():
            if k in known:
                setattr(self._cfg, k, v)
        self.save()

    def reload(self) -> AppConfig:
        return self.load()
