"""透明置顶用量条窗口。

设计要点：

- **无面板**：不绘制圆角底板，窗口本体只有进度条本身与左侧 ONAIR 灯。
  为了让轨道在任何壁纸上都能辨识，轨道采用"半透明浅色 + 深色描边"的双层绘制，
  而不是单一颜色填充——否则在深色壁纸上浅色轨道会消失在背景里。
- **单窗口四条目**：DeepSeek 余额、5 小时窗口、每周窗口三条进度条
  位于同一个顶层窗口内，因此天然作为一个整体，拖动时一起移动；
  底部再横贯一条 MiMo 年度额度条（长度 = 上方单条宽度 × mimo_bar_span，
  默认 3 即三条之和）。
- **ONAIR 灯**：左侧一个正方形指示灯，边长等于三条进度条的视觉总高度
  （不含底部的年度条）。两次检测之间任意一条额度出现消耗时亮橙色，否则浅灰。
- **信息延迟展示**：常驻界面只呈现进度条与灯，百分比与重置倒计时/余额
  在鼠标悬停时以提示框呈现，保持桌面整洁。
- **独立顶层窗口**：不设 Qt 父对象，避免被父窗口裁剪；
  与控制器之间通过信号通信。
"""

from __future__ import annotations

import sys
from typing import Optional

from PySide6.QtCore import QObject, QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QFont, QMouseEvent, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout,
                               QLabel, QToolTip, QVBoxLayout, QWidget)

from ..api import UsageSnapshot, WindowUsage
from ..config import effective_hit_pad, effective_size

#: 三条进度条的固定顺序（DeepSeek 余额在最上方）
KINDS = ("deepseek", "interval", "weekly")

#: 底部独立的 MiMo 年度条。它不参与灯的边长与上方三条的纵排布局，
#: 因此刻意不放进 KINDS，避免改动既有几何语义。
MIMO_KIND = "mimo"
ALL_KINDS = KINDS + (MIMO_KIND,)

#: 各条目对应的显隐配置键
VISIBILITY_KEYS = {
    "deepseek": "show_deepseek_bar",
    "interval": "show_interval_bar",
    "weekly": "show_weekly_bar",
    MIMO_KIND: "show_mimo_bar",
}

#: 窗口标题（tooltip 与错误提示中区分条目用）
WINDOW_TITLES = {
    "deepseek": "DeepSeek 余额",
    "interval": "5 小时窗口",
    "weekly": "每周窗口",
    MIMO_KIND: "MiMo 年度额度",
}

#: 悬停提示用的短标签，格式形如 ``5H: 81%, 2.1h`` / ``DS: 55%, ¥110``
SHORT_TITLES = {
    "deepseek": "DS",
    "interval": "5H",
    "weekly": "1W",
    MIMO_KIND: "MIMO",
}

#: MiniMax 的两个条目（DeepSeek 是独立数据源，不受其错误影响）
MINIMAX_KINDS = ("interval", "weekly")

#: ONAIR 灯配色
ONAIR_ON_BG = "#FF8C00"       # 亮橙色（有消耗）
ONAIR_OFF_BG = "#D6D6D8"      # 浅灰色（无消耗）
ONAIR_BORDER = "#3C3C3C"      # 深灰色圆角边线
ONAIR_TEXT = "#000000"        # 黑色 Arial 粗体

#: MiMo 年度条配色：消耗比例超过时间进度 -> 黄，否则绿
MIMO_AHEAD_COLOR = "#F5A524"
MIMO_OK_COLOR = "#30A46C"

#: 悬停宽限边距（像素）：指针离开窗口矩形这么多像素内，提示仍然保留。
#:
#: Windows 上窗口矩形之外的区域根本收不到鼠标事件，所以"更宽松的
#: hover"只能靠宽限实现 —— 而不是靠事件过滤器。
#:
#: 注意这是**离开**判定的容差，只需覆盖指针在窗口边缘的轻微抖动；
#: 「进入」判定的宽松由扩展热区（hit_pad）保证，两者互不冲突。
#: 容差过大会让指针明明已经移开、弹窗却还赖着不走。
HOVER_MARGIN = 16


