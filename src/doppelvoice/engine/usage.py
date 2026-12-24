"""豆包同传 UsageResponse 的三类 token；标价折算不是实际扣款。"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class TokenUsage:
    input_audio: float = 0
    output_text: float = 0
    output_audio: float = 0

    @classmethod
    def from_billing(cls, billing) -> TokenUsage | None:
        values = {}
        for item in billing.Items:
            if item.Unit in ('input_audio_tokens', 'output_text_tokens', 'output_audio_tokens'):
                if not isfinite(item.Quantity) or item.Quantity < 0:
                    return None
                values[item.Unit] = values.get(item.Unit, 0) + item.Quantity
        if not values:
            return None
        return cls(*(values.get(unit, 0) for unit in (
            'input_audio_tokens', 'output_text_tokens', 'output_audio_tokens')))

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(self.input_audio + other.input_audio, self.output_text + other.output_text,
                          self.output_audio + other.output_audio)

    @property
    def price(self) -> float:
        return ((self.input_audio + self.output_text) * 80 + self.output_audio * 300) / 1_000_000
