"""Qt 桌面端发言面板。配置只在 SettingsDialog 编辑；音频任务只使用会话快照。"""
from __future__ import annotations

import asyncio
import sys
from dataclasses import replace
from datetime import date, datetime
from time import monotonic

from loguru import logger
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QMainWindow, QMenu, QMessageBox, QPushButton,
    QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from doppelvoice.audio.routing import is_local_output, is_virtual_device
from doppelvoice.config import AppConfig, AudioConfig, Credentials
from doppelvoice.gui import platform_shortcuts
from doppelvoice.gui.bus import GuiEventBus
from doppelvoice.gui.env_io import has_credentials
from doppelvoice.gui.i18n import I18n
from doppelvoice.gui.mac_session import PressController
from doppelvoice.gui.restart import restart_application
from doppelvoice.gui.settings_dialog import SettingsDialog
from doppelvoice.gui.theme import ThemeName, stylesheet, tokens
from doppelvoice.gui.usage_dialog import UsageDialog
from doppelvoice.gui.usage_history import UsageLedger, new_record
from doppelvoice.gui.widgets.speech_panel import Caption, DeviceRow, WavePanel, icon, label
from doppelvoice.pipeline.orchestrator import Orchestrator
from doppelvoice.utils.log import safe_error_message


def _row(parent=None, spacing=10):
    layout = QHBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return layout


def _button(action, name='quietButton'):
    button = QPushButton()
    button.setObjectName(name)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(lambda: action())
    return button


