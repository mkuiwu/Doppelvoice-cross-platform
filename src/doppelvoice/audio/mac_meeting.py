"""macOS 13+ 会议字幕输入。只订阅所选应用的音频，不注册屏幕或麦克风输出。"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import cache
import os
import platform

import numpy as np

from .resample import resample_int16


_PERMISSION_TIMEOUT = 30.0
_START_TIMEOUT = 10.0
_EXITED = '会议应用未运行或已退出，请打开应用后重新选择。'
_PERMISSION = '请在系统设置 → 隐私与安全性 → 屏幕与系统音频录制中允许声亦，然后重新启动声亦。'


def _applications():
    import AppKit

    own_id = AppKit.NSRunningApplication.currentApplication().bundleIdentifier()
    for app in AppKit.NSWorkspace.sharedWorkspace().runningApplications():
        bundle = app.bundleIdentifier()
        if (bundle and bundle != own_id and app.processIdentifier() not in (-1, os.getpid())
                and app.activationPolicy() == AppKit.NSApplicationActivationPolicyRegular
                and not app.isTerminated()):
            yield str(bundle), app


def running_apps() -> list[tuple[str, str]]:
    """仅查 NSWorkspace，不枚举可录制窗口，也不触发系统录制授权。"""
    names = {bundle: str(app.localizedName() or bundle) for bundle, app in _applications()}
    return sorted(((name, bundle) for bundle, name in names.items()), key=lambda pair: pair[0].casefold())


def _pcm16(data: bytes, fmt, frames: int) -> bytes:
    # AudioStreamBasicDescription；CoreMedia 独立安装时 PyObjC 返回九元组。
    rate, codec, flags, _, _, stride, channels, bits, _ = fmt
    floating, big_endian, signed, planar = flags & 1, flags & 2, flags & 4, flags & 32
    width = bits // 8
    if (codec != int.from_bytes(b'lpcm', 'big') or big_endian or channels not in (1, 2)
            or rate <= 0 or stride != width * (1 if planar else channels)
            or len(data) != frames * channels * width):
        raise ValueError('Unexpected linear PCM layout')
    if floating and bits == 32:
        samples = np.frombuffer(data, dtype='<f4') * 32768.0
    elif signed and not floating and bits == 16:
        samples = np.frombuffer(data, dtype='<i2')
    else:
        raise ValueError('Unsupported PCM encoding')
    if channels == 2:
        samples = (samples.reshape(2, -1).mean(axis=0) if planar
                   else samples.reshape(-1, 2).mean(axis=1))
    mono = np.clip(samples, -32768, 32767).astype('<i2')
    return resample_int16(mono, int(rate), 16000).astype('<i2', copy=False).tobytes()


def _read_sample(sample) -> bytes:
    import CoreMedia as cm

    if not cm.CMSampleBufferIsValid(sample) or not cm.CMSampleBufferDataIsReady(sample):
        return b''
    frames = cm.CMSampleBufferGetNumSamples(sample)
    if not frames:
        return b''
    desc = cm.CMSampleBufferGetFormatDescription(sample)
    fmt = cm.CMAudioFormatDescriptionGetStreamBasicDescription(desc)
    block = cm.CMSampleBufferGetDataBuffer(sample)
    if block is None:
        raise ValueError('Missing audio buffer')
    # CMBlockBuffer 可能跨多个内存段，不能假定首段指针包含整个包。
    status, data = cm.CMBlockBufferCopyDataBytes(block, 0, cm.CMBlockBufferGetDataLength(block), None)
    if status:
        raise ValueError('Cannot copy audio buffer')
    return _pcm16(data, fmt, frames)


def _error(error) -> RuntimeError:
    code = error.code() if error is not None else None
    if code in (-3801, -3803):
        return RuntimeError('未获得系统音频录制权限。' + _PERMISSION)
    if code == -3806:
        return RuntimeError(_EXITED)
    return RuntimeError(f'应用音频采集失败或已被系统停止（{code}），请检查应用与录制权限。')


@cache
def _output_type():
    import objc
    from Foundation import NSObject

    class DVMeetingOutput(NSObject, protocols=[objc.protocolNamed('SCStreamOutput'),
                                               objc.protocolNamed('SCStreamDelegate')]):
        def stream_didOutputSampleBuffer_ofType_(self, stream, sample, kind):
            if kind == self.audio_type:
                self.receive(sample)

        def stream_didStopWithError_(self, stream, error):
            self.fail(_error(error))

    return DVMeetingOutput


def _kit():
    if int(platform.mac_ver()[0].split('.')[0] or 0) < 13:
        raise RuntimeError('会议字幕采集需要 macOS 13 或更高版本。')
    try:
        import CoreMedia  # noqa: F401  在注册回调前加载 CMSampleBufferRef 的类型信息
        import ScreenCaptureKit
    except ImportError as exc:
        raise RuntimeError('缺少系统音频采集组件，请重新安装声亦的 Mac 版。') from exc
    return ScreenCaptureKit


def _stream(sc, content, app, output):
    targets = [a for a in content.applications() if a.processID() == app.processIdentifier()
               and a.bundleIdentifier() == app.bundleIdentifier()]
    if not targets or app.isTerminated():
        raise RuntimeError(_EXITED)
    displays = content.displays()
    if not displays:
        raise RuntimeError('未找到可用显示器，无法创建应用音频过滤器。')
    # ScreenCaptureKit 的按应用白名单必须绑定显示器；不订阅视频帧。
    scope = sc.SCContentFilter.alloc().initWithDisplay_includingApplications_exceptingWindows_(
        displays[0], targets, [])
    if scope is None:
        raise RuntimeError('无法限定到所选应用，已取消音频采集。')
    cfg = sc.SCStreamConfiguration.new()
    cfg.setCapturesAudio_(True)
    cfg.setExcludesCurrentProcessAudio_(True)
    cfg.setSampleRate_(16000)
    cfg.setChannelCount_(1)
    if hasattr(cfg, 'setCaptureMicrophone_'):
        cfg.setCaptureMicrophone_(False)
    stream = sc.SCStream.alloc().initWithFilter_configuration_delegate_(scope, cfg, output)
    ok, error = stream.addStreamOutput_type_sampleHandlerQueue_error_(output, output.audio_type, None, None)
    if not ok:
        raise _error(error)
    return stream


def _resolve(future, value):
    """原生回调可能在任务取消、事件循环关闭甚至下一次会话开始后抵达。"""
    def finish():
        if not future.done():
            future.set_result(value)

    try:
        future.get_loop().call_soon_threadsafe(finish)
    except RuntimeError:  # loop closed
        pass


async def capture(bundle_id: str, on_pcm: Callable[[bytes], None], stopped: asyncio.Event) -> None:
    """将 16kHz 单声道 PCM16 小端包交给 on_pcm；回调运行于原生队列。"""
    if stopped.is_set():
        return
    sc = _kit()
    app = next((a for bundle, a in _applications() if bundle == bundle_id), None)
    if app is None:
        raise RuntimeError(_EXITED)
    loop = asyncio.get_running_loop()
    failed = loop.create_future()
    stop = asyncio.create_task(stopped.wait())
    stream = None
    closed = False

    async def wait(pending, timeout, message):
        deadline = loop.time() + timeout
        while not stopped.is_set():
            if app.isTerminated():
                raise RuntimeError(_EXITED)
            if failed.done():
                raise failed.result()
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise RuntimeError(message)
            if pending.done():
                return True
            await asyncio.wait((pending, stop, failed), timeout=min(remaining, 0.5),
                               return_when=asyncio.FIRST_COMPLETED)
        return False

    def receive(sample):
        if closed or stopped.is_set():
            return
        try:
            pcm = _read_sample(sample)
            if pcm and not closed and not stopped.is_set():
                on_pcm(pcm)
        except Exception:
            _resolve(failed, RuntimeError('无法处理应用音频，请检查音频格式后重试。'))

    def started(error):
        if closed and error is None:  # 首次停止可能发生在系统启动完成之前
            stream.stopCaptureWithCompletionHandler_(None)
        else:
            _resolve(ready, error)

    try:
        permission = loop.create_future()
        # 授权回调只返回结果。只有仍然存活且未超时的协程有权创建流。
        sc.SCShareableContent.getShareableContentWithCompletionHandler_(
            lambda content, error: _resolve(permission, (content, error)))
        if not await wait(permission, _PERMISSION_TIMEOUT, '等待录制授权超时。' + _PERMISSION):
            return
        content, error = permission.result()
        if error is not None or content is None:
            raise _error(error)
        output = _output_type().new()
        output.audio_type = sc.SCStreamOutputTypeAudio
        output.receive = receive
        output.fail = lambda exc: _resolve(failed, exc)
        stream = _stream(sc, content, app, output)
        del content, permission
        ready = loop.create_future()
        stream.startCaptureWithCompletionHandler_(started)
        if not await wait(ready, _START_TIMEOUT, '启动应用音频采集超时，请重试。'):
            return
        if ready.result() is not None:
            raise _error(ready.result())
        await wait(stop, float('inf'), '')
    finally:
        closed = True
        stop.cancel()
        if stream is not None:
            try:
                stream.removeStreamOutput_type_error_(output, output.audio_type, None)
            finally:
                done = loop.create_future()
                stream.stopCaptureWithCompletionHandler_(lambda error: _resolve(done, error))
                await asyncio.wait((done,), timeout=0.75)
