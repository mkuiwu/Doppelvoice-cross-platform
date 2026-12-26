"""Offline setup checks and hidden AppKit window tests."""
import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

if sys.platform != 'darwin':
    pytest.skip('macOS setup guide', allow_module_level=True)

import AppKit as A

from doppelvoice.config import AppConfig, Credentials
from doppelvoice.gui import mac_setup as setup


@pytest.fixture
def panel(monkeypatch):
    devices = [SimpleNamespace(name=name, index=i, max_input_channels=channels[0], max_output_channels=channels[1])
               for i, (name, channels) in enumerate([('Built-in Mic', (1, 0)), ('MixDesk X System', (2, 2)),
                                                    ('MixDesk X WebRTC', (2, 2)), ('AirPods', (0, 2))])]
    monkeypatch.setattr(setup, 'list_devices', lambda: devices)
    monkeypatch.setattr(setup.sd, 'query_devices', lambda kind: {'index': 0})
    cfg = AppConfig(credentials=Credentials(api_key='not-a-real-key'))
    return SimpleNamespace(cfg=replace(cfg, audio=replace(cfg.audio, output_device='MixDesk X WebRTC')),
                           credential_error='', _can_translate=lambda: True, permission='已授权',
                           key_status_for=lambda name: '已加密保存', session=SimpleNamespace(mode='idle'))


def test_existing_keys_and_unreadable_store(panel):
    assert setup._service(panel).ready and 'not-a-real-key' not in setup._service(panel).detail
    panel._can_translate = lambda: False
    panel.cfg = replace(panel.cfg, credentials=Credentials())
    assert not setup._service(panel).ready and '千问' in setup._service(panel).detail
    panel.credential_error = 'secret details'
    panel.key_status_for = Mock(side_effect=AssertionError)
    assert '密钥库' in setup._service(panel).detail and 'secret' not in setup._service(panel).detail
    panel.key_status_for.assert_not_called()


def test_audio_routes_use_real_input_and_do_not_change_defaults(panel, monkeypatch):
    audio = panel.cfg.audio
    assert setup._audio(audio).ready
    missing = replace(audio, output_device='BlackHole 2ch')
    assert not setup._audio(missing).ready and 'MixDesk X WebRTC' in setup._audio(missing).detail
    assert missing.output_device == 'BlackHole 2ch'
    assert 'AirPods' in setup._audio(replace(audio, output_mode='both')).detail
    assert setup._audio(replace(missing, output_mode='local', monitor_device='AirPods')).ready
    monkeypatch.setattr(setup.sd, 'query_devices', lambda kind: {'index': 1})
    assert not setup._audio(audio).ready and 'Built-in Mic' in setup._audio(audio).detail
    assert setup._audio(replace(audio, input_device='Built-in')).ready


def test_show_only_once_when_needed_and_allow_manual_recheck(panel, monkeypatch):
    status = Mock(return_value='已授权')
    guide = setup.SetupGuide(panel, status)
    guide.refresh()
    status.assert_not_called()
    guide.show_if_needed()
    assert guide.window is None
    status.return_value = '待申请'
    guide = setup.SetupGuide(panel, status)
    guide._present = Mock()
    guide.show_if_needed()
    guide.show_if_needed()
    guide._present.assert_called_once()
    assert not guide._present.call_args.args[0][2].ready
    status.return_value = '已授权'
    guide.show()
    assert all(check.ready for check in guide._present.call_args.args[0])
    monkeypatch.setattr(setup, 'list_devices', Mock(side_effect=RuntimeError('sensitive')))
    checks = guide._checks()
    assert [check.ready for check in checks] == [True, False, True]
    assert 'sensitive' not in checks[1].detail


def test_relaunch_does_not_repeat_guide_for_caption_only_users(panel):
    defaults = Mock()
    defaults.boolForKey_.return_value = False
    guide = setup.SetupGuide(panel, lambda: '待申请', defaults)
    guide._present = Mock()
    guide.show_if_needed()
    guide._present.assert_called_once()
    defaults.setBool_forKey_.assert_called_once_with(True, 'setupGuideShown')
    defaults.boolForKey_.return_value = True
    again = setup.SetupGuide(panel, lambda: '待申请', defaults)
    again._present = Mock()
    again.show_if_needed()
    again._present.assert_not_called()
    again.show()
    again._present.assert_called_once()


def test_hidden_guide_window_actions_and_refresh(panel):
    A.NSApplication.sharedApplication()
    guide = setup.SetupGuide(panel)
    guide._build()
    guide._render(guide._checks())
    win = guide.window
    assert not win.isReleasedWhenClosed() and not win.isVisible()
    assert '已就绪' in guide.title.stringValue()
    assert win.frame().size.height < 500
    buttons = {v.title(): v for v in win.contentView().subviews() if isinstance(v, A.NSButton)}
    for button in buttons.values():
        assert button.target().respondsToSelector_(button.action())
    panel.settings = SimpleNamespace(window=SimpleNamespace(isVisible=lambda: True),
                                     _tab='providers', _show_page=Mock())
    panel._open_preferences = Mock()
    buttons['音频设置'].performClick_(None)
    panel._open_preferences.assert_called_once_with('audio')
    panel.settings._show_page.assert_called_once_with('audio')
    panel.permission = '未授权'
    guide.window = SimpleNamespace(isVisible=lambda: True)
    buttons['重新检测'].performClick_(None)
    assert '1 项' in guide.title.stringValue()
    guide.window = win
    win.close()
    guide.refresh()
    guide._render(guide._checks())
    assert not win.isVisible() and '未授权' in guide.rows[2][1].stringValue()
