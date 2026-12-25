"""Preferences live in the dialog until Save; translation and self-check use snapshots."""
from __future__ import annotations

import asyncio
import os
from dataclasses import replace

from loguru import logger
from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QDoubleSpinBox, QFrame, QHBoxLayout,
    QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox, QStackedWidget,
    QVBoxLayout, QWidget,
)

from doppelvoice.audio.devices import list_unique_devices
from doppelvoice.audio.routing import is_local_output, is_virtual_device, preferred_monitor
from doppelvoice.config import AppConfig, Credentials, QWEN_MODEL, QWEN_REGIONS, valid_workspace
from doppelvoice.engine.factory import probe
from doppelvoice.gui.env_io import read_env, write_env
from doppelvoice.gui.i18n import I18n
from doppelvoice.gui.preferences import preference_values
from doppelvoice.gui.widgets.panel_settings import GroupBox, Segments, STYLE, Switch, button, label
from doppelvoice.utils.log import safe_error_message

_TABS = ('providers', 'audio', 'language', 'advanced')
_LANGS = ('zh', 'en', 'ja', 'id', 'es', 'pt', 'de', 'fr')


def _line(*widgets):
    result = QWidget()
    layout = QHBoxLayout(result)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(9)
    for widget in widgets:
        layout.addWidget(widget)
    return result


def _combo(items, current):
    combo = QComboBox()
    for text, data in items:
        combo.addItem(text, data)
    combo.setCurrentIndex(combo.findData(current))
    combo.setFixedWidth(277)
    return combo


def _entry(value, placeholder, password=False):
    field = QLineEdit()
    field.setPlaceholderText(placeholder)
    field.setFixedWidth(277)
    if password:
        field.setEchoMode(QLineEdit.EchoMode.Password)
        field.setClearButtonEnabled(True)
    field.setText(value)
    return field


def _spin(value, low, high, step, suffix):
    field = QSpinBox()
    field.setRange(min(low, value), max(high, value))
    field.setSingleStep(step)
    field.setValue(value)
    field.setSuffix(suffix)
    return field


