"""MeetingSession 只用模拟采集和客户端，不打开设备或访问网络。"""
from __future__ import annotations

import asyncio
from dataclasses import replace
import sys
import threading
import types

import pytest

from doppelvoice.config import AppConfig, Credentials
from doppelvoice.engine.base import TranslationEvent
from doppelvoice.gui.meeting_session import MeetingSession
from doppelvoice.gui.usage_history import UsageLedger


class FakeClient:
    def __init__(self):
        self.connected = self.started = self.finished = self.closed = False
        self.sent: list[bytes] = []
        self._finish = asyncio.Event()

    async def connect(self):
        self.connected = True

    async def start_session(self):
        self.started = True

    async def send_audio(self, pcm):
        self.sent.append(pcm)

    async def finish_session(self):
        self.finished = True
        self._finish.set()

    async def close(self):
        self.closed = True

    async def iter_events(self):
        yield TranslationEvent(kind="source_text", text="hello", is_definite=True)
        await self._finish.wait()
        yield TranslationEvent(kind="session_finished")


def test_late_usage_and_text_after_stop_with_slow_capture_shutdown(monkeypatch, tmp_path):
    import doppelvoice.gui.meeting_session as meeting
    from doppelvoice.engine.usage import TokenUsage

    sent = threading.Event()
    class WithTail(FakeClient):
        async def send_audio(self, pcm):
            sent.set()

        async def iter_events(self):
            await self._finish.wait()
            yield TranslationEvent('target_text', text='final', is_definite=True)
            yield TranslationEvent('usage', usage=TokenUsage(1000, 500, 0))
            yield TranslationEvent('session_finished')

    async def capture(self, bundle, stopped, generation):
        self._on_pcm(b'\x01\x00' * 160, generation)
        await stopped.wait()
        await asyncio.sleep(.16)  # system output cleanup may finish after sender

    monkeypatch.setattr(meeting, 'create_client', lambda cfg: WithTail())
    monkeypatch.setattr(MeetingSession, '_capture', capture)
    ledger = UsageLedger(tmp_path / 'usage.json')
    session = MeetingSession(ledger)
    try:
        session.start('demo', AppConfig(Credentials(provider='qwen', workspace='demo', api_key='fake')))
        assert sent.wait(2)
        session.stop()
        session._future.result(timeout=3)
        events = []
        session.poll(events.append)
        assert session.mode == 'idle' and not session.error and session._cfg is None
        assert any(e.text == 'final' for e in events)
        row, = ledger.records()
        assert row.status == 'success' and row.reported
        assert row.cost == pytest.approx(.09) and row.estimated_cost == 0
        assert 'final' not in ledger.path.read_text()
    finally:
        session.close()


def test_stop_during_connect_never_starts_capture(monkeypatch, tmp_path, fake_capture):
    import doppelvoice.gui.meeting_session as meeting

    connecting = threading.Event()
    class Connecting(FakeClient):
        async def connect(self):
            connecting.set()
            await asyncio.Event().wait()

    client = Connecting()
    monkeypatch.setattr(meeting, 'create_client', lambda cfg: client)
    session = MeetingSession(UsageLedger(tmp_path / 'usage.json'))
    try:
        session.start('demo', AppConfig(Credentials(api_key='fake')))
        assert connecting.wait(2)
        session.stop()
        wait_idle(session)
        assert not client.started and client.closed and fake_capture == []
    finally:
        session.close()


@pytest.fixture
def fake_capture(monkeypatch):
    calls = []

    async def capture(bundle_id, on_pcm, stopped):
        calls.append(bundle_id)
        on_pcm(b"\x00\x10" * 160)
        while not stopped.is_set():
            await asyncio.sleep(0.005)

    module = types.ModuleType("doppelvoice.audio.mac_meeting")
    module.capture = capture
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return calls


def wait_idle(session: MeetingSession, timeout=3):
    end = threading.Event()
    for _ in range(int(timeout * 1000 / 10)):
        session.poll()
        if session.mode == "idle":
            return
        end.wait(0.01)
    pytest.fail(f"session did not become idle: {session.mode}, {session.error}")


def test_local_meter_auto_stops_without_ledger(monkeypatch, fake_capture, tmp_path):
    import doppelvoice.gui.meeting_session as meeting

    monkeypatch.setattr(meeting, "_TEST_SECONDS", 0.03)
    ledger = UsageLedger(tmp_path / "usage.json")
    session = MeetingSession(ledger)
    try:
        session.start("com.example.Meeting", None)
        assert session.mode == "test"
        wait_idle(session)
        assert fake_capture == ["com.example.Meeting"]
        assert session.seconds > 0
        assert ledger.records() == []
        assert 0 <= session.level <= 1
    finally:
        session.close()


