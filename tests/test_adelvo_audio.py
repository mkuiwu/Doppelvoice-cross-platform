"""Offline tests for bundled Adelvo packages, dual 2ch routing and monitoring."""
from __future__ import annotations

import asyncio
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from doppelvoice.audio import adelvo_drivers as drv
from doppelvoice.audio import line_capture
from doppelvoice.audio.devices import DeviceInfo
from doppelvoice.audio.routing import is_local_output, is_virtual_device
from doppelvoice.config import AppConfig, AudioConfig, Credentials
from doppelvoice.gui.meeting_options import MeetingOptions
from doppelvoice.gui.meeting_session import MeetingSession
from doppelvoice.gui.usage_history import UsageLedger

SYSTEM = DeviceInfo(10, 'MixDesk X System', 2, 2, 48000, 'Core Audio')
WEBRTC = DeviceInfo(11, 'MixDesk X WebRTC', 2, 2, 48000, 'Core Audio')
PHONES = DeviceInfo(12, '外置耳机', 0, 2, 48000, 'Core Audio')
MIC = DeviceInfo(13, 'MacBook Pro 麦克风', 1, 0, 48000, 'Core Audio')


def qwen_cfg():
    return AppConfig(Credentials(provider='qwen', api_key='fake', workspace='demo'),
                     audio=AudioConfig(output_device=drv.SPEECH_OUTPUT))


def test_bundled_official_packages_match_pinned_digests_and_corresponding_source():
    for kind in ('install', 'uninstall'):
        target = drv.verify_package(kind, check_apple=False)
        assert target.is_file() and drv.sha256_file(target) == drv._PACKAGES[kind][1]
    root = target.parent
    assert (root / 'LICENSE-GPL-3.0.txt').read_text().startswith('                    GNU GENERAL PUBLIC LICENSE')
    assert (root / 'source/adelvo/build_installer.sh').is_file()
    assert (root / 'source/BlackHole/BlackHole/BlackHole.c').is_file()
    assert (root / 'source/BlackHole/LICENSE').is_file()
    assert (root / 'source/BlackHole/VERSION').read_text().strip() == '0.7.1'


def test_verify_package_rejects_tampering_before_apple_check(tmp_path, monkeypatch):
    pkg = tmp_path / drv.INSTALL_NAME
    pkg.write_bytes(b'not the official package')
    checked = Mock()
    monkeypatch.setattr(drv, 'verify_signature', checked)
    with pytest.raises(RuntimeError, match='完整性校验失败'):
        drv.verify_package('install', pkg)
    checked.assert_not_called()
    with pytest.raises(RuntimeError, match='缺少音频组件'):
        drv.verify_package('install', tmp_path / 'missing.pkg', check_apple=False)


def test_apple_signature_check_requires_team_id_and_notarization(monkeypatch, tmp_path):
    monkeypatch.setattr(drv, 'sys', SimpleNamespace(platform='darwin'))
    pkg = tmp_path / drv.INSTALL_NAME
    pkg.write_bytes(b'archive')
    monkeypatch.setattr(drv, 'sha256_file', lambda p: drv.INSTALL_SHA256)
    runs = [
        SimpleNamespace(returncode=0, stdout='Developer ID Installer: Mathias Schneider (G539CDL493)\n'
                                         'Notarization: trusted by the Apple notary service'),
        SimpleNamespace(returncode=0, stdout='', stderr=''),
    ]
    monkeypatch.setattr(drv.subprocess, 'run', lambda *a, **k: runs.pop(0))
    assert drv.verify_package('install', pkg).name == drv.INSTALL_NAME

    bad_runs = [
        SimpleNamespace(returncode=0, stdout='Developer ID Installer: Someone Else (ABCDE12345)\n'
                                            'Notarization: trusted by the Apple notary service'),
        SimpleNamespace(returncode=0, stdout='', stderr=''),
    ]
    monkeypatch.setattr(drv.subprocess, 'run', lambda *a, **k: bad_runs.pop(0))
    with pytest.raises(RuntimeError, match='Developer ID 签名或公证'):
        drv.verify_package('install', pkg)


def test_installed_bundle_verification_checks_team_id(monkeypatch, tmp_path):
    (tmp_path / drv.SPEECH_DRIVER_BUNDLE).mkdir()
    monkeypatch.setattr(drv, 'HAL_DIR', tmp_path)
    monkeypatch.setattr(sys, 'platform', 'darwin')
    runs = [SimpleNamespace(returncode=0, stderr=''),
            SimpleNamespace(returncode=0, stderr=f'TeamIdentifier={drv.TEAM_ID}\n')]
    monkeypatch.setattr(drv.subprocess, 'run', lambda *a, **k: runs.pop(0))
    assert drv.verify_installed_bundle(drv.SPEECH_DRIVER_BUNDLE)

    runs = [SimpleNamespace(returncode=0, stderr=''),
            SimpleNamespace(returncode=0, stderr='TeamIdentifier=OTHER99999\n')]
    monkeypatch.setattr(drv.subprocess, 'run', lambda *a, **k: runs.pop(0))
    assert not drv.verify_installed_bundle(drv.SPEECH_DRIVER_BUNDLE)


