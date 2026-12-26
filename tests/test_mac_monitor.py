"""No audio streams: inject device changes and check selection and launch policy."""
import sys
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

if sys.platform != 'darwin':
    pytest.skip('macOS monitoring', allow_module_level=True)

from doppelvoice import mac
from doppelvoice.audio import mac_monitor as routes
from doppelvoice.config import AppConfig, AudioConfig, Credentials
from doppelvoice.gui.meeting_options import MeetingOptions
from doppelvoice.gui.preferences import preference_values


def test_duplex_warning_detects_meeting_and_speech_outputs(monkeypatch):
    phones = 'EDIFIER W280NB Pro'
    monkeypatch.setattr(routes, 'bluetooth_input', lambda name: phones if name in (None, phones) else '')
    monkeypatch.setattr(routes, 'default_output', lambda: (phones, True))
    audio = AudioConfig(output_mode='meeting')
    assert '内置麦克风' in routes.bluetooth_warning(audio)
    assert not routes.bluetooth_warning(replace(audio, input_device='MacBook Pro麦克风'))
    monkeypatch.setattr(routes, 'default_output', lambda: ('Built-in speakers', False))
    assert not routes.bluetooth_warning(audio)
    assert routes.bluetooth_warning(audio, MeetingOptions(monitor_device=phones))
    assert routes.bluetooth_warning(replace(audio, input_device=phones, output_mode='both', monitor_device=phones))
    assert audio.input_device is None


def test_mic_warning_updates_on_selection_without_saving(monkeypatch):
    import AppKit as A
    from doppelvoice.gui import mac_preferences as prefs
    A.NSApplication.sharedApplication()
    monkeypatch.setattr(prefs, 'bluetooth_warning', lambda audio, meeting: 'risk' if not audio.input_device else '')
    monkeypatch.setattr(prefs, 'list_unique_devices', lambda direction: [NS(name='Built-in Mic')])
    p = prefs.MacPreferences.alloc().init()
    owner = Mock()
    p.build(owner)
    try:
        p._draft = {'audio': AudioConfig()}
        p.route.setSelectedSegment_(0)
        p._refresh_devices(p._draft['audio'])
        assert '断音' in p.mic_hint.stringValue()
        p.mic.selectItemAtIndex_(1)
        assert p.mic.sendAction_to_(p.mic.action(), p.mic.target())
        assert '断音' not in p.mic_hint.stringValue()
        owner.save_preferences.assert_not_called()
    finally:
        p.window.close()


def test_default_changes_between_utterances_and_never_uses_speaker(monkeypatch):
    names = ['EDIFIER W280NB Pro', 'USB headset', 'MacBook Pro扬声器']
    state = Mock(return_value=(names[0], True))
    monkeypatch.setattr(routes, 'default_output', state)
    monkeypatch.setattr(routes, 'list_unique_devices', lambda _: [NS(name=n, all_indices=[i]) for i,n in enumerate(names)])
    assert routes.monitor_choices(names, None)[1] == names[0]
    assert routes.resolve_monitor(routes.FOLLOW) == names[0]
    state.return_value = names[1], True
    assert routes.resolve_monitor(routes.FOLLOW) == names[1]
    assert routes.resolve_monitor(names[0]) == names[0]
    assert routes.monitor_choices(names, 'off', meeting=True)[1] == 'off'
    state.return_value = names[2], False
    with pytest.raises(ValueError, match='防外放'):
        routes.resolve_monitor(routes.FOLLOW)
    assert routes.resolve_monitor(names[2]) == names[2]
    assert routes.monitor_choices(names, routes.FOLLOW)[1] == routes.FOLLOW


@pytest.mark.parametrize('indexes', [[], [1, 2]])
def test_missing_or_ambiguous_headphone_fails_closed(monkeypatch, indexes):
    monkeypatch.setattr(routes, 'default_output', lambda: ('headset', True))
    monkeypatch.setattr(routes, 'list_unique_devices', lambda _: [NS(name='headset', all_indices=indexes)])
    with pytest.raises(ValueError, match='唯一'):
        routes.resolve_monitor(routes.FOLLOW)


def test_follow_is_saved_and_unsafe_output_blocks_before_mic(monkeypatch):
    cfg = AppConfig(Credentials(), audio=AudioConfig(output_mode='both', monitor_device=routes.FOLLOW))
    assert preference_values(cfg)['MONITOR_DEVICE'] == routes.FOLLOW
    MeetingOptions(monitor_device=routes.FOLLOW).validate()
    monkeypatch.setattr(routes, 'default_output', lambda: ('MacBook Pro扬声器', False))
    session = NS(mode='idle')
    mac.PressController.start(session, cfg, 'raw')
    assert session.mode == 'idle' and '防外放' in session.error


def test_rescan_waits_for_both_audio_controllers(monkeypatch):
    reset = Mock()
    monkeypatch.setattr(mac, 'refresh_portaudio', reset)
    panel = mac.MacPanel.alloc().init()
    panel.cfg = AppConfig(Credentials())
    panel.session, panel.meeting = NS(mode='finishing'), NS(mode='idle')
    panel.settings, panel.guide = Mock(), Mock()
    assert not panel.rescan_audio() and panel._audio_pending
    panel.session.mode, panel.meeting.mode = 'idle', 'test'
    assert not panel.rescan_audio()
    reset.assert_not_called()
    panel.meeting.mode = 'idle'
    assert panel.rescan_audio() and not panel._audio_pending
    reset.assert_called_once()
    panel.settings.devices_changed.assert_called_once()


def test_refresh_rebuilds_portaudio_table_and_preserves_draft(monkeypatch):
    import AppKit as A
    from doppelvoice.gui import mac_preferences as prefs
    A.NSApplication.sharedApplication()
    backend = Mock(_initialized=1)
    names = ['MacBook Pro扬声器']
    backend._initialize.side_effect = lambda: names.append('EDIFIER W280NB Pro')
    monkeypatch.setattr(routes, 'sd', backend)
    monkeypatch.setattr(routes, 'default_output', lambda: ('EDIFIER W280NB Pro', True))
    monkeypatch.setattr(prefs, 'list_unique_devices', lambda direction: [NS(name=n) for n in names])
    p = prefs.MacPreferences.alloc().init()
    owner = Mock()
    p.build(owner)
    try:
        audio = AudioConfig(output_mode='both', monitor_device=names[0])
        p._draft = {'audio':audio}
        p.route.setSelectedSegment_(2)
        p._refresh_devices(audio)
        def rescan():
            routes.refresh_portaudio()
            p.devices_changed()
            return True
        owner.rescan_audio.side_effect = rescan
        p.refreshDevices_(None)
        backend._terminate.assert_called_once()
        backend._initialize.assert_called_once()
        assert p._value(p.monitor) == names[0]
        assert names[1] in p.monitor.itemTitles()
        p.monitor.selectItemAtIndex_(1)
        assert p._audio_draft() == replace(audio, monitor_device=routes.FOLLOW)
        p.devices_changed()
        assert p._value(p.monitor) == routes.FOLLOW
    finally:
        p.window.close()
