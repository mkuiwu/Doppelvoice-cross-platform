"""Offline session setup, with no real sockets, audio devices or credentials."""
import asyncio
import json
import ssl
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from loguru import logger
from websockets.exceptions import InvalidStatus

from doppelvoice.config import AppConfig, Credentials, NetworkConfig
from doppelvoice.engine import doubao, factory, qwen, warm
from doppelvoice.engine.connection import open_session
from doppelvoice.engine.protocol import EventType, ast_pb


@pytest.fixture
def cfg():
    return AppConfig(Credentials(api_key='synthetic'), network=NetworkConfig(reconnect_base_s=.001))


def _client(cfg):
    return SimpleNamespace(cfg=cfg, ws=SimpleNamespace(close_code=None), connect=AsyncMock(),
                           start_session=AsyncMock(), close=AsyncMock(), reset_session=Mock(),
                           send_audio=AsyncMock(), finish_session=AsyncMock())


@pytest.mark.parametrize('phase, failure', [('connect', ConnectionResetError()),
                                            ('start_session', asyncio.TimeoutError()),
                                            ('connect', InvalidStatus(SimpleNamespace(status_code=503)))])
def test_one_fresh_client_only_before_audio(cfg, phase, failure):
    first, second = _client(cfg), _client(cfg)
    getattr(first, phase).side_effect = failure
    make = Mock(side_effect=[first, second])
    assert asyncio.run(open_session(cfg, make)) is second
    assert make.call_count == 2
    first.close.assert_awaited_once()
    second.connect.assert_awaited_once()
    second.start_session.assert_awaited_once()
    second.close.assert_not_awaited()
    for client in first, second:
        client.send_audio.assert_not_awaited()
        client.finish_session.assert_not_awaited()


@pytest.mark.parametrize('error, hint', [(401, '鉴权'), (403, '鉴权'), (402, '余额'), (429, '受限'),
                                         (400, '参数'), (ssl.SSLCertVerificationError('private'), '证书'),
                                         (ConnectionError('HTTP 401 private'), '鉴权'),
                                         (ValueError('private'), '配置'), (RuntimeError('private'), '连接'),
                                         (OSError('private'), '连接')])
def test_no_retry_for_rejection_or_unknown_failure(cfg, error, hint):
    client = _client(cfg)
    if isinstance(error, int):
        error = InvalidStatus(SimpleNamespace(status_code=error, body=b'private'))
    client.connect.side_effect = error
    make = Mock(return_value=client)
    with pytest.raises((ValueError, RuntimeError), match=hint) as failure:
        asyncio.run(open_session(cfg, make))
    assert 'private' not in str(failure.value)
    make.assert_called_once_with(cfg)
    client.close.assert_awaited_once()


@pytest.mark.parametrize('limits', [{'reconnect_max_retries': 0}, {'startup_timeout_s': .05, 'reconnect_base_s': 1}])
def test_no_retry_when_disabled_or_backoff_exceeds_budget(cfg, limits):
    cfg.network = replace(cfg.network, **limits)
    client = _client(cfg)
    client.connect.side_effect = ConnectionError()
    make = Mock(return_value=client)
    with pytest.raises(RuntimeError, match='连接'):
        asyncio.run(open_session(cfg, make))
    make.assert_called_once_with(cfg)
    client.close.assert_awaited_once()


def test_startup_budget_caps_handshake_and_cleanup(cfg):
    cfg.network = replace(cfg.network, startup_timeout_s=.04)
    client = _client(cfg)
    client.start_session.side_effect = asyncio.Event().wait
    client.close.side_effect = asyncio.Event().wait
    make = Mock(return_value=client)

    async def run():
        with pytest.raises(RuntimeError, match='握手超时'):
            await asyncio.wait_for(open_session(cfg, make), .5)

    asyncio.run(run())
    client.close.assert_awaited_once()
    make.assert_called_once_with(cfg)


