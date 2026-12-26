"""Fake PortAudio and CoreAudio: no physical device, user data or provider access."""
import threading
from dataclasses import replace
from unittest.mock import Mock

import pytest

from doppelvoice.audio import line_capture as lc, mac_devices as ca
from doppelvoice.audio.devices import DeviceInfo
from doppelvoice.gui import meeting_session as ms


LINE = DeviceInfo(3, 'MixDesk X System', 2, 2, 48000, 'Core Audio')
PHONES = DeviceInfo(8, 'EDIFIER W280NB Pro', 0, 2, 44100, 'Core Audio')


@pytest.fixture
def session(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError('Unexpected network or capture call')

    monkeypatch.setattr(ms, 'create_client', unexpected)
    monkeypatch.setattr(ms, 'open_session', unexpected)
    monkeypatch.setattr(ms, 'upload', unexpected)
    monkeypatch.setattr(ms.MeetingSession, '_capture', unexpected)
    monkeypatch.setattr(lc.sd, 'RawInputStream', unexpected)
    monkeypatch.setattr(lc.sd, 'RawOutputStream', unexpected)
    monkeypatch.setattr(lc, 'list_devices', lambda: [LINE, PHONES])
    monkeypatch.setattr(ca, '_ca', Mock())

    def read(system, selector, result):
        result[0], result[1] = 3, 8
        return 8

    monkeypatch.setattr(ca, '_read', read)
    monkeypatch.setattr(ca, '_name', lambda i: LINE.name if i == 3 else PHONES.name)
    monkeypatch.setattr(ca, '_number', lambda i, key: ca._code(b'virt' if i == 3 else b'blue'))
    monkeypatch.setattr(ca, '_headphones', lambda _: True)
    obj = ms.MeetingSession(Mock())
    try:
        yield obj
    finally:
        obj.close()
        obj.ledger.record.assert_not_called()
        assert obj._client is None and obj._audio.empty() and obj._events.empty()


def test_monitor_is_continuous_exclusive_and_offline(session, monkeypatch):
    started = threading.Event()
    ended = threading.Event()

    def monitor(name, headphones, stop, on_level):
        assert name == LINE.name and headphones == PHONES.name
        on_level(.25, 12)
        started.set()
        assert stop.wait(2)
        ended.set()

    monkeypatch.setattr(lc, 'run_monitor', monitor)
    monkeypatch.setattr(ms, '_TEST_SECONDS', 0)
    session.start_monitor(LINE.name, PHONES.name)
    assert started.wait(1)
    session.start('ignored', Mock())
    session.start('ignored', None)
    with pytest.raises(ValueError):
        session.start_monitor(LINE.name, PHONES.name)
    assert session.mode == 'monitor' and session.level == .5 and session.seconds == 12
    assert session._cfg is None and not session._accept_audio
    session.stop()
    session.stop()
    session._future.result(timeout=2)
    session.poll()
    assert ended.is_set() and session.mode == 'idle' and not session.error


@pytest.mark.parametrize('source,target', [
    ('MacBook Pro 麦克风', PHONES.name), ('', PHONES.name), (LINE.name, 'off'),
    (LINE.name, '跟随系统默认输出'), (LINE.name, 'MixDesk X WebRTC'), (LINE.name, ''),
])
def test_no_alias_no_mic_no_loop(session, source, target):
    with pytest.raises(ValueError):
        session.start_monitor(source, target)
    assert session.mode == 'idle' and session._thread is None


@pytest.mark.parametrize('bad', ['input', 'output', 'ambiguous', 'speaker', 'physical'])
def test_devices_fail_closed(session, monkeypatch, bad):
    devices = [LINE, PHONES]
    if bad == 'speaker':
        monkeypatch.setattr(ca, '_headphones', lambda _: False)
    elif bad == 'physical':
        monkeypatch.setattr(ca, '_number', lambda *_: ca._code(b'bltn'))
    elif bad == 'ambiguous':
        devices.append(replace(PHONES, index=9))
    else:
        i = int(bad == 'output')
        devices[i] = replace(devices[i], name=devices[i].name + ' alias')
    monkeypatch.setattr(lc, 'list_devices', lambda: devices)
    session.start_monitor(LINE.name, PHONES.name)
    session._future.result(timeout=2)
    session.poll()
    assert session.mode == 'idle' and ('虚拟输入' if bad == 'physical' else '耳机') in session.error


@pytest.mark.parametrize('exit_kind', ['close', 'input', 'output', 'output_open'])
def test_monitor_routes_stereo_and_releases_both_devices(session, monkeypatch, exit_kind):
    streams = {}
    received = threading.Event()
    original = session._monitor_level

    def level(rms, duration):
        original(rms, duration)
        received.set()

    monkeypatch.setattr(session, '_monitor_level', level)

    class Stream:
        def __init__(self, *, device, channels, blocksize, callback, **kw):
            self.device, self.active, self.callback = device, True, callback
            assert channels == 2
            assert blocksize == (960 if device == LINE.index else 882)

        def __enter__(self):
            if exit_kind == 'output_open':
                raise lc.sd.PortAudioError('unavailable')
            streams[self.device] = self
            if self.device == LINE.index:
                self.callback(b'\x00\x40\x00\xc0' * 960, 960, None, None)
            return self

        def __exit__(self, *args):
            self.closed = True
            self.active = False

    monkeypatch.setattr(lc.sd, 'RawInputStream', Stream)
    monkeypatch.setattr(lc.sd, 'RawOutputStream', Stream)
    session.start_monitor(LINE.name, PHONES.name)
    if exit_kind == 'output_open':
        session._future.result(timeout=2)
        session.poll()
        assert not streams and session.error and session.mode == 'idle'
        return
    assert received.wait(1)
    assert session.seconds == pytest.approx(.02)
    data = bytearray(882 * 4)
    streams[PHONES.index].callback(data, 882, None, None)
    assert int.from_bytes(data[400:402], 'little', signed=True) > 0
    assert int.from_bytes(data[402:404], 'little', signed=True) < 0
    streams[PHONES.index].callback(data, 882, None, None)
    assert not any(data)  # do not replay the last frame on starvation
    if exit_kind == 'close':
        session.close()
        assert not session._thread.is_alive()
    else:
        streams[LINE.index if exit_kind == 'input' else PHONES.index].active = False
        session._future.result(timeout=2)
        session.poll()
        assert session.error and session.mode == 'idle'
    assert all(s.closed for s in streams.values())
