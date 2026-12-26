"""原声直通：一次采集，按当前路由输出，不访问豆包。"""
from __future__ import annotations

import asyncio
import queue
import threading
import time
from contextlib import ExitStack

import numpy as np
import sounddevice as sd

from doppelvoice.audio.devices import DeviceInfo
from doppelvoice.audio.diagnostics import AudioStats
from doppelvoice.audio.resample import resample_int16
from doppelvoice.audio.routing import is_virtual_device, output_targets
from doppelvoice.config import AppConfig, AudioConfig


def validate_route(mic: DeviceInfo, output: DeviceInfo, audio: AudioConfig) -> None:
    if audio.output_mode != 'local' and not is_virtual_device(output.name):
        raise RuntimeError('请选择虚拟输出设备（MixDesk X WebRTC、BlackHole 2ch 或 CABLE Input）')
    if is_virtual_device(mic.name) or (audio.output_mode != 'local' and mic.index == output.index):
        raise RuntimeError('请用实体麦克风作为输入，避免虚拟声卡音频回环')


def _stereo(pcm: bytes, src_rate: int, dst_rate: int, channels: int = 2) -> bytes:
    samples = np.frombuffer(pcm, dtype=np.int16)
    if src_rate != dst_rate:
        samples = resample_int16(samples, src_rate, dst_rate)
    return np.repeat(samples, 2).tobytes() if channels == 2 else samples.tobytes()


def _run_blocking(mic: DeviceInfo, outputs: tuple[DeviceInfo, ...],
                  released: threading.Event, stats: AudioStats | None = None) -> float:
    """在 worker 线程内保持 PortAudio 生命周期，返回实际直通秒数。"""
    src_rate = int(mic.default_samplerate)
    chunk_ms = 20
    frames = max(1, src_rate * chunk_ms // 1000)
    audio: queue.Queue[bytes] = queue.Queue(maxsize=10)
    dropped = 0

    def callback(indata, frame_count, time_info, status):
        nonlocal dropped
        if released.is_set():
            return
        chunk = bytes(indata)
        try:
            audio.put_nowait(chunk)
        except queue.Full:
            dropped += 1

    sent_samples = 0
    # 先打开输出；上下文管理器自动 start/stop，不重复启动 PortAudio 流。
    with ExitStack() as stack:
        sinks = []
        for output in outputs:
            rate = int(output.default_samplerate)
            channels = min(2, output.max_output_channels)
            stream = stack.enter_context(sd.RawOutputStream(
                samplerate=rate, blocksize=max(1, rate * chunk_ms // 1000),
                device=output.index, channels=channels, dtype='int16', latency='low',
            ))
            sinks.append((stream, rate, channels))

        def play(chunk):
            if stats is not None:
                stats.record_input(chunk, src_rate)
            for stream, rate, channels in sinks:
                pcm = _stereo(chunk, src_rate, rate, channels)
                stream.write(pcm)
            if stats is not None:
                stats.record_output(pcm)

        if released.is_set():
            return 0.0
        with sd.RawInputStream(
            samplerate=src_rate, blocksize=frames, device=mic.index,
            channels=1, dtype='int16', latency='low', callback=callback,
        ) as source:
            last_frame = time.monotonic()
            while not released.is_set() and not dropped:
                try:
                    chunk = audio.get(timeout=0.05)
                except queue.Empty:
                    if not released.is_set() and (time.monotonic() - last_frame > 2 or
                                                  (source is not None and not source.active)):
                        raise RuntimeError('麦克风未返回音频帧，请检查输入设备或权限')
                    continue
                last_frame = time.monotonic()
                play(chunk)
                sent_samples += len(chunk) // 2
        # 麦克风已关闭，排空松键前入队的尾帧。
        while not audio.empty():
            chunk = audio.get_nowait()
            play(chunk)
            sent_samples += len(chunk) // 2
    if dropped:
        raise RuntimeError('原声直通音频缓存溢出，请重试')
    return sent_samples / src_rate


async def run_raw(cfg: AppConfig, released: asyncio.Event,
                  mic: DeviceInfo, output: DeviceInfo) -> float:
    """按住期间直通；released 置位后排空已进入回调的尾帧再返回。"""
    if released.is_set():
        return 0.0
    validate_route(mic, output, cfg.audio)
    outputs = output_targets(cfg.audio, output)
    thread_release = threading.Event()

    async def watch_release():
        await released.wait()
        thread_release.set()

    watcher = asyncio.create_task(watch_release())
    try:
        return await asyncio.to_thread(_run_blocking, mic, outputs, thread_release, cfg.audio.stats)
    finally:
        # 取消 asyncio 任务不会自动停止 to_thread 中的采集线程。
        thread_release.set()
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
