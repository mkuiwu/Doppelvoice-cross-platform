"""Capture a virtual audio line as 16 kHz mono PCM, with optional local monitoring.

No screen recording and no default microphone fallback. The monitor only ever
writes to a local physical output and never feeds back into a virtual device.
"""
from __future__ import annotations

import asyncio
import queue
import threading
from dataclasses import dataclass
from typing import Callable

import numpy as np
import sounddevice as sd
from loguru import logger

from doppelvoice.audio.devices import DeviceInfo, find_device
from doppelvoice.audio.resample import resample_int16
from doppelvoice.audio.routing import is_local_output


@dataclass(frozen=True)
class LineCaptureResult:
    seconds: float
    peak: float
    frames: int
    monitor_error: str = ''


def _mono(pcm: bytes, channels: int) -> np.ndarray:
    samples = np.frombuffer(pcm, dtype=np.int16).reshape(-1, channels)
    if channels == 1:
        return samples[:, 0]
    return np.rint(samples.mean(axis=1)).astype(np.int16)


def _to_monitor(pcm: bytes, src_rate: int, channels: int, out: DeviceInfo, out_channels: int) -> bytes:
    rate = int(out.default_samplerate)
    samples = np.frombuffer(pcm, dtype=np.int16).reshape(-1, channels)
    if src_rate != rate:
        cols = [resample_int16(np.ascontiguousarray(samples[:, c]), src_rate, rate) for c in range(channels)]
        size = min((len(c) for c in cols), default=0)
        samples = np.column_stack([c[:size] for c in cols]) if size else np.empty((0, channels), dtype=np.int16)
    if out_channels == channels:
        return samples.tobytes()
    if out_channels == 2 and channels == 1:
        return np.repeat(samples, 2, axis=1).tobytes()
    mono = np.rint(samples.mean(axis=1)).astype(np.int16) if samples.shape[0] else np.array([], dtype=np.int16)
    return np.repeat(mono, out_channels).tobytes() if out_channels > 1 else mono.tobytes()


def run_line(device_name: str, on_pcm: Callable[[bytes], None], stop: threading.Event, *,
             monitor_name: str = '', on_monitor_error: Callable[[str], None] | None = None,
             devices: list[DeviceInfo] | None = None) -> LineCaptureResult:
    """Blocking worker meant for a worker thread; returns when stop is set."""
    dev = find_device(device_name, need_input=True) if devices is None else next(
        (d for d in devices if d.name == device_name and d.max_input_channels > 0), None)
    if dev is None:
        raise RuntimeError(f'找不到会议音频输入设备「{device_name}」，请先安装音频驱动或刷新设备。')
    src_rate = int(dev.default_samplerate or 48000)
    channels = 2 if dev.max_input_channels >= 2 else 1
    frames = max(1, int(src_rate * 0.02))
    incoming: queue.Queue[bytes] = queue.Queue(maxsize=40)
    monitor_q: queue.Queue[bytes] = queue.Queue(maxsize=20)
    done = threading.Event()
    monitor_error = ''

    def report_monitor_error(message: str) -> None:
        nonlocal monitor_error
        monitor_error = message
        logger.warning('Meeting local monitor stopped: {}', message)
        if on_monitor_error is not None:
            try:
                on_monitor_error(message)
            except Exception:
                logger.debug('Monitor error callback failed', exc_info=True)

    def monitor_loop() -> None:
        out = find_device(monitor_name, need_output=True)
        if out is None or not is_local_output(out.name) or out.index == dev.index:
            report_monitor_error('原声监听只能输出到实体耳机或扬声器，请重新选择监听设备。')
            return
        out_rate = int(out.default_samplerate or 48000)
        out_channels = min(2, out.max_output_channels)
        try:
            with sd.RawOutputStream(
                samplerate=out_rate, blocksize=max(1, int(out_rate * 0.02)), device=out.index,
                channels=out_channels, dtype='int16', latency='low',
            ) as stream:
                while not stop.is_set() and not done.is_set():
                    try:
                        chunk = monitor_q.get(timeout=0.05)
                    except queue.Empty:
                        continue
                    stream.write(_to_monitor(chunk, src_rate, channels, out, out_channels))
        except Exception:
            report_monitor_error('原声监听输出已中断（耳机可能已断开），字幕仍在继续。')

    def in_callback(indata, frame_count, time_info, status) -> None:
        if stop.is_set() or done.is_set():
            return
        chunk = bytes(indata)
        try:
            incoming.put_nowait(chunk)
        except queue.Full:
            try:
                incoming.get_nowait()
                incoming.put_nowait(chunk)
            except (queue.Empty, queue.Full):
                pass

    writer = threading.Thread(target=monitor_loop, name='DoppelvoiceMonitor', daemon=True) if monitor_name else None
    read_frames = 0
    peak = 0.0
    try:
        with sd.RawInputStream(
            samplerate=src_rate, blocksize=frames, device=dev.index,
            channels=channels, dtype='int16', latency='low', callback=in_callback,
        ) as stream:
            if writer is not None:
                writer.start()
            while not stop.is_set():
                try:
                    chunk = incoming.get(timeout=0.05)
                except queue.Empty:
                    if not stream.active and not stop.is_set():
                        raise RuntimeError('会议音频输入流已停止，请检查虚拟音频驱动。')
                    continue
                mono = _mono(chunk, channels)
                samples = mono if src_rate == 16000 else resample_int16(mono, src_rate, 16000)
                if len(mono):
                    peak = max(peak, float(np.max(np.abs(mono.astype(np.int32)))) / 32768.0)
                read_frames += mono.size
                on_pcm(samples.astype(np.int16).tobytes())
                if writer is not None and writer.is_alive():
                    try:
                        monitor_q.put_nowait(chunk)
                    except queue.Full:
                        try:
                            monitor_q.get_nowait()
                            monitor_q.put_nowait(chunk)
                        except (queue.Empty, queue.Full):
                            pass
    except sd.PortAudioError:
        raise RuntimeError('无法打开会议音频输入设备，请检查驱动和音频格式。') from None
    finally:
        done.set()
        if writer is not None and writer.is_alive():
            writer.join(timeout=1.5)
    return LineCaptureResult(read_frames / src_rate, peak, read_frames, monitor_error)


async def capture_line(device_name: str, on_pcm: Callable[[bytes], None], stopped: asyncio.Event, *,
                       monitor_name: str = '', on_monitor_error: Callable[[str], None] | None = None) -> None:
    thread_stop = threading.Event()

    async def watch_stop() -> None:
        await stopped.wait()
        thread_stop.set()

    watcher = asyncio.create_task(watch_stop())
    try:
        await asyncio.to_thread(run_line, device_name, on_pcm, thread_stop,
                                monitor_name=monitor_name, on_monitor_error=on_monitor_error)
    finally:
        thread_stop.set()
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
