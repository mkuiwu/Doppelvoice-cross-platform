"""只替换硬件、网络和解码数据，不连接真实设备或服务。"""
import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from doppelvoice.audio.devices import DeviceInfo
from doppelvoice.audio.diagnostics import AudioStats
from doppelvoice.config import AppConfig, AudioConfig, Credentials
from doppelvoice.engine.doubao import TranslationEvent
from doppelvoice.pipeline import ptt


@pytest.fixture
def rig(monkeypatch):
    mic = DeviceInfo(0, "Mic", 1, 0, 16000, "Core Audio")
    cable = DeviceInfo(1, "BlackHole 2ch", 2, 2, 48000, "Core Audio")
    monkeypatch.setattr(ptt, "find_device", lambda *a, **kw: cable)
    monkeypatch.setattr(ptt, "list_devices", lambda: [mic, cable])
    monkeypatch.setattr(ptt.sd, "query_devices", lambda **kw: {"index": 0})
    input_stream, output_stream = Mock(), Mock()
    open_input = Mock(return_value=input_stream)
    open_output = Mock(return_value=output_stream)
    monkeypatch.setattr(ptt.sd, "RawInputStream", open_input)
    monkeypatch.setattr(ptt.sd, "RawOutputStream", open_output)
    client = SimpleNamespace(connect=AsyncMock(), start_session=AsyncMock(), send_audio=AsyncMock(),
                             finish_session=AsyncMock(), close=AsyncMock())
    monkeypatch.setattr(ptt, "create_client", lambda cfg: client)
    cfg = AppConfig(Credentials("test", "test"), audio=AudioConfig(output_device=cable.name))
    events = []
    released = asyncio.Event()

    def record():
        open_input.call_args.kwargs["callback"](b"\x01\x00" * 320, 320, None, None)

    def observe(ev):
        events.append(ev.kind)
        if ev.kind == "capture_started":
            input_stream.start.assert_called_once()
            record()

    return SimpleNamespace(cfg=cfg, released=released, client=client, events=events,
                           observe=observe, record=record, open_input=open_input,
                           open_output=open_output, input_stream=input_stream,
                           output_stream=output_stream)


def play_tail(rig, output):
    # The Windows event loop may fire a 10 ms timer before drain() starts.
    # Model the recurring hardware callback, not a one-shot timer. Keep the
    # first non-silent block so the sample and duration assertions remain exact.
    loop = asyncio.get_running_loop()
    callback = rig.open_output.call_args.kwargs['callback']

    def pull():
        if rig.output_stream.close.called:
            return
        callback(output, 480, None, None)
        if not any(output):
            loop.call_later(.02, pull)

    loop.call_soon(pull)


def test_release_during_connection_keeps_first_and_last_frame_and_plays_tail(rig, monkeypatch):
    stats = AudioStats()
    rig.cfg.audio = replace(rig.cfg.audio, stats=stats)
    stopped = asyncio.Event()
    finished = asyncio.Event()
    rig.input_stream.stop.side_effect = stopped.set
    rig.client.finish_session.side_effect = finished.set
    monkeypatch.setattr(ptt.OggOpusDecoder, "drain", lambda self, sr: b"\x03\x00" * 480)
    output = bytearray(480 * 4)

    async def connect():
        for _ in range(4):
            rig.record()
        rig.released.set()
        await asyncio.wait_for(stopped.wait(), timeout=1)
        rig.record()  # 模拟停机后的迟到回调，不能上传

    async def responses():
        await finished.wait()
        yield TranslationEvent(kind="target_text", text="hi")
        yield TranslationEvent(kind="audio", audio=b"ogg")
        yield TranslationEvent(kind="session_finished")  # 末句没有 sentence_end

    def observe(ev):
        rig.observe(ev)
        if ev.kind == "session_finished":
            # 短于 jitter 阈值的 10ms 尾音也必须送入双声道后再返回。
            play_tail(rig, output)

    rig.client.connect.side_effect = connect
    rig.client.iter_events = responses
    assert asyncio.run(ptt.run_press(rig.cfg, rig.released, observe)) == pytest.approx((0.1, 0.01))
    assert rig.events == ["capture_started", "session_started", "target_text", "session_finished"]
    assert [len(c.args[0]) for c in rig.client.send_audio.await_args_list] == [2560, 640]
    assert rig.open_output.call_args.kwargs["channels"] == 2
    assert output == b"\x03\x00\x03\x00" * 480
    assert stats.sent == 3200 and stats.received == 3
    assert stats.first_audio_ms is not None and stats.decoded_seconds == pytest.approx(.01)
    assert stats.recorded_seconds == pytest.approx(.1)
    assert stats.peak_input > 0 and stats.peak_output > 0
    rig.client.finish_session.assert_awaited_once()
    rig.client.close.assert_awaited_once()
    rig.output_stream.close.assert_called_once()


def test_release_without_frames_skips_connection(rig):
    assert asyncio.run(ptt.run_press(rig.cfg, rig.released, lambda ev: rig.released.set())) == (0, 0)
    rig.client.connect.assert_not_awaited()
    rig.input_stream.close.assert_called_once()


