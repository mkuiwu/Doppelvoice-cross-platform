"""虚拟麦克风播放：jitter buffer + 自动重采样。"""
from __future__ import annotations

import asyncio
import threading
from contextlib import ExitStack
from copy import copy
from time import monotonic
from typing import Optional

import numpy as np
import sounddevice as sd
from loguru import logger

from doppelvoice.audio.devices import DeviceInfo, find_device
from doppelvoice.audio.leveling import TranslationLeveler
from doppelvoice.audio.resample import resample_int16 as _resample
from doppelvoice.audio.routing import output_targets
from doppelvoice.config import AudioConfig


_WARN_INTERVAL_S = 5.0


class VirtualMicPlayback:
    """把译音 PCM 连续写入虚拟麦设备。

    关键设计：运行时把设备原生 sr 暴露给外部（例如 opus decoder），
    让上游直接 resample 到设备率，避免双重重采样引入速度/失真问题。
    """

    def __init__(self, cfg: AudioConfig):
        self.cfg = cfg
        # 兼容两种推送：若上游按 output_sample_rate 推，playback 再重采样到 dst_sr
        self.src_sr = cfg.output_sample_rate
        self.dst_sr: int = cfg.output_sample_rate
        self.stream: Optional[sd.RawOutputStream] = None
        self._output_channels = cfg.channels

        # Jitter buffer：按设备帧累积 int16 样本，回调时按需取
        self._lock = threading.Lock()
        self._buf = bytearray()
        self._started = False
        self._min_start_bytes = 0    # 首次蓄能阈值（默认 jitter_buffer_ms）
        self._restart_bytes = 0      # 下溢后重启阈值
        self._next_warn = 0.0
        self._silence_chunk: bytes = b""
        self._underruns = 0
        self._bytes_written = 0

    def start(self, *, device: DeviceInfo | None = None, stereo: bool = False) -> None:
        dev = device or find_device(self.cfg.output_device, need_output=True)
        if dev is None:
            raise RuntimeError(
                f"译音播放：找不到输出虚拟麦 '{self.cfg.output_device}'，请检查虚拟音频设备。"
            )
        # 用设备原生采样率，避免 Windows 软重采样失真
        self.dst_sr = int(dev.default_samplerate)
        frames_per_chunk = int(self.dst_sr * self.cfg.chunk_ms / 1000)

        # 44.1 kHz 等设备每毫秒不是整数帧；先按完整时长向上取整到帧。
        self._output_channels = 2 if stereo else self.cfg.channels
        frame_bytes = 2 * self._output_channels
        self._min_start_bytes = (self.dst_sr * self.cfg.jitter_buffer_ms + 999) // 1000 * frame_bytes
        self._restart_bytes = (self.dst_sr * self.cfg.restart_buffer_ms + 999) // 1000 * frame_bytes
        self._silence_chunk = bytes(frames_per_chunk * frame_bytes)
        logger.debug(
            f"playback cap: jitter={self.cfg.jitter_buffer_ms}ms restart={self.cfg.restart_buffer_ms}ms "
            f"max_buf={self.cfg.playback_limit_s}s (format={self.cfg.output_format})"
        )

        logger.info(
            f"opening audio output: device={dev.name} sr={self.dst_sr}Hz jitter={self.cfg.jitter_buffer_ms}ms "
            f"chunk={frames_per_chunk} frames"
        )
        try:
            self.stream = sd.RawOutputStream(
                samplerate=self.dst_sr,
                blocksize=frames_per_chunk,
                device=dev.index,
                channels=self._output_channels,
                dtype="int16",
                latency="low",
                callback=self._callback,
            )
            self.stream.start()
        except Exception as exc:
            self.stop()
            raise RuntimeError("译音播放：无法启动输出设备，请检查设备连接和音频设置。") from exc

    def _callback(self, outdata, frames, time_info, status):  # noqa: D401
        if status:
            logger.debug(f"playback status: {status}")
        need = frames * 2 * self._output_channels
        with self._lock:
            if not self._started:
                threshold = self._min_start_bytes if self._underruns == 0 else self._restart_bytes
                if self._buf and len(self._buf) >= threshold:
                    self._started = True
                else:
                    outdata[:] = self._silence_chunk[:need]
                    return
            if len(self._buf) >= need:
                # 直接 slice 写 ctypes buffer，省一次中间 bytes() 拷贝
                outdata[:] = self._buf[:need]
                del self._buf[:need]
            else:
                # underrun：能吐多少吐多少，其余静音
                have_len = len(self._buf)
                outdata[:have_len] = self._buf[:have_len]
                outdata[have_len:] = self._silence_chunk[:need - have_len]
                self._buf.clear()
                self._underruns += 1
                self._started = False  # 下次按 _restart_bytes 重新起播
        if self.cfg.stats is not None:
            self.cfg.stats.record_output(bytes(outdata))

    def push_pcm(self, pcm_bytes: bytes) -> None:
        _enqueue((self,), pcm_bytes, self.src_sr)

    @property
    def _bytes_per_second(self) -> int:
        return self.dst_sr * 2 * self._output_channels

    def buffer_depth_ms(self) -> int:
        with self._lock:
            return len(self._buf) * 1000 // self._bytes_per_second

    @property
    def device_sample_rate(self) -> int:
        """设备原生采样率（start() 后才有效）。供上游直接 resample 避免双重重采样。"""
        return self.dst_sr

    def push_pcm_at_device_rate(self, pcm_bytes: bytes) -> None:
        """接收已经按设备原生 sr 重采样好的 PCM，直接进 buffer 不再 resample。"""
        _enqueue((self,), pcm_bytes, self.dst_sr)

    async def drain(self) -> None:
        """尾音可能不足 jitter 门限，强制播放并等回调消费完；stop 再排空设备。"""
        with self._lock:
            deadline = monotonic() + len(self._buf) / self._bytes_per_second + self.cfg.playback_grace_s
            self._started = bool(self._buf)
        while True:
            with self._lock:
                if not self._buf:
                    return
            if monotonic() >= deadline:
                raise TimeoutError("译音播放超时，请检查输出设备是否正常工作。")
            await asyncio.sleep(0.01)

    def flush(self) -> None:
        """清空缓冲（用于重连时丢弃旧会话残留）。"""
        with self._lock:
            self._buf.clear()
            self._started = False
            self._underruns = 0
            self._next_warn = 0.0

    def stop(self) -> None:
        if self.stream is not None:
            try:
                try:
                    self.stream.stop()
                finally:
                    self.stream.close()
            except Exception:
                logger.exception("Failed to close output stream")
            self.stream = None
        logger.info(f"playback stopped, underruns={self._underruns}, bytes={self._bytes_written}")