def test_open_official_installer_never_uses_sudo_and_opens_installer_app(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'darwin')
    fake_pkg = Path('/tmp/adelvo-official.pkg')
    monkeypatch.setattr(drv, 'verify_package', Mock(return_value=fake_pkg))
    popen = Mock()
    monkeypatch.setattr(drv.subprocess, 'Popen', popen)
    assert drv.open_official_installer('install') == fake_pkg
    args = popen.call_args.args[0]
    assert args[:3] == ['/usr/bin/open', '-a', 'Installer'] and 'sudo' not in args


def test_device_status_recognizes_two_independent_stereo_buses():
    status = drv.device_status([SYSTEM, WEBRTC, MIC])
    assert status.ready and status.speech_ready and status.meeting_ready
    assert '已就绪' in status.summary

    partial = drv.device_status([SYSTEM, MIC])
    assert not partial.ready and partial.meeting_ready and not partial.speech_ready

    unloaded = drv.device_status([])
    assert not unloaded.ready

    assert is_virtual_device(SYSTEM.name) and is_virtual_device(WEBRTC.name)
    assert not is_local_output(SYSTEM.name) and not is_local_output(WEBRTC.name)
    assert is_local_output(PHONES.name) and not is_virtual_device(MIC.name)


def test_meeting_options_enforce_virtual_input_local_monitor_and_no_loop():
    base = qwen_cfg()
    opts = MeetingOptions(source_kind='device', input_device=drv.MEETING_INPUT, monitor_device=PHONES.name)
    cfg = opts.config(base, base.credentials)
    assert cfg.audio.input_device == drv.MEETING_INPUT and cfg.audio.output_device is None
    assert cfg.translation.mode == 's2t'

    # Never fall back to a physical microphone in virtual-line mode.
    with pytest.raises(ValueError, match='虚拟音频设备'):
        MeetingOptions(source_kind='device', input_device=MIC.name).validate()
    with pytest.raises(ValueError, match='原声监听只能输出到实体'):
        replace(opts, monitor_device=drv.SPEECH_OUTPUT).validate()

    # Speaking into and listening on the same virtual line creates a feedback loop.
    same = replace(base, audio=replace(base.audio, output_device=drv.MEETING_INPUT))
    with pytest.raises(ValueError, match='回环'):
        opts.config(same, base.credentials)


