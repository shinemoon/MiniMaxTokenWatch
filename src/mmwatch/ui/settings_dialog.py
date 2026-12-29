"""设置对话框。

分组：接口配置 / 显示与外观 / 阈值告警 / 行为与自启。
对话框只负责收集值并回传，真正持久化由 Controller 统一处理。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSpinBox,
                               QTabWidget, QVBoxLayout, QWidget)

from .. import autostart
from ..config import (MAX_BASE_HEIGHT, MAX_BASE_WIDTH, MAX_SCALE,
                      MIN_BASE_HEIGHT, MIN_BASE_WIDTH, MIN_BAR_HEIGHT,
                      MIN_BAR_WIDTH, MIN_SCALE, effective_hit_pad,
                      effective_size)


class SettingsDialog(QDialog):
    """应用设置对话框。

    对话框只负责收集值并回传：持久化由 ConfigStore 完成，
    生效逻辑（刷新 banner / 重查用量）由 Controller 订阅信号处理。

    用信号而非 ``self.parent()`` 查找控制器：本对话框刻意不设 Qt 父对象
    （parent=None），否则无法作为独立窗口显示在任务栏中，
    父对象查找必然拿到 None，导致 Apply 静默失效。
    """

    #: 设置已应用，携带收集到的配置值
    applied = Signal(dict)
    #: 用户点击「重置进度条位置」
    resetPositionsRequested = Signal()

    def __init__(self, cfg, store, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.store = store

        self.setWindowTitle("MiniMax Token 用量监控 — 设置")
        self.setMinimumWidth(520)
        self.setModal(False)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_api_tab(), "接口")
        self.tabs.addTab(self._build_display_tab(), "显示")
        self.tabs.addTab(self._build_alert_tab(), "阈值")
        self.tabs.addTab(self._build_behavior_tab(), "行为")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Apply
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(
            self._on_apply
        )

        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        layout.addWidget(buttons)

        self.load_from_config()

    # ---------------- 构建界面 ----------------

    def _build_api_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)

        self.ed_api_key = QLineEdit()
        self.ed_api_key.setPlaceholderText("sk-cp-... （Token 方案订阅密钥）")
        self.ed_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        show_key = QCheckBox("显示")
        show_key.toggled.connect(
            lambda on: self.ed_api_key.setEchoMode(
                QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password)
        )
        row = QHBoxLayout()
        row.addWidget(self.ed_api_key, 1)
        row.addWidget(show_key)
        holder = QWidget()
        holder.setLayout(row)
        form.addRow("API Key", holder)

        self.cb_region = QComboBox()
        self.cb_region.addItem("中国大陆区（api.minimaxi.com）", "cn")
        self.cb_region.addItem("国际版（api.minimax.io）", "global")
        form.addRow("区域", self.cb_region)

        self.ed_group_id = QLineEdit()
        self.ed_group_id.setPlaceholderText("可选，部分旧版开放平台端点需要")
        form.addRow("GroupId", self.ed_group_id)

        self.sp_refresh = QSpinBox()
        self.sp_refresh.setRange(15, 3600)
        self.sp_refresh.setSuffix(" 秒")
        form.addRow("刷新间隔", self.sp_refresh)

        self.sp_timeout = QSpinBox()
        self.sp_timeout.setRange(3, 120)
        self.sp_timeout.setSuffix(" 秒")
        form.addRow("请求超时", self.sp_timeout)

        form.addRow(QLabel("── DeepSeek 余额 ──"))

        self.ed_deepseek_key = QLineEdit()
        self.ed_deepseek_key.setPlaceholderText("sk-... （DeepSeek 开放平台 API Key）")
        self.ed_deepseek_key.setEchoMode(QLineEdit.EchoMode.Password)
        show_ds_key = QCheckBox("显示")
        show_ds_key.toggled.connect(
            lambda on: self.ed_deepseek_key.setEchoMode(
                QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password)
        )
        ds_row = QHBoxLayout()
        ds_row.addWidget(self.ed_deepseek_key, 1)
        ds_row.addWidget(show_ds_key)
        ds_holder = QWidget()
        ds_holder.setLayout(ds_row)
        form.addRow("DeepSeek API Key", ds_holder)

        self.sp_ds_full = QSpinBox()
        self.sp_ds_full.setRange(1, 1000000)
        self.sp_ds_full.setSuffix(" 元")
        self.sp_ds_full.setToolTip(
            "余额达到该金额即视为 100%（满格）。\n"
            "例如默认 200 元时，余额 110 元显示为 55%。")
        form.addRow("满格基准余额", self.sp_ds_full)

        form.addRow(QLabel("── 小米 MiMo Token Plan（年度）──"))

        self.ed_mimo_key = QLineEdit()
        self.ed_mimo_key.setPlaceholderText("tp-... / ttp-... （Token Plan 专属 Key）")
        self.ed_mimo_key.setEchoMode(QLineEdit.EchoMode.Password)
        show_mimo_key = QCheckBox("显示")
        show_mimo_key.toggled.connect(
            lambda on: self.ed_mimo_key.setEchoMode(
                QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password)
        )
        mimo_row = QHBoxLayout()
        mimo_row.addWidget(self.ed_mimo_key, 1)
        mimo_row.addWidget(show_mimo_key)
        mimo_holder = QWidget()
        mimo_holder.setLayout(mimo_row)
        form.addRow("MiMo API Key", mimo_holder)

        self.cb_mimo_cluster = QComboBox()
        self.cb_mimo_cluster.addItem("中国集群（token-plan-cn）", "cn")
        self.cb_mimo_cluster.addItem("新加坡集群（token-plan-sgp）", "sgp")
        self.cb_mimo_cluster.addItem("欧洲集群（token-plan-ams）", "ams")
        self.cb_mimo_cluster.setToolTip(
            "需与购买套餐时 Token Plan 页面展示的 Base URL 集群一致。")
        form.addRow("集群", self.cb_mimo_cluster)

        hint = QLabel(
            "密钥获取：MiniMax 开放平台 → 用户中心 → Token 方案 / 订阅管理；\n"
            "DeepSeek 开放平台 → API Keys；MiMo → Token Plan 页面专属 Key\n"
            "（tp- 个人版 / ttp- 团队版，仅创建时可见，与按量付费 sk- Key 不通用）。\n"
            "本工具仅调用只读额度接口，不会产生任何计费调用。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #6B7280; font-size: 11px;")
        form.addRow(hint)
        return page

    def _build_display_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)

        self.ck_deepseek = QCheckBox("显示 DeepSeek 余额进度条（最上方）")
        form.addRow(self.ck_deepseek)
        self.ck_interval = QCheckBox("显示 5 小时窗口进度条")
        form.addRow(self.ck_interval)
        self.ck_weekly = QCheckBox("显示每周窗口进度条")
        form.addRow(self.ck_weekly)
        self.ck_mimo = QCheckBox("显示 MiMo 年度额度条（底部长条）")
        form.addRow(self.ck_mimo)

        tip = QLabel(
            "进度条本身即全部常驻信息。满格代表额度充足，\n"
            "消耗时从右向左变短；鼠标悬停可看到剩余百分比与重置倒计时。\n"
            "左侧 ONAIR 灯在两次检测之间检测到任意一条有消耗时亮起橙色；\n"
            "底部 MiMo 年度条按年度节奏显示黄（超前）/绿（健康）两色。"
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #6B7280; font-size: 11px;")
        form.addRow(tip)

        self.sp_scale = QDoubleSpinBox()
        self.sp_scale.setRange(MIN_SCALE, MAX_SCALE)
        self.sp_scale.setSingleStep(0.1)
        self.sp_scale.setDecimals(2)
        self.sp_scale.setSuffix(" ×")
        self.sp_scale.setToolTip(
            "对下面几项统一乘算。\n"
            "例如缩放 0.6 × 时，宽度 200 的条实际只有 120 px。\n"
            "下限 0.2 ×，可以做出很小的迷你条。")
        form.addRow("整体缩放", self.sp_scale)

        self.sp_bar_w = QSpinBox()
        self.sp_bar_w.setRange(MIN_BASE_WIDTH, MAX_BASE_WIDTH)
        self.sp_bar_w.setSuffix(" px")
        form.addRow("进度条宽度", self.sp_bar_w)

        self.sp_bar_h = QSpinBox()
        self.sp_bar_h.setRange(MIN_BASE_HEIGHT, MAX_BASE_HEIGHT)
        self.sp_bar_h.setSuffix(" px")
        form.addRow("进度条高度", self.sp_bar_h)

        self.sp_hit_pad = QSpinBox()
        self.sp_hit_pad.setRange(0, 60)
        self.sp_hit_pad.setSuffix(" px")
        self.sp_hit_pad.setToolTip(
            "鼠标可命中范围在进度条之外的额外边距。\n"
            "热区完全透明，不影响外观，仅让悬停与拖动更容易。\n"
            "填 0 表示按条高自动推算。\n"
            "条形可以画得很细，热区单独撑开 —— 两者互不影响。")
        form.addRow("鼠标热区边距", self.sp_hit_pad)

        self.sp_mimo_span = QSpinBox()
        self.sp_mimo_span.setRange(1, 8)
        self.sp_mimo_span.setSuffix(" × 单条宽度")
        self.sp_mimo_span.setToolTip(
            "底部 MiMo 年度条的长度 = 上方单条进度条宽度 × 该倍数。\n"
            "默认 3，即等于其余三条宽度之和；设为 1 则与单条等宽。")
        form.addRow("MiMo 条长度倍数", self.sp_mimo_span)

        # ---- 实际生效值实时预览 ----
        # 关键：宽度/高度/热区在配置里是「基础值」，屏幕上真正画出来的是
        # 「基础值 × 缩放」并被钳制到下限后的结果。不把实际生效值摆出来，
        # 用户改了数值却看不到任何变化，会误判成「设置没保存」。
        self.lbl_effective = QLabel()
        self.lbl_effective.setWordWrap(True)
        self.lbl_effective.setStyleSheet(
            "color: #6B7280; font-size: 11px; padding: 4px 0;")
        form.addRow("实际生效", self.lbl_effective)

        for w in (self.sp_scale, self.sp_bar_w, self.sp_bar_h, self.sp_hit_pad):
            w.valueChanged.connect(self._refresh_effective)

        self.ck_on_top = QCheckBox("始终置顶")
        form.addRow(self.ck_on_top)
        self.ck_click_through = QCheckBox("鼠标穿透（无法拖动，需通过设置调整位置）")
        form.addRow(self.ck_click_through)
        return page

    def _build_alert_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)

        self.sp_warn = QSpinBox()
        self.sp_warn.setRange(0, 100)
        self.sp_warn.setSuffix(" %")
        form.addRow("警告阈值（剩余低于此值变黄）", self.sp_warn)

        self.sp_crit = QSpinBox()
        self.sp_crit.setRange(0, 100)
        self.sp_crit.setSuffix(" %")
        form.addRow("严重阈值（剩余低于此值变红）", self.sp_crit)

        self.ck_notify = QCheckBox("窗口重置时发送系统通知")
        form.addRow(self.ck_notify)

        note = QLabel(
            "阈值基于「剩余百分比」判定：剩余越少越接近耗尽。\n"
            "严重阈值应小于警告阈值，否则警告色不会生效。"
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #6B7280; font-size: 11px;")
        form.addRow(note)
        return page

    def _build_behavior_tab(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)

        self.ck_autostart = QCheckBox("开机自动启动")
        self.ck_autostart.toggled.connect(self._on_autostart_toggled)
        form.addRow(self.ck_autostart)

        self.lbl_autostart_status = QLabel(autostart.autostart_status_text())
        self.lbl_autostart_status.setStyleSheet("color: #6B7280; font-size: 11px;")
        form.addRow("当前状态", self.lbl_autostart_status)

        self.ck_minimized = QCheckBox("启动时最小化到托盘")
        form.addRow(self.ck_minimized)

        self.ck_close_tray = QCheckBox("关闭窗口时最小化到托盘（不退出程序）")
        form.addRow(self.ck_close_tray)

        self.ck_notify_reset = QCheckBox("额度窗口重置时通知")
        form.addRow(self.ck_notify_reset)

        btns = QHBoxLayout()
        reset_pos = QPushButton("重置进度条位置")
        reset_pos.clicked.connect(self._on_reset_positions)
        btns.addWidget(reset_pos)
        btns.addStretch(1)
        holder = QWidget()
        holder.setLayout(btns)
        form.addRow(holder)
        return page

    # ---------------- 生效值预览 ----------------

    def _current_size(self) -> tuple[int, int]:
        """按界面当前填写的值计算实际生效的宽高。

        这里刻意**不读** self.cfg，而是按控件实时值算，
        这样用户改数字的瞬间就能看到生效结果。
        """
        scale = max(MIN_SCALE, float(self.sp_scale.value()))
        bar_w = max(MIN_BAR_WIDTH, int(int(self.sp_bar_w.value()) * scale))
        bar_h = max(MIN_BAR_HEIGHT, int(int(self.sp_bar_h.value()) * scale))
        return bar_w, bar_h

    def _refresh_effective(self) -> None:
        """刷新「实际生效」提示行。

        把缩放乘算与下限钳制的结果显式呈现出来，消除
        「数值改了但屏幕没变」的困惑。
        """
        if not hasattr(self, "lbl_effective"):
            return
        scale = max(MIN_SCALE, float(self.sp_scale.value()))
        bar_w, bar_h = self._current_size()
        base_w = int(self.sp_bar_w.value())
        base_h = int(self.sp_bar_h.value())
        pad = effective_hit_pad({"hit_pad": int(self.sp_hit_pad.value())}, bar_h)

        notes = []
        # 缩放不是 1.0 时，提示乘算关系
        if abs(scale - 1.0) > 1e-9:
            notes.append(f"缩放 {scale:g}× 已乘算")

        # 触及下限钳制时明确说明——这正是「改了却没变」的元凶。
        # 注意：乘算结果「恰好等于」下限时，视觉上同样表现为「改了没变」，
        # 也要一并提示。
        clamped_w = int(base_w * scale) <= MIN_BAR_WIDTH
        clamped_h = int(base_h * scale) <= MIN_BAR_HEIGHT
        if clamped_w:
            need_w = int(MIN_BAR_WIDTH / scale) + 1
            notes.append(f"宽度 {base_w}×{scale:g}={int(base_w * scale)} "
                         f"被下限钳到 {MIN_BAR_WIDTH} px，"
                         f"调到 {need_w} 以上才会变宽")
        if clamped_h:
            need_h = int(MIN_BAR_HEIGHT / scale) + 1
            notes.append(f"高度 {base_h}×{scale:g}={int(base_h * scale)} "
                         f"被下限钳到 {MIN_BAR_HEIGHT} px，"
                         f"调到 {need_h} 以上才会变高")

        text = f"进度条 {bar_w} × {bar_h} px    热区边距 {pad} px"
        if clamped_w or clamped_h:
            text += ("\n⚠ 此处被下限钳制，改小数值屏幕上看不出变化。"
                     "要看到变化请调大数值或提高整体缩放。")
        elif notes:
            text += "\n" + "　".join(notes)
        self.lbl_effective.setText(text)

    # ---------------- 载入 / 回传 ----------------

    def load_from_config(self) -> None:
        c = self.cfg
        self.ed_api_key.setText(c.api_key)
        idx = self.cb_region.findData(c.region)
        self.cb_region.setCurrentIndex(max(0, idx))
        self.ed_group_id.setText(c.group_id)
        self.sp_refresh.setValue(int(c.refresh_interval))
        self.sp_timeout.setValue(int(c.timeout))
        self.ed_deepseek_key.setText(c.deepseek_api_key)
        self.sp_ds_full.setValue(int(c.deepseek_full_balance))
        self.ed_mimo_key.setText(c.mimo_api_key)
        idx = self.cb_mimo_cluster.findData(c.mimo_cluster)
        self.cb_mimo_cluster.setCurrentIndex(max(0, idx))

        self.ck_deepseek.setChecked(c.show_deepseek_bar)
        self.ck_interval.setChecked(c.show_interval_bar)
        self.ck_weekly.setChecked(c.show_weekly_bar)
        self.ck_mimo.setChecked(c.show_mimo_bar)
        self.sp_mimo_span.setValue(int(c.mimo_bar_span))
        self.sp_scale.setValue(float(c.scale))
        self.sp_bar_w.setValue(int(c.bar_width))
        self.sp_bar_h.setValue(int(c.bar_height))
        self.sp_hit_pad.setValue(int(c.hit_pad))
        self.ck_on_top.setChecked(c.always_on_top)
        self.ck_click_through.setChecked(c.click_through)

        self.sp_warn.setValue(int(c.warn_percent))
        self.sp_crit.setValue(int(c.crit_percent))
        self.ck_notify.setChecked(c.notify_on_reset)

        self.ck_autostart.setChecked(autostart.is_autostart_enabled())
        self.ck_minimized.setChecked(c.start_minimized)
        self.ck_close_tray.setChecked(c.close_to_tray)
        self.ck_notify_reset.setChecked(c.notify_on_reset)

        # 载入后刷新生效值预览
        self._refresh_effective()

    def collect_values(self) -> dict:
        """收集界面上的值。"""
        warn = int(self.sp_warn.value())
        crit = int(self.sp_crit.value())
        if crit > warn:
            crit = warn

        return {
            "api_key": self.ed_api_key.text().strip(),
            "region": self.cb_region.currentData(),
            "group_id": self.ed_group_id.text().strip(),
            "refresh_interval": int(self.sp_refresh.value()),
            "timeout": int(self.sp_timeout.value()),
            "deepseek_api_key": self.ed_deepseek_key.text().strip(),
            "deepseek_full_balance": float(self.sp_ds_full.value()),
            "mimo_api_key": self.ed_mimo_key.text().strip(),
            "mimo_cluster": self.cb_mimo_cluster.currentData(),

            "show_deepseek_bar": self.ck_deepseek.isChecked(),
            "show_interval_bar": self.ck_interval.isChecked(),
            "show_weekly_bar": self.ck_weekly.isChecked(),
            "show_mimo_bar": self.ck_mimo.isChecked(),
            "mimo_bar_span": int(self.sp_mimo_span.value()),
            "scale": float(self.sp_scale.value()),
            "bar_width": int(self.sp_bar_w.value()),
            "bar_height": int(self.sp_bar_h.value()),
            "hit_pad": int(self.sp_hit_pad.value()),
            "always_on_top": self.ck_on_top.isChecked(),
            "click_through": self.ck_click_through.isChecked(),

            "warn_percent": warn,
            "crit_percent": crit,
            "notify_on_reset": self.ck_notify.isChecked(),

            "start_minimized": self.ck_minimized.isChecked(),
            "close_to_tray": self.ck_close_tray.isChecked(),
        }

    # ---------------- 事件 ----------------

    def _on_autostart_toggled(self, checked: bool) -> None:
        ok = autostart.set_autostart(checked)
        if ok:
            self.lbl_autostart_status.setText(autostart.autostart_status_text())
        else:
            self.lbl_autostart_status.setText("设置开机自启失败（请检查权限）")
            self.ck_autostart.blockSignals(True)
            self.ck_autostart.setChecked(autostart.is_autostart_enabled())
            self.ck_autostart.blockSignals(False)

    def _on_reset_positions(self) -> None:
        self.resetPositionsRequested.emit()

    def _on_apply(self) -> None:
        values = self.collect_values()
        self.store.update(values)
        # store.update 会把 store.cfg 替换为新对象，这里同步自身引用，
        # 否则对话框继续持有过期配置。
        self.cfg = self.store.cfg
        self.applied.emit(values)
        self.lbl_autostart_status.setText(autostart.autostart_status_text())

    def _on_accept(self) -> None:
        self._on_apply()
        self.accept()

    def reject(self) -> None:
        # 取消时恢复自启勾选的真实状态
        self.ck_autostart.blockSignals(True)
        self.ck_autostart.setChecked(autostart.is_autostart_enabled())
        self.ck_autostart.blockSignals(False)
        super().reject()