def _enqueue(sinks: tuple[VirtualMicPlayback, ...], data: bytes, src_sr: int) -> None:
    """先在锁外转换，再按路由顺序加锁；任一路超限都不改动已有队列。"""
    if not data or not sinks:
        return
    primary = sinks[0]
    cfg = primary.cfg
    limit = cfg.playback_limit_s
    if len(data) % (2 * cfg.channels):
        raise RuntimeError("译音播放：收到的 PCM 音频帧不完整。")
    overflow = f"译音播放缓存超过 {limit:g} 秒上限，请暂停发言并检查输出设备。"
    if len(data) / (src_sr * 2 * cfg.channels) > limit:
        raise RuntimeError(overflow)  # 巨大的单块无需重采样、扩声道

    converted = {}
    chunks = []
    for sink in sinks:
        key = (sink.dst_sr, sink._output_channels)
        if key not in converted:
            pcm = np.frombuffer(data, dtype=np.int16)
            if src_sr != sink.dst_sr:
                pcm = _resample(pcm, src_sr, sink.dst_sr)
            if sink._output_channels == 2 and cfg.channels == 1:
                pcm = pcm.repeat(2)
            converted[key] = pcm
        chunks.append((sink, converted[key]))

    with ExitStack() as locks:
        for sink in sinks:
            locks.enter_context(sink._lock)
        depth = max((len(sink._buf) + pcm.nbytes) / sink._bytes_per_second for sink, pcm in chunks)
        if depth > limit:
            raise RuntimeError(overflow)
        for sink, pcm in chunks:
            sink._buf.extend(pcm)
            sink._bytes_written += pcm.nbytes
        now = monotonic()
        warn = depth >= cfg.playback_warn_s and now >= primary._next_warn
        if warn:
            primary._next_warn = now + _WARN_INTERVAL_S
    if warn:
        logger.warning("Translation playback backlog: {:.3f}s, limit={}s, format={}, outputs={}",
                       depth, limit, cfg.output_format, len(sinks))


class RoutedPlayback:
    """一份译音送到选定的设备。每路有独立的采样率和播放缓冲。"""

    def __init__(self, cfg: AudioConfig):
        self.cfg = cfg
        self._sinks: list[VirtualMicPlayback] = []
        self._leveler: TranslationLeveler | None = None

    def start(self, primary: DeviceInfo) -> None:
        try:
            for device in output_targets(self.cfg, primary):
                sink = VirtualMicPlayback(self.cfg)
                self._sinks.append(sink)
                sink.start(device=device, stereo=device.max_output_channels >= 2)
        except Exception:
            self.stop()
            raise

    @property
    def device_sample_rate(self) -> int:
        return self._sinks[0].device_sample_rate

    def push_pcm(self, data: bytes) -> None:
        self._push(data, self.cfg.output_sample_rate)

    def push_pcm_at_device_rate(self, data: bytes) -> None:
        # Ogg 只解码一次，解码器按第一路采样率返回单声道。
        if self._sinks:
            self._push(data, self.device_sample_rate)

    def _push(self, data: bytes, rate: int) -> None:
        frame_bytes = self.cfg.channels * 2
        if (not self._sinks or not data or not getattr(self.cfg, 'level_translation', False)
                or len(data) % frame_bytes or len(data) / (rate * frame_bytes) > self.cfg.playback_limit_s):
            # Keep the existing frame validation / oversized chunk rejection ahead of DSP.
            _enqueue(tuple(self._sinks), data, rate)
            return
        # Process once before fan-out. Commit detector state only if all sinks accepted the chunk.
        leveler = copy(self._leveler) if self._leveler and self._leveler.rate == rate else TranslationLeveler(
            rate, self.cfg.channels, getattr(self.cfg, 'translation_trim_db', 0.))
        _enqueue(tuple(self._sinks), leveler.process(data), rate)
        self._leveler = leveler

    def buffer_depth_ms(self) -> int:
        return max((sink.buffer_depth_ms() for sink in self._sinks), default=0)

    async def drain(self) -> None:
        await asyncio.gather(*(sink.drain() for sink in self._sinks))

    def flush(self) -> None:
        self._leveler = None
        for sink in self._sinks:
            sink.flush()

    def stop(self) -> None:
        self._leveler = None
        for sink in self._sinks:
            sink.stop()
        self._sinks.clear()
