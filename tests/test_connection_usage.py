"""离线接入回归，不访问真实凭据、麦克风或网络。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from doppelvoice.config import AppConfig, Credentials
from doppelvoice.engine import warm
from doppelvoice.engine.doubao import DoubaoClient, TranslationEvent
from doppelvoice.gui import mac_session
from doppelvoice.engine.protocol import EventType, ast_pb
from doppelvoice.engine.usage import TokenUsage


def test_no_plaintext_repr():
    cred = Credentials(api_key='fake-test-key', app_key='fake-app', access_key='fake-access')
    assert 'fake-' not in repr(cred) and 'fake-' not in repr(AppConfig(cred))


def test_protobuf_usage_distinguishes_missing_and_zero():
    c = DoubaoClient(AppConfig(credentials=Credentials()))
    r = ast_pb.TranslateResponse(event=EventType.UsageResponse)
    assert c._classify(r).usage is None
    items = r.response_meta.Billing.Items
    items.add(Unit='input_audio_tokens', Quantity=0)
    assert c._classify(r).usage == TokenUsage()
    items.add(Unit='input_audio_tokens', Quantity=12.5)
    items.add(Unit='output_audio_tokens', Quantity=20)
    items.add(Unit='output_text_tokens', Quantity=5)
    r.response_meta.Message = 'OK'
    usage = c._classify(r).usage
    assert usage == TokenUsage(12.5, 5, 20)
    assert usage.price == pytest.approx(.0074)


def test_prewarm_reuse_failure_and_expiration(monkeypatch):
    cfg = AppConfig(credentials=Credentials(api_key='fake'))
    def make_client(config):
        return SimpleNamespace(cfg=config, ws=SimpleNamespace(close_code=None), connect=AsyncMock(),
                               reset_session=Mock(), start_session=AsyncMock(), close=AsyncMock())
    factory = Mock(side_effect=make_client)
    monkeypatch.setattr(warm, 'DoubaoClient', factory)

    async def check():
        pool = warm.WarmConnection(idle_seconds=.01)
        await pool.prepare(cfg)
        first = pool._idle
        first.start_session.assert_not_awaited()
        assert await pool.start(cfg) is first
        pool.keep(first)
        first.start_session.side_effect = ConnectionError('disconnected')
        second = await pool.start(cfg)
        first.close.assert_awaited_once()
        assert second is not first and factory.call_count == 2
        pool.keep(second)
        await asyncio.sleep(.04)
        second.close.assert_awaited_once()
        assert pool._idle is None
        await pool.close()
    asyncio.run(check())


def test_meter_fallback_only_for_missing_sessions(monkeypatch):
    reports = iter([TokenUsage(7, 10, 20), None, TokenUsage()])

    async def fake(cfg, released, emit):
        emit(TranslationEvent(kind='usage', usage=next(reports)))
        return 2, 1

    monkeypatch.setattr(mac_session, 'run_press', fake)
    ctrl = mac_session.PressController()
    try:
        for _ in range(3):
            ctrl.start(AppConfig(credentials=Credentials(api_key='fake')), 'manual')
            ctrl._future.result(timeout=2)
            ctrl.poll()
        assert ctrl.reports == 2 and ctrl.unreported == 1
        assert ctrl.tokens == TokenUsage(7, 10, 20)
        assert ctrl.cost == pytest.approx(ctrl.tokens.price + .0085)
    finally:
        ctrl.close()