def _repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class MainWindow(QMainWindow):
    def __init__(self, cfg: AppConfig, i18n: I18n, theme: ThemeName = 'light'):
        super().__init__()
        self.cfg, self.i18n, self._theme = cfg, i18n, theme
        self.bus = GuiEventBus()
        self.ledger = UsageLedger()
        self.press = PressController(ledger=self.ledger)
        self.orchestrator: Orchestrator | None = None
        self.run_task: asyncio.Task | None = None
        self._usage_dialog = None
        self._settings = None
        self._quitting = self._restart = self._exit_ready = False
        self._last_key = None
        self._after_stop = None
        self._state = 'idle'  # Presentation only. press.mode and run_task own the actual interlock.
        self._stopping = False
        self._started = 0.
        self._day = None
        self._audio = cfg.audio
        self.setWindowTitle('Doppelvoice')
        self.resize(504, 670)
        self.setMinimumWidth(480)
        self._build_ui()
        self.bus.source_text.connect(self.src_view.feed)
        self.bus.target_text.connect(self.tgt_view.feed)
        self.bus.error.connect(self._error)
        self.i18n.language_changed.connect(self._render)
        self._settings_saved()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(40)
        QApplication.instance().aboutToQuit.connect(self.press.close)

    def _tr(self, zh, en):
        return en if self.i18n.lang == 'en' else zh

    def _build_ui(self):
        central = QWidget()
        central.setObjectName('central')
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        body = QVBoxLayout()
        body.setContentsMargins(24, 6, 24, 18)
        body.setSpacing(16)
        layout.addLayout(body, 1)

        top = _row()
        self.feedback = label('feedback')
        self.feedback.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.settings_btn = _button(self._open_settings)
        top.addWidget(self.feedback, 1)
        top.addWidget(self.settings_btn)
        body.addLayout(top)

        heading = _row()
        logo = label('logo')
        logo.setFixedSize(34, 34)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setPixmap(icon('audio', '#ffffff', 22).pixmap(22, 22))
        heading.addWidget(logo)
        heading.addWidget(label('brand', 'Doppelvoice'))
        heading.addStretch()
        self.provider_btn = _button(self._open_settings)
        self.badge = label('badge')
        heading.addWidget(self.provider_btn)
        heading.addWidget(self.badge)
        body.addLayout(heading)
        self.wave = WavePanel()
        body.addWidget(self.wave, 5)

        self.pages = QStackedWidget()
        self.pages.setMinimumHeight(110)
        self.shortcuts = QWidget()
        cards = _row(self.shortcuts, 12)
        self.translate_hint = label('shortTranslate')
        self.raw_hint = label('shortRaw')
        for text, keys in ((self.translate_hint, 'Right Alt'), (self.raw_hint, 'Right Ctrl  +  Right Alt')):
            card = QFrame()
            card.setObjectName('shortcutCard')
            items = QVBoxLayout(card)
            items.setAlignment(Qt.AlignmentFlag.AlignCenter)
            items.setSpacing(10)
            items.addWidget(text, 0, Qt.AlignmentFlag.AlignHCenter)
            items.addWidget(label('keycap', keys), 0, Qt.AlignmentFlag.AlignHCenter)
            cards.addWidget(card, 1)
        self.pages.addWidget(self.shortcuts)
        self.captions = QWidget()
        captions = QVBoxLayout(self.captions)
        captions.setContentsMargins(2, 1, 2, 1)
        captions.setSpacing(7)
        self.src_view, self.tgt_view = Caption(), Caption()
        self.src_tag, self.tgt_tag = label('sourceTag'), label('targetTag')
        for caption, tag, stretch in ((self.src_view, self.src_tag, 1), (self.tgt_view, self.tgt_tag, 2)):
            line = _row()
            line.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
            line.addWidget(caption, 1)
            captions.addLayout(line, stretch)
        self.pages.addWidget(self.captions)
        self.note = QWidget()
        note = QVBoxLayout(self.note)
        note.setContentsMargins(0, 0, 0, 0)
        note.setSpacing(7)
        note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.note_icon = label('noteIcon')
        self.note_icon.setFixedSize(34, 34)
        self.note_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.note_title, self.note_tip = label('noteTitle'), label('noteTip')
        for item in (self.note_icon, self.note_title, self.note_tip):
            note.addWidget(item, 0, Qt.AlignmentFlag.AlignCenter)
        self.pages.addWidget(self.note)
        body.addWidget(self.pages, 3)

        devices = QFrame()
        devices.setObjectName('devices')
        device_layout = QVBoxLayout(devices)
        device_layout.setContentsMargins(1, 1, 1, 1)
        device_layout.setSpacing(0)
        self.input_row = DeviceRow('mic')
        self.output_row = DeviceRow('headphones')
        separator = QFrame()
        separator.setObjectName('deviceLine')
        separator.setFixedHeight(1)
        device_layout.addWidget(self.input_row)
        device_layout.addWidget(separator)
        device_layout.addWidget(self.output_row)
        for row in (self.input_row, self.output_row):
            row.clicked.connect(lambda: self._open_settings('audio'))
        body.addWidget(devices)

        actions = _row(spacing=12)
        self.primary = _button(self._primary, 'primaryAction')
        self.secondary = _button(self._secondary, 'secondaryAction')
        for button, stretch in ((self.primary, 14), (self.secondary, 10)):
            button.setFixedHeight(44)
            actions.addWidget(button, stretch)
        body.addLayout(actions)
        body.addSpacing(1)

        foot = QFrame()
        foot.setObjectName('speechFooter')
        foot.setFixedHeight(52)
        footer = _row(foot)
        footer.setContentsMargins(18, 0, 18, 0)
        self.usage_btn = _button(self._open_usage)
        self.cost = label('speechCost')
        self.more = _button(self._more)
        footer.addWidget(self.usage_btn)
        footer.addStretch()
        footer.addWidget(self.cost)
        footer.addStretch()
        footer.addWidget(self.more)
        layout.addWidget(foot)
        for shortcut, callback in (('Ctrl+,', self._open_settings), ('Ctrl+Q', self.close)):
            action = QAction(self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(lambda checked=False, fn=callback: fn())
            self.addAction(action)

    def _render(self):
        tr, t = self._tr, self.i18n.t
        colors = tokens(self._theme)
        local = self._state == 'raw'
        test = self._state == 'selfcheck'
        idle = self._state == 'idle'
        ready = has_credentials(self.cfg.credentials)
        self.settings_btn.setText(t('action.settings'))
        self.usage_btn.setText(t('action.usage'))
        self.more.setText(tr('更多', 'More'))
        for widget, name in ((self.settings_btn, 'settings'), (self.usage_btn, 'chart'), (self.more, 'more')):
            widget.setIcon(icon(name, colors['text_muted']))
        self.provider_btn.setText((tr('阿里千问', 'Qwen') if self.cfg.provider == 'qwen' else tr('豆包同传', 'Doubao')) + '  ›')
        self.provider_btn.setToolTip(self.cfg.model)
        for widget in (self.settings_btn, self.provider_btn, self.input_row, self.output_row):
            widget.setEnabled(idle)
        self.wave.theme = self._theme
        self.wave.local = local
        self.wave.labels = (tr('输入', 'Input'), tr('输出', 'Output'))
        source = 'auto' if self.cfg.provider == 'qwen' else self.cfg.translation.source_language
        target = self.cfg.translation.target_language
        direction = t('config.lang.zhen') if target == 'zhen' else f"{t('config.lang.'+source)}    →    {t('config.lang.'+target)}"
        self.wave.heading = tr('本地直通', 'Local passthrough') if local else (
            tr('本地录音自检', 'Local mic test') if test else direction)
        self.wave.update()
        self.translate_hint.setText(tr('按住翻译', 'Hold to translate'))
        self.raw_hint.setText(tr('按住说原声', 'Hold for passthrough'))
        self.shortcuts.setToolTip(t('ptt.hotkeys'))
        self.src_tag.setText(t('subtitle.source'))
        self.tgt_tag.setText(t('subtitle.target'))
        self.src_tag.setVisible(self.cfg.show_source)
        self.src_view.setVisible(self.cfg.show_source)
        self.src_tag.setFixedWidth(self.tgt_tag.sizeHint().width())
        for view, size, tone, weight in ((self.src_view, 15, 'text_muted', 400),
                                         (self.tgt_view, self.cfg.font_size, 'text', 600)):
            view.setStyleSheet(f'color:{colors[tone]};font-size:{size}px;font-weight:{weight};border:none;background:transparent;')
        self.src_view.setPlaceholderText(tr('等待发言…', 'Listening…'))
        self.tgt_view.setPlaceholderText(tr('等待译文…', 'Waiting for translation…'))
        if idle and self.cfg.hotkeys and sys.platform == 'win32':
            self.pages.setCurrentWidget(self.shortcuts)
        elif idle or local or test:
            if test:
                title = tr('请正常说话，录满 5 秒后自动回放', 'Speak for 5 seconds, then listen to the replay')
                tip = tr('关麦后仅在耳机播放，不上传、不保存录音。', 'Headphones only. Nothing uploaded or saved.')
            elif local:
                title = tr('正在直通原声，不进行翻译', 'Sending your voice without translation')
                tip = (tr('先松开右 Alt，再松开右 Ctrl 即可停止。', 'Release Right Alt before Right Ctrl to stop.')
                       if self.press.mode == 'raw' else tr('点击「停止直通」结束。', 'Click Stop to finish.'))
            else:
                title = tr('手动发言', 'Manual controls')
                tip = tr('全局快捷键未启用，请使用下方按钮。', 'Global shortcuts are off. Use the buttons below.')
            self.note_icon.setPixmap(icon('headphones' if test else 'shield' if local else 'mic', colors['primary']).pixmap(20, 20))
            self.note_title.setText(title)
            self.note_tip.setText(tip)
            self.pages.setCurrentWidget(self.note)
        else:
            self.pages.setCurrentWidget(self.captions)
        self._show_devices()
        if idle:
            self._badge(tr('已就绪', 'Ready') if ready else tr('待配置', 'Setup'), 'ready' if ready else 'off')
            main, alt, glyph = tr('开始翻译', 'Start translation'), tr('原声直通', 'Passthrough'), 'audio'
        elif local:
            self._badge(tr('原声中', 'Live voice'), 'raw')
            main, alt, glyph = tr('停止直通', 'Stop passthrough'), tr('切换到翻译', 'Translate'), 'lang'
        elif test:
            self._badge(tr('录音中', 'Recording'), 'busy')
            main, alt, glyph = t('ptt.selfcheck.cancel'), tr('音频设备', 'Audio devices'), 'headphones'
        else:
            self._badge(tr('翻译中', 'Translating'), 'busy')
            main, alt, glyph = tr('停止翻译', 'Stop translation'), tr('查看统计', 'View usage'), 'chart'
        self.primary.setObjectName('primaryAction' if idle else 'stopAction')
        self.primary.setText(t('status.finishing') if self._stopping else main)
        self.primary.setIcon(icon('mic' if idle else 'stop', '#ffffff'))
        self.primary.setEnabled(not self._stopping)
        _repolish(self.primary)
        self.secondary.setText(alt)
        self.secondary.setIcon(icon(glyph, colors['text']))
        self.secondary.setEnabled(not self._stopping)
        if self._stopping:
            self._badge(t('status.finishing'), 'busy')
        self._update_cost()

    def _show_devices(self):
        a = self._audio
        name = a.input_device or self.i18n.t('ptt.default_input')
        virtual = a.output_device or self._tr('未选择虚拟麦', 'Select virtual mic')
        monitor = a.monitor_device or self.i18n.t('config.pick_monitor')
        output = {'local': monitor + self._tr(' · 仅本地试听', ' · Local only'), 'meeting': virtual,
                  'both': f'{virtual} + {monitor}'}[a.output_mode]
        self.input_row.describe(self.i18n.t('config.input_device'), name)
        self.output_row.describe(self._tr('输出至', 'Output'), output)

    def _badge(self, text, state):
        self.badge.setText('●  ' + text)
        if self.badge.property('state') != state:
            self.badge.setProperty('state', state)
            _repolish(self.badge)

    def _notify(self, text: str, error=False):
        self.feedback.setToolTip(text)
        self.feedback.setText(self.feedback.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, self.width() - 150))
        self.feedback.setProperty('error', error)
        _repolish(self.feedback)
        if error:
            self._badge(self.i18n.t('status.error'), 'error')

    def _error(self, message: str):
        self._notify(message, True)

    def _update_cost(self):
        if self._state == 'idle':
            today = date.today()
            if self._day != today:
                self._today = self.ledger.summary('today')
                self._day = today
            text = self._tr('今日约', 'Today ≈') + f"  ¥{self._today['cost']:.4f}"
            if self._today['unknown_runs']:
                text += ' *'
                self.cost.setToolTip(self._tr('不含用量未知的记录', 'Excludes runs with missing usage'))
            else:
                self.cost.setToolTip('')
        elif self._state in ('raw', 'selfcheck'):
            text = self._tr('本地处理 · 免费', 'Local · Free')
        else:
            run = self.orchestrator if self.run_task is not None else self.press
            text = self._tr('本次约', 'This run ≈') + f'  ¥{run.current_cost():.4f}'
        self.cost.setText(text)

    def _begin(self, state: str, audio: AudioConfig):
        self._state = state
        self._audio = audio
        self._started = monotonic()
        self._notify('')
        self.cost.setToolTip('')
        self.wave.reset()
        self._clear_subtitles()
        self._render()

    def _finished(self, stats, error=''):
        previous = self._state
        self._state = 'idle'
        self._day = None
        self._audio = self.cfg.audio
        self.wave.reset()
        self._stopping = False
        self._render()
        if error:
            self._error(error)
        elif previous == 'selfcheck':
            self._notify(stats.summary(self.i18n.lang))
        elif stats.quiet or (previous == 'translation' and not stats.decoded_seconds):
            self._notify(stats.summary(self.i18n.lang))
        else:
            self._notify('')
        if self._usage_dialog is not None and self._usage_dialog.isVisible():
            self._usage_dialog.refresh()
        after, self._after_stop = self._after_stop, None
        if after and not error and not self._quitting and QApplication.activeModalWidget() is None:
            after()

    def _tick(self):
        """Poll even during modal/continuous runs to consume held shortcut edges safely."""
        if self._quitting:
            return
        key = platform_shortcuts.get_mode()
        enabled = (self.cfg.hotkeys and self.run_task is None and self.press.mode != 'selfcheck'
                   and self._settings is None and QApplication.activeModalWidget() is None
                   and QApplication.activePopupWidget() is None)
        if key and enabled and self.press.mode == 'idle':
            reason = self._output_error(self.cfg.audio)
            if key == 'translate' and not has_credentials(self.cfg.credentials):
                reason = self.i18n.t('dialog.error.no_credentials')
            if reason:
                if not self._last_key:
                    self._error(reason)
                enabled = False
        self._last_key = key
        self.press.key(key == 'translate', key == 'raw', self.cfg, enabled=enabled)
        if self._state == 'idle' and self.press.mode in ('raw', 'hold'):
            self._begin('raw' if self.press.mode == 'raw' else 'translation', self.cfg.audio)
        self.press.poll(self.bus.emit_event)
        if self.run_task is None:
            if self.press.mode == 'idle' and self._state != 'idle':
                self._finished(self.press.stats, self.press.error)
                return
            if self.press.mode == 'finishing' and not self._stopping:
                self._stopping = True
                self._render()
        if self._state == 'idle':
            if self._day != date.today():
                self._update_cost()
            return
        stats = self.orchestrator.stats if self.run_task is not None else self.press.stats
        seconds = int(monotonic() - self._started)
        if self._state == 'selfcheck':
            elapsed = f'00:0{min(5, int(stats.recorded_seconds))} / 00:05'
            if stats.stage == 'replay' and not self._stopping:
                self._badge(self._tr('回放中', 'Replay'), 'busy')
                self.note_title.setText(self._tr('已关闭麦克风，正在回放', 'Mic closed · replaying'))
        else:
            elapsed = f'{seconds // 60:02d}:{seconds % 60:02d}'
        self.wave.sample(stats.input_level, stats.output_level, elapsed)
        self.wave.setToolTip(stats.summary(self.i18n.lang))
        if self._state == 'translation' and not self._stopping:
            connecting = stats.stage in ('opening', 'connecting')
            self._badge(self.i18n.t('status.connecting') if connecting else self._tr('翻译中', 'Translating'), 'busy')
        self._update_cost()

    def _output_error(self, audio: AudioConfig):
        if audio.output_mode != 'local' and not is_virtual_device(audio.output_device or ''):
            return self.i18n.t('ptt.select_output')
        if audio.output_mode != 'meeting' and not is_local_output(audio.monitor_device or ''):
            return self.i18n.t('ptt.select_monitor')
        return ''

    def _primary(self):
        if self._state == 'idle':
            self._start_translation()
        else:
            self._stop()

    def _secondary(self):
        if self._state == 'idle':
            if reason := self._output_error(self.cfg.audio):
                self._error(reason)
                self._open_settings('audio')
                return
            self.press.start(self.cfg, 'passthrough')
            self._begin('raw', self.cfg.audio)
        elif self._state == 'translation':
            self._open_usage()
        else:
            # Only an explicit button click may start translation after local mode ends.
            self._after_stop = self._start_translation if self._state == 'raw' else lambda: self._open_settings('audio')
            self._stop()

    def _stop(self):
        self._stopping = True
        if self.run_task is not None:
            self.orchestrator.stop()
        else:
            self.press.stop()
        self._render()

    def _selfcheck(self, draft: AppConfig):
        if self._state != 'idle' or self._quitting:
            return
        audio = replace(draft.audio, output_mode='local', output_device=None)
        if reason := self._output_error(audio):
            self._error(reason)
            return
        self.press.selfcheck(AppConfig(Credentials(), audio=audio))
        self._begin('selfcheck', audio)

    def _start_translation(self):
        if self._quitting or self.run_task is not None or self.press.mode != 'idle':
            return
        if not has_credentials(self.cfg.credentials):
            self._error(self.i18n.t('dialog.error.no_credentials'))
            self._open_settings()
            return
        if reason := self._output_error(self.cfg.audio):
            self._error(reason)
            self._open_settings('audio')
            return
        try:
            loop = asyncio.get_running_loop()
            self.orchestrator = Orchestrator(self.cfg, event_bus=self.bus)
        except (RuntimeError, ValueError) as exc:
            self._error(safe_error_message(exc))
            return
        self._orch_started_at = datetime.now().astimezone().isoformat(timespec='seconds')
        self.run_task = loop.create_task(self._run_orch())
        self._begin('translation', self.cfg.audio)

    async def _run_orch(self):
        run = self.orchestrator
        error = ''
        try:
            await run.run()
        except asyncio.CancelledError:
            error = 'Cancelled'
            raise
        except Exception as exc:
            logger.exception('Continuous translation failed')
            error = safe_error_message(exc) or 'Translation failed'
        finally:
            self.run_task = None
            self.orchestrator = None
            cfg, stats = run.cfg, run.stats
            status = 'success' if stats.decoded_seconds else ('no_output' if stats.sent else 'error')
            if error:
                status = 'cancelled' if error == 'Cancelled' else 'error'
            self.ledger.record(new_record(
                mode='translation', status=status, started_at=self._orch_started_at, error=error,
                provider=cfg.provider, model=cfg.model, direction=cfg.direction, first_audio_ms=stats.first_audio_ms,
                region=cfg.credentials.region if cfg.provider == 'qwen' else '',
                tokens=run.tokens, cost=run.cost, estimated_cost=run.estimated_cost, reported=bool(run.reports),
                recorded_seconds=stats.recorded_seconds, output_seconds=stats.decoded_seconds,
                sent_bytes=stats.sent, received_bytes=stats.received,
                input_device=cfg.audio.input_device or '',
                output_device=(cfg.audio.monitor_device if cfg.audio.output_mode == 'local' else cfg.audio.output_device) or '',
            ))
            if not self._quitting:
                self._finished(stats, error)

    def _open_settings(self, tab='providers'):
        if self._quitting or self._state != 'idle' or self._settings is not None:
            return
        dialog = SettingsDialog(self.cfg, self.i18n, self)
        dialog.set_tab(tab)
        dialog.settings_saved.connect(self._settings_saved)
        dialog.selfcheck_requested.connect(self._selfcheck)
        dialog.usage_requested.connect(self._open_usage)
        dialog.finished.connect(self._settings_closed)
        self._settings = dialog
        dialog.open()  # do not run a nested event loop while qasync is probing credentials

    def _settings_closed(self, result):
        self._settings.deleteLater()
        self._settings = None

    def _settings_saved(self):
        self._audio = self.cfg.audio
        self.press.prepare(self.cfg, self.cfg.warm)
        self._clear_subtitles()
        self._notify('')
        self._render()

    def _open_usage(self):
        if self._usage_dialog is None:
            self._usage_dialog = UsageDialog(self.ledger, self.i18n, self)
        self._usage_dialog.refresh()
        self._usage_dialog.show()
        self._usage_dialog.raise_()
        self._usage_dialog.activateWindow()

    def _clear_subtitles(self):
        self.src_view.clear()
        self.tgt_view.clear()

    def _more(self):
        t = self.i18n.t
        menu = QMenu(self)
        settings = menu.addAction(t('settings.tab.advanced'), lambda: self._open_settings('advanced'))
        settings.setEnabled(self._state == 'idle')
        if self._state == 'idle' and not self.tgt_view.document().isEmpty():
            show = self.pages.currentWidget() is not self.captions
            text = self._tr('查看上次字幕', 'Show last subtitles') if show else self._tr('返回待机', 'Back to idle')
            menu.addAction(text, lambda: self.pages.setCurrentWidget(self.captions) if show else self._render())
        menu.addAction(t('action.clear_subtitles'), self._clear_subtitles)
        language = menu.addMenu(t('menu.lang'))
        for code in ('zh', 'en'):
            language.addAction(t('menu.lang.' + code), lambda checked=False, c=code: self.i18n.set_language(c))
        other = 'dark' if self._theme == 'light' else 'light'
        menu.addAction(t('menu.view.theme.' + other), lambda: self._set_theme(other))
        menu.addSeparator()
        menu.addAction(t('menu.help.docs'), lambda: QDesktopServices.openUrl(QUrl('https://github.com/mkuiwu/Doppelvoice-cross-platform')))
        menu.addAction(t('menu.help.about'), self._about)
        menu.addSeparator()
        menu.addAction(t('action.restart'), lambda: self._exit(True))
        menu.addAction(t('menu.file.exit'), self.close)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.more.mapToGlobal(self.more.rect().topLeft()))

    def _set_theme(self, theme: ThemeName):
        self._theme = theme
        QApplication.instance().setStyleSheet(stylesheet(theme))
        self._render()

    def _about(self):
        from doppelvoice import __version__
        QMessageBox.about(self, self.i18n.t('dialog.about.title'),
                          self.i18n.t('dialog.about.body', version=__version__))

    def closeEvent(self, event):  # noqa: N802
        if self._exit_ready:
            event.accept()
            return
        event.ignore()
        QTimer.singleShot(0, lambda: self._exit(False))

    def _exit(self, restart):
        if self._quitting:
            return
        if self._state != 'idle':
            answer = QMessageBox.question(
                self, self.i18n.t('app.title'),
                self._tr('将停止当前运行，确定继续吗？', 'This stops the current session. Continue?'),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._quitting = True
        self._restart = restart
        self._timer.stop()
        self.press.stop()
        if self.orchestrator is not None:
            self.orchestrator.stop()
            self.run_task.get_loop().create_task(self._graceful_quit(self.run_task))
        else:
            self._quit()

    async def _graceful_quit(self, task):
        try:
            await asyncio.wait_for(task, timeout=5)
        except (Exception, asyncio.CancelledError):
            logger.warning('Continuous translation did not finish cleanly during shutdown')
        self._quit()

    def _quit(self):
        self.press.close()
        if self._restart:
            try:
                restart_application()
            except OSError as exc:
                QMessageBox.warning(self, self.i18n.t('status.error'), safe_error_message(exc))
        self._exit_ready = True
        QApplication.instance().quit()
