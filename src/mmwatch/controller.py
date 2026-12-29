"""主控制器：整合定时刷新、托盘、设置联动与后台线程。

架构：
- QApplication 主线程负责 UI 与定时器。
- MiniMax 用量、DeepSeek 余额、MiMo 年度额度**三路并行**在线程池中查询，
  互不阻塞。
- 结果按「检测轮次」聚合：一轮内三路都返回后，统一更新界面并
  与上一轮比较，判定 ONAIR 灯是否点亮。

ONAIR 判据是「任意一条对应的**已消耗量**增加」：

两家平台都没有公开「已耗费 token 数」的接口，因此三条各用可获得的
最细粒度消耗口径（显示完全不受影响）：

- MiniMax 两条：``/v1/token_plan/remains`` 的额度计数
  （``total_count`` / ``usage_count``，点数或次数），无计数时退化为
  ``used_percent`` / ``100 - remaining_percent``。
- DeepSeek 一条：``满格基准 - 原样余额``（已消耗金额，Decimal 精确），
  与余额下降严格等价。
- MiMo 一条：``quota.used_credits``（年度已用积分，Decimal 整数精度）。

全部用 Decimal 无损比较，无阈值：任意幅度的消耗增量都会点亮。
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Optional

from PySide6.QtCore import (QObject, QPoint, QRunnable, Qt, QThreadPool, QTimer,
                            Signal, Slot)
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from .api import ApiError, MiniMaxUsageClient, UsageSnapshot
from .autostart import is_autostart_enabled, set_autostart
from .config import ConfigStore
from .deepseek_api import (DeepSeekBalanceClient, DeepSeekSnapshot,
                           balance_to_consumed)
from .mimo_api import (MimoPlanClient, MimoSnapshot, mimo_to_usage,
                       progress_text, year_progress)
from .ui.banner import BannerController, KINDS
from .ui.settings_dialog import SettingsDialog


def _as_decimal(value) -> Optional[Decimal]:
    """把判定字典里的值无损转成 Decimal；无法转换返回 None。"""
    if isinstance(value, Decimal):
        return value
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


# ---------------- 后台查询线程 ----------------

class _FetchSignals(QObject):
    """QRunnable 不是 QObject，无法直接定义信号。

    用一个独立的 QObject 承载信号，并转移到主线程发出。
    """

    finished = Signal(object)   # UsageSnapshot
    failed = Signal(str, str)    # message, kind


class _FetchTask(QRunnable):
    """在后台线程池中执行一次 MiniMax 用量查询。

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
        # 自保：线程池调度期间 Controller 可能已丢弃对本 task 的引用，
        # 若 signals 随之被 GC，工作线程里 emit 会报
        # "Signal source has been deleted"。持有到 run 结束再释放。
        self._signals_ref = self.signals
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
            self._signals_ref = None


class _DeepSeekFetchTask(QRunnable):
    """在后台线程池中执行一次 DeepSeek 余额查询。"""

    def __init__(self, cfg) -> None:
        super().__init__()
        self._api_key = cfg.deepseek_api_key
        self._timeout = cfg.timeout
        self._full_balance = cfg.deepseek_full_balance
        self.signals = _FetchSignals()   # finished 携带 DeepSeekSnapshot
        self._signals_ref = self.signals
        self.setAutoDelete(True)

    @Slot()
    def run(self) -> None:
        client = DeepSeekBalanceClient(self._api_key, self._timeout,
                                       self._full_balance)
        try:
            snap = client.fetch()
            self.signals.finished.emit(snap)
        except ApiError as e:
            self.signals.failed.emit(e.message, e.kind)
        except Exception as e:  # noqa: BLE001
            self.signals.failed.emit(f"未知错误：{e}", "network")
        finally:
            client.close()
            self._signals_ref = None


