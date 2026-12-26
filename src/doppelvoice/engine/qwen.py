"""百炼 Qwen 3.8 LiveTranslate：一个 WebSocket 对应一次翻译会话。"""
from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import AsyncIterator

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from doppelvoice.config import AppConfig, QWEN_MODEL, QWEN_REGIONS, valid_workspace
from doppelvoice.engine.base import TranslationEvent
from doppelvoice.engine.connection import connection_error, service_error
from doppelvoice.engine.usage import TokenUsage

_AUDIO_LANGUAGES = frozenset(
    'zh en ar de fr es pt id it ko ru th vi ja tr hi ms nl ur nb sv da he fi pl is cs fil fa'.split()
)
_ASR = 'conversation.item.input_audio_transcription'
_SUBTITLES = {_ASR: 'source_text', 'response.audio_transcript': 'target_text', 'response.text': 'target_text'}


class _DirectConnect(connect):
    # 旧版 websockets 可能携带 Authorization 跟随重定向；只允许选定工作空间的固定端点。
    def process_redirect(self, exc: Exception) -> Exception:
        return exc


def _event_error(stage: str, event: object) -> Exception:
    if not isinstance(event, dict):
        return service_error(stage, detail=event)
    error = event.get('error') or event
    if not isinstance(error, dict):
        return service_error(stage, detail=error)
    code = error.get('code') or error.get('status_code') or error.get('type')
    return service_error(stage, code, (error.get('type'), error.get('message'), error.get('status_code')))


def _endpoint(cfg: AppConfig) -> str:
    c, a, t = cfg.credentials, cfg.audio, cfg.translation
    if cfg.provider != 'qwen' or cfg.model != QWEN_MODEL:
        raise ValueError('千问服务商或模型配置不匹配')
    if c.region not in QWEN_REGIONS:
        raise ValueError('千问地域无效')
    if not valid_workspace(c.workspace):
        raise ValueError('请填写有效的百炼工作空间 ID，而非完整域名')
    if c.app_key or c.access_key or not re.fullmatch(r'[!-~]+', c.api_key or ''):
        raise ValueError('请单独配置千问 API Key')
    if (a.input_sample_rate, a.channels, a.bits, a.output_format, a.output_sample_rate) != (16000, 1, 16, 'pcm', 24000):
        raise ValueError('千问需要 16 kHz 单声道 PCM16 输入、24 kHz PCM 输出')
    if t.mode not in ('s2s', 's2t') or t.target_language == 'zhen' or not t.target_language:
        raise ValueError('请为千问指定单一目标语种')
    if t.mode == 's2s' and t.target_language not in _AUDIO_LANGUAGES:
        raise ValueError('千问不支持该语种的语音输出')
    return f'wss://{c.workspace}.{c.region}.maas.aliyuncs.com/api-ws/v1/realtime?model={QWEN_MODEL}'


