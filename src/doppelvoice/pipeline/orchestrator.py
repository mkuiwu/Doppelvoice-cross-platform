"""
流水线编排：采集 → WebSocket 发送；WebSocket 接收 → 播放 + 字幕打印。
具备：优雅退出、上传前有限重试、指标周期打印。
"""
from __future__ import annotations

import asyncio
import signal
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional, Protocol

from loguru import logger

from doppelvoice.audio.capture import MicCapture
from doppelvoice.audio.diagnostics import AudioStats
from doppelvoice.audio.debug_output import translated_wav
from doppelvoice.audio.opus_decoder import OggOpusDecoder
from doppelvoice.audio.playback import RoutedPlayback, VirtualMicPlayback
from doppelvoice.pipeline.ptt import _devices
from doppelvoice.pipeline.timing import StreamProgress, open_until_stopped, run_until_stopped, timed, upload
from doppelvoice.engine.base import TranslationClient, TranslationEvent
from doppelvoice.engine.connection import open_session
from doppelvoice.engine.factory import create_client, session_config
from doppelvoice.engine.pricing import estimate, price
from doppelvoice.engine.usage import TokenUsage
from doppelvoice.config import AppConfig

Playback = RoutedPlayback | VirtualMicPlayback


class _FatalRemote(Exception):
    """服务端致命错误（鉴权/参数/权限/音频格式）——不重连，直接退出。"""
    def __init__(self, code: Optional[int], message: Optional[str]):
        super().__init__(f"FATAL remote code={code} msg={message}")
        self.code = code
        self.message = message


@dataclass
class _ReceiverContext:
    """_receiver_loop 内部跨多个 handler 的可变状态。"""
    decoder: Optional["OggOpusDecoder"]
    playback_sr: int
    dump_root: Optional[Path]
    sentence_idx: int = 0
    chunk_count_this_sentence: int = 0
    in_sentence: bool = False
    logged_first_audio: bool = False


# 区分服务端临时错误与配置错误；已建立的翻译会话均不重发。
_TRANSIENT_CODES = {
    0,         # 未填
    11301,     # LIMIT_QPS
    11303,     # SERVER_BUSY
    21100,     # ERROR_PROCESSING
    21200,     # TIMEOUT_WAITING
    21201,     # TIMEOUT_PROCESSING
    21300,     # INTERRUPTED
    21701,     # AUDIO_DOWNLOAD_FAIL
    29900,     # ERROR_UNKNOWN（可能是瞬时）
}


class EventBus(Protocol):
    """供 GUI 订阅事件。"""
    def emit(self, ev: TranslationEvent) -> None: ...


def _drain_queue(q: asyncio.Queue) -> int:
    """清空队列，返回丢弃的元素数。"""
    n = 0
    while True:
        try:
            q.get_nowait()
            n += 1
        except asyncio.QueueEmpty:
            break
    return n