def test_meeting_retries_before_capture_only_and_waits_for_late_captions(monkeypatch, tmp_path):
    import doppelvoice.gui.meeting_session as meeting

    class Failed(FakeClient):
        async def connect(self):
            raise ConnectionResetError()

    class Slow(FakeClient):
        async def iter_events(self):
            await self._finish.wait()
            for i in range(5):
                await asyncio.sleep(.03)
                yield TranslationEvent('target_text', text=f'caption {i}')
            yield TranslationEvent('session_finished')

    failed, active = Failed(), Slow()
    clients = iter([failed, active])
    calls = []
    async def capture(self, bundle, stopped, generation):
        assert failed.closed and active.started
        calls.append(bundle)
        self._on_pcm(bytes(320), generation)
        # Natural silence is not a response timeout before the input ends.
        await asyncio.sleep(.14)

    monkeypatch.setattr(meeting, 'create_client', lambda cfg: next(clients))
    monkeypatch.setattr(MeetingSession, '_capture', capture)
    ledger = UsageLedger(tmp_path / 'usage.json')
    session = MeetingSession(ledger)
    cfg = AppConfig(Credentials(api_key='fake'))
    cfg.network = replace(cfg.network, reconnect_base_s=.001, tail_idle_s=.1)
    try:
        session.start('demo', cfg)
        wait_idle(session)
        assert not session.error and calls == ['demo'] and active.sent == [bytes(320)]
        row, = ledger.records()
        assert row.status == 'success' and row.sent_bytes == 320 and active.closed
    finally:
        session.close()


def test_network_natural_end_records_no_output_with_estimate(monkeypatch, tmp_path):
    import doppelvoice.gui.meeting_session as meeting

    async def capture(bundle_id, on_pcm, stopped):
        on_pcm(b"\x00\x10" * 160)

    module = types.ModuleType("doppelvoice.audio.mac_meeting")
    module.capture = capture
    monkeypatch.setitem(sys.modules, module.__name__, module)
    client = FakeClient()
    monkeypatch.setattr(meeting, "create_client", lambda cfg: client)
    monkeypatch.setattr(meeting, "session_config", lambda cfg: cfg)
    ledger = UsageLedger(tmp_path / "usage.json")
    session = MeetingSession(ledger)
    try:
        session.start("meeting.bundle", AppConfig(Credentials(api_key="fake")))
        wait_idle(session)
        row = ledger.records()[0]
        assert row.mode == "captions"
        assert row.status == "no_output"
        assert row.input_device == "meeting.bundle"
        assert row.estimated_cost > 0 and not row.reported
    finally:
        session.close()


def test_network_error_stops_capture_and_redacts_error(monkeypatch, fake_capture, tmp_path):
    import doppelvoice.gui.meeting_session as meeting

    class BrokenClient(FakeClient):
        async def send_audio(self, pcm):
            raise RuntimeError("api_key=super-secret-token-123456")

    monkeypatch.setattr(meeting, "create_client", lambda cfg: BrokenClient())
    monkeypatch.setattr(meeting, "session_config", lambda cfg: cfg)
    ledger = UsageLedger(tmp_path / "usage.json")
    session = MeetingSession(ledger)
    try:
        session.start("bundle", AppConfig(Credentials(api_key="fake")))
        wait_idle(session)
        assert session.error and "super-secret" not in session.error
        assert ledger.records()[0].status == "error"
        assert "super-secret" not in ledger.records()[0].error
    finally:
        session.close()


def test_network_session_uses_s2t_and_records_captions(monkeypatch, fake_capture, tmp_path):
    import doppelvoice.gui.meeting_session as meeting

    client = FakeClient()
    seen = {}
    monkeypatch.setattr(meeting, "create_client", lambda cfg: (seen.setdefault("cfg", cfg), client)[1])
    monkeypatch.setattr(meeting, "session_config", lambda cfg: cfg)
    ledger = UsageLedger(tmp_path / "usage.json")
    cfg = AppConfig(Credentials(provider="qwen", api_key="fake", workspace="ws", region="cn-beijing"))
    session = MeetingSession(ledger)
    events = []
    try:
        session.start("bundle", cfg)
        for _ in range(100):
            session.poll(events.append)
            if client.started:
                break
            asyncio.run(asyncio.sleep(0.01))
        assert seen["cfg"].translation.mode == "s2t"
        assert seen["cfg"].audio.input_sample_rate == 16000
        session.stop()
        for _ in range(300):
            session.poll(events.append)
            if session.mode == "idle":
                break
            asyncio.run(asyncio.sleep(0.01))
        assert session.mode == "idle"
        assert client.finished and client.closed
        assert any(ev.kind == "source_text" for ev in events)
        rows = ledger.records()
        assert len(rows) == 1 and rows[0].mode == "captions"
        assert rows[0].status == ('no_output' if rows[0].sent_bytes else 'cancelled')
    finally:
        session.close()


def test_stop_blocks_late_capture_upload(monkeypatch, fake_capture, tmp_path):
    import doppelvoice.gui.meeting_session as meeting

    client = FakeClient()
    monkeypatch.setattr(meeting, "create_client", lambda cfg: client)
    monkeypatch.setattr(meeting, "session_config", lambda cfg: cfg)
    cfg = AppConfig(Credentials(provider="doubao", api_key="fake", resource_id="res"))
    session = MeetingSession(UsageLedger(tmp_path / "usage.json"))
    try:
        session.start("bundle", cfg)
        asyncio.run(asyncio.sleep(0.03))
        session.stop()
        sent_at_stop = len(client.sent)
        wait_idle(session)
        assert len(client.sent) == sent_at_stop
    finally:
        session.close()