class FakeInStream:
    def __init__(self, kwargs, payload, stop_event):
        self.kwargs, self.payload, self.stop_event = kwargs, payload, stop_event
        self.active = False
        self._thread = None
        self.stopped_local = threading.Event()

    def __enter__(self):
        self.active = True

        def feed():
            frames = len(self.payload) // (2 * self.kwargs['channels'])
            for _ in range(500):
                if self.stop_event.is_set() or self.stopped_local.is_set():
                    break
                self.kwargs['callback'](self.payload, frames, None, None)
                time.sleep(0.002)

        self._thread = threading.Thread(target=feed, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.active = False
        self.stopped_local.set()
        if self._thread is not None:
            self._thread.join(timeout=1)


def test_line_capture_mixes_stereo_for_asr_and_keeps_stereo_on_headphones(monkeypatch):
    sr = 48000
    left = np.full((sr // 10,), 12000, dtype=np.int16)      # 100ms stereo test pattern
    right = np.full((sr // 10,), -4000, dtype=np.int16)
    stereo = np.empty((left.size, 2), dtype=np.int16)
    stereo[:, 0], stereo[:, 1] = left, right
    payload = stereo.tobytes()

    written = []
    stop = threading.Event()

    def find(name, need_input=False, need_output=False):
        return {'MixDesk X System': SYSTEM, '外置耳机': PHONES}.get(name)

    monkeypatch.setattr(line_capture, 'find_device', find)
    monkeypatch.setattr(line_capture.sd, 'RawInputStream',
                        lambda **kw: FakeInStream(kw, payload, stop))

    class MonitorStream:
        def __init__(self, **kw):
            self.kwargs = kw
            self.data = []

        def __enter__(self):
            written.append(self)
            return self

        def __exit__(self, *a):
            pass

        def write(self, b):
            self.data.append(b)

    monkeypatch.setattr(line_capture.sd, 'RawOutputStream', MonitorStream)
    received = []

    def on_pcm(pcm):
        received.append(pcm)
        if sum(len(x) for x in received) >= 16000 * 2 * 0.05 and written and sum(map(len, written[0].data)) > 10000:
            stop.set()

    result = line_capture.run_line(SYSTEM.name, on_pcm, stop, monitor_name=PHONES.name)
    assert result.peak > 0.1 and not result.monitor_error
    pcm = b''.join(received)
    samples = np.frombuffer(pcm, dtype=np.int16)
    # Mono mixdown of +12000 and -4000 is about +4000 at 16 kHz.
    assert abs(int(np.median(samples)) - 4000) < 120
    # Headphones receive L/R separately, not a collapsed mono copy.
    out = np.frombuffer(b''.join(written[0].data), dtype=np.int16).reshape(-1, 2)
    assert abs(int(np.median(out[:, 0])) - 12000) < 100 and abs(int(np.median(out[:, 1])) + 4000) < 100


def test_monitor_failure_does_not_stop_caption_audio(monkeypatch):
    payload = (np.ones((480,), dtype=np.int16) * 9000).tobytes()
    stop = threading.Event()
    errors = []
    monkeypatch.setattr(line_capture, 'find_device',
                        lambda name, **kw: SYSTEM if name == SYSTEM.name else PHONES)
    monkeypatch.setattr(line_capture.sd, 'RawInputStream',
                        lambda **kw: FakeInStream(kw, payload, stop))

    class BrokenOut:
        def __init__(self, **kw):
            pass

        def __enter__(self):
            raise RuntimeError('headphones gone')

        def __exit__(self, *a):
            pass

    monkeypatch.setattr(line_capture.sd, 'RawOutputStream', BrokenOut)
    got = []

    def on_pcm(b):
        got.append(b)
        if len(b''.join(got)) > 3200 and errors:
            stop.set()

    result = line_capture.run_line(SYSTEM.name, on_pcm, stop, monitor_name=PHONES.name,
                                  on_monitor_error=errors.append)
    assert got and errors and '字幕仍在继续' in errors[0]
    assert '原声监听输出已中断' in result.monitor_error


def test_line_capture_never_falls_back_to_physical_microphone(monkeypatch):
    monkeypatch.setattr(line_capture, 'find_device', lambda name, **kw: None)
    with pytest.raises(RuntimeError, match='找不到会议音频输入设备'):
        line_capture.run_line('不存在的虚拟声卡', Mock(), threading.Event())


class FakeClient:
    def __init__(self):
        self.finished = asyncio.Event()
        self.sent = 0
        self.closed = False

    async def connect(self):
        pass

    async def start_session(self):
        pass

    async def send_audio(self, pcm):
        self.sent += len(pcm)

    async def finish_session(self):
        self.finished.set()

    async def close(self):
        self.closed = True

    async def iter_events(self):
        from doppelvoice.engine.base import TranslationEvent
        await self.finished.wait()
        yield TranslationEvent('target_text', text='meeting caption', is_definite=True)
        yield TranslationEvent('session_finished')


def test_meeting_session_device_mode_test_summary_and_monitor_error(tmp_path, monkeypatch):
    from doppelvoice.audio import line_capture as lc

    async def fake_capture(name, on_pcm, stopped, *, monitor_name='', on_monitor_error=None):
        assert name == drv.MEETING_INPUT and monitor_name == PHONES.name
        if on_monitor_error:
            on_monitor_error('耳机已断开，字幕继续')
        pcm = (np.ones(320, dtype=np.int16) * 10000).tobytes()
        for _ in range(40):
            on_pcm(pcm)
            await asyncio.sleep(0.002)

    monkeypatch.setattr(lc, 'capture_line', fake_capture)
    session = MeetingSession(UsageLedger(tmp_path / 'usage.json'))
    session.start(drv.MEETING_INPUT, None, source_kind='device', monitor_device=PHONES.name)
    deadline = time.monotonic() + 3
    while session.mode != 'idle' and time.monotonic() < deadline:
        session.poll()
        time.sleep(0.02)
    session.poll()
    assert session.mode == 'idle' and '已检测到会议声音' in session.message
    assert '耳机已断开' in session.monitor_error
    assert list(tmp_path.glob('*.json')) == []  # Local level tests never write billing records.


def test_meeting_session_device_mode_network_pipeline_records_input(tmp_path, monkeypatch):
    from doppelvoice.audio import line_capture as lc

    clients = []
    seen_monitor = []

    async def fake_capture(name, on_pcm, stopped, *, monitor_name='', on_monitor_error=None):
        seen_monitor.append(monitor_name)
        pcm = (np.ones(320, dtype=np.int16) * 10000).tobytes()
        for _ in range(20):
            on_pcm(pcm)
            await asyncio.sleep(0.002)
        while not stopped.is_set():
            await asyncio.sleep(0.01)

    monkeypatch.setattr(lc, 'capture_line', fake_capture)
    import doppelvoice.gui.meeting_session as ms
    monkeypatch.setattr(ms, 'create_client', lambda cfg: clients.append(FakeClient()) or clients[-1])
    monkeypatch.setattr('doppelvoice.audio.adelvo_drivers.device_status',
                        lambda: drv.DriverStatus(True, True, True, True))

    ledger = UsageLedger(tmp_path / 'usage.json')
    session = MeetingSession(ledger)
    session.start(drv.MEETING_INPUT, qwen_cfg(), source_kind='device', monitor_device=PHONES.name)
    deadline = time.monotonic() + 3
    while (not clients or clients[0].sent < 3200) and time.monotonic() < deadline:
        time.sleep(0.01)
    session.stop()
    assert session._future is not None
    session._future.result(timeout=3)
    session.poll()
    assert session.mode == 'idle' and not session.error
    assert seen_monitor == [PHONES.name] and clients[0].closed
    row, = ledger.records()
    assert row.mode == 'captions' and row.input_device == drv.MEETING_INPUT and row.status == 'success'


@pytest.mark.skipif(sys.platform != 'darwin', reason='AppKit only')
def test_meeting_preferences_device_mode_controls_and_install(monkeypatch):
    import AppKit as A
    from doppelvoice.gui.mac_preferences import MacPreferences

    A.NSApplication.sharedApplication()
    monkeypatch.setattr('doppelvoice.gui.mac_preferences.list_unique_devices',
                        Mock(return_value=[SimpleNamespace(name='BlackHole 2ch')]))
    cfg = AppConfig(credentials=Credentials(provider='qwen'))
    speech = dict(provider='qwen', profiles={'qwen': cfg.credentials}, audio=cfg.audio, translation=cfg.translation,
                  warm=False, hotkeys=True, show_source=True, dump_audio_to_disk=False, log_subtitle_text=False,
                  font_size=21)
    session = SimpleNamespace(mode='idle', level=0, message='待机', error='', monitor_error='')
    owner = SimpleNamespace(
        meeting_options=MeetingOptions(source_kind='device'), meeting=session,
        meeting_apps=Mock(return_value=[('Zoom', 'us.zoom.xos')]),
        test_meeting=Mock(), cancel_meeting_test=Mock(), preview_captions=Mock(), end_caption_preview=Mock(),
        caption_style=lambda: dict(bilingual=True, size=24, source_size=16, opacity=.78, delay=6, time_mode='clock'),
        save_meeting=Mock(), preferences=Mock(return_value=speech), save_preferences=Mock(),
        key_status_for=Mock(return_value='未配置'), meeting_profile=Mock(return_value=None),
        credential_error='', reset_credentials=Mock(return_value=True),
        monitor_outputs=Mock(return_value=[PHONES.name, 'MacBook Pro 扬声器']),
        meeting_line_devices=Mock(return_value=[SYSTEM.name, WEBRTC.name, 'BlackHole 2ch']),
        driver_status=Mock(return_value=drv.DriverStatus(True, True, True, True)),
        install_drivers=Mock(return_value='已打开官方安装器'), uninstall_drivers=Mock(return_value='已取消卸载'))
    p = MacPreferences.alloc().init()
    p.build(owner)
    p.load_draft('meeting')
    try:
        m = p.meeting_page
        assert not p.window.isVisible() and not m.device.isHidden() and m.app.isHidden()
        assert m.monitor.isEnabled() and p._value(m.monitor) == PHONES.name
        assert '就绪' in m.driver_status_label.stringValue()
        assert m.test.isEnabled()  # MixDesk X System is available

        m.install_btn.performClick_(None)
        owner.install_drivers.assert_called_once()

        choose(m.source_kind, 1)
        assert m.device.isHidden() and not m.app.isHidden() and m.monitor.isHidden()
        choose(m.app, 1)
        m.test.performClick_(None)
        owner.test_meeting.assert_called_once_with('us.zoom.xos')

        choose(m.source_kind, 0)
        choose(m.device, 1)
        p.save_(None)
        args = owner.save_meeting.call_args.args
        assert args[0].source_kind == 'device' and args[0].input_device == WEBRTC.name
        assert args[0].monitor_device == PHONES.name
    finally:
        p.window.close()


def choose(control, index):
    if hasattr(control, 'setSelectedSegment_'):
        control.setSelectedSegment_(index)
    else:
        control.selectItemAtIndex_(index)
    assert control.sendAction_to_(control.action(), control.target())