class Orchestrator:
    def __init__(self, cfg: AppConfig, event_bus: Optional[EventBus] = None):
        # 关键：拍快照。子 config (audio/translation/network) 是 frozen 的，
        # GUI 后续 `cfg.audio = replace(..)` 不会影响我们这份会话。
        self.cfg = session_config(cfg)
        self.stats = AudioStats(stage='opening')
        self.tokens = TokenUsage()
        self.reports = 0
        self.estimated_cost = 0.0
        self._billing_start = None
        self.cfg.audio = replace(self.cfg.audio, stats=self.stats)
        self.event_bus = event_bus
        self._stop = asyncio.Event()
        self._metrics_task: Optional[asyncio.Task] = None
        # 暴露给 GUI 读取 peak_level（替代了之前的独立 mic meter 流）
        self.capture: Optional[MicCapture] = None
        self.playback: Optional[Playback] = None

    @property
    def cost(self) -> float:
        return price(self.cfg.provider, self.cfg.credentials.region, self.tokens) + self.estimated_cost

    def current_cost(self) -> float:
        if self._billing_start is None:
            return self.cost
        sent, decoded, reports = self._billing_start
        if reports != self.reports:
            return self.cost
        return self.cost + estimate(self.cfg.provider, self.cfg.credentials.region,
                                    (self.stats.sent - sent) / (2 * self.cfg.audio.input_sample_rate),
                                    self.stats.decoded_seconds - decoded)

    def stop(self) -> None:
        """线程安全：供 GUI / 外部代码触发优雅停机。"""
        self._stop.set()

    def _emit_status(self, key: str, msg: str) -> None:
        if self.event_bus is not None and hasattr(self.event_bus, "status"):
            try:
                self.event_bus.status.emit(key, msg)
            except Exception:
                logger.debug("event_bus.status.emit failed", exc_info=True)

    async def run(self) -> None:
        loop = asyncio.get_running_loop()

        for sig_name in ("SIGINT", "SIGTERM"):
            if hasattr(signal, sig_name):
                try:
                    loop.add_signal_handler(getattr(signal, sig_name), self._stop.set)
                except NotImplementedError:
                    pass

        self._emit_status("opening_audio", "打开音频设备…")
        mic = None
        if self.cfg.audio.output_mode == 'meeting':
            playback = VirtualMicPlayback(self.cfg.audio)
            playback.start()
        else:
            mic, output = _devices(self.cfg.audio)
            playback = RoutedPlayback(self.cfg.audio)
            playback.start(output)
        self.playback = playback

        capture_q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=max(
            50, int(self.cfg.network.startup_timeout_s * 1000 / self.cfg.audio.chunk_ms) + 2))
        capture = MicCapture(self.cfg.audio, capture_q, loop)
        try:
            capture.start(device=mic)
        except Exception:
            playback.stop()
            self.playback = None
            raise
        self.capture = capture
        self._emit_status("audio_ready", "音频就绪")

        self._metrics_task = asyncio.create_task(self._metrics_loop(playback, capture_q))

        try:
            if not self._stop.is_set():
                await run_until_stopped(self._one_session(capture_q, playback), self._stop,
                                        self.cfg.network.tail_limit_s)
        except _FatalRemote as exc:
            raise RuntimeError(exc.message or '翻译服务拒绝请求。') from None
        finally:
            if self._metrics_task:
                self._metrics_task.cancel()
                await asyncio.gather(self._metrics_task, return_exceptions=True)
            capture.stop()
            playback.stop()
            self.capture = None
            self.playback = None
            self.stats.stage = 'done'
            logger.info("已退出")

    async def _one_session(self, capture_q: asyncio.Queue[bytes], playback: Playback) -> None:
        _drain_queue(capture_q)
        playback.flush()

        client = None
        tasks = []
        self._billing_start = (self.stats.sent, self.stats.decoded_seconds, self.reports)
        try:
            self._emit_status("ws_connecting", "连接翻译服务…")
            self.stats.stage = 'connecting'
            client = await open_until_stopped(open_session(self.cfg, create_client), self._stop)
            if client is None or self._stop.is_set():
                return
            self.stats.stage = 'connected'
            progress = StreamProgress(self.cfg)
            self._emit_status("running", "运行中")

            async def finish_input():
                await self._stop.wait()
                if self.capture is not None:
                    await self.capture.finish()
                await capture_q.put(b'')

            sender = asyncio.create_task(self._sender_loop(client, capture_q), name="sender")
            receiver = asyncio.create_task(self._receiver_loop(client, playback, progress), name="receiver")
            stopper = asyncio.create_task(finish_input(), name="stopper")
            tasks = [sender, receiver, stopper]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)

            # Stop capture, send the queued tail, then receive final audio AND usage.
            if self._stop.is_set() and not receiver.done():
                await timed(stopper, self.cfg.audio.capture_timeout_s, '麦克风采集停止超时。')
                await timed(sender, self.cfg.network.send_timeout_s, '音频发送超时，未自动重传。')
                await progress.finish(client, receiver)
                await playback.drain()
                return

            # Give an in-flight service rejection priority over a generic socket failure.
            if sender in done and receiver not in done and not self._stop.is_set():
                await asyncio.wait((receiver,), timeout=1.5)

            for task in (receiver, sender, stopper):
                if task.done():
                    task.result()
            await playback.drain()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            # Estimate only when this session received no billing report.
            self.estimated_cost += self.current_cost() - self.cost
            self._billing_start = None
            if client is not None:
                await client.close()

    async def _sender_loop(self, client: TranslationClient, capture_q: asyncio.Queue[bytes]) -> None:
        """Only Doubao uses silence keepalives; b'' marks the end of captured audio."""
        chunk_samples = int(self.cfg.audio.input_sample_rate * self.cfg.audio.chunk_ms / 1000)
        silence = b"\x00\x00" * chunk_samples
        keepalive_s = self.cfg.audio.keepalive_ms / 1000
        now = asyncio.get_running_loop().time
        last_frame, last_duration = now(), self.stats.recorded_seconds
        while True:
            try:
                chunk = await asyncio.wait_for(capture_q.get(), timeout=min(keepalive_s, self.cfg.audio.capture_timeout_s))
                last_frame = now()
            except asyncio.TimeoutError:
                # MicCapture counts even frames removed by local silence filtering.
                # Quiet audio is not a failed input device.
                if self.stats.recorded_seconds != last_duration:
                    last_frame, last_duration = now(), self.stats.recorded_seconds
                if not self._stop.is_set() and now() - last_frame >= self.cfg.audio.capture_timeout_s:
                    raise TimeoutError('麦克风采集超时，请检查输入设备。')
                if self.cfg.provider != 'doubao' or self._stop.is_set():
                    continue
                chunk = silence
            if not chunk:
                return
            self.stats.mark_send()
            await upload(client, chunk, self.cfg.network)
            self.stats.sent += len(chunk)

    async def _receiver_loop(self, client: TranslationClient, playback: Playback, progress: StreamProgress) -> None:
        """收事件主循环。具体每种事件分发给 _handle_* 协助函数，避免一个 80+ 行
        多重嵌套的 if/elif 大锅。"""
        ctx = _ReceiverContext(
            decoder=OggOpusDecoder() if self.cfg.audio.output_format == "ogg_opus" else None,
            playback_sr=playback.device_sample_rate,
            dump_root=(
                self.cfg.log_dir / "sentences" / time.strftime("%Y%m%d_%H%M%S")
                if self.cfg.dump_audio_to_disk else None
            ),
        )
        logger.info('Receiver: {} {} -> {} Hz', self.cfg.provider, self.cfg.audio.output_format, ctx.playback_sr)

        # Opus already saves each received sentence on explicit opt-in.
        with translated_wav(self.cfg, self.cfg.audio.output_sample_rate) as save:
            await self._receive_events(client, playback, ctx, save, progress)

    async def _receive_events(self, client, playback, ctx, save, progress):
        async for ev in client.iter_events():
            progress.observe(ev)
            kind = ev.kind
            if kind == "audio" and ev.audio:
                self.stats.received += len(ev.audio)
                self._handle_audio(ev, ctx, playback)
                if ctx.decoder is None:
                    save(ev.audio)
            elif kind in ("sentence_start", "sentence_end", "tts_ended"):
                self._handle_sentence(ev, ctx, playback)
            elif kind in ("target_text", "source_text"):
                self._handle_subtitle(ev)
            elif kind == "error":
                self._handle_error(ev)  # 抛 _FatalRemote / RuntimeError
            elif kind == "session_finished":
                if not self._stop.is_set():
                    raise RuntimeError('同传会话提前结束，请手动重新开始。')
                if ctx.decoder and ctx.decoder.has_data():
                    self._drain_sentence(ctx, playback, suffix='_end')
                logger.info('Translation session finished')
                return
            elif kind == "usage":
                if ev.usage is not None:
                    self.tokens = self.tokens + ev.usage
                    self.reports += 1
        raise ConnectionError('翻译服务未返回会话结束事件')

    # ── _receiver_loop 的协助函数 ──

    def _handle_audio(
        self, ev: TranslationEvent, ctx: "_ReceiverContext", playback: Playback
    ) -> None:
        if not ctx.logged_first_audio:
            logger.info('First translated audio bytes={} format={}', len(ev.audio), self.cfg.audio.output_format)
            ctx.logged_first_audio = True
        if self.event_bus is not None:
            self.event_bus.emit(ev)
        if ctx.decoder is not None:
            ctx.decoder.feed(ev.audio)
            ctx.chunk_count_this_sentence += 1
        else:
            playback.push_pcm(ev.audio)
            self.stats.add_decoded(len(ev.audio) / (2 * self.cfg.audio.output_sample_rate))

    def _handle_sentence(
        self, ev: TranslationEvent, ctx: "_ReceiverContext", playback: Playback
    ) -> None:
        if ctx.decoder is None:
            return
        if ev.kind == "sentence_start":
            ctx.decoder.reset()
            ctx.in_sentence = True
            ctx.chunk_count_this_sentence = 0
            logger.debug("sentence_start")
            return

        if ev.kind == "sentence_end":
            ctx.in_sentence = False
            if not ctx.decoder.has_data():
                logger.debug(f"sentence_end 但无数据（chunks={ctx.chunk_count_this_sentence}）")
                return
            self._drain_sentence(ctx, playback, suffix="")
            return

        # tts_ended：flush 残留
        if ev.kind == "tts_ended" and ctx.decoder.has_data():
            self._drain_sentence(ctx, playback, suffix="_endflush")

    def _drain_sentence(
        self, ctx: "_ReceiverContext", playback: Playback, *, suffix: str
    ) -> None:
        ctx.sentence_idx += 1
        blob_size = ctx.decoder.size()
        dump_path = (
            ctx.dump_root / f"{ctx.sentence_idx:03d}{suffix}.ogg"
            if ctx.dump_root is not None else None
        )
        pcm = ctx.decoder.drain(ctx.playback_sr, dump_path=dump_path)
        if not pcm:
            logger.warning(
                f"[sent #{ctx.sentence_idx}{suffix}] 解码失败 "
                f"({ctx.chunk_count_this_sentence} chunks / {blob_size} B)"
            )
            return
        playback.push_pcm_at_device_rate(pcm)
        self.stats.add_decoded(len(pcm) / (2 * ctx.playback_sr))
        logger.info(
            f"[sent #{ctx.sentence_idx}{suffix}] {ctx.chunk_count_this_sentence} chunks / "
            f"{blob_size} B ogg → {len(pcm)} B PCM @ {ctx.playback_sr}Hz "
            f"({len(pcm) // 2 / ctx.playback_sr:.2f}s)"
        )

    def _handle_subtitle(self, ev: TranslationEvent) -> None:
        if not (ev.text or "").strip():
            return  # 服务端 VAD 误触发会发空 start/end 对
        is_target = ev.kind == "target_text"
        if self.cfg.log_subtitle_text:
            tag = ("译文" if is_target else "原文") + ("" if ev.is_definite else "·")
            (logger.info if is_target else logger.debug)(f"[{tag}] {ev.text}")
        elif is_target:
            logger.info(f"[译文{'·终' if ev.is_definite else '·'}] ({len(ev.text)} chars)")
        if self.event_bus is not None:
            self.event_bus.emit(ev)

    def _handle_error(self, ev: TranslationEvent) -> None:
        logger.error('Translation service error event={} code={}', ev.raw_event, ev.status_code)
        if ev.status_code in _TRANSIENT_CODES:
            raise RuntimeError(ev.message or '翻译服务暂时不可用，请稍后再试。')
        raise _FatalRemote(ev.status_code, ev.message)

    async def _metrics_loop(self, playback: Playback, cap_q: asyncio.Queue[bytes]) -> None:
        try:
            while not self._stop.is_set():
                await asyncio.sleep(5)
                logger.info(
                    f"[metrics] capture_q={cap_q.qsize()}/{cap_q.maxsize} "
                    f"playback_buf={playback.buffer_depth_ms()}ms"
                )
        except asyncio.CancelledError:
            pass
