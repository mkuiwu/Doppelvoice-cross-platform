"""Offline integration: no real devices, screen capture, secrets or network."""
from dataclasses import asdict, replace
import os
import sys
from unittest.mock import Mock, patch

import pytest

from doppelvoice.config import AppConfig, Credentials
from doppelvoice.engine.base import TranslationEvent
from doppelvoice.gui.meeting_options import MeetingOptions
from doppelvoice.gui.usage_history import UsageLedger, new_record


QWEN = MeetingOptions('Demo', 'org.example.demo', own_key=True, workspace='example', source_kind='app')


def test_credentials_bound_to_provider_region_and_workspace():
    cfg = AppConfig(Credentials(api_key='speaker'), log_subtitle_text=True, dump_audio_to_disk=True)
    key = QWEN.independent_credentials('meeting-only', None)
    new = QWEN.config(cfg, key)
    assert new.provider == 'qwen' and new.translation.mode == 's2t'
    assert not new.translation.voice_clone and new.direction == 'auto → zh'
    assert not new.log_subtitle_text and not new.dump_audio_to_disk
    assert cfg.provider == 'doubao' and cfg.translation.mode == 's2s'
    assert cfg.credentials.api_key == 'speaker' and new.credentials.api_key == 'meeting-only'
    assert QWEN.independent_credentials('', key) is key
    for other in [replace(QWEN, workspace='other'), replace(QWEN, region='ap-southeast-1'),
                  replace(QWEN, provider='doubao', source='en')]:
        with pytest.raises(ValueError):
            other.independent_credentials('', key)
        with pytest.raises(ValueError):
            other.config(cfg, key)
    doubao = MeetingOptions('Demo', 'org.example.demo', 'doubao', 'en', 'zh')
    assert doubao.config(cfg, cfg.credentials).direction == 'en → zh'
    assert not doubao.independent_credentials('ignored', key)


def test_ledger_separates_mic_and_app(tmp_path):
    ledger = UsageLedger(tmp_path / 'usage.json')
    for mode, value in [('captions', .12), ('translation', .34)]:
        ledger.record(new_record(mode=mode, status='success', recorded_seconds=10, cost=value))
    ledger.record(new_record(mode='captions', status='no_output'))
    summary = ledger.summary()
    assert summary['caption_cost'] == .12 and summary['cost'] == pytest.approx(.46)
    assert summary['translation_seconds'] == summary['caption_seconds'] == 10
    assert summary['caption_runs'] == 2 and summary['unknown_runs'] == 1


class Defaults(dict):
    def dictionaryForKey_(self, key):
        return self.get(key)

    def setObject_forKey_(self, value, key):
        self[key] = value


@pytest.fixture
def panel(monkeypatch, tmp_path):
    if sys.platform != 'darwin':
        pytest.skip('AppKit only')
    from doppelvoice import mac
    mac.A.NSApplication.sharedApplication()
    monkeypatch.setattr(mac.AppConfig, 'load', staticmethod(lambda **kw: AppConfig(Credentials(), warm=False)))
    monkeypatch.setattr(mac, 'microphone_permission', lambda: '未测试')
    store = mac.CredentialStore(tmp_path / 'keys')
    monkeypatch.setattr(mac, 'CredentialStore', lambda: store)
    monkeypatch.setattr(mac, 'select_provider', lambda cfg, name: Credentials(provider=name))
    monkeypatch.setattr(mac, 'write_env', Mock())
    monkeypatch.setattr(mac.PressController, 'prepare', Mock())
    monkeypatch.setattr(mac, 'UsageLedger', lambda: UsageLedger(tmp_path / 'usage.json'))
    def new_captions():
        view = actual.alloc().init()
        build = view.build
        view.build = lambda host: build(host, Defaults())
        view.reveal = view.layout
        return view
    actual = mac.MacCaptions
    factory = Mock()
    factory.alloc.return_value.init.side_effect = new_captions
    monkeypatch.setattr(mac, 'MacCaptions', factory)
    p = mac.MacPanel.alloc().init()
    p.meeting_apps = lambda: [('Demo', 'org.example.demo')]
    p._confirm_upload = lambda *_: True
    p.build()
    p.meeting.start = Mock()
    p.meeting.stop = Mock()
    p.session.stop = Mock()
    try:
        with patch.dict(os.environ, {}):
            yield p
    finally:
        p.session.mode = p.meeting.mode = 'idle'
        p.timer = Mock()
        p.captions.keys = Mock()
        p.willTerminate_(None)
        p.shutdown()
        p.timer.invalidate.assert_called_once()
        p.window.close()


