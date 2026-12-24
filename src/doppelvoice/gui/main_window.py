"""主窗口：现代化布局，菜单栏 + 工具栏 + 状态徽章 + 输入电平 + 双字幕 + 状态栏。"""
from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from typing import Optional

from loguru import logger
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from doppelvoice.audio import devices as audio_devices
from doppelvoice.audio.routing import is_local_output, is_virtual_device, preferred_monitor
from doppelvoice.config import AppConfig
from doppelvoice.gui import platform_shortcuts
from doppelvoice.gui.bus import GuiEventBus
from doppelvoice.gui.env_io import has_credentials
from doppelvoice.gui.i18n import I18n
from doppelvoice.gui.mac_session import PressController
from doppelvoice.gui.settings_dialog import SettingsDialog
from doppelvoice.gui.subtitle_view import SubtitleView
from doppelvoice.gui.theme import ThemeName, stylesheet
from doppelvoice.gui.widgets.audio_meter import AudioLevelMeter
from doppelvoice.gui.widgets.status_badge import StatusBadge
from doppelvoice.pipeline.orchestrator import Orchestrator

# 豆包同传 2.0 公开 API 支持的语言代码（来自官方接入文档 1756902，2025-10-11）
# zhen = 中英互译（自动双向，源/目标都填 zhen）
SUPPORTED_LANGS: tuple[str, ...] = ("zh", "en", "ja", "id", "es", "pt", "de", "fr", "zhen")


