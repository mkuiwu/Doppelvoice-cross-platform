"""用模拟的 PortAudio 回调验证译音的突发缓存、起播和排空。"""
import asyncio
from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest

from doppelvoice.audio import playback, routing
from doppelvoice.audio.devices import DeviceInfo
from doppelvoice.audio.resample import resample_int16
from doppelvoice.config import AudioConfig


CABLE = DeviceInfo(1, 'BlackHole 2ch', 2, 2, 48000, 'Core Audio')
PHONES = DeviceInfo(2, 'Headphones', 0, 2, 48000, 'Core Audio')


@pytest.fixture
def streams(monkeypatch):
    opened = {}

    def open_stream(**kwargs):
        opened[kwargs['device']] = kwargs
        return Mock()

    monkeypatch.setattr(playback.sd, 'RawOutputStream', open_stream)
    monkeypatch.setattr(routing, 'list_devices', lambda: [PHONES])
    return opened


def render(stream, frames=None):
    frames = frames or stream['blocksize']
    out = bytearray(frames * stream['channels'] * 2)
    stream['callback'](memoryview(out), frames, None, None)
    return out


def test_qwen_pcm_burst_reaches_both_outputs_without_loss(streams):
    cfg = AudioConfig(output_mode='both', monitor_device=PHONES.name,
                      output_format='pcm', output_sample_rate=24000)
    player = playback.RoutedPlayback(cfg)
    player.start(CABLE)
    try:
        source = np.arange(241920, dtype=np.int16)
        assert source.nbytes == 483840
        player.push_pcm(source.tobytes())
        assert set(streams) == {CABLE.index, PHONES.index}
        assert [s.buffer_depth_ms() for s in player._sinks] == [10080, 10080]
        expected = resample_int16(source, 24000, 48000).repeat(2).tobytes()
        for stream in streams.values():
            assert b''.join(render(stream) for _ in range(126)) == expected
        asyncio.run(player.drain())
        assert player.buffer_depth_ms() == 0
    finally:
        player.stop()


@pytest.mark.parametrize('fmt', ['pcm', 'ogg_opus'])
def test_warn_once_per_route_and_reject_overflow_without_partial_writes(streams, monkeypatch, fmt):
    phones = replace(PHONES, default_samplerate=44100, max_output_channels=1)
    monkeypatch.setattr(routing, 'list_devices', lambda: [phones])
    warning = Mock()
    monkeypatch.setattr(playback.logger, 'warning', warning)
    clock = Mock(return_value=0.0)
    monkeypatch.setattr(playback, 'monotonic', clock)
    cfg = AudioConfig(output_mode='both', monitor_device=phones.name, output_format=fmt)
    player = playback.RoutedPlayback(cfg)
    player.start(CABLE)
    push = player.push_pcm if fmt == 'pcm' else player.push_pcm_at_device_rate
    try:
        push(b'\x01\x00' * (48000 * 2))
        warning.assert_not_called()
        push(bytes(48000 * 2))  # 恰好 3 秒
        push(bytes(48000 * 2))
        warning.assert_called_once()
        clock.return_value = 5.0
        push(bytes(48000 * 2 * 26))  # 恰好 30 秒，仍可接受
        assert warning.call_count == 2
        for call in warning.call_args_list:
            assert 'backlog' in call.args[0]
            assert all(isinstance(x, (float, int)) or x == fmt for x in call.args[1:])
        render(streams[CABLE.index])  # 虚拟麦有余量，耳机仍满
        before = [bytes(s._buf) for s in player._sinks]
        assert [len(buf) for buf in before] == [48000 * 4 * 30 - 3840 * 4, 44100 * 2 * 30]
        with pytest.raises(RuntimeError, match='译音播放.*30'):
            push(bytes(480 * 2))
        assert [s._buf for s in player._sinks] == before
    finally:
        player.stop()


@pytest.mark.parametrize('settings,start,restart', [
    ({}, 5292, 3528),  # 44.1 kHz × 120 / 80 ms
    ({'jitter_buffer_ms': 121, 'restart_buffer_ms': 81}, 5337, 3573),
])
def test_thresholds_round_up_to_whole_frames(streams, settings, start, restart):
    player = playback.VirtualMicPlayback(AudioConfig(**settings))
    player.start(device=replace(PHONES, default_samplerate=44100))
    stream = streams[PHONES.index]
    try:
        for threshold in (start, restart):
            player.push_pcm_at_device_rate(b'\x01\x00' * (threshold - 1))
            assert not any(render(stream))
            player.push_pcm_at_device_rate(b'\x01\x00')
            assert render(stream, threshold) == b'\x01\x00' * threshold
            assert not any(render(stream))  # 强制下溢
    finally:
        player.stop()


@pytest.mark.parametrize('settings,grace', [({}, 5.0), ({'playback_grace_s': 1.5}, 1.5)])
def test_stalled_output_timeout_counts_remaining_audio_and_grace(streams, monkeypatch, settings, grace):
    player = playback.VirtualMicPlayback(AudioConfig(**settings))
    player.start(device=CABLE)
    try:
        player.push_pcm(bytes(48000 * 2))
        render(streams[CABLE.index], 24000)
        deadline = 0.5 + grace
        clock = Mock(side_effect=[0.0, deadline - 0.001, deadline])
        monkeypatch.setattr(playback, 'monotonic', clock)
        with pytest.raises(TimeoutError, match='译音播放.*超时'):
            asyncio.run(player.drain())
        assert clock.call_count == 3
    finally:
        player.stop()


def test_custom_cap_rejects_single_oversized_block_before_resampling(streams, monkeypatch):
    cfg = AudioConfig(output_sample_rate=24000, playback_warn_s=0.2, playback_limit_s=0.4)
    player = playback.VirtualMicPlayback(cfg)
    player.start(device=CABLE)
    resample = Mock()
    monkeypatch.setattr(playback, '_resample', resample)
    try:
        with pytest.raises(RuntimeError, match='译音播放.*0.4'):
            player.push_pcm(bytes(9601 * 2))
        resample.assert_not_called()
        assert player.buffer_depth_ms() == 0
    finally:
        player.stop()


def test_incomplete_pcm_frame_has_playback_error(streams):
    player = playback.VirtualMicPlayback(AudioConfig(output_format='pcm'))
    player.start(device=CABLE)
    try:
        with pytest.raises(RuntimeError, match='译音播放.*PCM'):
            player.push_pcm(b'\x01')
        assert player.buffer_depth_ms() == 0
    finally:
        player.stop()


def test_failed_second_stream_reports_playback_stage_and_closes_both(monkeypatch):
    first, second = Mock(), Mock()
    failure = OSError('unavailable')
    second.start.side_effect = failure
    monkeypatch.setattr(playback.sd, 'RawOutputStream', Mock(side_effect=[first, second]))
    monkeypatch.setattr(routing, 'list_devices', lambda: [PHONES])
    player = playback.RoutedPlayback(AudioConfig(output_mode='both', monitor_device=PHONES.name))
    with pytest.raises(RuntimeError, match='译音播放.*输出设备') as exc:
        player.start(CABLE)
    assert exc.value.__cause__ is failure
    first.close.assert_called_once()
    second.close.assert_called_once()
