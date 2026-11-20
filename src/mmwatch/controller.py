"""主控制器：整合定时刷新、托盘、设置联动与后台线程。

架构：
- QApplication 主线程负责 UI 与定时器。
- 网络请求在 QThread 工作线程中执行，避免阻塞界面。
- 结果通过信号回传主线程更新 banner。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import (QObject, QPoint, QRunnable, Qt, QThreadPool, QTimer,
                            Signal, Slot)
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from .api import ApiError, MiniMaxUsageClient, UsageSnapshot
from .autostart import is_autostart_enabled, set_autostart
from .config import ConfigStore
from .ui.banner import BannerController
from .ui.settings_dialog import SettingsDialog


# ---------------- 后台查询线程 ----------------

class _FetchSignals(QObject):
    """QRunnable 不是 QObject，无法直接定义信号。

    用一个独立的 QObject 承载信号，并转移到主线程发出。
    """

    finished = Signal(object)   # UsageSnapshot
    failed = Signal(str, str)    # message, kind


class _FetchTask(QRunnable):
    """在后台线程池中执行一次用量查询。

    通过 QThreadPool 调度，保证网络请求不阻塞 UI 线程。
    历史状态 ``_history`` 由调用方持有并在各任务间共享，
    以便跨次采样推断计数字段语义。
    """

    def __init__(self, cfg, history: dict) -> None:
        super().__init__()
        self._api_key = cfg.api_key
        self._region = cfg.region
        self._group_id = cfg.group_id
        self._timeout = cfg.timeout
        self._history = history

        self.signals = _FetchSignals()
        self.setAutoDelete(True)

    @Slot()
    def run(self) -> None:
        client = MiniMaxUsageClient(self._api_key, self._region,
                                    self._group_id, self._timeout,
                                    history=self._history)
        try:
            snap = client.fetch()
            self.signals.finished.emit(snap)
        except ApiError as e:
            self.signals.failed.emit(e.message, e.kind)
        except Exception as e:  # noqa: BLE001
            self.signals.failed.emit(f"未知错误：{e}", "network")
        finally:
            client.close()


# ---------------- 应用主体 ----------------

class Controller(QObject):
    """应用主控对象。"""

    def __init__(self, app, store: ConfigStore) -> None:
        super().__init__()
        self.app = app
        self.store = store
        self.cfg = store.cfg
        self._dialog: Optional[SettingsDialog] = None
        self._last_snap: Optional[UsageSnapshot] = None
        self._last_reset_at = {"interval": None, "weekly": None}

        # ---- banner ----
        self.banners = BannerController(self.cfg, self.store)
        # 让 BannerController 的父对象指向 Controller，
        # 其 show_context_menu 才能回落到 Controller 的实现
        self.banners.setParent(self)
        self._apply_topmost()

        # ---- 后台查询 ----
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        # 计数字段语义推断所需的跨次采样历史（各线程共享同一字典）
        self._history: dict = {}
        self._inflight = False
        self._req_id = 0

        # ---- 定时器 ----
        self._timer = QTimer(self)
        self._timer.setInterval(max(15, int(self.cfg.refresh_interval)) * 1000)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()

        # ---- 托盘 ----
        self.tray = QSystemTrayIcon(self._make_icon(), self)
        self.tray.setToolTip("MiniMax Token 用量监控")
        self._build_tray_menu()
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

        # 首次立即刷新
        QTimer.singleShot(300, self.refresh)

    # ---------------- 图标 ----------------

    def _make_icon(self) -> QIcon:
        """程序化生成托盘图标：一个双色环形仪表。"""
        pm = QPixmap(64, 64)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QColor("#30A46C"))
        p.drawArc(4, 4, 56, 56, 0, 270 * 16)
        p.setPen(QColor("#F5A524"))
        p.drawArc(4, 4, 56, 56, 270 * 16, 90 * 16)
        p.end()
        return QIcon(pm)

    # ---------------- 托盘菜单 ----------------

    def _build_tray_menu(self) -> None:
        menu = QMenu()
        self._menu = menu

        act_refresh = QAction("立即刷新", menu)
        act_refresh.triggered.connect(self.refresh)
        menu.addAction(act_refresh)

        act_settings = QAction("设置…", menu)
        act_settings.triggered.connect(self.open_settings)
        menu.addAction(act_settings)

        menu.addSeparator()

        self.act_visible_interval = QAction("显示 5 小时窗口", menu, checkable=True)
        self.act_visible_interval.setChecked(self.cfg.show_interval_bar)
        self.act_visible_interval.triggered.connect(
            lambda on: self._toggle_visible("interval", on))
        menu.addAction(self.act_visible_interval)

        self.act_visible_weekly = QAction("显示每周窗口", menu, checkable=True)
        self.act_visible_weekly.setChecked(self.cfg.show_weekly_bar)
        self.act_visible_weekly.triggered.connect(
            lambda on: self._toggle_visible("weekly", on))
        menu.addAction(self.act_visible_weekly)

        self.act_topmost = QAction("始终置顶", menu, checkable=True)
        self.act_topmost.setChecked(self.cfg.always_on_top)
        self.act_topmost.triggered.connect(self._toggle_topmost)
        menu.addAction(self.act_topmost)

        menu.addSeparator()

        act_autostart = QAction("开机自启动", menu, checkable=True)
        act_autostart.setChecked(is_autostart_enabled())
        act_autostart.triggered.connect(self._toggle_autostart)
        menu.addAction(act_autostart)

        menu.addSeparator()

        act_quit = QAction("退出", menu)
        act_quit.triggered.connect(self.quit)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.open_settings()

    # ---------------- 动作 ----------------

    def _toggle_visible(self, kind: str, on: bool) -> None:
        """显示/隐藏某一条进度条。

        两条条在同一个窗口里，隐藏其中一条只会改变窗口高度，
        不会影响整体位置。
        """
        key = f"show_{kind}_bar"
        self.store.update({key: on})
        self.cfg = self.store.cfg
        self.banners.cfg = self.cfg
        self.banners.apply_config()
        if kind == "interval":
            self.act_visible_interval.setChecked(on)
        else:
            self.act_visible_weekly.setChecked(on)

    def _toggle_topmost(self, on: bool) -> None:
        self.store.update({"always_on_top": on})
        self.cfg = self.store.cfg
        self._apply_topmost()
        self.act_topmost.setChecked(on)

    def _apply_topmost(self) -> None:
        """应用置顶标志。

        注意：这里必须尊重用户对各条目的显隐选择，
        不能无条件 show()，否则会覆盖"隐藏某条进度条"的选择。
        """
        on = bool(self.cfg.always_on_top)
        w = self.banners.window
        flags = w.windowFlags()
        if on:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowType.WindowStaysOnTopHint
        # setWindowFlags 会隐藏窗口，需按配置重新决定显隐
        w.setWindowFlags(flags)
        w.setVisible(True)

    def _toggle_autostart(self, on: bool) -> None:
        ok = set_autostart(on)
        if not ok:
            QMessageBox.warning(self.banners, "提示", "设置开机自启失败，请检查权限。")

    def open_settings(self) -> None:
        """打开设置对话框。

        对话框是**单例复用**的（关闭不销毁），因此这里必须区分两种状态：
        - 已存在且可见 → 提到前台
        - 已存在但已隐藏（用户之前关闭过）→ 重新 show()

        只调 raise_()/activateWindow() 是不够的：Qt 的 raise_() 只调整
        已显示窗口的层叠顺序，对隐藏窗口无效，会导致「打开一次之后就
        再也打不开」。

        两种状态都要先 ``load_from_config()``：对话框持有的是创建时的配置
        引用，而配置可能被别的途径改过（托盘菜单切换显隐、拖动进度条改位置等）。
        不重载的话，打开时显示的是过期的值，用户会以为「设置没保存」。
        """
        if self._dialog is not None:
            try:
                # 无论可见与否，先把最新配置同步进界面
                self._dialog.cfg = self.cfg
                self._dialog.load_from_config()
                if self._dialog.isVisible():
                    self._dialog.raise_()
                    self._dialog.activateWindow()
                else:
                    self._dialog.show()
                    self._dialog.raise_()
                    self._dialog.activateWindow()
                return
            except RuntimeError:
                # 对话框已被 Qt 销毁（C++ 层面失效），重建一个
                self._dialog = None

        self._dialog = SettingsDialog(self.cfg, self.store, parent=None)
        self._dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        # 用信号连接而非 parent() 查找：对话框 parent=None，
        # 靠父对象回传回调会静默失效。
        self._dialog.applied.connect(self.on_settings_changed)
        self._dialog.resetPositionsRequested.connect(
            lambda: self._reset_position("bars"))
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()

    def show_context_menu(self, global_pos: QPoint, kind: str) -> None:
        """banner 右键菜单。"""
        menu = QMenu()
        act_refresh = menu.addAction("立即刷新")
        act_refresh.triggered.connect(self.refresh)
        menu.addSeparator()
        act_settings = menu.addAction("设置…")
        act_settings.triggered.connect(self.open_settings)
        act_reset = menu.addAction("重置此 banner 位置")
        act_reset.triggered.connect(lambda: self._reset_position(kind))
        menu.addSeparator()
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(self.quit)
        menu.exec(global_pos)

    def _reset_position(self, kind: str = "bars") -> None:
        """重置进度条窗口到默认位置。"""
        w = self.banners.window
        w._default_position()
        self.store.update({"pos_bars": [w.x(), w.y()]})

    # ---------------- 设置回调 ----------------

    def on_settings_changed(self, values: dict) -> None:
        """设置对话框应用后由 Controller 处理。"""
        self.cfg = self.store.cfg
        self.banners.cfg = self.cfg
        self.banners.apply_config()
        self._apply_topmost()

        self._timer.setInterval(max(15, int(self.cfg.refresh_interval)) * 1000)
        # 配置变更（尤其 API Key）后立即重查：
        # 作废仍在飞行的旧请求，避免其响应覆盖新配置下的结果
        self._req_id += 1
        self._inflight = False

        self.act_visible_interval.setChecked(self.cfg.show_interval_bar)
        self.act_visible_weekly.setChecked(self.cfg.show_weekly_bar)
        self.act_topmost.setChecked(self.cfg.always_on_top)

        # 配置变了（尤其是 API Key），立即重查
        self.refresh()

    # ---------------- 刷新 ----------------

    def refresh(self) -> None:
        """触发一次用量查询（在后台线程执行）。"""
        if not self.cfg.api_key:
            self.banners.update_error("未配置 API Key", "auth")
            return
        # 防重入：上一次请求未返回时不再发起新请求，避免任务堆积
        if self._inflight:
            return
        self._inflight = True
        self._req_id += 1
        req_id = self._req_id

        task = _FetchTask(self.cfg, self._history)
        task.signals.finished.connect(lambda s, rid=req_id: self._on_fetch_ok(s, rid))
        task.signals.failed.connect(lambda m, k, rid=req_id: self._on_fetch_fail(m, k, rid))
        # 保持 task 引用，避免被垃圾回收导致信号断开
        self._task = task
        try:
            self._pool.start(task)
        except Exception as e:  # noqa: BLE001
            self._inflight = False
            self.banners.update_error(f"刷新失败：{e}", "network")

    def _on_fetch_ok(self, snap: UsageSnapshot, req_id: int = -1) -> None:
        # 丢弃过期响应：配置变更后先前的请求即使后到也不应覆盖新结果
        if req_id != -1 and req_id != self._req_id:
            return
        self._inflight = False
        self._last_snap = snap
        self.banners.update_usage(snap)
        self._check_reset_notify(snap)
        self._update_tooltip(snap)

    def _on_fetch_fail(self, msg: str, kind: str, req_id: int = -1) -> None:
        if req_id != -1 and req_id != self._req_id:
            return
        self._inflight = False
        self.banners.update_error(msg, kind)

    def _check_reset_notify(self, snap: UsageSnapshot) -> None:
        """检测窗口重置并发送系统通知。"""
        if not self.cfg.notify_on_reset:
            return
        for kind, w in (("interval", snap.interval), ("weekly", snap.weekly)):
            if w is None or not w.reset_at:
                continue
            prev = self._last_reset_at.get(kind)
            if prev is not None and w.reset_at > prev:
                title = "MiniMax Token 用量"
                msg = f"{w.title}已重置，剩余 {w.remaining_percent:.0f}%" if w.has_usage \
                    else f"{w.title}已重置"
                self.tray.showMessage(title, msg, QSystemTrayIcon.MessageIcon.Information, 5000)
            self._last_reset_at[kind] = w.reset_at

    def _update_tooltip(self, snap: UsageSnapshot) -> None:
        """更新托盘提示。

        与 banner 的悬停提示保持同一套语义与格式（剩余额度 + 倒计时）。
        """
        parts = []
        for tag, u in (("5H", snap.interval), ("1W", snap.weekly)):
            if u is None or not u.has_usage:
                continue
            rem = u.remaining_percent
            if rem is None:
                rem = 100.0 - (u.used_percent or 0.0)
            parts.append(f"{tag}: {rem:.0f}%")
        text = "MiniMax Token 用量"
        if parts:
            text += " — " + " / ".join(parts)
        self.tray.setToolTip(text)

    # ---------------- 退出 ----------------

    def quit(self) -> None:
        self._timer.stop()
        self._pool.clear()
        self._pool.waitForDone(2000)
        self.tray.hide()
        self.banners.close_all()
        self.app.quit()
