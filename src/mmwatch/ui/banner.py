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

from PySide6.QtCore import QObject, QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QImage, QMouseEvent, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout,
                               QLabel, QToolTip, QVBoxLayout, QWidget)

from ..api import UsageSnapshot, WindowUsage
from ..config import effective_hit_pad, effective_size

#: 两条进度条的固定顺序
KINDS = ("interval", "weekly")

#: 窗口标题（tooltip 与错误提示中区分两个条目用）
WINDOW_TITLES = {
    "interval": "5 小时窗口",
    "weekly": "每周窗口",
}

#: 悬停提示用的短标签，格式形如 ``5H: 81%, 2.1h``
SHORT_TITLES = {
    "interval": "5H",
    "weekly": "1W",
}

#: 悬停宽限边距（像素）：指针离开窗口矩形这么多像素内，提示仍然保留。
#:
#: Windows 上窗口矩形之外的区域根本收不到鼠标事件，所以"更宽松的
#: hover"只能靠宽限实现 —— 而不是靠事件过滤器。
#: 指针从 banner 划向提示面板时，中间这段空隙也不会让提示闪断。
HOVER_MARGIN = 48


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
        #: 自定义悬停提示面板（QFrame），比系统 tooltip 更可控
        self._tip_panel: Optional[QFrame] = None
        self._tip_labels: list = []
        self._tooltip_lines: list = []
        #: 毛玻璃底图（桌面内容的模糊抓屏）
        self._tip_blur_bg = None
        self._tip_bg_label = None

        # 悬停延时：鼠标扫过热区时先不显示，停留一会儿再弹出
        self._tip_timer = QTimer(self)
        self._tip_timer.setSingleShot(True)
        self._tip_timer.setInterval(180)
        self._tip_timer.timeout.connect(self._show_tip_panel)

        # 悬停宽限：鼠标移出 banner 后不立刻收起，改为轮询判断
        # 指针是否仍停留在「窗口 + 额外余量」的范围内。
        # 这让悬停判定比窗口矩形宽松得多 —— 指针稍微划出去，
        # 或者从 banner 移到提示面板上时，提示都不会闪断。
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

        格式形如 ``5H: 81%, 2.1h`` —— 百分比为**剩余**额度，
        与进度条填充长度严格对应（条越满，剩余越多）。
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
        return f"{tag}: {rem:.0f}%, {self._format_remaining(u)}"

    def _refresh_tooltip(self) -> None:
        """更新悬停提示。

        只保留两条核心信息，各占一行；不再有"拖动可整体移动"等操作说明，
        保持面板克制。
        """
        lines = [self._line_text(k) for k in self._visible_kinds]
        self._tooltip_lines = lines
        self.setToolTip("\n".join(lines))
        # 自定义面板已显示时同步刷新内容
        if self._tip_panel is not None:
            self._update_tip_panel()

    # ---------------- 自定义悬停面板 ----------------

    def _build_tip_panel(self) -> QFrame:
        """构建悬停提示面板。

        外观走**毛玻璃**路线：
        - 底层用 ``QGraphicsBlurEffect`` 模糊背后的桌面内容
        - 叠一层高透明度的深色底，形成磨砂质感
        - 大圆角 + 细高光描边，模拟玻璃边缘的反光

        字体比常规略小（11px），配合更宽的左右留白，
        让面板显得精致而非笨重。
        """
        panel = QFrame()
        panel.setObjectName("mmwTipPanel")
        panel.setStyleSheet(
            "QFrame#mmwTipPanel {"
            "  background-color: rgba(30, 30, 34, 120);"
            "  border: 1px solid rgba(255, 255, 255, 70);"
            "  border-radius: 14px;"
            "}"
        )
        # 不接受焦点、不参与窗口激活，避免打断用户操作
        panel.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        panel.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        panel.setWindowFlags(
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )

        # 毛玻璃：模糊背后的桌面内容
        #
        # 注意 Windows 上 QGraphicsBlurEffect 只作用于**本控件自身**绘制的内容，
        # 并不会真的去采样桌面像素。要得到真正的背景模糊，
        # 需要抓取屏幕内容作为底图 —— 这里用较低分辨率抓屏后放大，
        # 天然得到柔和的模糊效果，同时开销可控。
        self._tip_blur_bg = self._grab_screen_blur()
        if self._tip_blur_bg is not None:
            blurred = QLabel(panel)
            self._tip_bg_label = blurred

        layout = QVBoxLayout(panel)
        # 左右留白加大，让文字不贴边
        layout.setContentsMargins(18, 9, 18, 9)
        layout.setSpacing(3)

        self._tip_labels = []
        for _ in range(2):
            lbl = QLabel()
            lbl.setStyleSheet(
                "color: #F5F5F7;"
                "font-family: 'Segoe UI', 'Microsoft YaHei UI';"
                "font-size: 11px;"
                "background: transparent;"
            )
            layout.addWidget(lbl)
            self._tip_labels.append(lbl)

        self._update_tip_panel()
        return panel

    @staticmethod
    def _grab_screen_blur():
        """抓取光标附近的屏幕内容并做模糊，作为毛玻璃底图。

        低分辨率抓取 + 放大 + 高斯模糊，可以得到柔和的磨砂质感，
        开销远低于全屏实时模糊。
        """
        try:
            screen = QApplication.primaryScreen()
            if screen is None:
                return None
            geo = screen.availableGeometry()
            # 只抓光标附近的一小块，够面板用即可
            region_w, region_h = 260, 120
            x = max(geo.left(), min(QCursor.pos().x() - region_w // 2,
                                    geo.right() - region_w))
            y = max(geo.top(), min(QCursor.pos().y() - region_h // 2,
                                   geo.bottom() - region_h))
            pm = screen.grabWindow(0, x, y, region_w, region_h)
            if pm.isNull():
                return None
            # 缩小再放大 = 天然模糊
            small = pm.scaled(region_w // 8, region_h // 8,
                              Qt.AspectRatioMode.IgnoreAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
            blurred = small.scaled(region_w, region_h,
                                   Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation)
            # 叠一层暗色，保证白字可读（面板底色本身也会再叠一层）
            p = QPainter(blurred)
            p.fillRect(blurred.rect(), QColor(24, 24, 28, 90))
            p.end()
            return blurred
        except Exception:  # noqa: BLE001
            return None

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

    def _apply_blur_bg(self, panel: Optional[QFrame] = None) -> None:
        """把模糊底图按圆角裁切后铺到面板上。

        底图若直接铺满，会盖掉面板自身的圆角与高光描边 —— 所以这里
        用一张带圆角 alpha 蒙版的图，并且内缩 1px，让描边完整露出。
        """
        panel = panel or self._tip_panel
        if panel is None or self._tip_bg_label is None \
                or self._tip_blur_bg is None:
            return
        w = max(1, panel.width())
        h = max(1, panel.height())
        radius = 13  # 比面板的 14px 圆角略小，避免溢出边缘
        mask = QImage(w, h, QImage.Format.Format_ARGB32)
        mask.fill(Qt.GlobalColor.transparent)
        mp = QPainter(mask)
        mp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        mp.setPen(Qt.PenStyle.NoPen)
        mp.setBrush(QColor(255, 255, 255, 255))
        mp.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), radius, radius)
        mp.end()

        scaled = self._tip_blur_bg.scaled(
            w - 2, h - 2,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation).toImage()
        composed = QImage(w, h, QImage.Format.Format_ARGB32)
        composed.fill(Qt.GlobalColor.transparent)
        cp = QPainter(composed)
        cp.drawImage(1, 1, scaled)
        cp.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        cp.drawImage(0, 0, mask)
        cp.end()

        self._tip_bg_label.setPixmap(QPixmap.fromImage(composed))
        self._tip_bg_label.setGeometry(panel.rect())
        self._tip_bg_label.lower()

    def _keep_bg_behind(self) -> None:
        """确保毛玻璃底图始终绘制在文字下方。

        ``lower()`` 只调整同级控件的层叠顺序，而面板里还挂着布局管理的
        文字标签 —— 因此每次都要把底图压到最底层。
        """
        if self._tip_bg_label is None or self._tip_panel is None:
            return
        self._tip_bg_label.setGeometry(self._tip_panel.rect())
        self._tip_bg_label.lower()

    def _show_tip_panel(self) -> None:
        """在鼠标位置附近显示提示面板。"""
        if self._tip_panel is None:
            self._tip_panel = self._build_tip_panel()
        self._update_tip_panel()
        if not self._tip_panel.isVisible():
            self._tip_panel.adjustSize()
            self._tip_panel.show()
        # 尺寸确定后再套毛玻璃底图（底图需要按面板实际尺寸做圆角裁切）
        self._refresh_blur_bg()
        if not self._tip_tick.isActive():
            self._tip_tick.start()
        # 定位到鼠标右下角，靠近屏幕边缘时自动翻转
        self._position_tip_panel()

    def _refresh_blur_bg(self) -> None:
        """重新抓取模糊底图并铺满面板。"""
        if self._tip_panel is None:
            return
        # 抓屏期间先把面板藏起来，否则会把自己的内容也抓进底图
        was_visible = self._tip_panel.isVisible()
        if was_visible:
            self._tip_panel.hide()
        pm = self._grab_screen_blur()
        if pm is None:
            if was_visible:
                self._tip_panel.show()
            return
        self._tip_blur_bg = pm
        if self._tip_bg_label is None:
            self._tip_bg_label = QLabel(self._tip_panel)
        self._apply_blur_bg()
        if was_visible:
            self._tip_panel.show()
            self._keep_bg_behind()

    def _position_tip_panel(self, anchor: Optional[QPoint] = None) -> None:
        """把提示面板放到鼠标附近，并保证不出屏。

        ``anchor`` 为空时使用当前光标位置。
        """
        panel = self._tip_panel
        if panel is None:
            return
        cursor = QPoint(anchor) if anchor is not None else QCursor.pos()
        screen = QApplication.screenAt(cursor) or QApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else None

        x = cursor.x() + 14
        y = cursor.y() + 18
        if geo is not None:
            w, h = panel.width(), panel.height()
            if x + w > geo.right():
                x = cursor.x() - w - 14
            if y + h > geo.bottom():
                y = cursor.y() - h - 18
            x = max(geo.left(), min(x, geo.right() - w))
            y = max(geo.top(), min(y, geo.bottom() - h))
        panel.move(x, y)
        # 底图需铺满面板
        self._keep_bg_behind()

    def _hide_tip_panel(self) -> None:
        if self._tip_panel is not None and self._tip_panel.isVisible():
            self._tip_panel.hide()
        self._tip_tick.stop()
        self._hover_grace.stop()

    def _in_hover_zone(self, pos: QPoint) -> bool:
        """判断全局坐标是否落在「宽松悬停区」内。

        宽松悬停区 = 窗口矩形向外再扩展 ``hover_margin`` 像素。
        这样指针即使划出 banner 一小段距离，提示也不会立刻消失。
        """
        m = HOVER_MARGIN
        r = self.frameGeometry()
        return (r.left() - m <= pos.x() <= r.right() + m
                and r.top() - m <= pos.y() <= r.bottom() + m)

    def _check_hover_grace(self) -> None:
        """轮询：指针是否已彻底离开宽松悬停区。"""
        if self._tip_panel is None or not self._tip_panel.isVisible():
            self._hover_grace.stop()
            return
        cursor = QCursor.pos()
        # 指针在 banner 上，或在提示面板上，都算还在悬停
        if self._in_hover_zone(cursor):
            self._position_tip_panel()
            return
        if self._tip_panel.geometry().contains(cursor):
            return
        self._hide_tip_panel()
        self._hover_grace.stop()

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
        # 不立刻收起：启动宽限轮询，若指针只是稍微划出去（或移到提示面板上），
        # 提示保持不变。判定见 _check_hover_grace。
        if self._tip_panel is not None and self._tip_panel.isVisible():
            if not self._hover_grace.isActive():
                self._hover_grace.start()
        else:
            self._tip_timer.stop()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
        else:
            # 鼠标在热区内移动时，面板跟着走，避免"指针滑出面板就消失"
            if self._tip_panel is not None and self._tip_panel.isVisible():
                self._position_tip_panel()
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
