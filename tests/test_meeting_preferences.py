"""Exercise the native meeting draft off screen; never start real capture or providers."""
from __future__ import annotations

import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'darwin', reason='AppKit only')


@pytest.fixture
def prefs(monkeypatch):
    import AppKit as A

    from doppelvoice.config import AppConfig, Credentials
    from doppelvoice.gui.mac_preferences import MacPreferences
    from doppelvoice.gui.meeting_options import MeetingOptions

    A.NSApplication.sharedApplication()
    devices = Mock(return_value=[SimpleNamespace(name='BlackHole 2ch')])
    monkeypatch.setattr('doppelvoice.gui.mac_preferences.list_unique_devices', devices)
    cfg = AppConfig(credentials=Credentials(provider='qwen'))
    speech = dict(provider='qwen', profiles={'qwen': cfg.credentials}, audio=cfg.audio, translation=cfg.translation,
                  warm=False, hotkeys=True, show_source=True, dump_audio_to_disk=False, log_subtitle_text=False,
                  font_size=21)
    session = SimpleNamespace(mode='idle', level=0, message='待机', error='')

    def cancel():
        if session.mode == 'test':
            session.mode = 'idle'

    owner = SimpleNamespace(
        meeting_options=MeetingOptions(app_name='Zoom', bundle_id='demo.zoom', workspace='ws-demo',
                                       source_kind='app'),
        meeting=session, meeting_apps=Mock(return_value=[('Zoom', 'demo.zoom'), ('Meet', 'demo.meet')]),
        test_meeting=Mock(side_effect=lambda bundle: setattr(session, 'mode', 'test')),
        cancel_meeting_test=Mock(side_effect=cancel), preview_captions=Mock(), end_caption_preview=Mock(),
        caption_style=lambda: dict(bilingual=True, size=24, source_size=16, opacity=.78, delay=6, time_mode='clock'),
        save_meeting=Mock(), preferences=Mock(return_value=speech), save_preferences=Mock(),
        key_status_for=Mock(return_value='未配置'), meeting_profile=Mock(return_value=None),
        credential_error='', reset_credentials=Mock(return_value=True),
        monitor_outputs=Mock(return_value=['外置耳机']),
        meeting_line_devices=Mock(return_value=['MixDesk X System', 'MixDesk X WebRTC', 'BlackHole 2ch']),
        driver_status=Mock(), install_drivers=Mock(return_value='已打开安装器'),
        uninstall_drivers=Mock(return_value='已取消卸载'))
    p = MacPreferences.alloc().init()
    p.build(owner)
    p.load_draft('meeting')
    assert not p.window.isVisible()
    owner.preferences.assert_not_called()
    devices.assert_not_called()
    yield p
    p.window.close()


def choose(control, index):
    if hasattr(control, 'setSelectedSegment_'):
        control.setSelectedSegment_(index)
    else:
        control.selectItemAtIndex_(index)
    assert control.sendAction_to_(control.action(), control.target())


def test_independent_credentials_and_validation(prefs):
    import AppKit as A

    m, owner = prefs.meeting_page, prefs.owner
    assert isinstance(m.secret, A.NSSecureTextField)
    assert not m.workspace.isEnabled() and not m.region.isEnabled() and m.secret.isHidden()
    assert not m.source.isEnabled() and prefs._value(m.source) == 'auto'
    choose(m.keys, 1)
    assert m.workspace.isEnabled() and m.region.isEnabled() and m.secret.stringValue() == ''
    m.workspace.setStringValue_('ws-other')
    m.region.selectItemAtIndex_(1)
    m.secret.setStringValue_('test-only')
    owner.save_meeting.side_effect = ValueError('检查业务空间')
    prefs.save_(None)
    assert prefs._status_label.stringValue() == '检查业务空间' and m.options is not None
    assert m.secret.stringValue() == 'test-only'
    owner.save_meeting.side_effect = None
    prefs.save_(None)
    owner.save_meeting.assert_called_with(replace(owner.meeting_options, own_key=True, workspace='ws-other',
                                                 region='ap-southeast-1'), 'test-only', owner.caption_style())
    owner.save_preferences.assert_not_called()
    assert m.options is None and m.secret.stringValue() == ''