class QwenClient:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg.snapshot()
        self.ws: ClientConnection | None = None
        self._ready = False
        self._subtitles: dict[tuple, str] = {}
        self._total: TokenUsage | None = None

    async def connect(self) -> None:
        if self.ws is not None:
            raise RuntimeError('千问连接已打开')
        url = _endpoint(self.cfg)
        try:
            self.ws = await _DirectConnect(
                url, additional_headers={'Authorization': 'Bearer ' + self.cfg.credentials.api_key},
                open_timeout=self.cfg.network.connect_timeout_s, close_timeout=5, max_size=4 * 1024 * 1024,
            )
        except InvalidStatus as exc:
            raise connection_error('千问连接握手', exc) from None
        self._subtitles.clear()
        self._total = None

    def _session(self) -> dict:
        t = self.cfg.translation
        session = {
            'input_modalities': ['audio'],
            'output_modalities': ['text', 'audio'] if t.mode == 's2s' else ['text'],
            'audio': {'input': {'format': {'type': 'pcm', 'sample_rate': 16000}}},
            'translation': {'language': t.target_language},  # 3.8 自动识别源语言。
        }
        if t.mode == 's2s' and t.voice_clone:
            session['audio']['output'] = {'voice': 'default'}
            session.update(enable_voice_clone=True, voice_clone_options={'frequency': 'once'})
        return session

    async def _send(self, event: dict) -> None:
        if self.ws is None:
            raise RuntimeError('千问尚未连接')
        try:
            await asyncio.wait_for(self.ws.send(json.dumps(event)), self.cfg.network.send_timeout_s)
        except ConnectionClosed as exc:
            raise connection_error('千问发送' if self._ready else '千问会话', exc) from None

    async def _recv(self) -> dict:
        if self.ws is None:
            raise RuntimeError('千问尚未连接')
        try:
            data = json.loads(await self.ws.recv())
        except ConnectionClosed as exc:
            raise connection_error('千问会话接收', exc) from None
        if not isinstance(data, dict) or not isinstance(data.get('type'), str):
            raise RuntimeError('千问返回无效事件')
        return data

    async def _expect(self, expected: str) -> None:
        data = await self._recv()
        if data['type'] != expected:
            raise _event_error(f'千问会话握手未确认 {expected}', data)
        if data.get('session', {}).get('model', QWEN_MODEL) != QWEN_MODEL:
            raise ValueError('千问返回的会话模型不匹配')

    async def start_session(self) -> None:
        await asyncio.wait_for(self._handshake(), self.cfg.network.session_timeout_s)

    async def _handshake(self) -> None:
        await self._expect('session.created')
        await self._send({'type': 'session.update', 'session': self._session()})
        await self._expect('session.updated')
        self._ready = True

    async def send_audio(self, pcm_bytes: bytes) -> None:
        if not self._ready:
            raise RuntimeError('千问会话未就绪或已结束输入')
        await self._send({'type': 'input_audio_buffer.append', 'audio': base64.b64encode(pcm_bytes).decode('ascii')})

    async def finish_session(self) -> None:
        if self._ready:
            self._ready = False
            await self._send({'type': 'session.finish'})

    async def close(self) -> None:
        ws, self.ws = self.ws, None
        self._ready = False
        self._subtitles.clear()
        if ws is not None:
            await ws.close()

    def _usage_delta(self, usage: dict | None) -> TokenUsage | None:
        # response.done 的三项是会话累计值；重复、倒序、不完整的快照不可再次累加。
        if not usage:
            return None
        try:
            inputs, outputs = usage['input_tokens_details'], usage['output_tokens_details']
            values = (inputs['audio_tokens'], outputs['text_tokens'],
                      outputs['audio_tokens'] if self.cfg.translation.mode == 's2s' else 0)
        except (KeyError, TypeError):
            return None
        if any(type(n) is not int or n < 0 for n in values):
            return None
        total = TokenUsage(*values)
        if self._total == total:
            return None
        old = self._total or TokenUsage()
        delta = (total.input_audio - old.input_audio, total.output_text - old.output_text,
                 total.output_audio - old.output_audio)
        if min(delta) < 0:
            return None
        self._total = total
        return TokenUsage(*delta)

    def _subtitle(self, data: dict, stream: str, suffix: str) -> TranslationEvent | None:
        key = (stream, data.get('item_id') or data.get('response_id'), data.get('content_index', 0))
        if suffix == 'delta':
            text = self._subtitles.get(key, '') + data['delta']
            self._subtitles[key] = text
            return TranslationEvent(kind=_SUBTITLES[stream], text=text)
        if suffix in ('completed', 'done'):
            partial = self._subtitles.pop(key, '')
            return TranslationEvent(kind=_SUBTITLES[stream], text=data.get('transcript') or data.get('text') or partial,
                                    is_definite=True)
        return None

    async def iter_events(self) -> AsyncIterator[TranslationEvent]:
        # 语音检测期间长时间无事件是正常的。松键后由流水线限制等待尾音的时间。
        while True:
            data = await self._recv()
            kind = data['type']
            stream, _, suffix = kind.rpartition('.')
            if kind == 'session.finished':
                self._ready = False
                yield TranslationEvent(kind='session_finished')
                return
            if kind in ('error', _ASR + '.failed'):
                self._ready = False
                # 不把未受信任的服务端原文（可能含请求内容）写入错误日志或账本。
                stage = '千问语音识别失败' if stream == _ASR else '千问会话错误'
                yield TranslationEvent(kind='error', message=str(_event_error(stage, data)))
                return
            if kind == 'response.audio.delta':
                yield TranslationEvent(kind='audio', audio=base64.b64decode(data['delta'], validate=True))
            elif stream in _SUBTITLES:
                event = self._subtitle(data, stream, suffix)
                if event is not None:
                    yield event
            elif kind == 'response.done':
                response = data['response']
                usage = self._usage_delta(response.get('usage'))
                if usage is not None:
                    yield TranslationEvent(kind='usage', usage=usage)
                if response.get('status', 'completed') != 'completed':
                    self._ready = False
                    detail = response.get('status_details') or response
                    yield TranslationEvent(kind='error', message=str(_event_error('千问翻译未完成', detail)))
                    return
