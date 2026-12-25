"""
流水线编排：采集 → WebSocket 发送；WebSocket 接收 → 播放 + 字幕打印。
具备：优雅退出、指数退避重连、指标周期打印。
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
from doppelvoice.engine.base import TranslationClient, TranslationEvent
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


# 只对"瞬时"错误重连（对应 au_base.proto Code 枚举）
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
        # 重连计数：在 SessionStarted 后重置（不是 _one_session 完整跑完才重置），
        # 这样短抖动反复断网时不会指数累积到 30s 黑屏。Receiver loop 会调用 _on_session_started。
        self._reset_attempt: bool = False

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

        capture_q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=50)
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
            attempt = 0
            while not self._stop.is_set():
                self._reset_attempt = False
                try:
                    await self._one_session(capture_q, playback)
                    attempt = 0  # 成功完整跑完重置退避
                except (_FatalRemote, ValueError) as e:
                    raise RuntimeError(str(e)) from e
                except Exception as e:
                    if self._stop.is_set():
                        raise
                    if self._reset_attempt:
                        # SessionStarted 已发生过 → 这次断的是稳定会话，按"新一轮"算
                        attempt = 1
                    else:
                        attempt += 1
                    if self.cfg.network.reconnect_max_retries and attempt > self.cfg.network.reconnect_max_retries:
                        logger.error(f"超过最大重连次数 {self.cfg.network.reconnect_max_retries}，退出")
                        raise
                    delay = min(
                        self.cfg.network.reconnect_base_s * (2 ** (attempt - 1)),
                        self.cfg.network.reconnect_max_s,
                    )
                    logger.error(f"会话异常: {e!r}；{delay:.1f}s 后重连 (#{attempt})")
                    try:
                        await asyncio.wait_for(self._stop.wait(), timeout=delay)
                        break
                    except asyncio.TimeoutError:
                        continue
        finally:
            if self._metrics_task:
                self._metrics_task.cancel()
            capture.stop()
            playback.stop()
            self.capture = None
            self.playback = None
            self.stats.stage = 'done'
            logger.info("已退出")

    async def _one_session(self, capture_q: asyncio.Queue[bytes], playback: Playback) -> None:
        _drain_queue(capture_q)
        playback.flush()

        client = create_client(self.cfg)
        tasks = []
        self._billing_start = (self.stats.sent, self.stats.decoded_seconds, self.reports)
        try:
            self._emit_status("ws_connecting", "连接翻译服务…")
            self.stats.stage = 'connecting'
            await client.connect()
            self._emit_status("session_starting", "建立会话…")
            await client.start_session()
            self.stats.stage = 'connected'
            # SessionStarted 拿到 → 标记本次会话已"稳定"。
            # 后续若断线，退避计数从 1 起，而不是从上次累加（避免短抖动 → 30s 黑屏）。
            self._reset_attempt = True
            self._emit_status("running", "运行中")

            async def finish_input():
                await self._stop.wait()
                if self.capture is not None:
                    await self.capture.finish()
                await capture_q.put(b'')

            sender = asyncio.create_task(self._sender_loop(client, capture_q), name="sender")
            receiver = asyncio.create_task(self._receiver_loop(client, playback), name="receiver")
            stopper = asyncio.create_task(finish_input(), name="stopper")
            tasks = [sender, receiver, stopper]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)

            # Stop capture, send the queued tail, then receive final audio AND usage.
            if self._stop.is_set() and not receiver.done():
                await asyncio.wait_for(stopper, 5)
                await asyncio.wait_for(sender, 5)
                await asyncio.wait_for(client.finish_session(), 5)
                await asyncio.wait_for(receiver, 15)
                await playback.drain()
                return

            # 竞争处理：sender 先失败时，服务端的 SessionFailed/SessionCanceled/error
            # 可能还在接收缓冲里没被读取。给 receiver 一个短窗口读完终态帧再取消，
            # 避免 fatal 分类被 sender 的普通异常吞掉（致错误码变成瞬时重连）
            if sender in done and receiver not in done and not self._stop.is_set():
                try:
                    await asyncio.wait_for(asyncio.shield(receiver), timeout=1.5)
                except asyncio.TimeoutError:
                    pass
                except Exception:
                    pass  # receiver 抛异常不在这层处理，交给后面统一 raise

            for task in (receiver, sender, stopper):
                if task.done():
                    task.result()
            await playback.drain()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            # A reconnect starts a new billing session; estimate only missing sessions.
            self.estimated_cost += self.current_cost() - self.cost
            self._billing_start = None
            await client.close()

    async def _sender_loop(self, client: TranslationClient, capture_q: asyncio.Queue[bytes]) -> None:
        """Only Doubao uses silence keepalives; b'' marks the end of captured audio."""
        chunk_samples = int(self.cfg.audio.input_sample_rate * self.cfg.audio.chunk_ms / 1000)
        silence = b"\x00\x00" * chunk_samples
        keepalive_s = self.cfg.audio.keepalive_ms / 1000
        while True:
            try:
                chunk = await asyncio.wait_for(capture_q.get(), timeout=keepalive_s)
            except asyncio.TimeoutError:
                if self.cfg.provider != 'doubao' or self._stop.is_set():
                    continue
                chunk = silence
            if not chunk:
                return
            self.stats.mark_send()
            await client.send_audio(chunk)
            self.stats.sent += len(chunk)

    async def _receiver_loop(self, client: TranslationClient, playback: Playback) -> None:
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
            await self._receive_events(client, playback, ctx, save)

    async def _receive_events(self, client, playback, ctx, save):
        async for ev in client.iter_events():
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
                if ctx.decoder and ctx.decoder.has_data():
                    self._drain_sentence(ctx, playback, suffix='_end')
                logger.info("会话结束")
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
            logger.info(
                f"首个译音 chunk: {len(ev.audio)} bytes, "
                f"magic={ev.audio[:4]!r}, format={self.cfg.audio.output_format}"
            )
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
        logger.error(
            f"服务端错误 event={ev.raw_event} code={ev.status_code} msg={ev.message!r}"
        )
        # 只白名单里的瞬时错误重连；其它（鉴权/参数/格式）全部 fatal
        if ev.status_code in _TRANSIENT_CODES:
            raise RuntimeError(f"remote transient code={ev.status_code} msg={ev.message}")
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
