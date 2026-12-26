"""Select exactly one provider before opening devices or sending audio."""
import asyncio
import time
from dataclasses import replace

from doppelvoice.config import AppConfig, QWEN_MODEL
from doppelvoice.engine.base import TranslationClient
from doppelvoice.engine.connection import open_session
from doppelvoice.engine.doubao import DoubaoClient


def session_config(cfg: AppConfig) -> AppConfig:
    if cfg.provider == 'doubao':
        return cfg.snapshot()
    if cfg.provider != 'qwen':
        raise ValueError('不支持的翻译服务商')
    if not cfg.credentials.ready:
        raise ValueError('请先填写千问 API Key、工作空间 ID 和地域')
    if cfg.model != QWEN_MODEL:
        raise ValueError(f'当前仅支持千问模型 {QWEN_MODEL}')
    if 'zhen' in (cfg.translation.source_language, cfg.translation.target_language):
        raise ValueError('千问不支持 zhen 双向模式，请指定目标语种，如 en 或 zh')
    # Only override the session snapshot, not the user's Doubao/device settings.
    return replace(cfg, audio=replace(cfg.audio, input_sample_rate=16000, output_sample_rate=24000,
                                      output_format='pcm', channels=1, bits=16))


def create_client(cfg: AppConfig) -> TranslationClient:
    if cfg.provider == 'doubao':
        return DoubaoClient(cfg)
    if cfg.provider == 'qwen':
        from doppelvoice.engine.qwen import QwenClient
        return QwenClient(session_config(cfg))
    raise ValueError('不支持的翻译服务商')


async def probe(cfg: AppConfig) -> int:
    """Test authentication and session setup without opening the microphone."""
    start = time.monotonic()
    client = await open_session(cfg, create_client)
    try:
        elapsed = round((time.monotonic() - start) * 1000)
        await asyncio.wait_for(client.finish_session(), 3)

        async def wait_for_end():
            async for event in client.iter_events():
                if event.kind in ('session_finished', 'error'):
                    return

        # Some providers reject empty audio after successful authentication.
        try:
            await asyncio.wait_for(wait_for_end(), 2)
        except asyncio.TimeoutError:
            pass
        return elapsed
    finally:
        await client.close()
