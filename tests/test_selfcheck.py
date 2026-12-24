"""自检回归：只向模拟音频流读写测试帧。"""
import asyncio
import threading
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from doppelvoice.audio import selfcheck
from doppelvoice.audio.devices import DeviceInfo
from doppelvoice.audio.diagnostics import AudioStats
from doppelvoice.config import AppConfig, Credentials
from doppelvoice.gui import mac_session


MIC = DeviceInfo(4, 'MacBook Pro麦克风', 1, 0, 44100, 'Core Audio')
OUT = DeviceInfo(2, '外置耳机', 0, 2, 48000, 'Core Audio')


@pytest.fixture
def rig(monkeypatch):
    mic = Mock(read_available=790)
    mic.read.side_effect = lambda count: (b'\x10\x00' * count, False)
    out = Mock(write_available=815)
    capture = Mock(return_value=mic)
    playback = Mock(return_value=out)
    monkeypatch.setattr(selfcheck.sd, 'RawInputStream', capture)
    monkeypatch.setattr(selfcheck.sd, 'RawOutputStream', playback)
    return SimpleNamespace(mic=mic, out=out, capture=capture, playback=playback,
                           stats=Mock(), stopped=threading.Event())


def test_record_native_five_seconds_then_replay_stereo(rig):
    def open_output(**kwargs):
        rig.mic.close.assert_called_once()
        return rig.out

    rig.playback.side_effect = open_output
    asyncio.run(selfcheck.run_selfcheck(MIC, OUT, rig.stopped, rig.stats))
    assert rig.capture.call_args.kwargs['device'] == 4
    assert rig.capture.call_args.kwargs['samplerate'] == 44100
    assert rig.playback.call_args.kwargs['device'] == 2
    assert rig.playback.call_args.kwargs['samplerate'] == 48000
    assert sum(call.args[0] for call in rig.mic.read.call_args_list) == 44100 * 5
    assert sum(len(call.args[0]) for call in rig.stats.record_input.call_args_list) == 44100 * 5 * 2
    data = b''.join(call.args[0] for call in rig.out.write.call_args_list)
    frames = np.frombuffer(data, dtype=np.int16).reshape(48000 * 5, 2)
    assert frames.any() and np.array_equal(frames[:, 0], frames[:, 1])
    assert rig.stats.record_output.call_args_list == rig.out.write.call_args_list
    assert rig.stats.stage == 'replay'
    rig.out.stop.assert_called_once()
    rig.out.close.assert_called_once()


@pytest.mark.parametrize('mic,output', [
    (replace(MIC, name='CABLE Output'), OUT), (MIC, replace(OUT, name='BlackHole 2ch')),
    (MIC, replace(OUT, name='Virtual Audio')), (MIC, replace(OUT, index=-1)),
])
def test_unsafe_route_rejected_before_capture(rig, mic, output):
    with pytest.raises(RuntimeError):
        asyncio.run(selfcheck.run_selfcheck(mic, output, rig.stopped, rig.stats))
    rig.capture.assert_not_called()
    rig.playback.assert_not_called()


def test_stop_during_input_skips_replay(rig):
    rig.stats.record_input.side_effect = lambda *_: rig.stopped.set()
    asyncio.run(selfcheck.run_selfcheck(MIC, OUT, rig.stopped, rig.stats))
    rig.mic.close.assert_called_once()
    rig.playback.assert_not_called()


def test_stop_during_output_closes_without_drain(rig):
    rig.out.write.side_effect = lambda *_: rig.stopped.set()
    asyncio.run(selfcheck.run_selfcheck(MIC, OUT, rig.stopped, rig.stats))
    rig.out.write.assert_called_once()
    rig.out.stop.assert_not_called()
    rig.out.close.assert_called_once()


@pytest.mark.parametrize('stage', ['recording', 'replay'])
def test_stalled_stream_times_out_and_closes(rig, monkeypatch, stage):
    monkeypatch.setattr(selfcheck, '_STALL_SECONDS', .1)
    if stage == 'recording':
        rig.mic.read_available = 0
    else:
        rig.out.write_available = 0
    with pytest.raises(TimeoutError):
        asyncio.run(selfcheck.run_selfcheck(MIC, OUT, rig.stopped, rig.stats))
    assert rig.stats.stage == stage
    rig.mic.close.assert_called_once()
    if stage == 'replay':
        rig.out.close.assert_called_once()


def test_cancel_task_releases_stream_before_return(rig):
    async def check():
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        rig.mic.start.side_effect = lambda: loop.call_soon_threadsafe(started.set)
        rig.mic.read_available = 0
        task = asyncio.create_task(selfcheck.run_selfcheck(MIC, OUT, rig.stopped, rig.stats))
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        rig.mic.close.assert_called_once()
        rig.playback.assert_not_called()

    asyncio.run(check())


def test_signal_and_silence_are_distinct(monkeypatch):
    stats = AudioStats(stage='recording')
    stats.record_input(bytes(48000), 48000)
    assert stats.quiet and stats.input_level == 0
    stats.record_input(b'\x00\x10' * 960, 48000)
    assert not stats.quiet and 0 < stats.input_level < 1
    assert stats.output_level == 0
    stats.record_output(b'\x00\x20' * 960)
    assert stats.output_level > stats.input_level
    monkeypatch.setattr('doppelvoice.audio.diagnostics.time', SimpleNamespace(monotonic=lambda: float('inf')))
    assert stats.input_level == stats.output_level == 0
    stats.stage = 'done'
    assert '输出信号' in stats.summary()


def test_controller_local_only_and_hotkey_lock(rig, monkeypatch):
    def devices(audio):
        assert audio.output_mode == 'local' and audio.output_device is None
        return MIC, OUT

    monkeypatch.setattr(mac_session, '_devices', devices)
    network = Mock(side_effect=AssertionError('Unexpected translation'))
    monkeypatch.setattr(mac_session, 'run_press', network)
    ctrl = mac_session.PressController()
    cfg = AppConfig(credentials=Credentials(api_key='dummy'))
    try:
        ctrl.selfcheck(cfg)
        ctrl.key(True, False, cfg)
        ctrl._future.result(timeout=3)
        ctrl.poll()
        ctrl.key(True, False, cfg)
        assert ctrl.mode == 'idle' and '接近静音' in ctrl.message
        assert ctrl.stats.recorded_seconds == pytest.approx(5.)
        assert ctrl.stats.sent == ctrl.stats.received == ctrl.cost == 0
        network.assert_not_called()
    finally:
        ctrl.close()
