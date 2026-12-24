"""五秒本地自检：关麦后才回放，不走会议设备，不落盘。"""
from __future__ import annotations

import asyncio
import threading
import time
from typing import TYPE_CHECKING

import numpy as np
import sounddevice as sd

from doppelvoice.audio.devices import DeviceInfo
from doppelvoice.audio.resample import resample_int16
from doppelvoice.audio.routing import is_local_output, is_virtual_device

if TYPE_CHECKING:
    from doppelvoice.audio.diagnostics import AudioStats

_SECONDS = 5
_STALL_SECONDS = 2.0


def _transfer(device: DeviceInfo, stopped: threading.Event, stats: AudioStats,
              samples: np.ndarray | None = None) -> np.ndarray | None:
    recording = samples is None
    rate = int(device.default_samplerate)
    channels = 1 if recording else min(2, device.max_output_channels)
    frames = rate * _SECONDS if recording else len(samples)
    block = max(1, rate // 50)
    if recording:
        samples = np.empty(frames, dtype=np.int16)
    elif channels == 2:
        samples = np.repeat(samples, 2)
    stream_type = sd.RawInputStream if recording else sd.RawOutputStream
    stream = stream_type(device=device.index, samplerate=rate, channels=channels,
                         blocksize=block, dtype='int16', latency='low')
    try:
        if stopped.is_set():
            return None
        stream.start()
        stats.stage = 'recording' if recording else 'replay'
        offset = 0
        last_frame = time.monotonic()
        deadline = last_frame + _SECONDS + _STALL_SECONDS
        while offset < frames:
            if stopped.is_set():
                return None
            now = time.monotonic()
            if now - last_frame >= _STALL_SECONDS or now >= deadline:
                raise TimeoutError('麦克风未及时返回音频帧' if recording else '耳机未及时接收回放音频')
            # 只请求 PortAudio 已就绪的帧；断连时不会卡死在 read/write 上。
            ready = stream.read_available if recording else stream.write_available
            count = min(ready, block, frames - offset)
            if count <= 0:
                stopped.wait(0.005)
                continue
            if recording:
                data, overflowed = stream.read(count)
                if overflowed or len(data) != count * 2:
                    raise RuntimeError('麦克风采集丢帧，请重新测试')
                samples[offset:offset + count] = np.frombuffer(data, dtype=np.int16)
                stats.record_input(bytes(data), rate)
            else:
                pcm = samples[offset * channels:(offset + count) * channels].tobytes()
                stream.write(pcm)
                stats.record_output(pcm)
            offset += count
            last_frame = now
        if not recording and not stopped.is_set():
            stream.stop()  # 成功播放时再排空末尾缓冲，取消时直接关闭。
        return samples
    finally:
        stream.close()


def _check(mic: DeviceInfo, output: DeviceInfo, stopped: threading.Event, stats: AudioStats) -> None:
    if stopped.is_set():
        return
    recorded = _transfer(mic, stopped, stats)
    if recorded is None or stopped.is_set():
        return
    playback = resample_int16(recorded, int(mic.default_samplerate), int(output.default_samplerate))
    if not stopped.is_set():
        _transfer(output, stopped, stats, playback)


async def run_selfcheck(mic: DeviceInfo, output: DeviceInfo, stopped: threading.Event,
                        stats: AudioStats) -> None:
    """只在用户指定的实体设备上自检，取消时等待后台释放音频流。"""
    if stopped.is_set():
        return
    if (mic.index < 0 or mic.max_input_channels < 1 or not is_local_output(mic.name)
            or is_virtual_device(mic.name)):
        raise RuntimeError('自检需要实体麦克风')
    if (output.index < 0 or output.max_output_channels < 1 or not is_local_output(output.name)
            or is_virtual_device(output.name)):
        raise RuntimeError('自检需要本地耳机，不能使用虚拟声卡')
    if min(int(mic.default_samplerate), int(output.default_samplerate)) <= 0:
        raise RuntimeError('设备采样率无效，请重新选择设备')
    worker = asyncio.create_task(asyncio.to_thread(_check, mic, output, stopped, stats))
    try:
        await asyncio.shield(worker)
    except asyncio.CancelledError:
        stopped.set()
        await asyncio.gather(worker, return_exceptions=True)
        raise