def test_recommendation_cancel_save_and_listen(panel, monkeypatch):
    from types import SimpleNamespace as Device
    from doppelvoice import mac
    from doppelvoice.gui import mac_preferences as prefs
    from doppelvoice.audio.mac_monitor import FOLLOW
    from doppelvoice.audio.adelvo_drivers import SPEECH_OUTPUT, MEETING_INPUT
    microphones = ['Built-in Mic', MEETING_INPUT, SPEECH_OUTPUT]
    outputs = ['Headphones', MEETING_INPUT, SPEECH_OUTPUT]
    monkeypatch.setattr(prefs, 'list_unique_devices', lambda kind: [Device(name=n) for n in
                        (microphones if kind == 'input' else outputs)])
    monkeypatch.setattr(prefs, 'built_in_input', lambda _: 'Built-in Mic')
    panel.meeting_options = replace(panel.meeting_options, source_kind='app', app_name='Demo', bundle_id='org.demo')
    p = prefs.MacPreferences.alloc().init()
    p.build(panel)
    try:
        p.load_draft('audio')
        point = p.recommend.convertPoint_toView_((70, 16), p.canvas.superview())
        assert p.canvas.hitTest_(point) is p.recommend
        assert not mac.A.NSIntersectsRect(p.recommend.convertRect_toView_(p.recommend.bounds(), p.canvas),
                                          p.save_button.frame())
        p.recommend.performClick_(None)
        assert p.speech_line.stringValue() == SPEECH_OUTPUT and p.listen_line.stringValue() == MEETING_INPUT
        assert p._audio_draft().input_device == 'Built-in Mic' and p._audio_draft().monitor_device == FOLLOW
        p.cancel_(None)
        assert panel.meeting_options.source_kind == 'app'
        mac.write_env.assert_not_called()
        p.load_draft('audio')
        p.recommend.performClick_(None)
        p.trims['qwen'].selectItemAtIndex_(9)
        panel.meeting.mode = 'running'
        p.save_(None)
        assert '停止' in p._status_label.stringValue()
        mac.write_env.assert_not_called()
        panel.meeting.mode = 'idle'
        p.save_(None)
        assert panel.cfg.audio.output_device == SPEECH_OUTPUT
        assert panel.cfg.audio.output_mode == 'meeting'
        assert panel.cfg.audio.qwen_trim_db == 3 and os.environ['QWEN_TRIM_DB'] == '3'
        assert panel.meeting_options.source_kind == 'device'
        assert panel.captions.defaults['meeting']['input_device'] == MEETING_INPUT
        assert panel.captions.defaults['meeting']['monitor_device'] == FOLLOW
        panel.meeting.start.assert_not_called()
        panel._assert_no_loop = Mock()
        panel.meeting.start_monitor = Mock()
        monkeypatch.setattr(mac, 'resolve_monitor', lambda name: 'Headphones' if name == FOLLOW else None)
        panel.listenToggle_(None)
        panel.meeting.start_monitor.assert_called_once_with(MEETING_INPUT, 'Headphones')
        panel.meeting.mode = 'monitor'
        panel.render()
        assert panel.home.listen.title().strip() == '停止收听'
        assert not panel.home.meeting_toggle.isEnabled() and '不计费' in panel.home.meeting_info.stringValue()
        panel.listenToggle_(None)
        panel.meeting.stop.assert_called_once()
        panel.meeting.start.assert_not_called()
    finally:
        p.window.close()


def test_speech_and_meeting_overlap_and_tail(panel):
    p = panel
    style = dict(bilingual=True, size=28, source_size=18, opacity=.7, delay=10, time_mode='clock')
    p.save_meeting(QWEN, 'only-in-memory', style)
    assert p.caption_style() == style and p.captions.defaults['meeting'] == asdict(QWEN)
    assert 'only-in-memory' not in str(p.captions.defaults)
    p.session.mode = 'manual'
    p.render()
    p.meetingToggle_(None)
    assert p.meeting.start.call_args.args[1].credentials.api_key == 'only-in-memory'
    p.meeting.mode = 'running'
    p.captions.speech_feed.accept(TranslationEvent('target_text', text='speech'))
    p.meeting_feed.accept(TranslationEvent('target_text', text='会议'))
    p.render()
    assert p.captions.dst.stringValue() == '会议'
    p.captions.hide_(None)
    p.meeting.stop.assert_not_called()
    p.captions.toggle_(None)
    p.meetingToggle_(None)
    p.meeting.stop.assert_called_once()
    p.session.stop.assert_not_called()
    def finish(emit):
        emit(TranslationEvent('target_text', text='会议末句', is_definite=True))
        p.meeting.mode = 'idle'
    p.meeting.poll = finish
    p._poll_meeting()
    assert p.meeting_feed.current[1] == '会议末句'
    assert p.captions.feed is p.captions.speech_feed
    p.captions.toggle_(None)
    assert p.captions.dst.stringValue() == 'speech'