class BannerWindow(QWidget):
    """用量进度条窗口。

    一个窗口内左侧是 ONAIR 灯，右侧纵向排列三条进度条：
      - 上：DeepSeek 余额
      - 中：5 小时滚动窗口
      - 下：每周窗口

    灯与三条条作为一个整体随鼠标拖动而移动。
    """

    #: 拖动结束后发出，携带新位置
    moved = Signal(int, int)
    #: 请求显示右键菜单，携带全局坐标
    menuRequested = Signal(QPoint, str)

    def __init__(self, cfg, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.usages: dict = {k: None for k in ALL_KINDS}   # kind -> WindowUsage
        self.errors: dict = {k: "" for k in ALL_KINDS}       # kind -> 错误文案
        self.error_kind: str = ""
        #: ONAIR 灯：两次检测之间任意一条有消耗时为 True
        self._onair = False
        #: MiMo 年度条状态：True=超前消耗（黄）/False=节奏健康（绿）
        self._mimo_ahead: Optional[bool] = None

        self._dragging = False
        self._drag_offset = QPoint()
        #: 是否已定位到屏幕上。定位前不做位置钳制（窗口还没位置）。
        self._positioned = False
        #: 自定义悬停提示面板（QFrame），比系统 tooltip 更可控
        self._tip_panel: Optional[QFrame] = None
        self._tip_labels: list = []
        self._tooltip_lines: list = []

        # 悬停延时：鼠标扫过热区时先不显示，停留一会儿再弹出
        self._tip_timer = QTimer(self)
        self._tip_timer.setSingleShot(True)
        self._tip_timer.setInterval(180)
        self._tip_timer.timeout.connect(self._show_tip_panel)

        # 悬停宽限：鼠标移出 banner 后不立刻收起，改为轮询判断
        # 指针是否仍停留在「窗口 + 少量余量」的范围内，避免边缘抖动。
        # 轮询只负责**决定何时收起**，绝不重新定位面板。
        self._hover_grace = QTimer(self)
        self._hover_grace.setInterval(60)
        self._hover_grace.timeout.connect(self._check_hover_grace)

        # 倒计时刷新：提示显示期间定期更新重置倒计时文本
        self._tip_tick = QTimer(self)
        self._tip_tick.setInterval(30_000)
        self._tip_tick.timeout.connect(self._refresh_tooltip)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysStackOnTop, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._apply_appearance()
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._refresh_tooltip()

    # ---------------- 外观 ----------------

    def _apply_appearance(self) -> None:
        """计算视觉尺寸与命中区域。

        窗口分两层：
        - **视觉层**：真正画出来的 ONAIR 灯与进度条，位置紧凑。
        - **热区层**：透明的额外边距，把鼠标可命中范围扩展到
          内容之外，避免细条难以悬停/点中。

        热区完全透明，不影响外观观感。

        视觉层横向布局：

            [灯 S×S]  lamp_gap  [进度条 bar_w×bar_h] × n

        灯的边长 S 取「三条进度条的视觉总高度」，因此灯与右侧
        整组进度条等高，形成一个规整的正方形 + 横条组合。
        """
        c = self.cfg
        # 有效尺寸由 config 模块统一计算，设置界面展示的是同一个值，
        # 两边算式必须一致，否则会出现「界面改了、屏幕没变」。
        self._scale = max(0.2, float(c.scale))
        self._bar_w, self._bar_h = effective_size(c)

        # 条间距：略大于条高，形成清晰的视觉分组
        self._gap = max(2, int(round(self._bar_h * 0.9)))
        # 视觉边距：给描边留出空间，避免边缘被裁
        self._margin = max(2, int(round(self._bar_h * 0.5)))
        # 灯与进度条之间的水平留白
        self._lamp_gap = max(4, int(round(self._bar_h * 0.8)))

        # 热区边距：上下各扩展 hit_pad px，鼠标在条形附近即可命中。
        # 配置为 0 时按条高自动推算，保证细条也有足够的可点区域。
        self._hit_pad = effective_hit_pad(c, self._bar_h)

        self._visible_kinds = [k for k in KINDS if self._is_enabled(k)]
        if not self._visible_kinds:
            self._visible_kinds = [KINDS[0]]
        self._mimo_visible = self._is_enabled(MIMO_KIND)

        n = len(self._visible_kinds)
        # 上方视觉内容高度 = 三条条 + 间距 + 上下视觉边距
        visual_h = self._margin * 2 + n * self._bar_h + (n - 1) * self._gap
        # 灯是正方形，边长 = 上方三条进度条的视觉总高度（不含年度条）
        self._lamp_size = visual_h
        self._visual_h = visual_h

        # 上方区域所需宽度 = 热区 + 视觉边距 + 灯 + 灯间距 + 进度条 + 边距 + 热区
        upper_w = (self._hit_pad * 2 + self._margin * 2 + self._lamp_size
                   + self._lamp_gap + self._bar_w)
        upper_bottom = self._hit_pad + visual_h

        # ---- 底部 MiMo 年度条 ----
        # 长度 = 上方单条宽度 × mimo_bar_span，默认 3 即「其余三条之和」。
        # 左端与 ONAIR 灯左对齐，横贯整个组合下方。
        mimo_x = self._hit_pad + self._margin
        mimo_y = upper_bottom + self._gap
        span = max(1, min(8, int(getattr(c, "mimo_bar_span", 3) or 3)))
        mimo_w = span * self._bar_w
        # 长条是上方单条宽度的数倍，可能被放大到超出屏幕。
        # 按屏幕可用宽度钳制一次，避免「调宽后右缘出界、只看到一小截」。
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail_w = screen.availableGeometry().width()
            max_w = avail_w - (mimo_x + self._margin + self._hit_pad) - 2
            if max_w > 0:
                mimo_w = max(min(mimo_w, max_w), min(self._bar_w, max_w))
        self._mimo_rect = (mimo_x, mimo_y, mimo_w, self._bar_h) \
            if self._mimo_visible else None

        if self._mimo_visible:
            h = mimo_y + self._bar_h + self._margin + self._hit_pad
            w = max(upper_w, mimo_x + mimo_w + self._margin + self._hit_pad)
        else:
            h = visual_h + self._hit_pad * 2
            w = upper_w
        self.setFixedSize(w, h)
        self.updateGeometry()

        # 灯的位置（相对控件左上角）
        self._lamp_rect = (self._hit_pad + self._margin, self._hit_pad,
                           self._lamp_size, self._lamp_size)

        # 记录每条条的视觉位置（相对控件左上角），热区内缩后绘制
        self._bar_rects = {}
        bars_x = self._hit_pad + self._margin + self._lamp_size + self._lamp_gap
        y = self._hit_pad + self._margin
        for kind in self._visible_kinds:
            self._bar_rects[kind] = (bars_x, y, self._bar_w, self._bar_h)
            y += self._bar_h + self._gap

        # 尺寸变了就要重新钳制位置：变宽后右缘可能跑出屏幕，
        # 用户只看到没变化的一小截，会误以为「宽度没生效」。
        # 首次构造时窗口还没定位，跳过。
        if getattr(self, "_positioned", False):
            cx, cy = self._clamp_to_screen(self.x(), self.y())
            if (cx, cy) != (self.x(), self.y()):
                self.move(cx, cy)
                # 位置被调整后要持久化，否则下次启动会恢复到旧位置
                self.moved.emit(cx, cy)

    def _is_enabled(self, kind: str) -> bool:
        key = VISIBILITY_KEYS.get(kind)
        return bool(getattr(self.cfg, key, True)) if key else True

    # ---------------- 颜色 ----------------

    def _usage_color(self, kind: str) -> QColor:
        """按剩余量返回颜色：绿 -> 黄 -> 红。

        MiMo 年度条是例外：它**不走阈值告警**，而是按年度节奏在
        黄（超前消耗）/ 绿（节奏健康）两色之间切换。
        """
        if self.errors.get(kind):
            return QColor("#E5484D")
        if kind == MIMO_KIND:
            if self._mimo_ahead is None:
                return QColor("#8B8B8B")
            return QColor(MIMO_AHEAD_COLOR if self._mimo_ahead
                         else MIMO_OK_COLOR)
        u = self.usages.get(kind)
        if u is None:
            return QColor("#8B8B8B")
        if u.unlimited:
            return QColor("#30A46C")
        if not u.has_usage:
            return QColor("#8B8B8B")
        rem = u.remaining_percent or 0.0
        crit = float(self.cfg.crit_percent)
        warn = float(self.cfg.warn_percent)
        if rem <= crit:
            return QColor("#E5484D")
        if rem <= warn:
            return QColor("#F5A524")
        return QColor("#30A46C")

    # ---------------- 数据 ----------------

    def update_usage(self, snap: UsageSnapshot) -> None:
        """用 MiniMax 的查询结果更新 5 小时 / 每周两条。

        DeepSeek 是独立数据源，其错误与用量不受本方法影响。
        """
        if snap.error:
            for k in MINIMAX_KINDS:
                self.errors[k] = snap.error
            self.error_kind = snap.error_kind
        else:
            self.errors.update({k: "" for k in MINIMAX_KINDS})
            self.error_kind = ""
            self.usages["interval"] = snap.interval
            self.usages["weekly"] = snap.weekly
        self._refresh_tooltip()
        self.update()

    def update_deepseek(self, usage=None, error: str = "",
                        kind: str = "network") -> None:
        """单独更新 DeepSeek 余额条。"""
        self.errors["deepseek"] = error or ""
        if error:
            self.usages["deepseek"] = None
            self.error_kind = kind
        else:
            self.usages["deepseek"] = usage
        self._refresh_tooltip()
        self.update()

    def update_mimo(self, usage=None, ahead: Optional[bool] = None,
                    error: str = "", kind: str = "network") -> None:
        """单独更新底部 MiMo 年度条。

        ``ahead`` 由 :func:`mmwatch.mimo_api.year_progress` 给出：
        True=已用比例超过时间进度（黄），False=节奏健康（绿）。
        """
        self.errors[MIMO_KIND] = error or ""
        if error:
            self.usages[MIMO_KIND] = None
            self._mimo_ahead = None
            self.error_kind = kind
        else:
            self.usages[MIMO_KIND] = usage
            self._mimo_ahead = ahead
        self._refresh_tooltip()
        self.update()

    def set_onair(self, active: bool) -> None:
        """设置 ONAIR 灯状态（两次检测之间是否有消耗）。"""
        if self._onair != bool(active):
            self._onair = bool(active)
            self.update()

    def update_error(self, message: str, kind: str = "network") -> None:
        """MiniMax 查询失败：只标红其名下两条。"""
        for k in MINIMAX_KINDS:
            self.errors[k] = message
        self.error_kind = kind
        self._refresh_tooltip()
        self.update()

    def clear_error(self) -> None:
        self.errors = {k: "" for k in ALL_KINDS}
        self.error_kind = ""
        self._refresh_tooltip()
        self.update()

    # ---------------- 提示内容 ----------------

    # ---------------- 悬停提示 ----------------

    @staticmethod
    def _format_remaining(u) -> str:
        """把剩余量格式化成紧凑的时间文本。

        - 不足 1 分钟 -> ``<1m``
        - 不足 1 小时 -> ``12m``
        - 不足 1 天   -> ``2.1h``
        - 1 天以上     -> ``3.2d``

        5 小时窗口用小时单位、每周窗口用天单位，读起来更直观。
        """
        h = u.hours_until_reset
        if h is None:
            return "--"
        if h < 1 / 60:
            return "<1m"
        if h < 1:
            return f"{max(1, round(h * 60))}m"
        if h < 24:
            return f"{h:.1f}h"
        return f"{h / 24:.1f}d"

    def _line_text(self, kind: str) -> str:
        """构造单个条目的提示行。

        格式形如 ``5H: 81%, 2.1h`` 或 ``DS: 55%, ¥110.00`` ——
        百分比为**剩余**额度，与进度条填充长度严格对应（条越满，剩余越多）。
        有窗口重置时间的条目显示倒计时；DeepSeek 余额没有窗口概念，
        改用 ``WindowUsage.detail`` 给出的金额文本 —— 该文本由
        ``Decimal`` 原文生成，原样保留接口返回的全部小数位。
        """
        tag = SHORT_TITLES[kind]
        err = self.errors.get(kind)
        if err:
            return f"{tag}: {err}"

        u = self.usages.get(kind)
        if u is None:
            return f"{tag}: --"
        if u.unlimited:
            return f"{tag}: unlimited"
        if not u.has_usage:
            return f"{tag}: --"

        rem = u.remaining_percent
        if rem is None:
            rem = 100.0 - (u.used_percent or 0.0)
        tail = u.detail or self._format_remaining(u)
        return f"{tag}: {rem:.0f}%, {tail}"

    def _refresh_tooltip(self) -> None:
        """更新悬停提示。

        每个可见条目占一行；不再有"拖动可整体移动"等操作说明，
        保持面板克制。
        """
        lines = [self._line_text(k) for k in self._visible_kinds]
        if getattr(self, "_mimo_visible", False):
            lines.append(self._line_text(MIMO_KIND))
        self._tooltip_lines = lines
        self.setToolTip("\n".join(lines))
        # 自定义面板已显示时同步刷新内容
        if self._tip_panel is not None:
            self._update_tip_panel()

    # ---------------- 自定义悬停面板 ----------------

    def _build_tip_panel(self) -> QFrame:
        """构建悬停提示面板。

        外观走**原生亚克力毛玻璃**路线（Windows 10/11 系统合成器出模糊，
        不是抓屏模拟）：

        - 卡片本身是干净的深色半透明底 + 细描边 + 圆角
        - 显示时调 ``SetWindowCompositionAttribute`` 给窗口挂上
          ``ACCENT_ENABLE_ACRYLICBLURBEHIND``，由系统把背后桌面真实模糊后
          透进来 —— 换任何壁纸都是协调的磨砂质感，不会发灰发脏
        - 非 Windows 或调用失败时自动回退为纯半透明深色卡片，依然整洁

        文字用 12px 纯白，百分比在前、倒计时在后，一眼可读。
        """
        panel = QFrame()
        panel.setObjectName("mmwTipPanel")
        panel.setStyleSheet(
            "QFrame#mmwTipPanel {"
            "  background-color: rgba(28, 28, 32, 205);"
            "  border: 1px solid rgba(255, 255, 255, 28);"
            "  border-radius: 10px;"
            "}"
        )
        # 不接受焦点、不参与窗口激活，避免打断用户操作
        panel.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        panel.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        panel.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        panel.setWindowFlags(
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )

        layout = QVBoxLayout(panel)
        # 左右留白加大，让文字不贴边
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(3)

        self._tip_labels = []
        for _ in range(len(ALL_KINDS)):
            lbl = QLabel()
            lbl.setStyleSheet(
                "color: #FFFFFF;"
                "font-family: 'Segoe UI', 'Microsoft YaHei UI';"
                "font-size: 12px;"
                "background: transparent;"
            )
            layout.addWidget(lbl)
            self._tip_labels.append(lbl)

        self._update_tip_panel()
        return panel

    def _apply_native_blur(self) -> None:
        """给提示面板挂上 Windows 原生亚克力模糊。

        ``ACCENT_ENABLE_ACRYLICBLURBEHIND`` 由系统合成器实现，模糊的是
        面板**真正背后**的桌面内容 —— 与抓屏模拟相比不会因壁纸明暗而
        发灰发脏。GradientColor 为 ABGR 格式的深色 tint，保证白字可读。

        非 Windows 平台或调用失败时静默跳过：卡片本身的半透明深色底
        已经是干净的兜底外观。
        """
        if sys.platform != "win32" or self._tip_panel is None:
            return
        try:
            import ctypes

            class _ACCENT_POLICY(ctypes.Structure):
                _fields_ = [
                    ("AccentState", ctypes.c_uint),
                    ("AccentFlags", ctypes.c_uint),
                    ("GradientColor", ctypes.c_uint),
                    ("AnimationId", ctypes.c_uint),
                ]

            class _WCA_DATA(ctypes.Structure):
                _fields_ = [
                    ("Attribute", ctypes.c_uint),
                    ("Data", ctypes.POINTER(_ACCENT_POLICY)),
                    ("SizeOfData", ctypes.c_size_t),
                ]

            # GradientColor 是 0xAABBGGRR：深灰蓝 tint，alpha 0xA6 保证可读性
            accent = _ACCENT_POLICY(AccentState=4,  # ACCENT_ENABLE_ACRYLICBLURBEHIND
                                    GradientColor=0xA6201C1C)
            data = _WCA_DATA(
                Attribute=19,  # WCA_ACCENT_POLICY
                Data=ctypes.pointer(accent),
                SizeOfData=ctypes.sizeof(_ACCENT_POLICY))
            hwnd = int(self._tip_panel.winId())
            ctypes.windll.user32.SetWindowCompositionAttribute(
                hwnd, ctypes.byref(data))
            # Win11：让系统圆角与亚克力模糊区域保持一致
            try:
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, 33,  # DWMWA_WINDOW_CORNER_PREFERENCE
                    ctypes.byref(ctypes.c_int(2)),  # DWMWCP_ROUND
                    ctypes.sizeof(ctypes.c_int))
            except Exception:  # noqa: BLE001
                pass  # Win10 无此属性，静默忽略
        except Exception:  # noqa: BLE001
            pass  # 保持半透明卡片兜底

    def _update_tip_panel(self) -> None:
        """把当前提示文本写入面板标签。"""
        if not self._tip_labels:
            return
        lines = self._tooltip_lines or []
        for i, lbl in enumerate(self._tip_labels):
            if i < len(lines):
                lbl.setText(lines[i])
                lbl.setVisible(True)
            else:
                lbl.setVisible(False)

    def _show_tip_panel(self) -> None:
        """显示提示面板，并锚定到 banner 窗口附近。

        由延时定时器触发时指针可能已经移开，因此先复核一次悬停状态，
        避免弹出一个"没人要"的孤儿面板。
        """
        if not self._in_hover_zone(QCursor.pos()):
            self._tip_timer.stop()
            return
        if self._tip_panel is None:
            self._tip_panel = self._build_tip_panel()
        self._update_tip_panel()
        if not self._tip_panel.isVisible():
            self._tip_panel.adjustSize()
            self._tip_panel.show()
            # 窗口句柄就绪后再挂原生亚克力模糊
            self._apply_native_blur()
        if not self._tip_tick.isActive():
            self._tip_tick.start()
        # 面板可见期间持续轮询悬停状态。不依赖 leaveEvent 是否送达 ——
        # 程序化移动光标、窗口层级变化等情况下 Qt 可能不派发 leaveEvent，
        # 若轮询只在那时启动，弹窗就会一直留在桌面上。
        if not self._hover_grace.isActive():
            self._hover_grace.start()
        # 只在显示时定位一次，之后面板固定不动
        self._position_tip_panel()

    def _position_tip_panel(self, anchor: Optional[QPoint] = None) -> None:
        """把提示面板**锚定在 banner 窗口附近**，不跟随光标。

        面板以窗口自身几何为基准定位一次：优先放在窗口正上方、左对齐；
        上方空间不足时改放下方，最后按屏幕可见范围钳制。

        ``anchor`` 仅为兼容旧调用保留（用于选择所在屏幕），不改变
        「相对窗口定位」这一语义。面板绝不随鼠标移动重定位 —— 否则
        指针在热区内移动时面板会一直追着光标跑，看起来就像弹窗乱跑
        且 hover out 之后也不肯消失。
        """
        panel = self._tip_panel
        if panel is None:
            return
        r = self.frameGeometry()
        w, h = panel.width(), panel.height()
        ref = anchor if anchor is not None else r.center()
        screen = QApplication.screenAt(QPoint(ref)) or QApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else None

        x = r.left()
        y = r.top() - h - 8
        if geo is not None and y < geo.top():
            y = r.bottom() + 8
        if geo is not None:
            x = max(geo.left(), min(x, geo.right() - w))
            y = max(geo.top(), min(y, geo.bottom() - h))
        panel.move(x, y)

    def _hide_tip_panel(self) -> None:
        if self._tip_panel is not None and self._tip_panel.isVisible():
            self._tip_panel.hide()
        self._tip_timer.stop()
        self._tip_tick.stop()
        self._hover_grace.stop()

    def _in_hover_zone(self, pos: QPoint) -> bool:
        """判断全局坐标是否落在「悬停区」内。

        悬停区 = 窗口矩形向外扩展 ``HOVER_MARGIN`` 像素，用来容忍
        指针在窗口边缘的轻微抖动。扩展热区（hit_pad）已经在窗口矩形内，
        因此进入判定依旧宽松，而离开判定保持收紧。
        """
        m = HOVER_MARGIN
        r = self.frameGeometry()
        return (r.left() - m <= pos.x() <= r.right() + m
                and r.top() - m <= pos.y() <= r.bottom() + m)

    def _check_hover_grace(self) -> None:
        """轮询：指针一旦离开悬停区就立刻收起提示。

        这里**只做收起判定**，不重新定位面板。旧实现会把"指针落在
        提示面板矩形内"也算作悬停 —— 但面板设了
        ``WA_TransparentForMouseEvents``，用户永远不会真的悬停在它
        上面；而面板原先又定位在光标右下角，光标一移动就极易落进
        面板矩形，形成"弹窗怎么也不消失"的死循环。
        """
        if self._tip_panel is None or not self._tip_panel.isVisible():
            self._hover_grace.stop()
            return
        if self._in_hover_zone(QCursor.pos()):
            return
        self._hide_tip_panel()

    # ---------------- 绘制 ----------------

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 只绘制视觉层，热区保持完全透明
        self._draw_onair(p)
        for kind in self._visible_kinds:
            x, y, w, h = self._bar_rects[kind]
            self._draw_bar(p, x, y, w, h, kind)
        if getattr(self, "_mimo_visible", False) and self._mimo_rect:
            x, y, w, h = self._mimo_rect
            self._draw_bar(p, x, y, w, h, MIMO_KIND)

    def _draw_onair(self, p: QPainter) -> None:
        """绘制左侧正方形 ONAIR 灯。

        规格：
        - 边长 = 三条进度条的视觉总高度（正方形）
        - 圆角矩形 + 深灰色边线
        - 背景：有消耗时亮橙，否则浅灰
        - "ON" / "AIR" 两行居中，Arial 黑色粗体
        """
        x, y, s, _ = self._lamp_rect
        radius = max(3.0, s * 0.16)
        rect = QRectF(x, y, s, s)

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        p.fillPath(path, QColor(ONAIR_ON_BG if self._onair else ONAIR_OFF_BG))
        p.setPen(QPen(QColor(ONAIR_BORDER), max(1.2, s * 0.045)))
        p.drawPath(path)

        font = QFont("Arial")
        font.setBold(True)
        font.setPixelSize(max(7, int(round(s * 0.27))))
        p.setFont(font)
        p.setPen(QColor(ONAIR_TEXT))
        line_h = max(8, int(round(s * 0.34)))
        top = y + (s - line_h * 2) / 2.0
        for i, text in enumerate(("ON", "AIR")):
            p.drawText(QRectF(x, top + i * line_h, s, line_h),
                       Qt.AlignmentFlag.AlignCenter, text)

    def _draw_bar(self, p: QPainter, x: int, y: int, bw: int, bh: int,
                  kind: str) -> None:
        """绘制单条进度条：轨道 + 已用部分。

        无底板形态下，轨道必须同时在浅色与深色壁纸上可见，
        因此采用"深色外描边 + 浅色内描边"的双描边策略：
        浅色壁纸上靠深色描边界定边界，深色壁纸上靠浅色描边界定边界。

        **描边宽度随条高自适应**：细条若仍用 1.6px 的固定描边，
        描边会把条形本身糊满（2px 的条只剩 1px 实体），反而看不出进度。
        因此这里按条高比例收窄描边，最细时退化为 0.5px 的发丝线。
        """
        radius = bh / 2.0
        rect = QRectF(x, y, bw, bh)

        color = self._usage_color(kind)

        # 描边宽度：条高越大描边越明显，细条则收窄到发丝级
        stroke = max(0.5, min(1.6, bh * 0.16))
        inner_stroke = max(0.4, stroke * 0.75)
        # 内描边的内缩量也要跟着描边宽度走，否则会互相啃噬
        inset = stroke * 0.5

        # ---- 轨道底：半透明灰，让空槽有体积感 ----
        track = QPainterPath()
        track.addRoundedRect(rect, radius, radius)
        p.fillPath(track, QColor(128, 128, 135, 110))

        # ---- 轨道描边：深色在外、浅色在内，双壁纸通用 ----
        p.setPen(QPen(QColor(0, 0, 0, 170), stroke))
        p.drawPath(track)

        inner = QRectF(rect).adjusted(inset, inset, -inset, -inset)
        inner_track = QPainterPath()
        inner_track.addRoundedRect(inner, max(0.5, radius - inset),
                                   max(0.5, radius - inset))
        p.setPen(QPen(QColor(255, 255, 255, 150), inner_stroke))
        p.drawPath(inner_track)

        u = self.usages.get(kind)
        if self.errors.get(kind) or u is None or not u.has_usage or u.unlimited:
            return

        # ---- 已用部分 ----
        #
        # 语义：**满格 = 额度充足**，条形从右向左被"吃掉"。
        # 因此填充块右对齐，长度正比于**剩余**百分比：
        #   剩余 100% -> 整条填满（绿色）
        #   剩余 0%   -> 完全为空
        # 这样「条有多长」与 hover 里的百分比严格对应，无需心算。
        rem = max(0.0, min(100.0, u.remaining_percent if u.remaining_percent
                            is not None else (100.0 - (u.used_percent or 0.0))))
        ratio = rem / 100.0
        fill_w = int(round(bw * ratio))
        # 极细条上强制最小填充宽度，否则 1~2% 的余量完全看不见。
        # 但**额度耗尽（0%）时必须完全为空** —— 这是「空=0%」语义的底线，
        # 不能因为最小宽度而在末尾留下一截残色。
        if rem > 0:
            fill_w = max(min(bw, max(bh, 2)), fill_w)
        else:
            fill_w = 0
        if fill_w > 0:
            # 右对齐：填充块贴着条的右端，向左延伸
            fill_x = x + bw - fill_w
            fill = QPainterPath()
            fill.addRoundedRect(QRectF(fill_x, y, fill_w, bh), radius, radius)
            p.fillPath(fill, color)

            # 填充块同样加一圈深色描边，保证在深色壁纸上依然有清晰边界
            p.setPen(QPen(QColor(0, 0, 0, 160), inner_stroke))
            p.drawPath(fill)

    # ---------------- 交互 ----------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_offset = (event.globalPosition().toPoint()
                                 - self.frameGeometry().topLeft())
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            # 开始拖动时收起提示，避免面板跟着乱晃
            self._tip_timer.stop()
            self._hide_tip_panel()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.moved.emit(self.x(), self.y())
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:
        # 悬停时确保提示已是最新的（重置倒计时会随时间变化）
        self._refresh_tooltip()
        # 延时再显示：鼠标快速扫过热区时不必闪一下提示
        if not self._tip_timer.isActive():
            self._tip_timer.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        # 已经跑远则立即收起，不留在桌面上；只是轻微划出边缘时
        # 交给 _hover_grace 轮询（面板可见期间一直在跑）处理，避免抖动闪断。
        if self._tip_panel is not None and self._tip_panel.isVisible():
            if not self._in_hover_zone(QCursor.pos()):
                self._hide_tip_panel()
        else:
            self._tip_timer.stop()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
        else:
            # 面板锚定在窗口附近，鼠标在热区内移动时不重定位，
            # 否则弹窗会一直追着光标跑。
            super().mouseMoveEvent(event)

    # ---------------- 位置 ----------------

    def _clamp_to_screen(self, x: int, y: int):
        """把窗口位置钳制到所在屏幕的可见范围内。

        窗口尺寸变化后必须重新钳制：变宽时右缘会跑出屏幕，
        用户只看到没变化的一小截，会误以为「宽度没生效」。

        语义是「窗口**完整可见**」—— 注意 ``availableGeometry().right()``
        是开区间上界（等于 left + width），不能直接拿来减边距，
        否则仍会允许右缘出界。

        以窗口**中心点**所在的屏幕为准 —— 这样多屏场景下
        拖到副屏的窗口不会因为主屏钳制而被拽回来。
        """
        screen = QApplication.screenAt(QPoint(x + self.width() // 2,
                                               y + self.height() // 2))
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is None:
            return x, y
        geo = screen.availableGeometry()
        w, h = self.width(), self.height()

        # 窗口比屏幕还宽/高时无法完整可见，此时只保证左上角在屏内
        if w >= geo.width():
            x = geo.left()
        else:
            # 语义是「完整可见」：进度条变宽后若右缘出界，
            # 用户只看到没变化的一小截，会误以为「宽度没生效」。
            x = max(geo.left(), min(x, geo.right() - w))
        if h >= geo.height():
            y = geo.top()
        else:
            y = max(geo.top(), min(y, geo.bottom() - h))
        return x, y

    def restore_position(self, pos) -> None:
        """从配置恢复位置；无效时按主屏右下角排列。"""
        try:
            if pos and len(pos) == 2 and pos[0] is not None and pos[1] is not None:
                x, y = int(pos[0]), int(pos[1])
                x, y = self._clamp_to_screen(x, y)
                self.move(x, y)
                self._positioned = True
                return
        except (TypeError, ValueError):
            pass
        self._default_position()
        self._positioned = True

    def _default_position(self) -> None:
        """默认位置：主屏右下角。"""
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        x = geo.right() - self.width() - 24
        y = geo.bottom() - self.height() - 24
        self.move(x, max(geo.top(), y))

    def set_click_through(self, enabled: bool) -> None:
        """切换鼠标穿透（开启后无法拖动与悬停提示）。"""
        self._click_through = enabled
        self.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, bool(enabled)
        )
        if enabled:
            # 穿透后收不到鼠标事件，已显示的提示必须撤掉
            self._tip_timer.stop()
            self._hide_tip_panel()

    # ---------------- 右键菜单 ----------------

    def contextMenuEvent(self, event) -> None:
        self.menuRequested.emit(event.globalPos(), "bars")
        event.accept()


class BannerController(QObject):
    """管理进度条窗口。

    窗口是**独立顶层窗口**（无 Qt 父对象），这样才能显示在桌面任意位置、
    不被其他窗口遮挡或裁剪。
    """

    def __init__(self, cfg, store) -> None:
        super().__init__()
        self.cfg = cfg
        self.store = store

        self.window = BannerWindow(cfg)
        self.window.moved.connect(self.on_moved)
        self.window.menuRequested.connect(self.show_context_menu)
        self.window.restore_position(store.get("pos_bars", [None, None]))
        self.window.show()

    # 兼容旧接口：外部按 kind 访问
    @property
    def banners(self) -> dict:
        """保留按 kind 访问的视图，实际只有一个窗口。"""
        return {k: self.window for k in KINDS}

    def is_enabled(self, kind: str) -> bool:
        key = VISIBILITY_KEYS.get(kind)
        return bool(getattr(self.cfg, key, True)) if key else True

    def apply_config(self) -> None:
        """配置变更后重新应用外观与可见性。"""
        self.window.cfg = self.cfg
        self.window._apply_appearance()
        self.window.set_click_through(bool(self.cfg.click_through))
        self.window._refresh_tooltip()
        self.window.update()

    def update_usage(self, snap: UsageSnapshot) -> None:
        self.window.update_usage(snap)

    def update_deepseek(self, usage=None, error: str = "",
                        kind: str = "network") -> None:
        self.window.update_deepseek(usage, error, kind)

    def update_mimo(self, usage=None, ahead=None, error: str = "",
                    kind: str = "network") -> None:
        self.window.update_mimo(usage, ahead, error, kind)

    def set_onair(self, active: bool) -> None:
        self.window.set_onair(active)

    def update_error(self, message: str, kind: str = "network") -> None:
        self.window.update_error(message, kind)

    def on_moved(self, x: int, y: int) -> None:
        self.store.update({"pos_bars": [x, y]})

    def show_context_menu(self, global_pos: QPoint, kind: str) -> None:
        """由窗口的右键事件触发，转发给外部弹菜单。"""
        parent = self.parent()
        if parent is not None and hasattr(parent, "show_context_menu"):
            parent.show_context_menu(global_pos, kind)

    def close_all(self) -> None:
        self.window.close()