def test_cancel_handshake_closes_without_retry(cfg):
    client = _client(cfg)
    make = Mock(return_value=client)

    async def run():
        started = asyncio.Event()

        async def stall():
            started.set()
            await asyncio.Event().wait()

        client.start_session.side_effect = stall
        task = asyncio.create_task(open_session(cfg, make))
        await asyncio.wait_for(started.wait(), .5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    client.close.assert_awaited_once()
    make.assert_called_once_with(cfg)


@pytest.mark.parametrize('failure, retries', [(ConnectionError(), 1), (ValueError(), 0)])
def test_cached_handshake_counts_as_first_attempt(cfg, monkeypatch, failure, retries):
    cached, fresh = _client(cfg), _client(cfg)
    cached.start_session.side_effect = failure
    fresh.connect.side_effect = ConnectionError()
    make = Mock(return_value=fresh)
    monkeypatch.setattr(warm, 'DoubaoClient', make)

    async def run():
        pool = warm.WarmConnection()
        pool.keep(cached)
        with pytest.raises((ValueError, RuntimeError)):
            await pool.start(cfg)

    asyncio.run(run())
    cached.close.assert_awaited_once()
    assert make.call_count == fresh.close.await_count == retries


def test_probe_retries_setup_not_finish(cfg, monkeypatch):
    first, second = _client(cfg), _client(cfg)
    first.connect.side_effect = ConnectionError()
    second.finish_session.side_effect = ConnectionError()
    make = Mock(side_effect=[first, second])
    monkeypatch.setattr(factory, 'create_client', make)
    with pytest.raises(ConnectionError):
        asyncio.run(factory.probe(cfg))
    assert make.call_count == 2
    for client in first, second:
        client.close.assert_awaited_once()
        client.send_audio.assert_not_awaited()


def test_concurrent_prewarm_failure_spends_first_attempt(cfg, monkeypatch):
    first, fresh = _client(cfg), _client(cfg)
    fresh.connect.side_effect = ConnectionError()
    make = Mock(side_effect=[first, fresh])
    monkeypatch.setattr(warm, 'DoubaoClient', make)

    async def run():
        pool = warm.WarmConnection()
        connecting, fail = asyncio.Event(), asyncio.Event()

        async def preheat():
            connecting.set()
            await fail.wait()
            raise ConnectionError()

        first.connect.side_effect = preheat
        preparing = asyncio.create_task(pool.prepare(cfg))
        await asyncio.wait_for(connecting.wait(), .5)
        asyncio.get_running_loop().call_soon(fail.set)
        with pytest.raises(RuntimeError, match='连接'):
            await pool.start(cfg)
        with pytest.raises(RuntimeError, match='预热连接'):
            await preparing

    asyncio.run(run())
    assert make.call_count == 2
    first.close.assert_awaited_once()
    fresh.close.assert_awaited_once()


@pytest.mark.parametrize('provider, code, detail, hint', [
    ('qwen', 'InvalidApiKey', 'private', '鉴权'),
    ('qwen', 'insufficient_quota', 'private', '配额'),
    ('qwen', 'rate_limit_exceeded', 'private', '受限'),
    ('doubao', 403, 'private', '鉴权'),
    ('doubao', 0, 'authorization failed private', '鉴权'),
    ('doubao', 0, 'HTTP 402 private', '余额'),
    ('qwen', 'unknown', '429 private', '限流'),
    ('doubao', 429, 'private', '受限'),
    ('doubao', 500, 'quota exceeded private', '配额'),
])
def test_service_errors_are_safe_in_setup_stream_and_logs(cfg, monkeypatch, provider, code, detail, hint):
    ws = AsyncMock()
    dial = AsyncMock(return_value=ws)
    if provider == 'qwen':
        cfg.credentials = Credentials(provider='qwen', api_key='synthetic', workspace='ws-demo')
        monkeypatch.setattr(qwen, '_DirectConnect', dial)
        ws.recv.return_value = json.dumps({'type': 'error', 'error': {'code': code, 'message': detail}})
    else:
        monkeypatch.setattr(doubao.websockets, 'connect', dial)
        resp = ast_pb.TranslateResponse(event=EventType.SessionFailed)
        resp.response_meta.StatusCode, resp.response_meta.Message = code, detail
        ws.recv.return_value = resp.SerializeToString()
        ws.__aiter__.return_value = [ws.recv.return_value]

    async def run():
        with pytest.raises(ValueError, match=hint) as failure:
            await open_session(cfg, factory.create_client)
        assert 'private' not in str(failure.value)
        client = factory.create_client(cfg)
        client.ws = ws
        event = await anext(client.iter_events())
        assert event.kind == 'error' and hint in event.message and 'private' not in event.message

    logs = []
    sink = logger.add(logs.append)
    try:
        asyncio.run(run())
    finally:
        logger.remove(sink)
    assert 'private' not in ''.join(logs)
    dial.assert_awaited_once()
    ws.close.assert_awaited_once()
