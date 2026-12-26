"""仅用模拟的系统/录制接口和内存中的合成样本，不启动采集或请求权限。"""
import asyncio
import os
import struct
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from doppelvoice.audio import mac_meeting as meeting


def app(bundle, name='Meeting', pid=12345, policy=0):
    return SimpleNamespace(bundleIdentifier=lambda: bundle, localizedName=lambda: name,
                           processIdentifier=lambda: pid, processID=lambda: pid,
                           activationPolicy=lambda: policy, isTerminated=lambda: False)


def test_list_uses_only_workspace_and_excludes_self_and_helpers(monkeypatch):
    apps = [app('com.meet'), app('com.meet'), app('com.other', 'Alpha'), app(None),
            app('self'), app('another', pid=os.getpid()), app('helper', policy=1)]
    kit = MagicMock(NSApplicationActivationPolicyRegular=0)
    kit.NSRunningApplication.currentApplication.return_value = app('self')
    kit.NSWorkspace.sharedWorkspace.return_value.runningApplications.return_value = apps
    monkeypatch.setitem(sys.modules, 'AppKit', kit)
    monkeypatch.setattr(meeting, '_kit', lambda: pytest.fail('不能请求录制权限'))
    assert meeting.running_apps() == [('Alpha', 'com.other'), ('Meeting', 'com.meet')]


@pytest.fixture
def native(monkeypatch):
    target = app('com.meet')
    sc = MagicMock(SCStreamOutputTypeAudio=1)
    content = MagicMock()
    content.displays.return_value = ['display']
    content.applications.return_value = [app('other'), target, app('com.meet', pid=77)]
    request = sc.SCShareableContent.getShareableContentWithCompletionHandler_
    request.side_effect = lambda callback: callback(content, None)
    stream = sc.SCStream.alloc.return_value.initWithFilter_configuration_delegate_.return_value
    stream.addStreamOutput_type_sampleHandlerQueue_error_.return_value = True, None
    stream.startCaptureWithCompletionHandler_.side_effect = lambda callback: callback(None)
    stream.stopCaptureWithCompletionHandler_.side_effect = lambda callback: callback and callback(None)
    output = SimpleNamespace()
    monkeypatch.setattr(meeting, '_kit', lambda: sc)
    monkeypatch.setattr(meeting, '_applications', lambda: [('com.meet', target)])
    monkeypatch.setattr(meeting, '_output_type', lambda: SimpleNamespace(new=lambda: output))
    return SimpleNamespace(sc=sc, target=target, content=content, request=request, stream=stream, output=output)


def test_exact_app_audio_only_and_no_delivery_after_stop(native, monkeypatch):
    received = []
    stopped = asyncio.Event()
    monkeypatch.setattr(meeting, '_read_sample', lambda sample: sample)

    def start(callback):
        callback(None)
        native.output.receive(b'\x01\x02')
        stopped.set()
        native.output.receive(b'\x03\x04')

    native.stream.startCaptureWithCompletionHandler_.side_effect = start
    asyncio.run(meeting.capture('com.meet', received.append, stopped))
    native.output.receive(b'\x05\x06')
    assert received == [b'\x01\x02']
    scope = native.sc.SCContentFilter.alloc.return_value
    scope.initWithDisplay_includingApplications_exceptingWindows_.assert_called_once_with(
        'display', [native.target], [])
    cfg = native.sc.SCStreamConfiguration.new.return_value
    cfg.setCapturesAudio_.assert_called_once_with(True)
    cfg.setExcludesCurrentProcessAudio_.assert_called_once_with(True)
    cfg.setCaptureMicrophone_.assert_called_once_with(False)
    cfg.setSampleRate_.assert_called_once_with(16000)
    cfg.setChannelCount_.assert_called_once_with(1)
    native.stream.addStreamOutput_type_sampleHandlerQueue_error_.assert_called_once_with(native.output, 1, None, None)
    native.stream.removeStreamOutput_type_error_.assert_called_once_with(native.output, 1, None)
    native.stream.stopCaptureWithCompletionHandler_.assert_called_once()


def test_no_fallback_on_unavailable_or_restarted_app(native):
    with pytest.raises(RuntimeError, match='退出'):
        asyncio.run(meeting.capture('missing', None, asyncio.Event()))
    native.request.assert_not_called()
    native.content.applications.return_value = [app('com.meet', pid=77), app('other')]
    with pytest.raises(RuntimeError, match='退出'):
        asyncio.run(meeting.capture('com.meet', None, asyncio.Event()))
    native.sc.SCContentFilter.alloc.assert_not_called()
    native.stream.startCaptureWithCompletionHandler_.assert_not_called()


