"""豆包 AST 2.0 同声传译 WebSocket 客户端（纯 protobuf）。"""
from __future__ import annotations

import asyncio
import uuid
from typing import AsyncIterator, Optional
from urllib.parse import urlparse

import websockets
from loguru import logger
from websockets.exceptions import ConnectionClosed, InvalidStatus

from doppelvoice.engine.base import TranslationEvent
from doppelvoice.engine.connection import connection_error, service_error
from doppelvoice.engine.protocol import ast_pb, STATUS_SUCCESS, EventType
from doppelvoice.engine.usage import TokenUsage
from doppelvoice.config import AppConfig

# 单帧上限：正常 TTSResponse 一般 1-50KB，4MB 留足余量。
# 帮 ParseFromString 抵御恶意服务端构造的超大 protobuf。
_MAX_FRAME_BYTES = 4 * 1024 * 1024

# 允许的 WS hostname 白名单：防止 .env 注入恶意 URL 把凭据发到攻击者。
_ALLOWED_WS_HOSTS = {
    "openspeech.bytedance.com",
}


def _validate_ws_url(url: str) -> None:
    """拒绝 wss 之外的 scheme 和白名单外的 hostname。"""
    parsed = urlparse(url)
    if parsed.scheme != "wss":
        raise ValueError("WS URL must use wss://")
    host = parsed.hostname or ""
    if host not in _ALLOWED_WS_HOSTS and not any(
        host.endswith("." + h) for h in _ALLOWED_WS_HOSTS
    ):
        raise ValueError("WS hostname not in allowed list")


