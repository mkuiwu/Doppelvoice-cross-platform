"""Causal speech RMS leveling, not a broadcast LUFS meter. No lookahead or padding."""
import math

import numpy as np


class TranslationLeveler:
    """Keep the detector and gain ramp on a fixed clock, independent of packet sizes."""

    def __init__(self, rate: int, channels: int, trim_db: float):
        self.rate = rate
        self.channels = channels
        self.window = max(1, round(rate * .020))
        self.trim = 10 ** (max(-6., min(6., trim_db)) / 20) if math.isfinite(trim_db) else 1.
        self.frames = 0
        self.energy = 0.
        self.gain = self.next_gain = 1.
        self.started = False

    def _advance(self):
        rms = math.sqrt(self.energy / (self.window * self.channels))
        self.frames = 0
        self.energy = 0.
        self.gain = self.next_gain
        # Hold over pauses instead of cranking up the noise floor. Reduce gain
        # quickly, raise it slowly; the first voiced block sets the initial ramp.
        if rms < .005:
            return
        target = min(6., .1 / rms)  # -20 dBFS RMS, at most +15.6 dB auto boost
        speed = 1. if not self.started else .45 if target < self.gain else .08
        self.next_gain += speed * (target - self.gain)
        self.started = True

    def process(self, data: bytes) -> bytes:
        pcm = np.frombuffer(data, dtype=np.int16).astype(np.float64).reshape(-1, self.channels)
        pcm /= 32768.
        offset = 0
        while offset < len(pcm):
            count = min(self.window - self.frames, len(pcm) - offset)
            block = pcm[offset:offset + count]
            self.energy += float(np.sum(block * block))
            step = (self.next_gain - self.gain) / self.window
            ramp = self.gain + step * np.arange(self.frames, self.frames + count)
            block *= (ramp * self.trim)[:, None]
            offset += count
            self.frames += count
            if self.frames == self.window:
                self._advance()

        # Unity slope up to the knee, then smoothly approach 0.8 full scale.
        # Leave ~2 dB of headroom for the following device-rate conversion.
        peaks = np.abs(pcm) > .6
        high = pcm[peaks]
        pcm[peaks] = np.copysign(.6 + .2 * np.tanh((np.abs(high) - .6) / .2), high)
        return np.rint(pcm * 32768.).astype(np.int16).tobytes()