class MainWindow(QMainWindow):
    def __init__(self, cfg: AppConfig, i18n: I18n, theme: ThemeName = "dark"):
        super().__init__()
        self.cfg = cfg
        self.i18n = i18n
        self._theme = theme
        self.bus = GuiEventBus()
        self.orchestrator: Optional[Orchestrator] = None
        self.run_task: Optional[asyncio.Task] = None
        self.press = PressController() if sys.platform == 'win32' else None
        self._last_key = None
        self._press_status = None
        self._sentence_count = 0
        self._audio_bytes = 0
        # 电平表数据：从 orchestrator.capture.peak_level 拉，未启动时为 0

        self.setWindowTitle("Doppelvoice")
        self.resize(960, 760)
        self._quitting: bool = False

        self._build_ui()
        self._wire_signals()
        self._refresh_device_lists()
        self._apply_translations()
        self.i18n.language_changed.connect(self._apply_translations)

        self._metrics_timer = QTimer(self)
        self._metrics_timer.setInterval(150)  # 电平表 ~6Hz 更新足够流畅
        self._metrics_timer.timeout.connect(self._tick_metrics)
        self._metrics_timer.start()
        self._press_timer = QTimer(self)
        if self.press is not None:
            self._press_timer.timeout.connect(self._tick_press)
            self._press_timer.start(40)
            QApplication.instance().aboutToQuit.connect(self.press.close)

    # ── UI ──
    def _build_ui(self) -> None:
        self._build_menubar()
        self._build_toolbar()

        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(20, 14, 20, 14)
        outer.setSpacing(14)

        # 头部：标题 + 状态徽章
        header = QHBoxLayout()
        title = QLabel("Doppelvoice")
        title.setObjectName("title")
        self.subtitle_label = QLabel("")
        self.subtitle_label.setObjectName("muted")
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title_box.addWidget(title)
        title_box.addWidget(self.subtitle_label)
        header.addLayout(title_box)
        header.addStretch(1)
        self.status_badge = StatusBadge()
        self.status_badge.set_state("idle", self.i18n.t("status.idle"))
        header.addWidget(self.status_badge)
        outer.addLayout(header)

        self.hotkeys = QCheckBox()
        self.hotkeys.setChecked(True)
        self.hotkeys.setVisible(self.press is not None)
        outer.addWidget(self.hotkeys)

        # 设备配置行
        cfg_row = QHBoxLayout()
        cfg_row.setSpacing(10)
        self.input_label = QLabel()
        self.output_label = QLabel()
        self.input_dev = QComboBox()
        self.output_dev = QComboBox()
        self.refresh_btn = QPushButton()
        cfg_row.addWidget(self.input_label)
        cfg_row.addWidget(self.input_dev, 1)
        cfg_row.addWidget(self.output_label)
        cfg_row.addWidget(self.output_dev, 1)
        cfg_row.addWidget(self.refresh_btn)
        outer.addLayout(cfg_row)

        route_row = QHBoxLayout()
        route_row.setSpacing(10)
        self.output_mode_label = QLabel()
        self.output_mode = QComboBox()
        for mode in ('meeting', 'local', 'both'):
            self.output_mode.addItem(self.i18n.t(f'config.mode.{mode}'), mode)
        self._select_combo_by_data(self.output_mode, self.cfg.audio.output_mode, fallback='meeting')
        self.monitor_label = QLabel()
        self.monitor_dev = QComboBox()
        self.selfcheck_btn = QPushButton()
        self.selfcheck_btn.setVisible(self.press is not None)
        route_row.addWidget(self.output_mode_label)
        route_row.addWidget(self.output_mode)
        route_row.addWidget(self.monitor_label)
        route_row.addWidget(self.monitor_dev, 1)
        route_row.addWidget(self.selfcheck_btn)
        outer.addLayout(route_row)
        self.monitor_hint = QLabel()
        self.monitor_hint.setObjectName('muted')
        self.monitor_hint.setWordWrap(True)
        outer.addWidget(self.monitor_hint)
        self._update_output_controls()

        # 语种行
        lang_row = QHBoxLayout()
        self.src_lang_label = QLabel()
        self.src_lang = QComboBox()
        self.arrow_label = QLabel("→")
        self.arrow_label.setStyleSheet("font-size: 16px; padding: 0 6px;")
        self.tgt_lang_label = QLabel()
        self.tgt_lang = QComboBox()
        # 实际项填充延迟到 _populate_language_combos()，i18n 切换时会重绘
        self._populate_language_combos()
        lang_row.addWidget(self.src_lang_label)
        lang_row.addWidget(self.src_lang)
        lang_row.addWidget(self.arrow_label)
        lang_row.addWidget(self.tgt_lang_label)
        lang_row.addWidget(self.tgt_lang)
        lang_row.addStretch(1)
        outer.addLayout(lang_row)

        # 输入电平
        meter_row = QHBoxLayout()
        self.meter_label = QLabel()
        self.meter_label.setObjectName("muted")
        self.meter_label.setMinimumWidth(80)
        self.audio_meter = AudioLevelMeter()
        meter_row.addWidget(self.meter_label)
        meter_row.addWidget(self.audio_meter, 1)
        self.output_meter_label = QLabel()
        self.output_meter_label.setObjectName('muted')
        self.output_meter = AudioLevelMeter()
        meter_row.addWidget(self.output_meter_label)
        meter_row.addWidget(self.output_meter, 1)
        outer.addLayout(meter_row)
        self.diagnostics = QLabel()
        self.diagnostics.setObjectName('muted')
        outer.addWidget(self.diagnostics)

        # 双字幕
        split = QSplitter(Qt.Orientation.Vertical)
        self.src_view = SubtitleView()
        self.tgt_view = SubtitleView()
        src_wrap = self._wrap_titled(self.src_view, "subtitle.source")
        tgt_wrap = self._wrap_titled(self.tgt_view, "subtitle.target")
        self.src_wrap_label = src_wrap.findChild(QLabel)
        self.tgt_wrap_label = tgt_wrap.findChild(QLabel)
        split.addWidget(src_wrap)
        split.addWidget(tgt_wrap)
        split.setSizes([300, 380])
        outer.addWidget(split, 1)

        # 状态栏
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.metric_label = QLabel("")
        self.status_bar.addPermanentWidget(self.metric_label)

    def _wrap_titled(self, view: QWidget, _key: str) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        label = QLabel()
        label.setObjectName("h2")
        v.addWidget(label)
        v.addWidget(view, 1)
        return w

    def _build_menubar(self) -> None:
        mb = self.menuBar()
        mb.clear()

        self.menu_file = mb.addMenu("")
        self.act_settings = QAction(self)
        self.act_settings.setShortcut(QKeySequence("Ctrl+,"))
        self.act_settings.triggered.connect(self._open_settings)
        self.menu_file.addAction(self.act_settings)
        self.menu_file.addSeparator()
        self.act_exit = QAction(self)
        self.act_exit.setShortcut(QKeySequence("Ctrl+Q"))
        self.act_exit.triggered.connect(self.close)
        self.menu_file.addAction(self.act_exit)

        self.menu_view = mb.addMenu("")
        self.act_theme_dark = QAction(self, checkable=True)
        self.act_theme_light = QAction(self, checkable=True)
        theme_group = QActionGroup(self)
        theme_group.addAction(self.act_theme_dark)
        theme_group.addAction(self.act_theme_light)
        self.act_theme_dark.setChecked(self._theme == "dark")
        self.act_theme_light.setChecked(self._theme == "light")
        self.act_theme_dark.triggered.connect(lambda: self._set_theme("dark"))
        self.act_theme_light.triggered.connect(lambda: self._set_theme("light"))
        self.menu_view.addAction(self.act_theme_dark)
        self.menu_view.addAction(self.act_theme_light)

        self.menu_lang = mb.addMenu("")
        self.act_lang_zh = QAction(self, checkable=True)
        self.act_lang_en = QAction(self, checkable=True)
        lang_group = QActionGroup(self)
        lang_group.addAction(self.act_lang_zh)
        lang_group.addAction(self.act_lang_en)
        self.act_lang_zh.setChecked(self.i18n.lang == "zh")
        self.act_lang_en.setChecked(self.i18n.lang == "en")
        self.act_lang_zh.triggered.connect(lambda: self.i18n.set_language("zh"))
        self.act_lang_en.triggered.connect(lambda: self.i18n.set_language("en"))
        self.menu_lang.addAction(self.act_lang_zh)
        self.menu_lang.addAction(self.act_lang_en)

        self.menu_help = mb.addMenu("")
        self.act_about = QAction(self)
        self.act_about.triggered.connect(self._show_about)
        self.act_docs = QAction(self)
        self.act_docs.triggered.connect(lambda: QDesktopServices.openUrl(
            QUrl("https://github.com/")
        ))
        self.menu_help.addAction(self.act_docs)
        self.menu_help.addAction(self.act_about)

    def _build_toolbar(self) -> None:
        tb = QToolBar()
        tb.setMovable(False)
        tb.setFloatable(False)
        self.addToolBar(tb)

        self.start_btn = QPushButton()
        self.start_btn.setObjectName("primary")
        self.start_btn.setMinimumWidth(140)
        self.stop_btn = QPushButton()
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setMinimumWidth(120)
        self.stop_btn.setEnabled(False)
        self.settings_btn = QPushButton()
        self.clear_btn = QPushButton()

        tb.addWidget(self.start_btn)
        tb.addWidget(self.stop_btn)
        tb.addSeparator()
        tb.addWidget(self.clear_btn)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)
        tb.addWidget(self.settings_btn)

    def _wire_signals(self) -> None:
        self.start_btn.clicked.connect(self._on_start)
        self.stop_btn.clicked.connect(self._on_stop)
        self.clear_btn.clicked.connect(self._clear_subtitles)
        self.refresh_btn.clicked.connect(self._refresh_device_lists)
        self.settings_btn.clicked.connect(self._open_settings)
        self.output_mode.currentIndexChanged.connect(self._update_output_controls)
        self.selfcheck_btn.clicked.connect(self._on_selfcheck)
        # zhen 模式互锁：源/目标其一选 zhen 时另一端自动跟随；箭头形状随之切换
        self.src_lang.currentIndexChanged.connect(self._on_lang_changed)
        self.tgt_lang.currentIndexChanged.connect(self._on_lang_changed)

        self.bus.source_text.connect(self.src_view.feed)
        self.bus.target_text.connect(self.tgt_view.feed)
        self.bus.target_text.connect(self._count_sentence)
        self.bus.audio_received.connect(self._on_audio)
        self.bus.error.connect(self._on_error)
        self.bus.status.connect(self._on_status)

    def _apply_translations(self) -> None:
        i = self.i18n
        self.subtitle_label.setText(i.t("app.subtitle"))
        self.hotkeys.setText(i.t('ptt.hotkeys'))
        self.menu_file.setTitle(i.t("menu.file"))
        self.act_settings.setText(i.t("menu.file.settings"))
        self.act_exit.setText(i.t("menu.file.exit"))
        self.menu_view.setTitle(i.t("menu.view"))
        self.act_theme_dark.setText(i.t("menu.view.theme.dark"))
        self.act_theme_light.setText(i.t("menu.view.theme.light"))
        self.menu_lang.setTitle(i.t("menu.lang"))
        self.act_lang_zh.setText(i.t("menu.lang.zh"))
        self.act_lang_en.setText(i.t("menu.lang.en"))
        self.menu_help.setTitle(i.t("menu.help"))
        self.act_about.setText(i.t("menu.help.about"))
        self.act_docs.setText(i.t("menu.help.docs"))
        self.start_btn.setText("▶  " + i.t("action.start"))
        self.stop_btn.setText("■  " + i.t("action.stop"))
        self.clear_btn.setText(i.t("action.clear_subtitles"))
        self.settings_btn.setText(i.t("action.settings"))
        self.input_label.setText(i.t("config.input_device"))
        self.output_label.setText(i.t("config.output_device"))
        self.output_mode_label.setText(i.t('config.output_mode'))
        for index in range(self.output_mode.count()):
            mode = self.output_mode.itemData(index)
            self.output_mode.setItemText(index, i.t(f'config.mode.{mode}'))
        self.monitor_label.setText(i.t('config.monitor_device'))
        self.monitor_hint.setText(i.t('config.monitor_hint'))
        self.output_dev.setPlaceholderText(i.t('config.pick_output'))
        self.monitor_dev.setPlaceholderText(i.t('config.pick_monitor'))
        self.selfcheck_btn.setText(
            i.t('ptt.selfcheck.cancel') if self.press is not None and self.press.mode == 'selfcheck'
            else i.t('ptt.selfcheck.record')
        )
        self.input_dev.setItemText(0, i.t('ptt.default_input'))
        self.refresh_btn.setText("↻  " + i.t("action.refresh_devices"))
        self.src_lang_label.setText(i.t("config.source_lang"))
        self.tgt_lang_label.setText(i.t("config.target_lang"))
        self.meter_label.setText(i.t("stats.audio_level"))
        self.output_meter_label.setText(i.t('stats.output_level'))
        if self.src_wrap_label is not None:
            self.src_wrap_label.setText(i.t("subtitle.source"))
        if self.tgt_wrap_label is not None:
            self.tgt_wrap_label.setText(i.t("subtitle.target"))
        # 状态徽章重绘：state property 是映射后的值（idle/busy/running/error），
        # 但 i18n 表里只有 idle/running/error 等"原始 key"。直接读 status_key 才能查到翻译。
        cur_key = str(self.status_badge.property("status_key") or "idle")
        self.status_badge.set_state(
            self.status_badge.property("state") or "idle",
            i.t(f"status.{cur_key}"),
        )
        # 语言下拉显示文本随 UI 语言更新
        if hasattr(self, "src_lang") and self.src_lang.count() > 0:
            self._populate_language_combos()

    # ── 语言下拉填充 / i18n 重绘 ──
    def _populate_language_combos(self) -> None:
        """填充源/目标语言下拉，按当前 i18n 显示本地化语言名。

        - 显示文本：本地化的语言全名（如 "中文" / "Japanese"）
        - userData：豆包 API 接受的代码（zh/en/ja/id/es/pt/de/fr/zhen）
        保留当前选择，避免重绘后跳到第一项。
        """
        prev_src = self.src_lang.currentData() or self.cfg.translation.source_language
        prev_tgt = self.tgt_lang.currentData() or self.cfg.translation.target_language
        # blockSignals 防止填充期间触发不必要的回调
        self.src_lang.blockSignals(True)
        self.tgt_lang.blockSignals(True)
        try:
            self.src_lang.clear()
            self.tgt_lang.clear()
            for code in SUPPORTED_LANGS:
                label = self.i18n.t(f"config.lang.{code}")
                self.src_lang.addItem(label, code)
                self.tgt_lang.addItem(label, code)
            self._select_combo_by_data(self.src_lang, prev_src, fallback="zh")
            self._select_combo_by_data(self.tgt_lang, prev_tgt, fallback="en")
        finally:
            self.src_lang.blockSignals(False)
            self.tgt_lang.blockSignals(False)

    @staticmethod
    def _select_combo_by_data(combo: QComboBox, data: str, *, fallback: str) -> None:
        for i in range(combo.count()):
            if combo.itemData(i) == data:
                combo.setCurrentIndex(i)
                return
        for i in range(combo.count()):
            if combo.itemData(i) == fallback:
                combo.setCurrentIndex(i)
                return

    def _on_lang_changed(self) -> None:
        """zhen（中英互译）模式互锁：源和目标必须同为 zhen 或同非 zhen。

        - 用户把 sender 改成 zhen → 把另一端也设为 zhen
        - 用户把 sender 改成非 zhen，但另一端还是 zhen → 把另一端默认成 zh/en 中合适的一个
        - 否则不动另一端
        都用 blockSignals 防止互改触发递归。
        """
        sender = self.sender()
        src_code = self.src_lang.currentData()
        tgt_code = self.tgt_lang.currentData()
        other = self.tgt_lang if sender is self.src_lang else self.src_lang
        sender_code = src_code if sender is self.src_lang else tgt_code
        other_code = tgt_code if sender is self.src_lang else src_code

        target_other: str | None = None
        if sender_code == "zhen" and other_code != "zhen":
            target_other = "zhen"
        elif sender_code != "zhen" and other_code == "zhen":
            # 离开 zhen：另一端给一个合理的默认（避免源==目标）
            target_other = "en" if sender_code == "zh" else "zh"

        if target_other is not None:
            other.blockSignals(True)
            try:
                self._select_combo_by_data(other, target_other, fallback=target_other)
            finally:
                other.blockSignals(False)

        is_bidi = self.src_lang.currentData() == "zhen"
        self.arrow_label.setText("⇄" if is_bidi else "→")

    # ── 设备列表 ──
    def _refresh_device_lists(self) -> None:
        """每颗物理设备一条；host API 选择对用户透明（按设备管理器视角呈现）。"""
        previous_input = self.input_dev.currentData() if self.input_dev.count() else self.cfg.audio.input_device
        previous_output = self.output_dev.currentData() or self.cfg.audio.output_device
        previous_monitor = self.monitor_dev.currentData() or self.cfg.audio.monitor_device
        self.input_dev.clear()
        self.output_dev.clear()
        self.monitor_dev.clear()
        self.input_dev.addItem(self.i18n.t('ptt.default_input'), None)
        for u in audio_devices.list_unique_devices("input"):
            # tooltip 里带上选中的 host API，供调试时查看；正常 UI 干净
            self.input_dev.addItem(u.name, u.name)
            self.input_dev.setItemData(
                self.input_dev.count() - 1,
                f"{u.name}\n{self.i18n.t('device.tooltip.backend')}: {u.chosen_hostapi} · {int(u.default_samplerate)}Hz",
                Qt.ItemDataRole.ToolTipRole,
            )
        local_names = []
        for u in audio_devices.list_unique_devices("output"):
            if is_virtual_device(u.name):
                combo = self.output_dev
            elif is_local_output(u.name):
                combo = self.monitor_dev
                local_names.append(u.name)
            else:
                continue
            combo.addItem(u.name, u.name)
            combo.setItemData(
                combo.count() - 1,
                f"{u.name}\n{self.i18n.t('device.tooltip.backend')}: {u.chosen_hostapi} · {int(u.default_samplerate)}Hz",
                Qt.ItemDataRole.ToolTipRole,
            )
        if previous_input:
            self._select_by_substring(self.input_dev, previous_input)
        self.output_dev.setCurrentIndex(-1)
        if previous_output:
            self._select_by_substring(self.output_dev, previous_output)
        # 刷新后耳机消失时，不把试听音频自动转发到别的设备。
        monitor = previous_monitor or preferred_monitor(local_names)
        self.monitor_dev.setCurrentIndex(self.monitor_dev.findData(monitor) if monitor else -1)

    def _update_output_controls(self) -> None:
        mode = self.output_mode.currentData()
        editable = self.output_mode.isEnabled()
        self.output_dev.setEnabled(editable and mode != 'local')
        self.monitor_dev.setEnabled(editable and mode != 'meeting')
        self.selfcheck_btn.setText(
            self.i18n.t('ptt.selfcheck.cancel')
            if self.press is not None and self.press.mode == 'selfcheck'
            else self.i18n.t('ptt.selfcheck.record')
        )
        self.selfcheck_btn.setEnabled(
            self.press is not None
            and mode == 'local'
            and (self.press.mode in ('idle', 'selfcheck'))
            and self.run_task is None
        )

    def _output_error(self) -> str:
        mode = self.output_mode.currentData()
        if mode != 'local' and not is_virtual_device(self.output_dev.currentData() or ''):
            return self.i18n.t('ptt.select_output')
        monitor = self.monitor_dev.currentData()
        if mode != 'meeting' and (not monitor or not is_local_output(monitor)):
            return self.i18n.t('ptt.select_monitor')
        return ''

    def _on_selfcheck(self) -> None:
        """本地录音自检：只允许在本地试听模式，既不需要密钥也不需要虚拟麦。"""
        if self.press is None:
            return
        if self.press.mode == 'selfcheck':
            self.press.stop()
            # 松开快捷键前不重新触发翻译，避免点击按钮时误开麦。
            self._last_key = platform_shortcuts.get_mode()
            self._update_output_controls()
            return
        if self.press.mode != 'idle' or self.run_task is not None:
            return
        if self.output_mode.currentData() != 'local':
            self.status_bar.showMessage(self.i18n.t('ptt.selfcheck.local_only'), 5000)
            return
        if output_error := self._output_error():
            self.status_bar.showMessage(output_error, 5000)
            return
        self._pull_config()
        self.press.selfcheck(self.cfg)
        self._press_status = None
        self._set_running_state(True)

    @staticmethod
    def _select_by_substring(combo: QComboBox, hint: str) -> None:
        h = hint.lower()
        for i in range(combo.count()):
            name = (combo.itemData(i) or combo.itemText(i)).lower()
            if h in name:
                combo.setCurrentIndex(i)
                return

    # ── 启停 ──
    def _pull_config(self) -> None:
        # 子 config 是 frozen，用 replace 整体换
        self.cfg.translation = replace(
            self.cfg.translation,
            source_language=self.src_lang.currentData(),
            target_language=self.tgt_lang.currentData(),
        )
        self.cfg.audio = replace(
            self.cfg.audio, input_device=self.input_dev.currentData(),
            output_device=self.output_dev.currentData(), output_mode=self.output_mode.currentData(),
            monitor_device=self.monitor_dev.currentData(),
        )

    def _tick_press(self) -> None:
        """按键全局有效，但对话框、连续模式、收尾期间不允许新开麦。"""
        press = self.press
        if press is None or self._quitting:
            return
        mode = platform_shortcuts.get_mode()
        enabled = (self.hotkeys.isChecked() and self.run_task is None and press.mode != 'selfcheck'
                   and QApplication.activeModalWidget() is None)
        output_error = self._output_error() if mode and enabled else ''
        if mode and not self._last_key and enabled and press.mode == 'idle':
            if mode == 'translate' and not has_credentials(self.cfg.credentials):
                self.status_bar.showMessage(self.i18n.t('dialog.error.no_credentials'), 5000)
            elif output_error:
                self.status_bar.showMessage(output_error, 5000)
            else:
                self._pull_config()
                press.output_device = self.cfg.audio.output_device
        self._last_key = mode
        press.key(mode == 'translate', mode == 'raw', self.cfg,
                  enabled=enabled and not output_error)
        press.poll(self.bus.emit_event)
        if self.run_task is not None:
            return
        status = (press.mode, press.message)
        if status == self._press_status:
            return
        self._press_status = status
        self._set_running_state(press.mode != 'idle')
        self.stop_btn.setEnabled(press.mode in ('hold', 'raw', 'selfcheck'))
        if press.error:
            self.bus.error.emit(press.error)
            self.bus.status.emit('error', '')
        elif press.mode == 'idle':
            self.bus.status.emit('idle', '')
        elif press.mode == 'finishing':
            self.bus.status.emit('finishing', '')
        else:
            self.bus.status.emit(press.mode, '')
        self._update_output_controls()

    def _on_start(self) -> None:
        if self.run_task is not None or (self.press is not None and self.press.mode != 'idle'):
            return
        if not has_credentials(self.cfg.credentials):
            QMessageBox.warning(
                self, self.i18n.t("dialog.error.title"),
                self.i18n.t("dialog.error.no_credentials"),
            )
            self._open_settings()
            return
        if output_error := self._output_error():
            self.status_bar.showMessage(output_error, 5000)
            return
        self._pull_config()

        self.orchestrator = Orchestrator(self.cfg, event_bus=self.bus)
        self._set_running_state(True)
        self._sentence_count = 0
        self._audio_bytes = 0
        self.bus.status.emit("connecting", self.i18n.t("status.connecting"))

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # qasync 未启动 / loop 不在当前线程：直接报错而非静默
            logger.error("no running event loop; qasync not initialized?")
            self.bus.error.emit("event loop not available")
            self._set_running_state(False)
            return
        self.run_task = loop.create_task(self._run_orch())

    async def _run_orch(self) -> None:
        try:
            await self.orchestrator.run()
            self.bus.status.emit("stopped", self.i18n.t("status.stopped"))
        except Exception as e:
            logger.exception("orchestrator crash")
            self.bus.error.emit(repr(e))
            self.bus.status.emit("error", self.i18n.t("status.error"))
        finally:
            self.run_task = None
            self._set_running_state(False)

    def _on_stop(self) -> None:
        if self.press is not None and self.press.mode != 'idle':
            self.press.stop()
        elif self.orchestrator is not None:
            self.orchestrator.stop()

    def _set_running_state(self, running: bool) -> None:
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        for w in (self.src_lang, self.tgt_lang, self.input_dev, self.output_mode,
                  self.refresh_btn, self.settings_btn):
            w.setEnabled(not running)
        self._update_output_controls()
        # 菜单 File → Settings 也跟随禁用，避免运行中改 cfg 让用户误以为生效
        # （cfg 已 snapshot 给 orchestrator，本会话不会受影响，下次启动才生效）
        if hasattr(self, "act_settings"):
            self.act_settings.setEnabled(not running)

    # ── Bus 回调 ──
    def _count_sentence(self, text: str, is_definite: bool) -> None:
        if is_definite and text.strip():
            self._sentence_count += 1

    def _on_audio(self, n: int) -> None:
        self._audio_bytes += n

    def _on_error(self, msg: str) -> None:
        self.status_bar.showMessage(f"{self.i18n.t('status.error')}: {msg}", 8000)

    def _on_status(self, key: str, msg: str) -> None:
        state_map = {
            "idle": "idle", "stopped": "idle",
            "running": "running", "hold": "running", "raw": "running",
            "error": "error",
            "connecting": "busy", "opening_audio": "busy",
            "audio_ready": "busy", "session_starting": "busy",
        }
        state = state_map.get(key, "busy")
        display = msg or self.i18n.t(f"status.{key}")
        self.status_badge.set_state(state, display)
        # 同时记下原始 key，给 _apply_translations 切语言时反查 i18n 用
        self.status_badge.setProperty("status_key", key)

    def _tick_metrics(self) -> None:
        current = self.press if self.press is not None and self.run_task is None else self.orchestrator
        stats = current.stats if current else None
        self.audio_meter.set_level(stats.input_level if stats else 0.0)
        self.output_meter.set_level(stats.output_level if stats else 0.0)
        self.diagnostics.setText(stats.summary(self.i18n.lang) if stats else '')
        kb = self._audio_bytes / 1024
        if self.press is not None and self.run_task is None:
            tokens = self.press.tokens
            self.metric_label.setText(self.i18n.t('ptt.usage',
                raw=f'{self.press.raw_seconds:.1f}', sent=f'{self.press.seconds_in:.1f}',
                played=f'{self.press.seconds_out:.1f}', cost=f'{self.press.cost:.5f}',
                tokens=f'{tokens.input_audio:g}/{tokens.output_text:g}/{tokens.output_audio:g}'
                if self.press.reports else '—', missing=self.press.unreported))
            return
        self.metric_label.setText(
            f"{self.i18n.t('stats.audio_received')}: {kb:.1f} KB · "
            f"{self._sentence_count} {self.i18n.t('stats.sentences')}"
        )

    # ── 菜单 actions ──
    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.cfg, self.i18n, self)
        dlg.settings_saved.connect(self._on_settings_saved)
        dlg.exec()

    def _on_settings_saved(self) -> None:
        self.status_bar.showMessage(self.i18n.t("settings.saved"), 3000)

    def _set_theme(self, theme: ThemeName) -> None:
        self._theme = theme
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(stylesheet(theme))

    def _show_about(self) -> None:
        from doppelvoice import __version__
        QMessageBox.about(
            self,
            self.i18n.t("dialog.about.title"),
            self.i18n.t("dialog.about.body", version=__version__),
        )

    def _clear_subtitles(self) -> None:
        self.src_view.clear_all()
        self.tgt_view.clear_all()
        self._sentence_count = 0
        self._audio_bytes = 0

    # ── 关闭 ──
    def closeEvent(self, event):  # noqa: N802
        # 已经在退出过程中：直接接受第二次的 close 事件，不再弹确认框
        if self._quitting:
            event.accept()
            return
        if self.run_task is not None:
            ret = QMessageBox.question(
                self, self.i18n.t("app.title"), self.i18n.t("dialog.confirm_quit"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if ret != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._metrics_timer.stop()
        self._press_timer.stop()
        if self.press is not None:
            self.press.close()
        if self.orchestrator is not None:
            self.orchestrator.stop()
        if self.run_task is not None and not self.run_task.done():
            self._quitting = True
            event.ignore()
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                # 极端情况：loop 已经关；直接强退
                event.accept()
                return
            loop.create_task(self._graceful_quit())
        else:
            event.accept()

    async def _graceful_quit(self) -> None:
        if self.run_task is not None:
            try:
                await asyncio.wait_for(self.run_task, timeout=5.0)
            except asyncio.TimeoutError:
                self.run_task.cancel()
                try:
                    await asyncio.wait_for(self.run_task, timeout=3.0)
                except (asyncio.CancelledError, asyncio.TimeoutError):
                    pass
            except Exception:
                pass
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            app.quit()