class _MimoFetchTask(QRunnable):
    """在后台线程池中执行一次 MiMo 年度额度查询。"""

    def __init__(self, cfg) -> None:
        super().__init__()
        self._api_key = cfg.mimo_api_key
        self._cluster = cfg.mimo_cluster
        self._timeout = cfg.timeout
        self.signals = _FetchSignals()   # finished 携带 MimoSnapshot
        self._signals_ref = self.signals
        self.setAutoDelete(True)

    @Slot()
    def run(self) -> None:
        client = MimoPlanClient(self._api_key, self._cluster, self._timeout)
        try:
            snap = client.fetch()
            self.signals.finished.emit(snap)
        except ApiError as e:
            self.signals.failed.emit(e.message, e.kind)
        except Exception as e:  # noqa: BLE001
            self.signals.failed.emit(f"未知错误：{e}", "network")
        finally:
            client.close()
            self._signals_ref = None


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
        self._pool.setMaxThreadCount(4)
        # 计数字段语义推断所需的跨次采样历史（各线程共享同一字典）
        self._history: dict = {}
        self._inflight = False
        self._round_id = 0
        self._tasks: list = []
        #: 当前检测轮次的数据与完成标记
        self._round: dict = {}
        #: 上一轮各条目的剩余百分比（仅用于托盘/调试展示，不参与判定）
        self._prev_remaining: dict = {}
        #: 上一轮各条目的「已消耗量」-> (Decimal 值, 口径)。
        #: 口径是 count / percent / amount，前后两轮不一致时不比较，
        #: 以免端点回退或配置基准变化造成数值跳变误判。
        self._prev_consumed: dict = {}
        #: 上一轮 DeepSeek 的**原始精确余额**（Decimal），
        #: 作为消耗信号的兜底与调试依据
        self._prev_balance_dec = None

        # ---- 定时器 ----
        self._timer = QTimer(self)
        self._timer.setInterval(max(15, int(self.cfg.refresh_interval)) * 1000)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()

        # ---- 托盘 ----
        self.tray = QSystemTrayIcon(self._make_icon(), self)
        self.tray.setToolTip("额度用量监控")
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

        self.act_visible_deepseek = QAction("显示 DeepSeek 余额", menu, checkable=True)
        self.act_visible_deepseek.setChecked(self.cfg.show_deepseek_bar)
        self.act_visible_deepseek.triggered.connect(
            lambda on: self._toggle_visible("deepseek", on))
        menu.addAction(self.act_visible_deepseek)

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

        self.act_visible_mimo = QAction("显示 MiMo 年度条", menu, checkable=True)
        self.act_visible_mimo.setChecked(self.cfg.show_mimo_bar)
        self.act_visible_mimo.triggered.connect(
            lambda on: self._toggle_visible("mimo", on))
        menu.addAction(self.act_visible_mimo)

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

        三条条在同一个窗口里，隐藏其中一条只会改变窗口高度，
        不会影响整体位置。
        """
        key = f"show_{kind}_bar"
        self.store.update({key: on})
        self.cfg = self.store.cfg
        self.banners.cfg = self.cfg
        self.banners.apply_config()
        act = {
            "deepseek": self.act_visible_deepseek,
            "interval": self.act_visible_interval,
            "weekly": self.act_visible_weekly,
            "mimo": self.act_visible_mimo,
        }.get(kind)
        if act is not None:
            act.setChecked(on)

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
        self._round_id += 1
        self._inflight = False
        # 数据源或满格基准变了，历史消耗量不再可比，重置判定基准
        self._prev_remaining = {}
        self._prev_consumed = {}
        self._prev_balance_dec = None

        self.act_visible_deepseek.setChecked(self.cfg.show_deepseek_bar)
        self.act_visible_interval.setChecked(self.cfg.show_interval_bar)
        self.act_visible_weekly.setChecked(self.cfg.show_weekly_bar)
        self.act_visible_mimo.setChecked(self.cfg.show_mimo_bar)
        self.act_topmost.setChecked(self.cfg.always_on_top)

        # 配置变了（尤其是 API Key），立即重查
        self.refresh()

    # ---------------- 刷新 ----------------

    def refresh(self) -> None:
        """触发一次「检测轮次」：并行查询 MiniMax、DeepSeek 与 MiMo。

        三路结果都返回后才统一更新界面，并据此与上一轮比较出
        ONAIR 灯状态，避免先后顺序造成重复/误判。
        """
        if self._inflight:
            return
        self._inflight = True
        self._round_id += 1
        rid = self._round_id
        self._round = {
            "minimax": None, "deepseek": None, "mimo": None,
            "mm_done": False, "ds_done": False, "mimo_done": False,
        }
        self._tasks = []

        # ---- MiniMax ----
        if not self.cfg.api_key:
            self._on_mm_result(None, rid, "未配置 API Key", "auth")
        else:
            mm = _FetchTask(self.cfg, self._history)
            mm.signals.finished.connect(
                lambda s, r=rid: self._on_mm_result(s, r))
            mm.signals.failed.connect(
                lambda m, k, r=rid: self._on_mm_result(None, r, m, k))
            self._tasks.append(mm)

        # ---- DeepSeek ----
        if not self.cfg.deepseek_api_key:
            self._on_ds_result(None, rid, "未配置 DeepSeek Key", "auth")
        else:
            ds = _DeepSeekFetchTask(self.cfg)
            ds.signals.finished.connect(
                lambda s, r=rid: self._on_ds_result(s, r))
            ds.signals.failed.connect(
                lambda m, k, r=rid: self._on_ds_result(None, r, m, k))
            self._tasks.append(ds)

        # ---- MiMo 年度额度 ----
        if not self.cfg.mimo_api_key:
            self._on_mimo_result(None, rid, "未配置 MiMo Key", "auth")
        else:
            mo = _MimoFetchTask(self.cfg)
            mo.signals.finished.connect(
                lambda s, r=rid: self._on_mimo_result(s, r))
            mo.signals.failed.connect(
                lambda m, k, r=rid: self._on_mimo_result(None, r, m, k))
            self._tasks.append(mo)

        try:
            for t in self._tasks:
                self._pool.start(t)
        except Exception as e:  # noqa: BLE001
            self._inflight = False
            self.banners.update_error(f"刷新失败：{e}", "network")
            self.banners.update_deepseek(None, f"刷新失败：{e}", "network")

    def _on_mm_result(self, snap, rid: int, error: str = "",
                      kind: str = "") -> None:
        if rid != self._round_id:
            return
        self._round["minimax"] = snap if error == "" else (error, kind)
        self._round["mm_done"] = True
        self._try_finish_round(rid)

    def _on_ds_result(self, snap, rid: int, error: str = "",
                      kind: str = "") -> None:
        if rid != self._round_id:
            return
        self._round["deepseek"] = snap if error == "" else (error, kind)
        self._round["ds_done"] = True
        self._try_finish_round(rid)

    def _on_mimo_result(self, snap, rid: int, error: str = "",
                        kind: str = "") -> None:
        if rid != self._round_id:
            return
        self._round["mimo"] = snap if error == "" else (error, kind)
        self._round["mimo_done"] = True
        self._try_finish_round(rid)

    def _try_finish_round(self, rid: int) -> None:
        """三路都返回后统一提交本轮结果，并判定 ONAIR 灯。

        ``mimo_done`` 缺省视为已完成后向兼容只构造两路的旧测试/调用方。
        """
        if rid != self._round_id:
            return
        r = self._round
        if not (r.get("mm_done") and r.get("ds_done")
                and r.get("mimo_done", True)):
            return
        self._inflight = False

        # ---- 更新 MiniMax 两条 ----
        mm = r["minimax"]
        if isinstance(mm, tuple):
            msg, kind = mm
            self.banners.update_error(msg, kind)
        elif mm is not None:
            self._last_snap = mm
            self.banners.update_usage(mm)
            self._check_reset_notify(mm)

        # ---- 更新 DeepSeek 一条 ----
        ds = r["deepseek"]
        if isinstance(ds, tuple):
            msg, kind = ds
            self.banners.update_deepseek(None, msg, kind)
        elif ds is not None:
            self.banners.update_deepseek(ds.usage)

        # ---- 更新 MiMo 年度条 ----
        mo = r.get("mimo")
        mimo_usage = None
        mimo_prog = None
        mimo_info = None
        if isinstance(mo, tuple):
            msg, kind = mo
            self.banners.update_mimo(None, None, msg, kind)
        elif isinstance(mo, MimoSnapshot) and mo.info is not None:
            mimo_info = mo.info
            mimo_prog = year_progress(mimo_info)
            mimo_usage = mimo_to_usage(mimo_info, mimo_prog)
            self.banners.update_mimo(
                mimo_usage, mimo_prog.ahead if mimo_prog else None)

        # ---- 组装本轮各条的剩余百分比 ----
        current: dict = {}
        if isinstance(mm, UsageSnapshot) and not mm.error:
            for kind in ("interval", "weekly"):
                u = getattr(mm, kind)
                if u is not None and u.has_usage:
                    current[kind] = u.remaining_percent if u.remaining_percent \
                        is not None else 100.0 - (u.used_percent or 0.0)
        if isinstance(ds, DeepSeekSnapshot) and ds.usage is not None:
            u = ds.usage
            if u.has_usage:
                current["deepseek"] = u.remaining_percent if u.remaining_percent \
                    is not None else 100.0 - (u.used_percent or 0.0)
        if mimo_usage is not None and mimo_usage.has_usage:
            current["mimo"] = mimo_usage.remaining_percent

        # ---- 组装本轮各条的「已消耗量」（ONAIR 的唯一判据）----
        # 与上面的显示百分比完全解耦：计数/已用百分比/已消耗金额
        # 都是「消耗量增加」口径，任意幅度增加即点亮。
        current_consumed: dict = {}
        if isinstance(mm, UsageSnapshot) and not mm.error:
            for kind in ("interval", "weekly"):
                u = getattr(mm, kind)
                if u is not None and u.consumed is not None and u.consumed_unit:
                    current_consumed[kind] = (u.consumed, u.consumed_unit)
        cur_balance = None
        if isinstance(ds, DeepSeekSnapshot) and ds.info is not None:
            cur_balance = ds.info.exact_balance
            consumed_amount = balance_to_consumed(
                ds.info, self.cfg.deepseek_full_balance)
            if consumed_amount is not None:
                current_consumed["deepseek"] = (consumed_amount, "amount")
        if mimo_usage is not None and mimo_usage.consumed is not None:
            current_consumed["mimo"] = (mimo_usage.consumed, "credits")
        ds_detail = ds.info.detail_text() \
            if isinstance(ds, DeepSeekSnapshot) and ds.info is not None else ""
        mimo_detail = progress_text(mimo_prog) if mimo_prog is not None else ""

        # ---- 两次检测之间是否发生消耗 ----
        active = self._has_consumption(self._prev_consumed, current_consumed,
                                       self._prev_balance_dec, cur_balance)
        self.banners.set_onair(active)
        self._prev_remaining = current
        self._prev_consumed = current_consumed
        self._prev_balance_dec = cur_balance
        self._update_tray_tooltip(current, ds_detail, mimo_detail)

    @staticmethod
    def _has_consumption(prev: dict, current: dict,
                         prev_balance=None, cur_balance=None) -> bool:
        """任意一条的**已消耗量**相对上一轮增加即为「有消耗」。

        ``prev`` / ``current`` 形如 ``{kind: (Decimal 值, 口径)}``，
        口径为 ``count``（MiniMax 额度点数）、``percent``（MiniMax 已用
        百分比）或 ``amount``（DeepSeek 已消耗金额）。

        - 全部 Decimal 无损比较，**无阈值**：任意幅度的消耗增量都算。
        - 首次检测没有比较基准，返回 False。
        - 前后两轮口径不一致（端点回退/配置变更）时该条不比较。
        - 某条本轮缺数据（查询失败/未配置）时不参与判定。
        - 额度窗口重置、充值导致的消耗量下降不算消耗。
        - ``prev_balance`` / ``cur_balance`` 是 DeepSeek 原样余额兜底：
          消耗量信号缺失时仍能以任意幅度下降检出消耗。
        """
        if not prev and prev_balance is None:
            return False
        for kind, now in current.items():
            before = prev.get(kind)
            if before is None:
                continue
            try:
                prev_val, prev_unit = before
                cur_val, cur_unit = now
            except (TypeError, ValueError):
                continue
            if not cur_unit or prev_unit != cur_unit:
                continue
            a, b = _as_decimal(prev_val), _as_decimal(cur_val)
            if a is not None and b is not None and b > a:
                return True
        # 兜底：原样余额的精确比较，0.001 元甚至更小的消耗也能检出
        if prev_balance is not None and cur_balance is not None \
                and cur_balance < prev_balance:
            return True
        return False

    def _check_reset_notify(self, snap: UsageSnapshot) -> None:
        """检测窗口重置并发送系统通知。"""
        if not self.cfg.notify_on_reset:
            return
        for kind, w in (("interval", snap.interval), ("weekly", snap.weekly)):
            if w is None or not w.reset_at:
                continue
            prev = self._last_reset_at.get(kind)
            if prev is not None and w.reset_at > prev:
                title = "额度用量监控"
                msg = f"{w.title}已重置，剩余 {w.remaining_percent:.0f}%" if w.has_usage \
                    else f"{w.title}已重置"
                self.tray.showMessage(title, msg, QSystemTrayIcon.MessageIcon.Information, 5000)
            self._last_reset_at[kind] = w.reset_at

    def _update_tray_tooltip(self, current: dict, ds_detail: str = "",
                             mimo_detail: str = "") -> None:
        """更新托盘提示，与悬停提示保持同一套「剩余额度」语义。

        DeepSeek 额外附上原样余额文本；MiMo 附上年度节奏天数差。
        """
        parts = []
        for tag, kind in (("DS", "deepseek"), ("5H", "interval"),
                          ("1W", "weekly"), ("MIMO", "mimo")):
            if kind in current:
                text = f"{tag}: {current[kind]:.0f}%"
                if kind == "deepseek" and ds_detail:
                    text += f" ({ds_detail})"
                if kind == "mimo" and mimo_detail:
                    text += f" ({mimo_detail})"
                parts.append(text)
        text = "额度用量监控"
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