def test_qwen_ptt_skips_doubao_pool_and_plays_24k_pcm(rig):
    rig.cfg.credentials = Credentials(provider='qwen', api_key='fake', workspace='ws-demo')
    rig.client.start_session.side_effect = rig.released.set
    finished = asyncio.Event()
    rig.client.finish_session.side_effect = finished.set
    output = bytearray(480 * 4)

    async def responses():
        await finished.wait()
        yield TranslationEvent('audio', audio=b'\x40\x10' * 240)
        play_tail(rig, output)
        yield TranslationEvent('session_finished')

    rig.client.iter_events = responses
    pool = Mock()
    durations = asyncio.run(ptt.run_press(rig.cfg, rig.released, rig.observe, warm=pool))
    assert durations == pytest.approx((.02, .01)) and any(output)
    pool.start.assert_not_called()
    pool.keep.assert_not_called()
    rig.client.close.assert_awaited_once()


def test_release_during_device_startup_does_not_open_mic(rig):
    def release():
        asyncio.get_running_loop().call_soon_threadsafe(rig.released.set)

    rig.output_stream.start.side_effect = release
    assert asyncio.run(ptt.run_press(rig.cfg, rig.released, rig.observe)) == (0, 0)
    assert not rig.events
    rig.open_input.assert_not_called()
    rig.output_stream.close.assert_called_once()
    rig.client.connect.assert_not_awaited()


def test_default_input_blackhole_rejected_before_opening(rig, monkeypatch):
    monkeypatch.setattr(ptt.sd, "query_devices", lambda **kw: {"index": 1})
    with pytest.raises(RuntimeError, match="回环"):
        asyncio.run(ptt.run_press(rig.cfg, rig.released, rig.observe))
    rig.open_input.assert_not_called()
    rig.client.connect.assert_not_awaited()


def test_windows_cable_handles_default_output_and_rejects_loopback(monkeypatch):
    mic = DeviceInfo(0, 'Microphone', 1, 0, 44100, 'MME')
    cable = DeviceInfo(1, 'CABLE Input (VB-Audio Virtual Cable)', 0, 2, 48000, 'Windows WASAPI')
    loop = DeviceInfo(2, 'CABLE Output (VB-Audio Virtual Cable)', 2, 0, 48000, 'MME')
    speakers = DeviceInfo(3, 'Speakers', 0, 2, 48000, 'Windows WASAPI')
    monkeypatch.setattr('doppelvoice.audio.devices.list_devices', lambda: [mic, cable, loop, speakers])
    assert ptt._devices(AudioConfig(input_device=mic.name, output_device='CABLE Input')) == (mic, cable)
    with pytest.raises(RuntimeError, match='回环'):
        ptt._devices(AudioConfig(input_device=loop.name, output_device=cable.name))
    with pytest.raises(RuntimeError, match='虚拟输出'):
        ptt._devices(AudioConfig(input_device=mic.name, output_device=speakers.name))


def test_remote_error_stops_capture_without_retry(rig):
    async def responses():
        yield TranslationEvent(kind="error", status_code=123, message="rejected")

    rig.client.iter_events = responses
    with pytest.raises(RuntimeError, match="123"):
        asyncio.run(ptt.run_press(rig.cfg, rig.released, rig.observe))
    rig.client.connect.assert_awaited_once()
    rig.input_stream.close.assert_called_once()
    rig.client.close.assert_awaited_once()


def test_missing_terminal_event_times_out_and_cleans_up(rig):
    async def responses():
        await asyncio.Event().wait()
        yield TranslationEvent(kind="session_finished")

    rig.cfg.network = replace(rig.cfg.network, tail_idle_s=.015)
    rig.client.start_session.side_effect = rig.released.set
    rig.client.iter_events = responses
    with pytest.raises(TimeoutError, match='等待翻译结果超时'):
        asyncio.run(ptt.run_press(rig.cfg, rig.released, rig.observe))
    rig.client.finish_session.assert_awaited_once()
    rig.client.close.assert_awaited_once()
    rig.output_stream.close.assert_called_once()


def test_slow_transcript_progress_extends_wait_without_resending(rig):
    rig.cfg.credentials = Credentials(provider='qwen', api_key='fake', workspace='demo')
    rig.cfg.network = replace(rig.cfg.network, tail_idle_s=.1, tail_limit_s=1)
    rig.client.start_session.side_effect = rig.released.set
    finished = asyncio.Event()
    rig.client.finish_session.side_effect = finished.set

    async def responses():
        await finished.wait()
        for i in range(5):
            await asyncio.sleep(.03)
            yield TranslationEvent('target_text', text=str(i))
        yield TranslationEvent('session_finished')

    rig.client.iter_events = responses
    asyncio.run(ptt.run_press(rig.cfg, rig.released, rig.observe))
    assert rig.events.count('target_text') == 5
    rig.client.connect.assert_awaited_once()
    rig.client.send_audio.assert_awaited_once()


def test_no_second_attempt_after_upload_failure(rig):
    rig.client.start_session.side_effect = rig.released.set
    rig.client.send_audio.side_effect = ConnectionResetError()

    async def responses():
        await asyncio.Event().wait()
        yield TranslationEvent('session_finished')

    rig.client.iter_events = responses
    with pytest.raises(ConnectionError, match='发送中断'):
        asyncio.run(ptt.run_press(rig.cfg, rig.released, rig.observe))
    rig.client.send_audio.assert_awaited_once()
    rig.client.connect.assert_awaited_once()
    rig.client.close.assert_awaited_once()
