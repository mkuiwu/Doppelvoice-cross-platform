"""只用模拟设备和静音帧检查分流，不打开麦克风或连接网络。"""
import asyncio
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import Mock

import pytest

from doppelvoice.audio import devices, routing
from doppelvoice.audio.devices import DeviceInfo
from doppelvoice.audio.playback import RoutedPlayback
from doppelvoice.config import AppConfig, AudioConfig, Credentials
from doppelvoice.gui import mac_session
from doppelvoice.pipeline import ptt, raw


MIC = DeviceInfo(0, 'Mic', 1, 0, 48000, 'Core Audio')
CABLE = DeviceInfo(1, 'BlackHole 2ch', 2, 2, 48000, 'Core Audio')
PHONES = DeviceInfo(2, '外置耳机', 0, 2, 44100, 'Core Audio')
LOCAL = AudioConfig(output_mode='local', monitor_device=PHONES.name,
                    output_device=None, input_device=MIC.name)


@pytest.fixture(autouse=True)
def outputs(monkeypatch):
    monkeypatch.setattr(devices, 'list_devices', lambda: [MIC, PHONES])
    monkeypatch.setattr(routing, 'list_devices', lambda: [MIC, PHONES])


def test_local_never_falls_back_to_virtual_or_default(monkeypatch):
    assert ptt._devices(LOCAL) == (MIC, PHONES)
    assert routing.preferred_monitor(['Speakers', CABLE.name, PHONES.name]) == PHONES.name
    assert routing.preferred_monitor(['Speakers', CABLE.name]) is None
    for name in (None, 'CABLE Input', 'BlackHole 2ch', 'miaowaOutput 2ch', '耳机'):
        with pytest.raises(RuntimeError):
            ptt._devices(replace(LOCAL, monitor_device=name))
    monkeypatch.setattr(routing, 'list_devices', lambda: [CABLE])
    with pytest.raises(RuntimeError):
        ptt._devices(LOCAL)
    with pytest.raises(RuntimeError):
        routing.output_targets(LOCAL, CABLE)


@pytest.mark.parametrize('mode,expected', [('local', [2]), ('both', [1, 2]), ('meeting', [1])])
def test_translation_output_and_tail(monkeypatch, mode, expected):
    streams = {}

    def open_output(**kwargs):
        streams[kwargs['device']] = (kwargs, Mock())
        return streams[kwargs['device']][1]

    monkeypatch.setattr(raw.sd, 'RawOutputStream', open_output)
    player = RoutedPlayback(replace(LOCAL, output_mode=mode))
    player.start(PHONES if mode == 'local' else CABLE)
    try:
        assert list(streams) == expected
        player.push_pcm_at_device_rate(bytes(player.device_sample_rate // 10 * 2))
        assert player.buffer_depth_ms() == 100

        async def drain():
            draining = asyncio.create_task(player.drain())
            for _ in range(2):
                await asyncio.sleep(0)
            for params, _ in streams.values():
                frames = params['samplerate'] // 10
                params['callback'](bytearray(frames * 4), frames, None, None)
            await asyncio.wait_for(draining, timeout=1)

        asyncio.run(drain())
    finally:
        player.stop()
    for _, stream in streams.values():
        stream.close.assert_called_once()


@pytest.mark.parametrize('mode,expected', [('local', [2]), ('both', [1, 2])])
def test_raw_dispatch_single_capture(monkeypatch, mode, expected):
    import threading
    release = threading.Event()
    writes = {}

    @contextmanager
    def capture(**kwargs):
        kwargs['callback'](bytes(960 * 2), 960, None, None)
        yield

    @contextmanager
    def output(**kwargs):
        def write(data):
            writes[kwargs['device']] = len(data)
            release.set()
        yield Mock(write=write)

    monkeypatch.setattr(raw.sd, 'RawInputStream', capture)
    monkeypatch.setattr(raw.sd, 'RawOutputStream', output)
    targets = routing.output_targets(replace(LOCAL, output_mode=mode),
                                     PHONES if mode == 'local' else CABLE)
    assert raw._run_blocking(MIC, targets, release) == 0.02
    assert list(writes) == expected and writes[2] == 882 * 4
    if mode == 'both':
        assert writes[1] == 960 * 4


def test_preview_button_is_always_local(monkeypatch):
    async def local(cfg, released, mic, output):
        assert cfg.audio.output_mode == 'local' and not cfg.credentials.api_key
        assert output == PHONES
        await released.wait()
        return 1.5

    monkeypatch.setattr(mac_session, 'run_raw', local)
    monkeypatch.setattr(mac_session, 'run_press', Mock(side_effect=AssertionError('cloud call')))
    session = mac_session.PressController()
    try:
        session.start(AppConfig(Credentials(api_key='dummy'), audio=replace(LOCAL, output_mode='both')), 'preview')
        session.key(False, False, None)
        assert session.mode == 'preview'
        session.stop()
        session._future.result(timeout=2)
        session.poll()
        assert session.mode == 'idle' and session.cost == 0 and session.raw_seconds == 1.5
    finally:
        session.close()
