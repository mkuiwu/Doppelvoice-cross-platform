"""Settings are local drafts. No real keys, devices, user windows or services here."""
import os
import sys
import wave
from dataclasses import replace
from unittest.mock import Mock, patch

import pytest

from doppelvoice import config
from doppelvoice.audio.debug_output import translated_wav
from doppelvoice.config import AppConfig, AudioConfig, Credentials
from doppelvoice.gui import env_io, mac_session
from doppelvoice.gui.preferences import preference_values


def test_device_language_and_privacy_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(env_io, 'PROJECT_ROOT', tmp_path)
    cfg = AppConfig(Credentials(api_key='not-for-disk'), hotkeys=False, show_source=False,
                    warm=False, font_size=24, log_subtitle_text=True,
                    audio=AudioConfig(input_device='测试麦克风', output_mode='both',
                                      monitor_device='Test Headphones', jitter_buffer_ms=260))
    cfg.translation = replace(cfg.translation, target_language='fr', denoise=True, voice_clone=False)
    with patch.dict(os.environ, {}, clear=True):
        env_io.write_env(preference_values(cfg))
        loaded = AppConfig.load(allow_missing=True)
        assert not loaded.credentials.ready
        assert loaded.audio == cfg.audio and loaded.translation == cfg.translation
        assert loaded.font_size == 24 and not loaded.hotkeys and not loaded.warm and not loaded.show_source
        assert loaded.log_subtitle_text and not loaded.dump_audio_to_disk
        with pytest.raises(ValueError):
            env_io.write_env({'INPUT_DEVICE': 'foo\nDOUBAO_API_KEY=bad'})


def test_local_button_requires_explicit_stop_and_no_provider(monkeypatch):
    async def raw(cfg, stop, mic, output):
        assert not cfg.credentials.ready
        await stop.wait()
        return 1.5
    monkeypatch.setattr(mac_session, '_devices', lambda a: ('mic', 'sink'))
    monkeypatch.setattr(mac_session, 'run_raw', raw)
    ctrl = mac_session.PressController()
    try:
        cfg = AppConfig(Credentials(api_key='not-for-local'),
                        audio=AudioConfig(output_mode='both', monitor_device='Headphones'))
        ctrl.start(cfg, 'passthrough')
        ctrl.key(False, False, cfg)
        assert ctrl.mode == 'passthrough' and ctrl.current_cost() == 0
        ctrl.stop()
        ctrl._future.result(timeout=2)
        ctrl.poll()
        entry, = ctrl.ledger.records('last7')
        assert entry.provider == 'local' and entry.cost == 0 and entry.mode == 'raw'
        assert entry.output_device.endswith(' + Headphones')
    finally:
        ctrl.close()


def test_translated_output_only_saved_when_explicitly_enabled(tmp_path):
    cfg = AppConfig(Credentials(), log_dir=tmp_path)
    with translated_wav(cfg, 24000) as save:
        save(bytes(480))
    assert not list(tmp_path.iterdir())
    with translated_wav(replace(cfg, dump_audio_to_disk=True), 24000) as save:
        save(bytes(480))
    saved, = (tmp_path / 'sentences').glob('*.wav')
    with wave.open(str(saved), 'rb') as f:
        assert (f.getnframes(), f.getframerate()) == (240, 24000)


@pytest.mark.skipif(sys.platform != 'darwin', reason='AppKit only')
def test_native_home_and_draft_isolation(monkeypatch, tmp_path):
    import AppKit as A
    import objc
    from doppelvoice import mac
    A.NSApplication.sharedApplication()
    cfg = AppConfig(Credentials(api_key='fake-A'), warm=False)
    monkeypatch.setattr(mac, 'microphone_permission', lambda: '模拟')
    store = mac.CredentialStore(tmp_path / 'keys')
    monkeypatch.setattr(mac, 'CredentialStore', lambda: store)
    monkeypatch.setattr(mac, 'select_provider', lambda c, p: Credentials(provider=p))
    monkeypatch.setattr(AppConfig, 'load', staticmethod(lambda **kwargs: cfg))
    monkeypatch.setattr(mac_session.PressController, 'prepare', Mock())
    write = Mock(side_effect=OSError('read only'))
    monkeypatch.setattr(mac, 'write_env', write)
    panel = mac.MacPanel.alloc().init()
    with objc.autorelease_pool():
        panel.build()
    s = panel.session
    try:
        draft = panel.preferences()
        draft['provider'] = 'qwen'
        draft['profiles']['qwen'] = Credentials(provider='qwen', workspace='ws-demo', api_key='fake-B')
        with pytest.raises(OSError):
            panel.save_preferences(draft)
        assert panel.cfg.provider == 'doubao' and not panel._profiles['qwen'].ready
        assert store.load() == {}
        write.side_effect = None
        with patch.dict(os.environ, {}):
            panel.save_preferences(draft)
        assert 'fake-B' not in str(write.call_args) and 'fake-A' not in str(write.call_args)
        assert panel.cfg.provider == 'qwen' and panel._can_translate()
        assert store.load()['qwen'] == panel.cfg.credentials
        for mode, expected in [('idle', '开始翻译'), ('manual', '停止翻译'),
                               ('passthrough', '停止直通'), ('selfcheck', '取消自检')]:
            with objc.autorelease_pool():
                s.mode = mode
                panel.render()
                assert panel.home.manual.title() == expected
                view = panel.window.contentView()
                image = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
                view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), image)
                assert image.pixelsWide() >= 504
                button = panel.home.manual
                assert view.hitTest_(button.convertPoint_toView_((100, 20), view.superview())) is button
        with pytest.raises(ValueError, match='发言'):
            panel.save_preferences(draft)
    finally:
        s.mode = 'idle'
        s.close()
        panel.meeting.close()
        panel.captions.close()
        panel.window.close()
