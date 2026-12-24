"""Qt 的发言控制边界：不连接硬件、网络，也不需要 GUI 桌面。"""
import asyncio
from unittest.mock import AsyncMock

from doppelvoice.config import AppConfig, Credentials
from doppelvoice.engine.doubao import TranslationEvent
from doppelvoice.gui import env_io, mac_session


def test_api_key_in_settings_and_runtime(monkeypatch):
    monkeypatch.setattr(env_io, 'read_env', lambda: {'DOUBAO_API_KEY': 'test'})
    assert env_io.has_credentials()
    assert env_io.has_credentials(Credentials(api_key='test'))
    assert not env_io.has_credentials(Credentials(app_key='only-one'))


def test_windows_translation_requires_key_and_forwards_subtitles(monkeypatch):
    async def fake(cfg, released, emit):
        assert cfg.audio.output_device == 'CABLE Input (VB-Audio Virtual Cable)'
        await released.wait()
        emit(TranslationEvent(kind='target_text', text='Hi', is_definite=True))
        return 1.0, 1.0

    monkeypatch.setattr(mac_session, 'run_press', fake)
    press = mac_session.PressController(output_device='CABLE Input (VB-Audio Virtual Cable)')
    cfg = AppConfig(Credentials())
    try:
        press.key(True, False, cfg)
        assert press.mode == 'idle'
        cfg.credentials = Credentials(api_key='test')
        press.key(False, False, cfg)
        # 连续翻译或模态窗口期间的按键不能在恢复后自动开麦。
        press.key(True, False, cfg, enabled=False)
        press.key(True, False, cfg)
        assert press.mode == 'idle'
        press.key(False, False, cfg)
        press.key(True, False, cfg)
        assert press.mode == 'hold'
        press.key(False, False, cfg)
        press._future.result(timeout=2)
        events = []
        press.poll(events.append)
        assert events[0].text == 'Hi' and events[0].is_definite
        assert press.mode == 'idle'
    finally:
        press.close()


def test_raw_release_never_opens_translation(monkeypatch):
    translate = AsyncMock()
    monkeypatch.setattr(mac_session, 'run_press', translate)
    monkeypatch.setattr(mac_session, '_devices', lambda audio: ('mic', 'out'))

    async def local(cfg, released, mic, output):
        assert not env_io.has_credentials(cfg.credentials)
        await asyncio.wait_for(released.wait(), timeout=1)
        return 1.0

    monkeypatch.setattr(mac_session, 'run_raw', local)
    press = mac_session.PressController(output_device='CABLE Input')
    cfg = AppConfig(Credentials(api_key='test'))
    try:
        press.key(False, True, cfg)
        press.key(True, False, cfg)  # 先松右 Ctrl，右 Alt 仍按下
        press._future.result(timeout=2)
        press.poll()
        press.key(True, False, cfg)
        assert press.mode == 'idle' and press.cost == 0 and press.raw_seconds == 1
        translate.assert_not_called()
    finally:
        press.close()