class SettingsDialog(QDialog):
    settings_saved = Signal()
    selfcheck_requested = Signal(object)
    usage_requested = Signal()

    def __init__(self, cfg: AppConfig, i18n: I18n, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.t = i18n.t
        self._provider = cfg.provider
        self._probe_task = None
        self.setWindowTitle('Doppelvoice · ' + self.t('settings.title'))
        self.setModal(True)
        self.resize(1010, 650)
        self.setStyleSheet(STYLE)
        self._build_ui()
        self._show_provider(cfg.provider)
        self.set_tab('providers')
        self.finished.connect(self._cancel_probe)

    def _build_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        side = QFrame()
        side.setObjectName('sidebar')
        side.setFixedWidth(210)
        nav = QVBoxLayout(side)
        nav.setContentsMargins(14, 28, 14, 18)
        nav.setSpacing(6)
        nav.addWidget(label('   Doppelvoice', 'brand'))
        nav.addSpacing(19)
        nav.addWidget(label('   ' + self.t('prefs.caption'), 'hint'))
        self.nav = QButtonGroup(self)
        for index, tab in enumerate(_TABS):
            part = button(self.t('prefs.' + tab), lambda _=False, key=tab: self.set_tab(key), 'nav')
            part.setCheckable(True)
            self.nav.addButton(part, index)
            nav.addWidget(part)
        nav.addStretch()
        nav.addWidget(button(self.t('action.usage'), self._open_usage, 'nav'))
        nav.addWidget(button('‹   ' + self.t('prefs.back'), self.reject, 'nav'))
        layout.addWidget(side)
        main = QVBoxLayout()
        main.setContentsMargins(30, 23, 30, 19)
        main.setSpacing(16)
        heading = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(4)
        self.title = label('', 'titleText')
        self.subtitle = label('', 'hint', wrap=True)
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        heading.addLayout(titles, 1)
        heading.addWidget(button(self.t('settings.cancel'), self.reject, 'link'))
        heading.addWidget(button(self.t('prefs.save'), self._on_save, 'save'))
        main.addLayout(heading)
        self.tabs = QStackedWidget()
        for build in (self._providers, self._audio, self._language, self._advanced):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            page = QWidget()
            box = QVBoxLayout(page)
            box.setSpacing(13)
            box.setContentsMargins(1, 1, 5, 1)
            build(box)
            box.addStretch()
            scroll.setWidget(page)
            self.tabs.addWidget(scroll)
        main.addWidget(self.tabs, 1)
        layout.addLayout(main, 1)

    def set_tab(self, tab: str):
        index = _TABS.index(tab)
        self.nav.button(index).setChecked(True)
        self.tabs.setCurrentIndex(index)
        self.title.setText(self.t('prefs.' + tab))
        self.subtitle.setText(self.t('prefs.' + tab + '.hint'))
        if tab == 'audio' and not self.input_dev.count():
            self._refresh_devices()

    def _providers(self, layout):
        t = self.t
        layout.addWidget(label(t('prefs.choose'), 'section'))
        self.cards = {}
        self.card_group = QButtonGroup(self)
        cards = QHBoxLayout()
        cards.setSpacing(12)
        for key, model, glyph, color in (('qwen', 'Qwen LiveTranslate 3.8', 'Q', '#714be0'),
                                         ('doubao', 'Seed LiveInterpret 2.0', 'D', '#2765e7')):
            card = button('', lambda _=False, provider=key: self._show_provider(provider), 'provider')
            card.setCheckable(True)
            card.setAccessibleName(t('settings.provider.' + key))
            card.setMinimumHeight(80)
            self.card_group.addButton(card)
            row = QHBoxLayout(card)
            row.setContentsMargins(15, 12, 15, 12)
            row.setSpacing(11)
            logo = label(glyph)
            logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
            logo.setFixedSize(40, 40)
            background = '#ede8ff' if key == 'qwen' else '#e5f1ff'
            logo.setStyleSheet(f'color:{color};background:{background};border-radius:12px;font-size:20px;font-weight:700;')
            text = QVBoxLayout()
            text.setSpacing(3)
            text.addWidget(label(t('settings.provider.' + key), 'section'))
            text.addWidget(label(model, 'hint'))
            marker = label('○', 'dot')
            row.addWidget(logo)
            row.addLayout(text, 1)
            row.addWidget(marker)
            for widget in card.findChildren(QWidget):
                widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            cards.addWidget(card, 1)
            self.cards[key] = card, marker
        layout.addLayout(cards)
        # Do not call load_dotenv while editing: Cancel must leave the environment untouched.
        saved = read_env()
        def get(name, default=''):
            return os.getenv(name, saved.get(name, default))

        current = self.cfg.credentials
        self.resource_id = _entry(get('DOUBAO_RESOURCE_ID', 'volc.service_type.10053'), 'Resource ID')
        self.api_key = _entry(get('DOUBAO_API_KEY'), 'API Key', True)
        self.app_key = _entry(get('DOUBAO_APP_KEY'), 'App Key', True)
        self.access_key = _entry(get('DOUBAO_ACCESS_KEY'), 'Access Key', True)
        if current.provider == 'doubao':
            self.resource_id.setText(current.resource_id)
            if current.api_key:
                self.api_key.setText(current.api_key)
            elif current.app_key or current.access_key:
                self.app_key.setText(current.app_key)
                self.access_key.setText(current.access_key)
        default_auth = 'legacy' if not self.api_key.text() and self.app_key.text() else 'api'
        auth = get('DOUBAO_AUTH_MODE', default_auth)
        if current.provider == 'doubao' and current.ready:
            auth = 'api' if current.api_key else 'legacy'
        self.auth = Segments([('api', 'API Key'), ('legacy', t('prefs.legacy'))],
                             auth if auth in ('api', 'legacy') else default_auth)
        self.warm = Switch(self.cfg.warm)
        self.auth.changed.connect(self._auth_changed)
        self.doubao = GroupBox()
        self.doubao.add(t('prefs.auth'), self.auth)
        self.doubao.add(t('settings.api.resource_id'), self.resource_id)
        self.api_row = self.doubao.add('API Key', self.api_key)
        self.app_row = self.doubao.add('App Key', self.app_key)
        self.access_row = self.doubao.add('Access Key', self.access_key)
        self.doubao.add(t('prefs.warm'), self.warm, t('prefs.warm.hint'))
        self.qwen = GroupBox()
        qwen = current if current.provider == 'qwen' else Credentials(
            provider='qwen', api_key=get('DASHSCOPE_API_KEY'), workspace=get('DASHSCOPE_WORKSPACE'),
            region=get('QWEN_REGION', 'cn-beijing'))
        self.qwen_region = _combo([(t('settings.provider.qwen.beijing') + ' · cn-beijing', QWEN_REGIONS[0]),
                                   (t('settings.provider.qwen.singapore') + ' · ap-southeast-1', QWEN_REGIONS[1])],
                                  qwen.region)
        self.qwen_workspace = _entry(qwen.workspace, 'Workspace ID')
        self.qwen_api_key = _entry(qwen.api_key, 'DashScope API Key', True)
        self.qwen_region.currentIndexChanged.connect(lambda _: self.qwen_api_key.clear())
        self.qwen_workspace.textChanged.connect(lambda _: self.qwen_api_key.clear())
        self.qwen.add(t('settings.provider.qwen.region'), self.qwen_region, t('prefs.region.hint'))
        self.qwen.add(t('settings.provider.qwen.workspace'), self.qwen_workspace, t('prefs.workspace.hint'))
        self.qwen.add(t('settings.provider.qwen.api_key'), self.qwen_api_key)
        self.qwen.add(t('prefs.connection'), label(t('prefs.ondemand'), 'hint'), t('prefs.ondemand.hint'))
        heading = QHBoxLayout()
        self.test_result = label('', 'hint', wrap=True)
        heading.addWidget(label(t('prefs.credentials'), 'section'))
        heading.addStretch()
        heading.addWidget(button(t('settings.api.console_link') + ' ↗', self._open_provider_console, 'link'))
        layout.addLayout(heading)
        layout.addWidget(self.doubao)
        layout.addWidget(self.qwen)
        tools = QHBoxLayout()
        self.test_btn = button(t('settings.api.test'), self._on_test_connection)
        tools.addWidget(self.test_result, 1)
        tools.addWidget(self.test_btn)
        layout.addLayout(tools)
        self.help_label = label('', 'info', wrap=True)
        layout.addWidget(self.help_label)
        self._original = {field: field.text() for field in (self.api_key, self.app_key, self.access_key,
                                                              self.resource_id, self.qwen_api_key,
                                                              self.qwen_workspace)}
        self._original_region = self.qwen_region.currentData()
        for field in self._original:
            field.textChanged.connect(self._reset_status)
        self.qwen_region.currentIndexChanged.connect(self._reset_status)

    def _show_provider(self, provider):
        self._provider = provider
        for key, (card, marker) in self.cards.items():
            active = key == provider
            card.setChecked(active)
            marker.setText('◉' if active else '○')
            marker.setStyleSheet('color:#2765e7' if active else 'color:#a9b8ce')
        qwen = provider == 'qwen'
        self.qwen.setVisible(qwen)
        self.doubao.setVisible(not qwen)
        self.help_label.setText(self.t('settings.provider.qwen.help' if qwen else 'settings.api.help'))
        self._auth_changed()
        self._languages_changed()
        self.qwen_clone_row.setVisible(qwen)
        self.doubao_clone_row.setVisible(not qwen)
        self.denoise_row.setVisible(not qwen)
        self._voice_changed()
        self.output_sr.setEnabled(not qwen)
        self.qwen_rate.setVisible(qwen)
        self.doubao_rate.setVisible(not qwen)

    def _auth_changed(self):
        legacy = self.auth.value() == 'legacy'
        self.api_row.setVisible(not legacy)
        self.app_row.setVisible(legacy)
        self.access_row.setVisible(legacy)
        self._reset_status()

    def _credentials(self):
        if self._provider == 'qwen':
            return Credentials(provider='qwen', api_key=self.qwen_api_key.text().strip(),
                               workspace=self.qwen_workspace.text().strip(), region=self.qwen_region.currentData() or '')
        cred = Credentials(resource_id=self.resource_id.text().strip() or 'volc.service_type.10053')
        if self.auth.value() == 'legacy':
            return replace(cred, app_key=self.app_key.text().strip(), access_key=self.access_key.text().strip())
        return replace(cred, api_key=self.api_key.text().strip())

    def _credential_changes(self, cred):
        # Other providers, inactive authentication methods and environment-only secrets stay untouched.
        updates = {'TRANSLATION_PROVIDER': cred.provider}
        if cred.provider == 'qwen':
            updates['QWEN_MODEL'] = QWEN_MODEL
            if cred.region != self._original_region:
                updates['QWEN_REGION'] = cred.region
            fields = {'DASHSCOPE_WORKSPACE': self.qwen_workspace, 'DASHSCOPE_API_KEY': self.qwen_api_key}
        else:
            updates['DOUBAO_AUTH_MODE'] = self.auth.value()
            fields = {'DOUBAO_RESOURCE_ID': self.resource_id}
            if self.auth.value() == 'legacy':
                fields.update(DOUBAO_APP_KEY=self.app_key, DOUBAO_ACCESS_KEY=self.access_key)
            else:
                fields['DOUBAO_API_KEY'] = self.api_key
        for name, field in fields.items():
            if self._original[field] != field.text():
                updates[name] = field.text().strip()
        return updates

    def _open_provider_console(self):
        url = ('https://bailian.console.aliyun.com/' if self._provider == 'qwen'
               else 'https://console.volcengine.com/speech/new/setting/apikeys')
        QDesktopServices.openUrl(QUrl(url))

    def _set_status(self, text, color):
        self.test_result.setStyleSheet(f'color:{color};font-size:12px;')
        self.test_result.setText(text)

    def _reset_status(self):
        self._cancel_probe()
        self.test_btn.setEnabled(True)
        ready = self._credentials().ready
        self._set_status(self.t('prefs.complete' if ready else 'prefs.incomplete'), '#008667' if ready else '#a36512')

    def _cancel_probe(self):
        if self._probe_task:
            self._probe_task.cancel()
            self._probe_task = None

    def _on_test_connection(self):
        cred = self._credentials()
        if not cred.ready:
            self._reset_status()
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._set_status(self.t('settings.api.test.fail', error='No event loop'), '#bb3d4a')
            return
        draft = replace(self.cfg, credentials=cred, translation=self._translation())
        self.test_btn.setEnabled(False)
        self._set_status(self.t('settings.api.test.testing'), '#2765e7')
        self._probe_task = loop.create_task(self._test(draft))

    async def _test(self, draft):
        try:
            elapsed = await probe(draft)
            message, color = self.t('settings.api.test.ok') + f' · {elapsed} ms', '#008667'
        except Exception as exc:
            logger.warning('Connection test failed: {}', type(exc).__name__)
            message, color = self.t('settings.api.test.fail', error=safe_error_message(exc)), '#bb3d4a'
        # Credentials can change or the dialog can close while the network awaits a reply.
        if self._probe_task is asyncio.current_task():
            self._probe_task = None
            self.test_btn.setEnabled(True)
            self._set_status(message, color)

    def _audio(self, layout):
        t = self.t
        self.route = Segments([(key, t('config.mode.' + key)) for key in ('meeting', 'local', 'both')],
                              self.cfg.audio.output_mode)
        layout.addWidget(label(t('prefs.route'), 'section'))
        layout.addWidget(self.route)
        self.route_preview = label('', 'info', wrap=True)
        self.route_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.route_preview.setMinimumHeight(64)
        layout.addWidget(self.route_preview)
        heading = QHBoxLayout()
        heading.addWidget(label(t('prefs.devices'), 'section'))
        heading.addStretch()
        heading.addWidget(button('↻  ' + t('action.refresh_devices'), self._refresh_devices, 'link'))
        layout.addLayout(heading)
        devices = GroupBox()
        self.input_dev, self.output_dev, self.monitor_dev = QComboBox(), QComboBox(), QComboBox()
        for combo in (self.input_dev, self.output_dev, self.monitor_dev):
            combo.setFixedWidth(295)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.currentIndexChanged.connect(self._route_changed)
        devices.add(t('config.input_device'), self.input_dev)
        self.output_row = devices.add(t('config.output_device'), self.output_dev, t('prefs.output.hint'))
        devices.add(t('config.monitor_device'), self.monitor_dev, t('prefs.monitor.hint'))
        layout.addWidget(devices)
        self.route.changed.connect(self._route_changed)
        self.device_note = label('', 'hint', wrap=True)
        layout.addWidget(self.device_note)
        check = GroupBox()
        check.add(t('status.selfcheck'), button(t('ptt.selfcheck.record'), self._selfcheck), t('prefs.check.hint'))
        layout.addWidget(check)

    def _refresh_devices(self):
        a = self.cfg.audio
        try:
            inputs = [d.name for d in list_unique_devices('input') if not is_virtual_device(d.name)]
            outputs = [d.name for d in list_unique_devices('output')]
        except Exception as exc:
            logger.warning('Audio device enumeration failed: {}', type(exc).__name__)
            self.device_note.setText(self.t('prefs.device_error'))
            return
        virtuals = [name for name in outputs if is_virtual_device(name)]
        monitors = [name for name in outputs if is_local_output(name)]
        self._devices = {self.input_dev: inputs, self.output_dev: virtuals, self.monitor_dev: monitors}
        for combo, initial, empty in ((self.input_dev, a.input_device, 'ptt.default_input'),
                                      (self.output_dev, a.output_device, 'config.pick_output'),
                                      (self.monitor_dev, a.monitor_device or preferred_monitor(monitors), 'config.pick_monitor')):
            value = combo.currentData() if combo.count() else initial
            names = self._devices[combo]
            # Resolve the built-in VB-CABLE alias only when there is exactly one matching device.
            if combo is self.output_dev and value == 'CABLE Input' and value not in names:
                candidates = [n for n in names if n.lower().startswith('cable input')]
                if len(candidates) == 1:
                    value = candidates[0]
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(self.t(empty), None)
            for name in names:
                combo.addItem(name, name)
            if value and value not in names:
                combo.addItem(self.t('prefs.disconnected') + ' · ' + value, value)
            combo.setCurrentIndex(combo.findData(value) if value else 0)
            combo.blockSignals(False)
        self._route_changed()

    def _route_changed(self):
        route = self.route.value()
        self.output_row.setVisible(route != 'local')
        self.device_note.setText(self.t('config.monitor_hint'))
        mode = self.t('config.mode.' + route)
        self.route_preview.setText(f"{self.t('config.input_device')}    →    {self.t('status.hold')}    →    {mode}")
        for combo in (self.input_dev, self.output_dev, self.monitor_dev):
            combo.setToolTip(combo.currentText())

    def _draft_audio(self):
        a = self.cfg.audio
        return replace(a, output_mode=self.route.value(),
                       input_device=self.input_dev.currentData() if self.input_dev.count() else a.input_device,
                       output_device=self.output_dev.currentData() if self.output_dev.count() else a.output_device,
                       monitor_device=self.monitor_dev.currentData() if self.monitor_dev.count() else a.monitor_device,
                       chunk_ms=self.chunk_ms.value(), jitter_buffer_ms=self.jitter_ms.value(),
                       silence_rms_threshold=self.rms_gate.value(), output_sample_rate=self.output_sr.value())

    def _check_device_selection(self, audio, *, local_test=False):
        if not hasattr(self, '_devices'):
            return self.t('prefs.device_error')
        if audio.input_device and audio.input_device not in self._devices[self.input_dev]:
            return self.t('prefs.input_error')
        if not local_test and audio.output_mode != 'local' and audio.output_device not in self._devices[self.output_dev]:
            return self.t('ptt.select_output')
        if (local_test or audio.output_mode != 'meeting') and audio.monitor_device not in self._devices[self.monitor_dev]:
            return self.t('ptt.select_monitor')
        return ''

    def _selfcheck(self):
        audio = self._draft_audio()
        if error := self._check_device_selection(audio, local_test=True):
            self.device_note.setText(error)
            return
        # No cloud credentials even in the transient local check request.
        draft = replace(self.cfg, credentials=Credentials(),
                        audio=replace(audio, output_mode='local', output_device=None, stats=None))
        self.reject()
        self.selfcheck_requested.emit(draft)

    def _language(self, layout):
        t = self.t
        tr = self.cfg.translation
        self.src_lang, self.tgt_lang = QComboBox(), QComboBox()
        self._doubao_src = tr.source_language if tr.source_language in (*_LANGS, 'zhen') else 'zh'
        self._target = tr.target_language
        self.src_lang.currentIndexChanged.connect(lambda _: self._pair_languages(self.src_lang))
        self.tgt_lang.currentIndexChanged.connect(lambda _: self._pair_languages(self.tgt_lang))
        layout.addWidget(label(t('prefs.direction'), 'section'))
        langs = GroupBox()
        pair = QHBoxLayout()
        pair.setContentsMargins(3, 13, 3, 13)
        for title, combo in (('config.source_lang', self.src_lang), ('config.target_lang', self.tgt_lang)):
            if pair.count():
                pair.addWidget(label('    →    ', 'section'))
            field = QVBoxLayout()
            field.addWidget(label(t(title), 'hint'))
            field.addWidget(combo)
            pair.addLayout(field, 1)
        langs.rows.addLayout(pair)
        layout.addWidget(langs)
        layout.addWidget(label(t('prefs.voice'), 'section'))
        voices = GroupBox()
        self.doubao_clone = Switch(not tr.speaker_id)
        self.qwen_clone = Switch(tr.voice_clone)
        self.speaker_id = _entry(tr.speaker_id, 'Speaker ID')
        self.denoise = Switch(tr.denoise)
        self.doubao_clone_row = voices.add(t('prefs.clone'), self.doubao_clone, t('prefs.clone.hint'))
        self.qwen_clone_row = voices.add(t('prefs.clone'), self.qwen_clone, t('prefs.clone.hint'))
        self.speaker_row = voices.add('Speaker ID', self.speaker_id, t('prefs.speaker.hint'))
        self.doubao_clone.toggled.connect(self._voice_changed)
        self.denoise_row = voices.add(t('prefs.denoise'), self.denoise, t('settings.advanced.denoise.tip'))
        layout.addWidget(voices)
        layout.addWidget(label(t('prefs.caption_group'), 'section'))
        captions = GroupBox()
        self.show_source = Switch(self.cfg.show_source)
        sizes = (18, 21, 24)
        self.font_size = Segments([(n, t(f'prefs.font.{n}')) for n in sizes],
                                  self.cfg.font_size if self.cfg.font_size in sizes else 21)
        captions.add(t('prefs.show_source'), self.show_source)
        captions.add(t('prefs.font'), self.font_size)
        layout.addWidget(captions)

    def _voice_changed(self):
        self.speaker_row.setVisible(self._provider == 'doubao' and not self.doubao_clone.isChecked())

    def _languages_changed(self):
        qwen = self._provider == 'qwen'
        for combo in (self.src_lang, self.tgt_lang):
            combo.blockSignals(True)
            combo.clear()
            if qwen and combo is self.src_lang:
                combo.addItem(self.t('config.lang.auto'), 'auto')
            else:
                for code in _LANGS if qwen else (*_LANGS, 'zhen'):
                    combo.addItem(self.t('config.lang.' + code), code)
                value = self._doubao_src if combo is self.src_lang else self._target
                index = combo.findData(value)
                combo.setCurrentIndex(index if index >= 0 else combo.findData('en'))
            combo.blockSignals(False)
        self.src_lang.setEnabled(not qwen)
        if not qwen and 'zhen' in (self.src_lang.currentData(), self.tgt_lang.currentData()):
            self._pair_languages(self.src_lang if self.src_lang.currentData() == 'zhen' else self.tgt_lang)

    def _pair_languages(self, changed):
        if self._provider == 'doubao':
            other = self.tgt_lang if changed is self.src_lang else self.src_lang
            if changed.currentData() == 'zhen' or other.currentData() == 'zhen':
                other.blockSignals(True)
                value = 'zhen' if changed.currentData() == 'zhen' else ('zh' if other is self.src_lang else 'en')
                if value == changed.currentData() and value != 'zhen':
                    value = 'en' if value == 'zh' else 'zh'
                other.setCurrentIndex(other.findData(value))
                other.blockSignals(False)
            self._doubao_src = self.src_lang.currentData()
        self._target = self.tgt_lang.currentData()
        self._reset_status()

    def _translation(self):
        tr = self.cfg.translation
        qwen = self._provider == 'qwen'
        speaker = tr.speaker_id if qwen else ('' if self.doubao_clone.isChecked() else self.speaker_id.text().strip())
        return replace(tr, source_language=self.src_lang.currentData(), target_language=self.tgt_lang.currentData(),
                       speaker_id=speaker, voice_clone=self.qwen_clone.isChecked() if qwen else tr.voice_clone,
                       denoise=self.denoise.isChecked() if not qwen else tr.denoise)

    def _advanced(self, layout):
        t = self.t
        a = self.cfg.audio
        layout.addWidget(label(t('prefs.shortcuts'), 'section'))
        shortcuts = GroupBox()
        self.hotkeys = Switch(self.cfg.hotkeys)
        shortcuts.add(t('prefs.hotkeys'), self.hotkeys)
        shortcuts.add(t('status.hold'), label('Right Alt', 'keycap'))
        shortcuts.add(t('prefs.raw'), label('Right Ctrl   +   Right Alt', 'keycap'), t('prefs.raw.hint'))
        layout.addWidget(shortcuts)
        layout.addWidget(label(t('prefs.privacy'), 'section'))
        privacy = GroupBox()
        self.dump_audio = Switch(self.cfg.dump_audio_to_disk)
        self.log_subtitle = Switch(self.cfg.log_subtitle_text)
        privacy.add(t('settings.advanced.dump_audio'), self.dump_audio)
        privacy.add(t('settings.advanced.log_subtitle'), self.log_subtitle)
        privacy.add(t('action.usage'), button(t('prefs.view'), self._open_usage, 'link'), t('prefs.log.hint'))
        layout.addWidget(privacy)
        layout.addWidget(label(t('settings.advanced.warning'), 'info', wrap=True))
        extra = button(t('prefs.tuning') + '  ⌄', self._toggle_tuning, 'link')
        layout.addWidget(extra, 0, Qt.AlignmentFlag.AlignLeft)
        self.tuning = GroupBox()
        self.chunk_ms = _spin(a.chunk_ms, 20, 200, 20, ' ms')
        self.jitter_ms = _spin(a.jitter_buffer_ms, 60, 800, 20, ' ms')
        self.output_sr = _spin(a.output_sample_rate, 16000, 48000, 8000, ' Hz')
        self.rms_gate = QDoubleSpinBox()
        self.rms_gate.setRange(0.0, 1.0)
        self.rms_gate.setDecimals(4)
        self.rms_gate.setSingleStep(.005)
        self.rms_gate.setValue(a.silence_rms_threshold)
        self.tuning.add(t('settings.audio.chunk_ms'), self.chunk_ms)
        self.tuning.add(t('settings.audio.jitter_ms'), self.jitter_ms)
        self.tuning.add(t('settings.audio.rms_gate'), self.rms_gate)
        self.tuning.add(t('settings.audio.input_sr'), label(f'{a.input_sample_rate} Hz', 'hint'))
        self.doubao_rate = self.tuning.add(t('settings.audio.output_sr'), self.output_sr)
        self.qwen_rate = self.tuning.add(t('settings.audio.output_sr'), label('24000 Hz', 'hint'))
        self.tuning.hide()
        layout.addWidget(self.tuning)

    def _toggle_tuning(self):
        self.tuning.setVisible(self.tuning.isHidden())
        if not self.tuning.isHidden():
            self.tabs.currentWidget().ensureWidgetVisible(self.tuning)

    def _open_usage(self):
        self.reject()
        self.usage_requested.emit()

    def _on_save(self):
        credentials = self._credentials()
        if not credentials.ready and credentials != self.cfg.credentials:
            self.set_tab('providers')
            key = ('settings.provider.qwen.invalid_workspace' if self._provider == 'qwen'
                   and not valid_workspace(credentials.workspace) else 'prefs.incomplete')
            self._set_status(self.t(key), '#bb3d4a')
            return
        tr = self._translation()
        if self._provider == 'doubao' and not self.doubao_clone.isChecked() and not tr.speaker_id:
            self.set_tab('language')
            self.speaker_id.setFocus()
            QMessageBox.warning(self, self.t('settings.title'), self.t('prefs.speaker.hint'))
            return
        audio = self._draft_audio()
        if self.input_dev.count() and audio != self.cfg.audio:
            if error := self._check_device_selection(audio):
                self.set_tab('audio')
                self.device_note.setText(error)
                return
        draft = replace(self.cfg, audio=audio, credentials=credentials, translation=tr,
                        show_source=self.show_source.isChecked(), font_size=self.font_size.value(),
                        dump_audio_to_disk=self.dump_audio.isChecked(), log_subtitle_text=self.log_subtitle.isChecked(),
                        warm=self.warm.isChecked(), hotkeys=self.hotkeys.isChecked())
        try:
            updates = {**preference_values(draft), **self._credential_changes(credentials)}
            if any(any(c in value for c in '\r\n\0') for value in updates.values()):
                raise ValueError('Invalid control character')
            write_env(updates)
        except (OSError, ValueError) as exc:
            logger.warning('Saving preferences failed: {}', type(exc).__name__)
            QMessageBox.warning(self, self.t('settings.title'), self.t('prefs.save_error'))
            return
        os.environ.update(updates)
        self.cfg.audio, self.cfg.translation, self.cfg.credentials = draft.audio, draft.translation, draft.credentials
        self.cfg.hotkeys, self.cfg.warm = draft.hotkeys, draft.warm
        self.cfg.show_source, self.cfg.font_size = draft.show_source, draft.font_size
        self.cfg.dump_audio_to_disk, self.cfg.log_subtitle_text = draft.dump_audio_to_disk, draft.log_subtitle_text
        self.settings_saved.emit()
        self.accept()