def test_cancel_before_cloud_and_reuse_provider(panel):
    panel.meeting_options = replace(QWEN, own_key=False)
    panel._profiles['qwen'] = Credentials(provider='qwen', workspace='test', api_key='fake')
    panel._confirm_upload = lambda *_: False
    panel.meetingToggle_(None)
    panel.meeting.start.assert_not_called()
    panel._confirm_upload = lambda *_: True
    panel.meetingToggle_(None)
    assert panel.meeting.start.call_args.args[1].credentials == panel._profiles['qwen']
    panel.session.stop.assert_not_called()


def test_local_test_and_preview_never_submit(panel):
    panel.preview_captions(panel.caption_style())
    assert panel._preview.feed.current[1] and not any(panel.meeting_feed.current)
    panel.end_caption_preview()
    panel.test_meeting(QWEN.bundle_id)
    panel.meeting.start.assert_called_once_with(QWEN.bundle_id, None)
    panel.meeting.mode = 'running'
    panel.cancel_meeting_test()
    panel.meeting.stop.assert_not_called()
    panel.meeting.mode = 'test'
    panel.cancel_meeting_test()
    panel.meeting.stop.assert_called_once()


def test_native_preferences_save_and_reopen_without_speech_secrets(panel):
    from doppelvoice.gui.mac_preferences import MacPreferences
    prefs = MacPreferences.alloc().init()
    prefs.build(panel)
    panel.settings = prefs
    prefs.load_draft('meeting')
    page = prefs.meeting_page
    page.source_kind.setSelectedSegment_(1)
    page.app.selectItemAtIndex_(1)
    page.keys.setSelectedSegment_(1)
    page.keyChanged_(None)
    page.secret.setStringValue_('test-secret')
    page.workspace.setStringValue_('example')
    page.sliders['source_size'][0].setDoubleValue_(19)
    prefs.save_(None)
    assert panel.meeting_options == QWEN
    assert panel.cfg.provider == 'doubao' and panel.meeting_profile('qwen').api_key == 'test-secret'
    assert MeetingOptions.load(panel.captions.defaults) == QWEN
    assert 'test-secret' not in str(panel.captions.defaults)
    prefs.load_draft('meeting')
    assert page.secret.stringValue() == '' and page._style()['source_size'] == 19
    prefs.discard_draft()
    prefs.window.close()


def test_saved_accounts_survive_reload_and_clear_independently(panel):
    from doppelvoice import mac

    def save(provider, key):
        draft = panel.preferences()
        draft['provider'] = provider
        draft['profiles'][provider] = Credentials(provider=provider, api_key=key, workspace='demo' if provider == 'qwen' else '')
        panel.save_preferences(draft)

    save('doubao', 'demo-mic-one')
    save('qwen', 'demo-mic-two')
    other = MeetingOptions('Demo', 'org.example.demo', 'doubao', 'en', 'zh', own_key=True)
    panel.save_meeting(other, 'demo-cc-one', panel.caption_style())
    panel.save_meeting(QWEN, 'demo-cc-two', panel.caption_style())
    panel.save_meeting(replace(QWEN, own_key=False), '', panel.caption_style())
    panel.cfg = AppConfig(Credentials(provider='qwen', workspace='external', api_key='external'))
    panel._load_credentials()
    assert panel.cfg.credentials.api_key == 'demo-mic-two' and panel.cfg.credentials.workspace == 'demo'
    assert panel._profiles['doubao'].api_key == 'demo-mic-one'
    assert panel.key_status_for('qwen') == panel.key_status_for('doubao', meeting=True) == '已加密保存'
    assert panel.meeting_profile('doubao').api_key == 'demo-cc-one'
    assert panel.meeting_profile('qwen').api_key == 'demo-cc-two'
    assert 'demo-mic-' not in str(mac.write_env.call_args_list)
    assert 'demo-cc-' not in str(panel.captions.defaults)
    with pytest.raises(ValueError, match='地域'):
        panel.save_meeting(replace(QWEN, region='ap-southeast-1'), '', panel.caption_style())
    panel.save_meeting(QWEN, '', panel.caption_style(), clear_key=True)
    assert panel.meeting_profile('qwen') is None and panel._can_translate()
    panel.save_preferences(dict(panel.preferences(), clear_key=True))
    panel.cfg = AppConfig(Credentials(provider='qwen', workspace='external', api_key='external'))
    panel._load_credentials()
    assert not panel.cfg.credentials.api_key and not panel._can_translate()
    assert panel.meeting_profile('qwen') is None
    assert panel.key_status_for('doubao') == panel.key_status_for('doubao', meeting=True) == '已加密保存'


