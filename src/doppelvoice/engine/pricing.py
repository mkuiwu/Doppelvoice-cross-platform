"""同传公开标价（人民币），与服务商最终扣款可能不同。"""
from __future__ import annotations

from doppelvoice.engine.usage import TokenUsage

# 千问 LiveTranslate：每百万 Token 的音频输入、文本输出、音频输出单价。
_QWEN_RATES = {
    'cn-beijing': (40, 100, 160),
    'ap-southeast-1': (54.688, 145.835, 218.752),
}


def price(provider: str, region: str, tokens: TokenUsage) -> float:
    if provider == 'doubao':
        return tokens.price
    if provider == 'local':
        return 0.0
    if provider != 'qwen' or region not in _QWEN_RATES:
        raise ValueError('Unsupported translation provider or billing region')
    input_rate, text_rate, audio_rate = _QWEN_RATES[region]
    return (tokens.input_audio * input_rate + tokens.output_text * text_rate
            + tokens.output_audio * audio_rate) / 1_000_000


def estimate(provider: str, region: str, sent: float, played: float) -> float:
    """仅估算实际发送和解码的音频秒数；不推断文本、静音过滤和免费额度。"""
    if provider == 'doubao':
        return TokenUsage(sent * 6.25, 0, played * 25).price
    if provider == 'local':
        return 0.0
    return price(provider, region, TokenUsage(sent * 7, 0, played * 12.5))
