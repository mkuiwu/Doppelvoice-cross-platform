"""Use short simulated deadlines; no credentials, devices or network."""
import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest

from doppelvoice.config import AppConfig, Credentials, NetworkConfig
from doppelvoice.engine.base import TranslationEvent
from doppelvoice.engine.usage import TokenUsage
from doppelvoice.pipeline.timing import StreamProgress, open_until_stopped, run_until_stopped, upload


def test_defaults_and_safety_limits():
    cfg = AppConfig(Credentials())
    n, a = cfg.network, cfg.audio
    assert (n.connect_timeout_s, n.session_timeout_s, n.send_timeout_s, n.startup_timeout_s) == (15, 10, 10, 25)
    assert (n.reconnect_max_retries, n.reconnect_base_s, n.tail_idle_s, n.tail_limit_s) == (1, 1, 20, 60)
    assert (a.capture_timeout_s, a.playback_warn_s, a.playback_limit_s, a.playback_grace_s) == (5, 3, 30, 5)
    for invalid in ({'reconnect_max_retries': 2}, {'tail_idle_s': 0}, {'tail_limit_s': float('inf')}):
        with pytest.raises(ValueError):
            replace(n, **invalid)
    with pytest.raises(ValueError):
        replace(a, playback_limit_s=1)


@pytest.mark.parametrize('kind,mode,stage', [
    ('source_text', 's2s', '等待译文'), ('target_text', 's2s', '等待译音'),
    ('target_text', 's2t', '等待会话结束'), ('audio', 's2s', '等待会话结束'),
    ('usage', 's2t', '等待翻译结果')])
def test_timeout_identifies_last_stage_without_keeping_alive_on_duplicate_events(kind, mode, stage):
    async def run():
        cfg = AppConfig(Credentials(), network=NetworkConfig(tail_idle_s=.025))
        cfg.translation = replace(cfg.translation, mode=mode)
        progress = StreamProgress(cfg)
        event = TranslationEvent(kind, text='example', audio=b'xx', usage=TokenUsage())
        progress.observe(event)

        async def stalled():
            while True:
                await asyncio.sleep(.004)
                if kind != 'audio':
                    progress.observe(event)
                progress.observe(TranslationEvent('usage', usage=TokenUsage()))

        receiver = asyncio.create_task(stalled())
        try:
            with pytest.raises(TimeoutError, match=stage):
                await asyncio.wait_for(progress.finish(Mock(finish_session=AsyncMock()), receiver), .3)
        finally:
            receiver.cancel()
            await asyncio.gather(receiver, return_exceptions=True)
    asyncio.run(run())


def test_stop_budget_does_not_apply_during_silence_but_limits_continuous_tail():
    async def run():
        cfg = AppConfig(Credentials(), network=NetworkConfig(tail_idle_s=.12, tail_limit_s=.06))
        stopped = asyncio.Event()
        progress = StreamProgress(cfg)
        async def unending():
            while True:
                await asyncio.sleep(.005)
                progress.observe(TranslationEvent('audio', audio=b'xx'))

        async def stream():
            await asyncio.sleep(.15)  # longer than both limits, but not stopping yet
            stopped.set()
            task = asyncio.create_task(unending())
            try:
                await progress.finish(Mock(finish_session=AsyncMock()), task)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        with pytest.raises(TimeoutError, match='收尾超过总时限'):
            await asyncio.wait_for(run_until_stopped(stream(), stopped, cfg.network.tail_limit_s), 1)
        assert stopped.is_set() and progress.counts['audio'] > 1
        assert asyncio.all_tasks() == {asyncio.current_task()}
    asyncio.run(run())


def test_stalled_upload_is_never_repeated():
    async def stalled(data):
        await asyncio.Event().wait()
    client = Mock(send_audio=AsyncMock(side_effect=stalled))
    with pytest.raises(TimeoutError, match='发送超时'):
        asyncio.run(upload(client, b'example', NetworkConfig(send_timeout_s=.01)))
    client.send_audio.assert_awaited_once()


def test_cancel_coinciding_with_handshake_closes_unclaimed_socket():
    async def run():
        stop = asyncio.Event()
        client = Mock(close=AsyncMock())
        async def opening():
            stop.set()
            return client
        assert await open_until_stopped(opening(), stop) is None
        client.close.assert_awaited_once()
    asyncio.run(run())


def test_continuous_mic_distinguishes_filtered_silence_from_missing_frames():
    from doppelvoice.pipeline.orchestrator import Orchestrator

    async def run():
        cfg = AppConfig(Credentials(provider='qwen', workspace='demo', api_key='fake'))
        cfg.audio = replace(cfg.audio, keepalive_ms=5, capture_timeout_s=.05)
        session = Orchestrator(cfg)
        client = Mock(send_audio=AsyncMock())
        sender = asyncio.create_task(session._sender_loop(client, asyncio.Queue()))
        for _ in range(8):
            session.stats.input_rms(0., .01)
            await asyncio.sleep(.01)
        assert not sender.done()
        with pytest.raises(TimeoutError, match='麦克风采集超时'):
            await asyncio.wait_for(sender, 1)
        client.send_audio.assert_not_awaited()
    asyncio.run(run())
