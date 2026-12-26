"""Hidden AppKit lifecycle tests for the independent preferences controller."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def mock_devices(monkeypatch):
    if sys.platform == 'darwin':
        monkeypatch.setattr('doppelvoice.gui.mac_preferences.list_unique_devices', lambda kind: [
            SimpleNamespace(name=name) for name in (['Mic'] if kind == 'input' else ['BlackHole 2ch', '外置耳机'])])


@pytest.mark.skipif(sys.platform != 'darwin', reason='AppKit-only test')
def test_mac_preferences_build_show_cancel_and_reopen(monkeypatch):
    import AppKit as A

    from doppelvoice.config import AppConfig, Credentials
    from doppelvoice.gui.mac_preferences import MacPreferences

    A.NSApplication.sharedApplication()
    cfg = AppConfig(credentials=Credentials(provider='qwen', workspace='ws-demo'))
    saved = []

    class Owner:
        def preferences(self):
            return {
                'provider': 'qwen', 'profiles': {'qwen': cfg.credentials},
                'audio': cfg.audio, 'translation': cfg.translation,
                'warm': True, 'hotkeys': True, 'show_source': True,
                'dump_audio_to_disk': False, 'log_subtitle_text': False,
                'font_size': 21,
            }

        def save_preferences(self, draft):
            saved.append(draft)

        def probe_preferences(self, draft):
            return None

        def test_preferences(self, draft):
            return None

        def key_status_for(self, provider, meeting=False):
            return '未配置'

        credential_error = ''

        def reset_credentials(self):
            return True

        def showUsage_(self, sender):
            return None

    owner = Owner()
    prefs = MacPreferences.alloc().init()
    prefs.build(owner)
    prefs.load_draft('providers')
    assert prefs._draft['provider'] == 'qwen'
    assert not prefs.window.isReleasedWhenClosed()
    for i, tab in enumerate(('providers', 'audio', 'language', 'meeting', 'advanced')):
        prefs._tabs[i][1].performClick_(None)
        assert prefs._tab == tab and not prefs._pages[tab].isHidden()
        v = prefs.canvas
        for b in (prefs.save_button, prefs.cancel_button):
            assert v.hitTest_(b.convertPoint_toView_((30, 15), v.superview())) is b
        image = v.bitmapImageRepForCachingDisplayInRect_(v.bounds())
        v.cacheDisplayInRect_toBitmapImageRep_(v.bounds(), image)
    prefs._show_page('providers')
    prefs.secret.setStringValue_('never-share-this')
    prefs.cards[1][2].performClick_(None)
    assert prefs._draft['provider'] == 'doubao'
    assert prefs.secret.stringValue() == '' and prefs._collect()['profiles']['doubao'].api_key == ''
    prefs.reset_probe_state()
    prefs.probe_result('ok', True)
    prefs.discard_draft()
    assert not prefs.window.isVisible()
    prefs.window.close()
    prefs.load_draft('audio')
    assert prefs._draft['provider'] == 'qwen'
    prefs.cancel_button.performClick_(None)
    assert not saved


@pytest.mark.skipif(sys.platform != 'darwin', reason='AppKit-only test')
def test_mac_preferences_save_qwen_workspace_without_key_and_reject_changed_bound_key():
    import AppKit as A

    from doppelvoice.config import AppConfig, Credentials
    from doppelvoice.gui.mac_preferences import MacPreferences

    A.NSApplication.sharedApplication()
    existing = Credentials(provider='qwen', api_key='not-used-in-ui', workspace='ws-a', region='cn-beijing')
    saved = []

    class Owner:
        def preferences(self):
            return {'provider': 'qwen', 'profiles': {'qwen': existing}, 'audio': AppConfig(credentials=existing).audio,
                    'translation': AppConfig(credentials=existing).translation, 'warm': False, 'hotkeys': True,
                    'show_source': True, 'dump_audio_to_disk': False, 'log_subtitle_text': False, 'font_size': 21}
        def save_preferences(self, draft): saved.append(draft)
        def probe_preferences(self, draft): return None
        def test_preferences(self, draft): return None
        def showUsage_(self, sender): return None
        def key_status_for(self, provider, meeting=False): return '已加密保存'
        credential_error = ''
        def reset_credentials(self): return True

    prefs = MacPreferences.alloc().init()
    prefs.build(Owner())
    prefs.load_draft('providers')
    # Existing key is never copied into the secure text field.
    assert prefs.secret.stringValue() == ''
    prefs.workspace.setStringValue_('ws-b')
    with pytest.raises(ValueError, match='重新输入'):
        prefs._collect()
    prefs.secret.setStringValue_('temporary-key')
    draft = prefs._collect()
    assert draft['profiles']['qwen'].api_key == 'temporary-key'
    assert draft['profiles']['qwen'].workspace == 'ws-b'
    prefs.discard_draft()
