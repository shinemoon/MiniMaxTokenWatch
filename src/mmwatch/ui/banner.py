"""透明置顶用量条窗口。

设计要点：

- **无面板**：不绘制圆角底板，窗口本体只有两条进度条本身。
  为了让轨道在任何壁纸上都能辨识，轨道采用"半透明浅色 + 深色描边"的双层绘制，
  而不是单一颜色填充——否则在深色壁纸上浅色轨道会消失在背景里。
- **单窗口双条**：两条进度条（5 小时窗口 / 每周窗口）位于同一个顶层窗口内，
  因此天然作为一个整体，拖动时一起移动。
- **信息延迟展示**：常驻界面只呈现进度条本身，用度百分比与重置倒计时
  在鼠标悬停时以提示框（tooltip）呈现，保持桌面整洁。
- **独立顶层窗口**：不设 Qt 父对象，避免被父窗口裁剪；
  与控制器之间通过信号通信。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, QPoint, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QMouseEvent, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import QApplication, QWidget

from ..api import UsageSnapshot, WindowUsage
from ..config import effective_hit_pad, effective_size

#: 两条进度条的固定顺序
KINDS = ("interval", "weekly")

#: 窗口标题（tooltip 与错误提示中区分两个条目用）
WINDOW_TITLES = {
    "interval": "5 小时窗口",
    "weekly": "每周窗口",
}


class BannerWindow(QWidget):
    """用量进度条窗口。

    一个窗口内纵向排列两条进度条：
      - 上：5 小时滚动窗口
      - 下：每周窗口

    两者作为一个整体随鼠标拖动而移动。
    """

    #: 拖动结束后发出，携带新位置
    moved = Signal(int, int)
    #: 请求显示右键菜单，携带全局坐标
    menuRequested = Signal(QPoint, str)

    def __init__(self, cfg, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.usages: dict = {k: None for k in KINDS}   # kind -> WindowUsage
        self.errors: dict = {k: "" for k in KINDS}       # kind -> 错误文案
        self.error_kind: str = ""

        self._dragging = False
        self._drag_offset = QPoint()
        #: 是否已定位到屏幕上。定位前不做位置钳制（窗口还没位置）。
        self._positioned = False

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
        - **视觉层**：真正画出来的进度条，位置紧凑。
        - **热区层**：透明的额外边距，把鼠标可命中范围扩展到
          条形之外，避免细条难以悬停/点中。

        热区完全透明，不影响外观观感。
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

        # 热区边距：每条条上下各扩展 hit_pad px，鼠标在条形附近即可命中。
        # 配置为 0 时按条高自动推算，保证细条也有足够的可点区域。
        self._hit_pad = effective_hit_pad(c, self._bar_h)

        self._visible_kinds = [k for k in KINDS if self._is_enabled(k)]
        if not self._visible_kinds:
            self._visible_kinds = [KINDS[0]]

        n = len(self._visible_kinds)
        # 视觉内容高度
        visual_h = self._margin * 2 + n * self._bar_h + (n - 1) * self._gap
        # 窗口高度 = 视觉高度 + 上下热区
        h = visual_h + self._hit_pad * 2
        w = self._bar_w + self._margin * 2 + self._hit_pad * 2
        self._visual_h = visual_h
        self.setFixedSize(w, h)
        self.updateGeometry()

        # 记录每条条的视觉位置（相对控件左上角），热区内缩后绘制
        self._bar_rects = {}
        y = self._hit_pad + self._margin
        for kind in self._visible_kinds:
            self._bar_rects[kind] = (self._hit_pad + self._margin, y,
                                     self._bar_w, self._bar_h)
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
        if kind == "interval":
            return bool(self.cfg.show_interval_bar)
        return bool(self.cfg.show_weekly_bar)

    # ---------------- 颜色 ----------------

    def _usage_color(self, kind: str) -> QColor:
        """按剩余量返回颜色：绿 -> 黄 -> 红。"""
        if self.errors.get(kind):
            return QColor("#E5484D")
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
        """用一次查询结果更新所有进度条。"""
        if snap.error:
            for k in KINDS:
                self.errors[k] = snap.error
            self.error_kind = snap.error_kind
        else:
            self.errors = {k: "" for k in KINDS}
            self.error_kind = ""
            self.usages["interval"] = snap.interval
            self.usages["weekly"] = snap.weekly
        self._refresh_tooltip()
        self.update()

    def update_error(self, message: str, kind: str = "network") -> None:
        for k in KINDS:
            self.errors[k] = message
        self.error_kind = kind
        self._refresh_tooltip()
        self.update()

    def clear_error(self) -> None:
        self.errors = {k: "" for k in KINDS}
        self.error_kind = ""
        self._refresh_tooltip()
        self.update()

    # ---------------- 提示内容 ----------------

    def _line_text(self, kind: str) -> str:
        """构造某个条目的提示文本。"""
        title = WINDOW_TITLES[kind]
        err = self.errors.get(kind)
        if err:
            return f"{title}：{err}"

        u = self.usages.get(kind)
        if u is None:
            return f"{title}：等待数据…"
        if u.unlimited:
            return f"{title}：无限额"
        if not u.has_usage:
            return f"{title}：用量未知"

        parts = [f"{title}：已用 {u.used_percent:.0f}%"]
        if u.remaining_percent is not None:
            parts.append(f"剩余 {u.remaining_percent:.0f}%")
        if u.reset_text:
            parts.append(u.reset_text)
        return "  |  ".join(parts)

    def _refresh_tooltip(self) -> None:
        """更新悬停提示：两条信息合并展示。"""
        lines = [self._line_text(k) for k in self._visible_kinds]
        tip = "\n".join(lines)
        tip += "\n拖动可整体移动，右键打开菜单"
        self.setToolTip(tip)

    # ---------------- 绘制 ----------------

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 只绘制视觉层，热区保持完全透明
        for kind in self._visible_kinds:
            x, y, w, h = self._bar_rects[kind]
            self._draw_bar(p, x, y, w, h, kind)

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
        ratio = max(0.0, min(1.0, (u.used_percent or 0.0) / 100.0))
        # 极细条上强制最小填充宽度，否则 1~2% 的用量完全看不见
        fill_w = max(min(bw, max(bh, 2)), int(round(bw * ratio)))
        fill = QPainterPath()
        fill.addRoundedRect(QRectF(x, y, fill_w, bh), radius, radius)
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
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
        else:
            super().mouseMoveEvent(event)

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
        super().enterEvent(event)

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
        return {"interval": self.window, "weekly": self.window}

    def is_enabled(self, kind: str) -> bool:
        if kind == "interval":
            return bool(self.cfg.show_interval_bar)
        return bool(self.cfg.show_weekly_bar)

    def apply_config(self) -> None:
        """配置变更后重新应用外观与可见性。"""
        self.window.cfg = self.cfg
        self.window._apply_appearance()
        self.window.set_click_through(bool(self.cfg.click_through))
        self.window._refresh_tooltip()
        self.window.update()

    def update_usage(self, snap: UsageSnapshot) -> None:
        self.window.update_usage(snap)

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