def test_permission_denied(native):
    native.request.side_effect = lambda cb: cb(None, SimpleNamespace(code=lambda: -3801))
    with pytest.raises(RuntimeError, match='隐私与安全性'):
        asyncio.run(meeting.capture('com.meet', None, asyncio.Event()))
    native.stream.startCaptureWithCompletionHandler_.assert_not_called()


@pytest.mark.parametrize('reason', ['timeout', 'stop', 'cancel'])
def test_late_authorization_never_starts_capture(native, monkeypatch, reason):
    async def run():
        pending = asyncio.get_running_loop().create_future()
        native.request.side_effect = pending.set_result
        stopped = asyncio.Event()
        if reason == 'timeout':
            monkeypatch.setattr(meeting, '_PERMISSION_TIMEOUT', 0.01)
        task = asyncio.create_task(meeting.capture('com.meet', None, stopped))
        callback = await pending
        if reason == 'timeout':
            with pytest.raises(RuntimeError, match='授权超时'):
                await task
        elif reason == 'stop':
            stopped.set()
            await task
        else:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        await asyncio.to_thread(callback, native.content, None)
        native.sc.SCStream.alloc.assert_not_called()

    asyncio.run(run())


def test_late_start_repeats_stop_even_after_loop_closes(native, monkeypatch):
    monkeypatch.setattr(meeting, '_START_TIMEOUT', 0.01)
    native.stream.startCaptureWithCompletionHandler_.side_effect = None
    with pytest.raises(RuntimeError, match='采集超时'):
        asyncio.run(meeting.capture('com.meet', None, asyncio.Event()))
    native.stream.startCaptureWithCompletionHandler_.call_args.args[0](None)
    assert native.stream.stopCaptureWithCompletionHandler_.call_count == 2
    native.stream.removeStreamOutput_type_error_.assert_called_once()


def test_app_exit_while_capturing(native):
    def start(callback):
        callback(None)
        native.target.isTerminated = lambda: True

    native.stream.startCaptureWithCompletionHandler_.side_effect = start
    with pytest.raises(RuntimeError, match='退出'):
        asyncio.run(meeting.capture('com.meet', None, asyncio.Event()))
    native.stream.stopCaptureWithCompletionHandler_.assert_called_once()


@pytest.mark.parametrize('planar', [True, False])
def test_stereo_pcm16(planar):
    fmt = (16000, int.from_bytes(b'lpcm', 'big'), 44 if planar else 12, 0, 1, 2 if planar else 4, 2, 16, 0)
    data = struct.pack('<4h', *([100, -2, 200, -6] if planar else [100, 200, -2, -6]))
    assert meeting._pcm16(data, fmt, 2) == struct.pack('<2h', 150, -4)
    with pytest.raises(ValueError):
        meeting._pcm16(data[:-1], fmt, 2)


def test_pyobjc_delegate_with_synthetic_coremedia_sample():
    cm = pytest.importorskip('CoreMedia')
    cf = pytest.importorskip('CoreFoundation')
    sc = pytest.importorskip('ScreenCaptureKit')
    if not hasattr(sc, 'SCStreamOutputTypeAudio'):
        pytest.skip('macOS 13+')
    fmt = (16000.0, int.from_bytes(b'lpcm', 'big'), 41, 4, 1, 4, 1, 32, 0)
    data = struct.pack('<5f', -1.2, -.5, 0, .5, 1.2)
    status, desc = cm.CMAudioFormatDescriptionCreate(None, fmt, 0, None, 0, None, None, None)
    assert status == 0
    status, block = cm.CMBlockBufferCreateWithMemoryBlock(
        None, data, len(data), cf.kCFAllocatorNull, None, 0, len(data), cm.kCMBlockBufferAlwaysCopyDataFlag, None)
    assert status == 0
    status, sample = cm.CMAudioSampleBufferCreateReadyWithPacketDescriptions(
        None, block, desc, 5, cm.kCMTimeZero, None, None)
    assert status == 0
    received = []
    output = meeting._output_type().new()
    output.audio_type = sc.SCStreamOutputTypeAudio
    output.receive = lambda buffer: received.append(meeting._read_sample(buffer))
    callback = output.stream_didOutputSampleBuffer_ofType_
    assert b'opaqueCMSampleBuffer' in callback.signature
    callback(None, sample, sc.SCStreamOutputTypeScreen)
    callback(None, sample, sc.SCStreamOutputTypeAudio)
    assert received == [struct.pack('<5h', -32768, -16384, 0, 16384, 32767)]