class DoubaoClient:
    def __init__(self, cfg: AppConfig):
        if cfg.provider != 'doubao':
            raise ValueError('Doubao requires its own credentials')
        self.cfg = cfg
        self.ws: Optional[websockets.WebSocketClientProtocol] = None
        self.session_id: str = ""
        self.connection_id: str = ""
        self._sequence: int = 0
        # send_audio 模板：会话开始后构建一次，每次只改 binary_data 再 SerializeToString
        self._audio_req: Optional[ast_pb.TranslateRequest] = None

    # ── 连接 ──
    async def connect(self) -> None:
        # 关键：连接前校验 URL，防止 .env 注入把密钥发到攻击者
        _validate_ws_url(self.cfg.network.ws_url)
        cred = self.cfg.credentials
        self.connection_id = str(uuid.uuid4())
        headers = {
            "X-Api-Resource-Id": cred.resource_id,
            "X-Api-Connect-Id": self.connection_id,
            "X-Control-Require-Usage-Tokens-Return": "*",
        }
        if cred.api_key:
            headers["X-Api-Key"] = cred.api_key
        elif cred.app_key and cred.access_key:
            headers["X-Api-App-Key"] = cred.app_key
            headers["X-Api-Access-Key"] = cred.access_key
        else:
            raise RuntimeError("缺少豆包同传密钥，无法建立连接。")
        try:
            self.ws = await websockets.connect(
                self.cfg.network.ws_url,
                additional_headers=headers,
                max_size=_MAX_FRAME_BYTES,
                ping_interval=20,
                ping_timeout=30,
                open_timeout=self.cfg.network.connect_timeout_s,
                close_timeout=5,
            )
        except InvalidStatus as exc:
            raise connection_error('豆包连接握手', exc) from None
        logger.info("✓ ws open connection_id={}", self.connection_id)

    def _next_seq(self) -> int:
        self._sequence += 1
        return self._sequence

    def _fill_request_meta(self, meta) -> None:
        """RequestMeta 只填 SessionID（和官方 demo 对齐；网关层已用 header 鉴权）。"""
        meta.SessionID = self.session_id

    # ── 会话 ──
    def reset_session(self) -> None:
        self._audio_req = None
        self.session_id = ''
        self._sequence = 0

    async def start_session(self) -> None:
        await asyncio.wait_for(self._handshake(), self.cfg.network.session_timeout_s)

    async def _handshake(self) -> None:
        assert self.ws is not None
        self.session_id = str(uuid.uuid4())
        self._sequence = 0
        req = self._build_start_session()
        await self.ws.send(req.SerializeToString())
        logger.debug("sent StartSession session_id={}", self.session_id)

        raw = await self.ws.recv()
        resp = ast_pb.TranslateResponse()
        resp.ParseFromString(raw)
        if resp.response_meta.SessionID and resp.response_meta.SessionID != self.session_id:
            raise RuntimeError('豆包返回的会话编号不匹配')
        status = resp.response_meta.StatusCode
        if resp.event != EventType.SessionStarted or status not in (0, STATUS_SUCCESS):
            raise service_error('豆包会话握手', status, resp.response_meta.Message)
        logger.info("SessionStarted id={}", self.session_id)
        self._audio_req = self._build_audio_template()

    def _build_start_session(self) -> ast_pb.TranslateRequest:
        """对齐官方 ast_demo.py：format=wav, uid=did, 不设 platform。
        denoise 显式发送：默认 false 保留说话人音色细节供零样本克隆。
        """
        a = self.cfg.audio
        t = self.cfg.translation

        req = ast_pb.TranslateRequest()
        self._fill_request_meta(req.request_meta)
        req.event = EventType.StartSession

        req.user.uid = "ast_py_client"
        req.user.did = "ast_py_client"

        req.source_audio.format = "wav"  # 官方 demo 用 "wav"，不是 "pcm"
        req.source_audio.rate = a.input_sample_rate
        req.source_audio.bits = a.bits
        req.source_audio.channel = a.channels

        req.request.mode = t.mode
        req.request.source_language = t.source_language
        req.request.target_language = t.target_language
        if t.speaker_id:
            req.request.speaker_id = t.speaker_id

        # optional bool denoise = 7：显式发送，避免服务端默认（推测 true）磨平音色
        req.denoise = t.denoise

        if t.mode == "s2s":
            req.target_audio.format = a.output_format  # "ogg_opus"
            req.target_audio.rate = a.output_sample_rate
        return req

    def _build_audio_template(self) -> ast_pb.TranslateRequest:
        """预构 TaskRequest 模板：4 个静态字段一次填好，send_audio 只改 binary_data。"""
        a = self.cfg.audio
        req = ast_pb.TranslateRequest()
        self._fill_request_meta(req.request_meta)
        req.event = EventType.TaskRequest
        req.source_audio.format = "wav"
        req.source_audio.rate = a.input_sample_rate
        req.source_audio.bits = a.bits
        req.source_audio.channel = a.channels
        return req

    # ── 发送音频 ──
    async def send_audio(self, pcm_bytes: bytes) -> None:
        """TaskRequest 每包都带完整 source_audio 元数据（官方 demo 做法）。

        复用 _audio_req 模板：每秒 12-13 次调用，省掉每次 protobuf 对象重建。
        """
        assert self.ws is not None
        if self._audio_req is None:
            # 极少分支：start_session 之前就发音频；按老路径建包以保持鲁棒性
            self._audio_req = self._build_audio_template()
        self._audio_req.source_audio.binary_data = pcm_bytes
        await self._send(self._audio_req.SerializeToString())

    async def _send(self, data: bytes) -> None:
        assert self.ws is not None
        try:
            await asyncio.wait_for(self.ws.send(data), self.cfg.network.send_timeout_s)
        except ConnectionClosed as exc:
            raise connection_error('豆包会话发送', exc) from None

    async def finish_session(self) -> None:
        if self.ws is None or not self.session_id:
            return
        req = ast_pb.TranslateRequest()
        self._fill_request_meta(req.request_meta)
        req.event = EventType.FinishSession
        await self._send(req.SerializeToString())
        logger.debug("sent FinishSession")

    async def close(self) -> None:
        if self.ws is None:
            return
        ws, self.ws = self.ws, None
        try:
            await ws.close()
        except Exception:
            logger.debug('WebSocket close failed')

    # ── 接收事件流 ──
    async def iter_events(self) -> AsyncIterator[TranslationEvent]:
        """
        正常结束：收到 SessionFinished/SessionFailed 或调用方 break。
        异常断链：只交给上层安全错误，绝不自动重发音频。
        """
        assert self.ws is not None
        try:
            async for raw in self.ws:
                # 帧大小防御：max_size 已经是网络层兜底，这里再加显式校验
                if isinstance(raw, (bytes, bytearray)) and len(raw) > _MAX_FRAME_BYTES:
                    logger.warning(
                        "oversized frame {} bytes (limit {}), dropping",
                        len(raw), _MAX_FRAME_BYTES,
                    )
                    continue
                try:
                    resp = ast_pb.TranslateResponse()
                    resp.ParseFromString(raw)
                except Exception:
                    logger.warning('Protobuf decode failed')
                    continue
                ev = self._classify(resp)
                if ev is not None:
                    yield ev
        except ConnectionClosed as exc:
            raise connection_error('豆包会话接收', exc) from None

    def _classify(self, resp: "ast_pb.TranslateResponse") -> Optional[TranslationEvent]:
        status = resp.response_meta.StatusCode if resp.HasField("response_meta") else 0
        message = resp.response_meta.Message if resp.HasField("response_meta") else ""
        e = resp.event

        # 错误码（非 0 / 非 20000000）
        if status not in (0, STATUS_SUCCESS) or e in (EventType.SessionFailed, EventType.SessionCanceled):
            safe = service_error('豆包会话错误', status, message)
            return TranslationEvent(kind='error', raw_event=e, status_code=status, message=str(safe))

        if e == EventType.SessionStarted:
            return TranslationEvent(kind="session_started", raw_event=e)
        if e == EventType.SessionFinished:
            return TranslationEvent(kind="session_finished", raw_event=e)

        # 源语字幕
        if e in (EventType.SourceSubtitleStart, EventType.SourceSubtitleResponse, EventType.SourceSubtitleEnd):
            return TranslationEvent(
                kind="source_text",
                text=resp.text,
                raw_event=e,
                is_definite=(e == EventType.SourceSubtitleEnd),
            )
        # 译文字幕
        if e in (EventType.TranslationSubtitleStart, EventType.TranslationSubtitleResponse, EventType.TranslationSubtitleEnd):
            return TranslationEvent(
                kind="target_text",
                text=resp.text,
                raw_event=e,
                is_definite=(e == EventType.TranslationSubtitleEnd),
            )

        # TTS 音频
        if e == EventType.TTSResponse and resp.data:
            return TranslationEvent(kind="audio", audio=resp.data, raw_event=e)

        # TTS 句子边界（需要用于 ogg_opus 累积解码）
        if e == EventType.TTSSentenceStart:
            return TranslationEvent(kind="sentence_start", raw_event=e)
        if e == EventType.TTSSentenceEnd:
            return TranslationEvent(kind="sentence_end", raw_event=e)
        if e == EventType.TTSEnded:
            return TranslationEvent(kind="tts_ended", raw_event=e)
        if e == EventType.UsageResponse:
            usage = TokenUsage.from_billing(resp.response_meta.Billing)
            return TranslationEvent(kind="usage", raw_event=e, usage=usage,
                                    message=str(usage) if usage is not None else 'No token breakdown')
        if e == EventType.AudioMuted:
            return TranslationEvent(kind="raw", raw_event=e)

        logger.debug(f"unhandled event={EventType.Name(e) if e else 'None'}({e})")
        return None