def test_draft_probe_does_not_save_or_switch(panel):
    draft = panel.preferences()
    draft['provider'] = 'qwen'
    draft['profiles']['qwen'] = Credentials(provider='qwen', workspace='demo', api_key='probe-only')
    panel.session.probe = Mock()
    panel.probe_preferences(draft)
    assert panel.session.probe.call_args.args[0].credentials.api_key == 'probe-only'
    assert panel._store.load() == {} and panel.cfg.provider == 'doubao'
    panel._cancel_probe()
    panel.session.probe.return_value.cancel.assert_called_once()


def test_store_load_error_blocks_fallback_and_reset_needs_consent(panel, monkeypatch):
    from doppelvoice import mac
    bad = Mock()
    bad.load.side_effect = mac.CredentialStoreError('无法解密')
    panel._store = bad
    panel.cfg = AppConfig(Credentials(api_key='environment-key'))
    panel._load_credentials()
    assert not panel._can_translate() and not panel._profile('doubao').ready
    assert panel.credential_error and not panel._profile('qwen').ready
    alert = Mock()
    monkeypatch.setattr(mac.A, 'NSAlert', alert)
    answer = alert.alloc.return_value.init.return_value.runModal
    answer.return_value = mac.A.NSAlertFirstButtonReturn
    assert not panel.reset_credentials()
    bad.reset.assert_not_called()
    answer.return_value = mac.A.NSAlertSecondButtonReturn
    assert panel.reset_credentials() and not panel.credential_error
    bad.reset.assert_called_once_with()
    assert not panel._can_translate()


def test_reused_key_cannot_be_cleared_mid_session(panel):
    panel.meeting_options = replace(QWEN, own_key=False, provider='doubao', source='en')
    panel.meeting.mode = 'running'
    with pytest.raises(ValueError, match='停止字幕'):
        panel.save_preferences(dict(panel.preferences(), clear_key=True))
    assert not panel._store.load()


def test_native_clear_cancel_and_save_without_audio_devices(panel, monkeypatch):
    from doppelvoice.gui import mac_preferences
    monkeypatch.setattr(mac_preferences, 'list_unique_devices', lambda kind: [])
    prefs = mac_preferences.MacPreferences.alloc().init()
    prefs.build(panel)
    panel.settings = prefs
    prefs.load_draft('providers')
    prefs.secret.setStringValue_('demo-provider-key')
    prefs.save_(None)
    assert panel.key_status_for('doubao') == '已加密保存'
    prefs.load_draft('providers')
    assert not prefs.secret.stringValue() and not prefs.clear_key_button.isHidden()
    prefs.clear_key_button.performClick_(None)
    prefs.cancel_(None)
    assert panel._store.load()['doubao'].ready
    prefs.load_draft('providers')
    prefs.clear_key_button.performClick_(None)
    prefs.save_(None)
    assert not panel._store.load()['doubao'].ready
    assert not panel._can_translate()
    prefs.window.close()


def test_native_caption_key_clear_is_independent(panel):
    from doppelvoice.gui.mac_preferences import MacPreferences
    panel.save_meeting(QWEN, 'caption-demo-key', panel.caption_style())
    prefs = MacPreferences.alloc().init()
    prefs.build(panel)
    panel.settings = prefs
    prefs.load_draft('meeting')
    page = prefs.meeting_page
    assert page.hint.stringValue() == '已加密保存' and not page.secret.stringValue()
    assert page.workspace.stringValue() == QWEN.workspace
    page.clear_key_button.performClick_(None)
    prefs.cancel_(None)
    assert panel.meeting_profile('qwen').ready
    prefs.load_draft('meeting')
    page.clear_key_button.performClick_(None)
    prefs.save_(None)
    assert panel.meeting_profile('qwen') is None
    assert 'meeting:qwen' not in panel._store.load()
    prefs.window.close()
