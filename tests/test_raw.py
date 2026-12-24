"""原声直通的离线测试：验证不创建豆包客户端，保留尾帧。"""
import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from doppelvoice.audio.devices import DeviceInfo
from doppelvoice.config import AppConfig, AudioConfig, Credentials
from doppelvoice.pipeline import raw


def test_stereo_resamples_and_duplicates_mono():
    result = raw._stereo(b'\x01\x00\x02\x00', 2, 4)
    assert len(result) == 16


def test_run_raw_returns_without_touching_devices_when_released(monkeypatch):
    released = asyncio.Event()
    released.set()
    cfg = AppConfig(Credentials(api_key=''), audio=AudioConfig(output_device='BlackHole 2ch'))
    mic = SimpleNamespace(default_samplerate=48000, index=1)
    output = SimpleNamespace(default_samplerate=48000, index=2)
    called = False

    def fail(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError('released raw mode must not open PortAudio')

    monkeypatch.setattr(raw, '_run_blocking', fail)
    assert asyncio.run(raw.run_raw(cfg, released, mic, output)) == 0
    assert not called


def test_windows_raw_cable_resamples_mono_and_closes_streams(monkeypatch):
    mic = DeviceInfo(1, 'Microphone', 1, 0, 44100, 'MME')
    output = DeviceInfo(2, 'CABLE Input (VB-Audio Virtual Cable)', 0, 2, 48000, 'Windows WASAPI')
    cfg = AppConfig(Credentials(), audio=AudioConfig(input_device=mic.name, output_device=output.name))
    stream = Mock()
    released = asyncio.Event()

    @contextmanager
    def capture(**kwargs):
        assert kwargs['device'] == mic.index and kwargs['samplerate'] == 44100
        kwargs['callback'](b'\x01\x20' * 882, 882, None, None)
        yield None  # 上下文管理器已自动启动流，不能再次调用 start

    @contextmanager
    def play(**kwargs):
        assert kwargs['device'] == output.index and kwargs['channels'] == 2
        assert kwargs['samplerate'] == 48000
        yield stream

    async def check():
        loop = asyncio.get_running_loop()
        stream.write.side_effect = lambda chunk: loop.call_soon_threadsafe(released.set)
        return await asyncio.wait_for(raw.run_raw(cfg, released, mic, output), timeout=2)

    monkeypatch.setattr(raw.sd, 'RawInputStream', capture)
    monkeypatch.setattr(raw.sd, 'RawOutputStream', play)
    assert asyncio.run(check()) == 0.02
    stream.write.assert_called_once()
    frames = np.frombuffer(stream.write.call_args.args[0], dtype=np.int16).reshape(960, 2)
    assert frames.any() and np.array_equal(frames[:, 0], frames[:, 1])
