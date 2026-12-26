"""Offline integration: switch providers, finish the audio stream and charge once."""
import asyncio
import os
import sys
from dataclasses import replace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from doppelvoice import config
from doppelvoice.config import AppConfig, Credentials, QWEN_MODEL
from doppelvoice.engine.base import TranslationEvent
from doppelvoice.engine.doubao import DoubaoClient
from doppelvoice.engine.factory import create_client, session_config
from doppelvoice.engine.qwen import QwenClient
from doppelvoice.engine.usage import TokenUsage
from doppelvoice.gui import env_io, mac_session
from doppelvoice.pipeline import orchestrator


def qwen_config():
    return AppConfig(Credentials(provider='qwen', api_key='fake-qwen', workspace='ws-demo'))


def test_provider_persistence_and_key_isolation(monkeypatch, tmp_path):
    monkeypatch.setattr(config, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(env_io, 'PROJECT_ROOT', tmp_path)
    with patch.dict(os.environ, {}, clear=True):
        env_io.remember_provider('qwen')
        env_io.write_env({'DOUBAO_API_KEY': 'fake-doubao'})
        del os.environ['TRANSLATION_PROVIDER']  # fresh process, BOM-prefixed .env
        cfg = AppConfig.load(allow_missing=True)
        assert cfg.provider == 'qwen' and not cfg.credentials.ready and not cfg.credentials.api_key
        with pytest.raises(RuntimeError, match='DASHSCOPE'):
            AppConfig.load()
        env_io.write_env({'DASHSCOPE_API_KEY': 'fake-qwen', 'DASHSCOPE_WORKSPACE': 'ws-demo'})
        cfg = AppConfig.load()
        original = cfg.snapshot()
        assert isinstance(create_client(cfg), QwenClient)
        assert session_config(cfg).audio.output_sample_rate == 24000
        assert cfg.audio.output_format == 'ogg_opus'
        with pytest.raises(ValueError):
            DoubaoClient(cfg)
        cfg.credentials = env_io.select_provider(cfg, 'doubao')
        assert cfg.credentials.api_key == 'fake-doubao'
        assert isinstance(create_client(cfg), DoubaoClient)
        assert original.credentials.api_key == 'fake-qwen'
        assert 'fake-' not in repr(original)
        with pytest.raises(ValueError):
            create_client(AppConfig(Credentials(provider='other')))


def test_switching_with_one_controller_keeps_billing_separate(monkeypatch):
    async def fake_press(cfg, released, emit):
        if cfg.provider == 'doubao':
            emit(TranslationEvent('usage', usage=TokenUsage(7, 3, 12)))
        return 1, 1

    monkeypatch.setattr(mac_session, 'run_press', fake_press)
    ctrl = mac_session.PressController()
    try:
        for cfg in (AppConfig(Credentials(api_key='fake-doubao')), qwen_config()):
            ctrl.start(cfg, 'manual')
            ctrl._future.result(timeout=2)
            ctrl.poll()
        doubao, qwen = ctrl.ledger.records()
        assert doubao.reported and doubao.cost == pytest.approx(.0044)
        assert qwen.provider == 'qwen' and qwen.model == QWEN_MODEL and not qwen.reported
        assert qwen.direction == 'auto → en' and doubao.direction == 'zh → en'
        assert qwen.estimated_cost == pytest.approx(.00228)
        assert ctrl.cost == pytest.approx(doubao.cost + qwen.cost)
    finally:
        ctrl.close()


def test_continuous_stop_drains_last_pcm_and_accounts_for_reconnect(monkeypatch):
    run = orchestrator.Orchestrator(qwen_config())
    playback = Mock(device_sample_rate=48000, drain=AsyncMock())
    reported = TokenUsage(7, 3, 12)

    async def session(with_report):
        run._stop = asyncio.Event()
        q = asyncio.Queue()
        finished = asyncio.Event()
        client = AsyncMock()
        client.start_session.side_effect = lambda: q.put_nowait(bytes(32000))
        client.send_audio.side_effect = lambda chunk: run.stop()
        client.finish_session.side_effect = finished.set

        async def events():
            await finished.wait()
            yield TranslationEvent('audio', audio=bytes(48000))
            if with_report:
                yield TranslationEvent('usage', usage=reported)
            yield TranslationEvent('session_finished')

        client.iter_events = events
        monkeypatch.setattr(orchestrator, 'create_client', lambda cfg: client)
        await asyncio.wait_for(run._one_session(q, playback), timeout=2)
        client.send_audio.assert_awaited_once()
        client.finish_session.assert_awaited_once()
        client.close.assert_awaited_once()

    asyncio.run(session(True))
    asyncio.run(session(False))
    assert run.stats.decoded_seconds == 2 and run.tokens == reported
    assert run.stats.first_audio_ms is not None
    assert run.cost == pytest.approx(.0025 + .00228)
    assert playback.drain.await_count == 2


@pytest.mark.skipif(sys.platform != 'darwin', reason='AppKit only')
def test_mac_provider_switch_hidden_panel(monkeypatch, tmp_path):
    import AppKit as A
    from doppelvoice import mac

    A.NSApplication.sharedApplication()
    monkeypatch.setattr(mac, 'microphone_permission', lambda: '未测试')
    store = mac.CredentialStore(tmp_path / 'keys')
    monkeypatch.setattr(mac, 'CredentialStore', lambda: store)
    monkeypatch.setattr(mac, 'write_env', Mock())
    monkeypatch.setattr(mac, 'select_provider', lambda cfg, p: qwen_config().credentials)
    monkeypatch.setattr(AppConfig, 'load', staticmethod(lambda **kw: AppConfig(Credentials())))
    monkeypatch.setattr(mac_session.PressController, 'prepare', Mock())
    panel = mac.MacPanel.alloc().init()
    panel.build()
    try:
        draft = panel.preferences()
        draft['provider'] = 'qwen'
        assert panel.cfg.provider == 'doubao'
        with patch.dict(os.environ, {}):
            panel.save_preferences(draft)
        assert panel.key_status_for('qwen') == '环境配置' and store.load() == {}
        panel.render()
        assert panel._can_translate() and '千问' in panel.home.provider.title()
        assert panel.cfg.provider == 'qwen' and panel.home.manual.isEnabled()
        assert 'fake-qwen' not in str(mac.write_env.call_args)
        draft['profiles']['qwen'] = replace(panel.cfg.credentials, workspace='other-workspace')
        with pytest.raises(ValueError, match='工作空间'):
            panel.save_preferences(draft)
        assert panel.cfg.credentials.workspace == 'ws-demo'
    finally:
        panel.session.close()
        panel.meeting.close()
        panel.captions.close()
        panel.window.close()