def test_provider_switch_and_reuse_never_rebind_key(prefs):
    m, owner = prefs.meeting_page, prefs.owner
    choose(m.keys, 1)
    m.workspace.setStringValue_('ws-other')
    m.region.selectItemAtIndex_(1)
    m.secret.setStringValue_('test-only')
    choose(m.provider, 1)
    assert not m.workspace.isEnabled() and m.secret.stringValue() == ''
    assert (prefs._value(m.source), prefs._value(m.target)) == ('en', 'zh')
    choose(m.target, m.target.numberOfItems() - 1)
    assert prefs._value(m.source) == prefs._value(m.target) == 'zhen'
    choose(m.provider, 0)
    m.secret.setStringValue_('test-only')
    choose(m.keys, 0)
    assert m.secret.stringValue() == '' and not m.region.isEnabled()
    prefs.save_(None)
    owner.save_meeting.assert_called_once_with(owner.meeting_options, '', owner.caption_style())


def test_test_audio_refresh_switch_and_close(prefs):
    m, owner = prefs.meeting_page, prefs.owner
    choose(m.app, 2)
    m.test.performClick_(None)
    owner.test_meeting.assert_called_once_with('demo.meet')
    owner.meeting.message, owner.meeting.level = '检测中', .5
    prefs.refresh_meeting()
    assert m.test.title() == '停止检测' and m.status.stringValue() == '检测中'
    assert m.bars[0].fillColor() != m.bars[-1].fillColor() and not m.app.isEnabled()
    choose(m.sections, 1)
    assert owner.meeting.mode == 'idle'
    m.preview.performClick_(None)
    owner.preview_captions.assert_called_once_with(owner.caption_style())
    choose(m.delay, 4)
    owner.preview_captions.assert_called_with(dict(owner.caption_style(), delay=15))
    choose(m.time_mode, 1)
    owner.preview_captions.assert_called_with(dict(owner.caption_style(), delay=15, time_mode='elapsed'))
    owner.end_caption_preview.reset_mock()
    prefs._show_page('audio')
    owner.end_caption_preview.assert_called_once()
    assert '未保存的字幕草稿将丢弃' in prefs._status_label.stringValue()
    assert '更换耳机会同步会议收听' in prefs._status_label.stringValue()
    prefs._show_page('meeting')
    assert '仅保存会议字幕' in prefs._status_label.stringValue()
    choose(m.sections, 0)
    owner.meeting_apps.return_value = [('Zoom', 'demo.zoom')]
    m.reload.performClick_(None)
    assert prefs._value(m.app) == 'demo.meet' and '未运行' in m.app.titleOfSelectedItem()
    choose(m.keys, 1)
    m.secret.setStringValue_('test-only')
    owner.meeting.mode = 'test'
    prefs.window.close()
    assert owner.meeting.mode == 'idle' and m.secret.stringValue() == '' and m.options is None
    owner.save_meeting.assert_not_called()
    owner.save_preferences.assert_not_called()


@pytest.mark.parametrize('mode', ['running', 'starting'])
def test_style_is_a_live_draft_even_during_a_meeting(prefs, mode):
    m, owner = prefs.meeting_page, prefs.owner
    owner.meeting.mode = mode
    prefs.refresh_meeting()
    assert not m.test.isEnabled() and not m.keys.isEnabled() and not m.preview.isEnabled()
    choose(m.sections, 1)
    assert not m.style.isHidden() and m.audio.isHidden()
    m.sliders['size'][0].setDoubleValue_(36)
    m.sliders['opacity'][0].setDoubleValue_(66)
    m.delay.selectItemAtIndex_(0)
    choose(m.dual, 1)
    choose(m.time_mode, 2)
    style = dict(bilingual=False, size=36, source_size=16, opacity=.66, delay=0, time_mode='off')
    assert m.sample.style == style and not m.sliders['source_size'][0].isEnabled()
    owner.preview_captions.assert_not_called()
    owner.save_meeting.assert_not_called()
    prefs.save_(None)
    owner.save_meeting.assert_called_once_with(owner.meeting_options, '', style)
    assert owner.meeting.mode == mode


def test_cancel_resets_both_segments_and_speech_save_is_separate(prefs):
    m, owner = prefs.meeting_page, prefs.owner
    choose(m.keys, 1)
    m.secret.setStringValue_('test-only')
    choose(m.sections, 1)
    choose(m.dual, 1)
    m.resetStyle_(None)
    assert m.sample.style == owner.caption_style()
    choose(m.dual, 1)
    prefs.cancel_(None)
    prefs.load_draft('meeting')
    assert m.secret.stringValue() == '' and m.sample.style == owner.caption_style()
    assert m.sections.selectedSegment() == 0 and not m.audio.isHidden()
    prefs._show_page('providers')
    prefs.save_(None)
    owner.save_preferences.assert_called_once()
    owner.save_meeting.assert_not_called()
