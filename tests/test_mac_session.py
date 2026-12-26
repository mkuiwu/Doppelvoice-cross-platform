"""不依赖 AppKit 的 Mac 发言控制测试，全程不打开设备。"""
import asyncio
import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from doppelvoice.config import AppConfig, Credentials
from doppelvoice.engine.doubao import TranslationEvent
from doppelvoice.gui import mac_session as mac


def test_hold_ignores_key_repeat_and_does_not_reopen_after_tail(monkeypatch):
    calls = []

    async def fake(cfg, released, emit):
        calls.append(cfg.audio.output_device)
        await released.wait()
        emit(TranslationEvent(kind='target_text', text='Hello'))
        return 2, 1

    monkeypatch.setattr(mac, 'run_press', fake)
    session = mac.PressController()
    cfg = AppConfig(Credentials(api_key='fake'))
    try:
        session.key(True, False, cfg)
        session.key(True, False, cfg)
        assert session.mode == 'hold'
        session.key(False, False, None)
        session.key(True, False, cfg)
        assert session.mode == 'finishing'
        session._future.result(timeout=2)
        session.poll()
        session.key(True, False, cfg)
        assert session.mode == 'idle' and calls == [cfg.audio.output_device]
        assert session.target == 'Hello' and session.cost == pytest.approx(0.0085)
    finally:
        session.close()


def test_close_while_recording(monkeypatch):
    opened, closed = threading.Event(), threading.Event()

    async def fake(*args):
        try:
            opened.set()
            await asyncio.Event().wait()
        finally:
            closed.set()

    monkeypatch.setattr(mac, 'run_press', fake)
    session = mac.PressController()
    try:
        session.start(AppConfig(Credentials(api_key='fake')), 'manual')
        assert opened.wait(timeout=2)
    finally:
        session.close()
    assert closed.is_set()


def test_right_command_plus_option_stays_local_and_does_not_call_doubao(monkeypatch):
    calls = []

    async def fake_raw(cfg, released, mic, output):
        calls.append((cfg.credentials.api_key, mic, output))
        await released.wait()
        return 1.25

    monkeypatch.setattr(mac, 'run_raw', fake_raw)
    monkeypatch.setattr(mac, '_devices', lambda cfg: ('mic', 'blackhole'))
    session = mac.PressController()
    try:
        session.key(False, True, None)
        assert session.mode == 'raw'
        session.key(False, False, None)
        session._future.result(timeout=2)
        session.poll()
        assert session.mode == 'idle'
        assert session.raw_seconds == 1.25
        assert calls[0][0] == ''
    finally:
        session.close()


def test_tone_only_uses_blackhole(monkeypatch):
    stream = MagicMock()
    monkeypatch.setattr(mac.sd, 'OutputStream', stream)
    monkeypatch.setattr(mac, 'list_devices', lambda: [])
    with pytest.raises(RuntimeError, match='BlackHole'):
        mac.play_test_tone()
    stream.assert_not_called()
    cable = SimpleNamespace(name='BlackHole 2ch', max_output_channels=2, index=123, default_samplerate=48000)
    monkeypatch.setattr(mac, 'list_devices', lambda: [cable])
    mac.play_test_tone()
    assert stream.call_args.kwargs['device'] == 123
    assert stream.return_value.__enter__.return_value.write.call_args.args[0].shape == (48000, 2)


@pytest.mark.skipif(sys.platform != 'darwin', reason='Native Mac event flags')
def test_macos_right_modifier_flags_are_side_specific():
    """Device-dependent bits must distinguish right Option/Command from left keys."""
    from doppelvoice import mac as mac_app

    right_option_only = 0x80000 | 0x40
    right_command_only = 0x100000 | 0x10
    both = right_option_only | right_command_only
    assert mac_app.right_option(right_option_only)
    assert not mac_app.right_command(right_option_only)
    assert mac_app.right_command(right_command_only)
    assert not mac_app.right_option(right_command_only)
    assert mac_app.right_option(both) and mac_app.right_command(both)
