"""每次发言的数值反馈；不保留 PCM、字幕或密钥。"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np


def _rms(pcm: bytes) -> float:
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    return math.sqrt(float(np.dot(samples, samples)) / len(samples)) / 32768 if len(samples) else 0.0


def _level(reading: tuple[float, float]) -> float:
    # -60 dBFS 到 0 dBFS；停止回调后不保留过期电平。
    rms, timestamp = reading
    if rms <= .001 or time.monotonic() - timestamp > .3:
        return 0.0
    return min(1.0, 1 + math.log10(rms) / 3)


@dataclass
class AudioStats:
    stage: str = 'idle'
    recorded_seconds: float = 0.0
    sent: int = 0
    received: int = 0
    decoded_seconds: float = 0.0
    first_audio_ms: int | None = None
    _first_send: float | None = None
    peak_input: float = 0.0
    peak_output: float = 0.0
    _input: tuple[float, float] = (0., 0.)
    _output: tuple[float, float] = (0., 0.)

    def mark_send(self):
        if self._first_send is None:
            self._first_send = time.monotonic()

    def add_decoded(self, seconds: float):
        """Time to first playable PCM, not the physical speaker latency."""
        if seconds and self.first_audio_ms is None and self._first_send is not None:
            self.first_audio_ms = round((time.monotonic() - self._first_send) * 1000)
        self.decoded_seconds += seconds

    def record_input(self, pcm: bytes, rate: int):
        self.input_rms(_rms(pcm), len(pcm) / (2 * rate))

    def input_rms(self, rms: float, seconds: float):
        self.recorded_seconds += seconds
        self.peak_input = max(self.peak_input, rms)
        self._input = rms, time.monotonic()

    def record_output(self, pcm: bytes):
        rms = _rms(pcm)
        self.peak_output = max(self.peak_output, rms)
        self._output = rms, time.monotonic()

    @property
    def input_level(self):
        return _level(self._input)

    @property
    def output_level(self):
        return _level(self._output)

    @property
    def quiet(self):
        return self.recorded_seconds >= .5 and self.peak_input <= .001

    def summary(self, lang='zh') -> str:
        en = lang == 'en'
        if self.stage == 'idle':
            return 'Waiting for input' if en else '等待发言 · 尚未采集'
        if self.stage == 'cancelled':
            return 'Test cancelled' if en else '自检已取消'
        if self.stage == 'recording':
            return ('Recording' if en else '正在录音') + f' {self.recorded_seconds:.1f} / 5.0 s'
        if self.stage == 'replay':
            return 'Mic closed · replaying' if en else '麦克风已关闭 · 正在回放'
        if self.quiet:
            status = 'Very quiet input' if en else '输入接近静音，请检查麦克风'
        elif self.stage == 'error':
            status = 'Failed' if en else '操作失败'
        elif self.stage == 'done':
            if self.peak_output > .001:
                status = 'Output signal detected' if en else '已检测到输出信号'
            elif self.sent and not self.received:
                status = 'No translated audio' if en else '已上传，未返回译音'
            else:
                status = 'No output signal' if en else '未检测到有效输出'
        elif self.output_level:
            status = 'Playing' if en else '正在输出'
        elif self.stage == 'connecting':
            status = 'Connecting' if en else '正在连接翻译服务'
        elif self.stage == 'connected':
            status = 'Connected' if en else '翻译服务已连接'
        elif self.recorded_seconds:
            status = 'Capturing' if en else '采集中'
        else:
            status = 'Waiting for audio' if en else '等待音频帧'
        up, down = ('Sent', 'Received') if en else ('上传', '译音')
        return f'{status} · {up} {self.sent / 1024:.1f} KB · {down} {self.received / 1024:.1f} KB'
