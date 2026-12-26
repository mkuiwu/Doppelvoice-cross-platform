"""独立会议字幕后台会话。

该模块不使用麦克风权限；音频由指定应用采集（``audio.mac_meeting.capture``）或
虚拟音频线路采集（``audio.line_capture.capture_line``）提供，并以 16 kHz 单声道
PCM16 交给已有翻译客户端。UI 线程只调用同步的 start/stop/poll。
"""
from __future__ import annotations

import asyncio
import math
import queue
import threading
from array import array
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any

from doppelvoice.config import AppConfig
from doppelvoice.engine.base import TranslationEvent
from doppelvoice.engine.connection import open_session
from doppelvoice.engine.factory import create_client, session_config
from doppelvoice.engine.pricing import estimate, price
from doppelvoice.engine.usage import TokenUsage
from doppelvoice.gui.usage_history import UsageLedger, new_record
from doppelvoice.pipeline.timing import StreamProgress, open_until_stopped, run_until_stopped, timed, upload
from doppelvoice.utils.log import safe_error_message

_QUEUE_SIZE = 128
_TEST_SECONDS = 5.0
_CHUNK_BYTES_PER_SECOND = 16000 * 2


class MeetingSession:
    """可独立启停的会议字幕会话，和发言会话使用不同的事件循环及客户端。"""

    def __init__(self, ledger: UsageLedger):
        self.ledger = ledger
        self.mode = "idle"
        self.level = 0.0
        self.seconds = 0.0
        self.error = ""
        self.message = "待机"
        self.monitor_error = ""

        self._lock = threading.RLock()
        self._events: queue.Queue[TranslationEvent] = queue.Queue(maxsize=_QUEUE_SIZE)
        self._audio: queue.Queue[bytes] = queue.Queue(maxsize=_QUEUE_SIZE)
        self._accept_audio = False
        self._stop_thread = threading.Event()
        self._loop = asyncio.new_event_loop()
        self._thread: threading.Thread | None = None
        self._future = None
        self._recorded = False
        self._started_at = ""
        self._cfg: AppConfig | None = None
        self._bundle_id = ""
        self._sent_bytes = 0
        self._received_bytes = 0
        self._tokens = TokenUsage()
        self._client: Any = None
        self._closed = False
        self._generation = 0
        self._has_text = False
        self._reported = False
        self._source_kind = "app"
        self._monitor_device = ""
        self._peak = 0.0
        self._test_summary = ""

    def _ensure_loop(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run_loop, name="DoppelvoiceMeeting", daemon=True)
            self._thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_forever()
        finally:
            pending = asyncio.all_tasks(self._loop)
            for task in pending:
                task.cancel()
            if pending:
                self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self._loop.close()

    def _put_event(self, event: TranslationEvent) -> None:
        if event.kind == "target_text" and event.text:
            self._has_text = True
        if event.kind == "usage" and event.usage is not None:
            self._reported = True
        try:
            self._events.put_nowait(event)
        except queue.Full:
            # UI 落后时丢弃最旧的字幕增量，绝不阻塞音频采集线程。
            try:
                self._events.get_nowait()
                self._events.put_nowait(event)
            except queue.Empty:
                pass

    def _on_pcm(self, pcm: bytes, generation: int | None = None) -> None:
        """供采集线程调用；只接收 PCM，不执行网络操作。"""
        if not isinstance(pcm, (bytes, bytearray, memoryview)):
            return
        data = bytes(pcm)
        if not data or len(data) % 2:
            return
        samples = array('h', data)
        rms = math.sqrt(sum(x * x for x in samples) / len(samples)) / 32768.0
        with self._lock:
            if (generation is not None and generation != self._generation) or not self._accept_audio or self._closed:
                return
            self.level = min(1.0, math.sqrt(rms))
            self._peak = max(self._peak, self.level)
            self.seconds += len(samples) / 16000.0
            if self._cfg is None:  # 检测不缓存任何音频包。
                return
            try:
                self._audio.put_nowait(data)
            except queue.Full:
                # 有界队列满时丢弃当前帧；不阻塞采集，也不重传。
                return

    async def _capture(self, bundle_id: str, stopped: asyncio.Event, generation: int) -> None:
        if self._source_kind == "device":
            from doppelvoice.audio.line_capture import capture_line
            await capture_line(
                bundle_id, lambda pcm: self._on_pcm(pcm, generation), stopped,
                monitor_name=self._monitor_device, on_monitor_error=self._set_monitor_error,
            )
            return
        from doppelvoice.audio.mac_meeting import capture

        await capture(bundle_id, lambda pcm: self._on_pcm(pcm, generation), stopped)

    def _set_monitor_error(self, message: str) -> None:
        with self._lock:
            self.monitor_error = message

    async def _send_audio(self, capture_done: asyncio.Event, stopped: asyncio.Event) -> None:
        assert self._client is not None
        while True:
            if stopped.is_set():
                # stop() 后不再上传已排队音频。
                while True:
                    try:
                        self._audio.get_nowait()
                    except queue.Empty:
                        return
            try:
                pcm = await asyncio.to_thread(self._audio.get, True, 0.1)
            except queue.Empty:
                if capture_done.is_set():
                    return
                continue
            with self._lock:
                allowed = self._accept_audio and not stopped.is_set()
            if not allowed:
                continue
            await upload(self._client, pcm, self._cfg.network)
            self._sent_bytes += len(pcm)

    async def _receive(self, stopped: asyncio.Event, progress: StreamProgress) -> None:
        assert self._client is not None
        async for event in self._client.iter_events():
            progress.observe(event)
            if event.kind == "audio" and event.audio:
                self._received_bytes += len(event.audio)
            if event.kind == "usage" and event.usage is not None:
                self._tokens = self._tokens + event.usage
            if event.kind in ('source_text', 'target_text', 'usage'):
                self._put_event(event)
            if event.kind == "error":
                stopped.set()
                raise RuntimeError(event.message or '会议字幕服务返回错误，请检查服务商设置和额度。')
            if event.kind == "session_finished":
                if not stopped.is_set() and not self._finishing:
                    raise RuntimeError('会议字幕会话提前结束，请手动重新开始。')
                stopped.set()
                return
        raise RuntimeError('字幕会话接收中断，未收到会话结束确认。')

    async def _run_network(self, cfg: AppConfig, stopped: asyncio.Event) -> None:
        if stopped.is_set():
            raise asyncio.CancelledError
        self._client = await open_until_stopped(open_session(session_config(cfg), create_client), stopped)
        if self._client is None or stopped.is_set() or self._stop_thread.is_set():
            raise asyncio.CancelledError
        progress = StreamProgress(cfg)
        self._finishing = False
        self._put_event(TranslationEvent(kind="session_started"))
        with self._lock:
            if self.mode == "starting":
                self.mode = "running"
                self.message = "正在采集 · 会议字幕已连接"
        capture_done = asyncio.Event()

        async def capture_wrapper() -> None:
            try:
                await self._capture(self._bundle_id, stopped, self._generation)
            finally:
                capture_done.set()

        capture_task = asyncio.create_task(capture_wrapper())
        sender_task = asyncio.create_task(self._send_audio(capture_done, stopped))
        receiver_task = asyncio.create_task(self._receive(stopped, progress))
        stop_task = asyncio.create_task(stopped.wait())
        tasks = (capture_task, sender_task, receiver_task, stop_task)
        try:
            # Sender can finish first on a normal stop while ScreenCaptureKit
            # is still detaching. Do not mistake that for a network failure.
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            await timed(capture_task, cfg.audio.capture_timeout_s, '应用音频采集停止超时。')
            if receiver_task.done():
                receiver_task.result()
                return
            await timed(sender_task, cfg.network.send_timeout_s, '会议音频发送超时，未自动重传。')
            self._finishing = True
            await progress.finish(self._client, receiver_task)
        finally:
            stopped.set()
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_local(self, stopped: asyncio.Event) -> None:
        if stopped.is_set():
            return
        with self._lock:
            if self.mode != "stopping":
                self.mode = "test"
            self.message = "仅本地电平检测 · 5 秒后自动结束"
        capture_task = asyncio.create_task(self._capture(self._bundle_id, stopped, self._generation))
        try:
            try:
                await asyncio.wait_for(asyncio.shield(capture_task), timeout=_TEST_SECONDS)
            except asyncio.TimeoutError:
                stopped.set()
                await asyncio.wait_for(capture_task, timeout=3.0)
        finally:
            if not capture_task.done():
                capture_task.cancel()
            await asyncio.gather(capture_task, return_exceptions=True)
        if self.seconds < 0.2:
            self._test_summary = '未收到有效音频帧，请检查虚拟音频设备是否已加载。'
        elif self._peak < 0.005:
            self._test_summary = '已连接输入设备但未检测到声音 · 请确认会议软件正在播放且扬声器已选到该设备。'
        else:
            self._test_summary = f'已检测到会议声音 · 电平正常（峰值 {self._peak:.0%}）'
        self.message = self._test_summary

    def _record(self, status: str, error: str = "") -> None:
        if self._cfg is None or self._recorded:
            return
        self._recorded = True
        cfg = self._cfg
        error = safe_error_message(RuntimeError(error)) if error else ""
        try:
            cost = price(cfg.provider, cfg.credentials.region, self._tokens) if self._reported \
                else estimate(cfg.provider, cfg.credentials.region, self._sent_bytes / _CHUNK_BYTES_PER_SECOND, 0.0)
        except Exception:
            cost = 0.0
        estimated_cost = 0.0 if self._reported else cost
        self.ledger.record(new_record(
            mode="captions", status=status, started_at=self._started_at, tokens=self._tokens,
            provider=cfg.provider, model=cfg.model, region=cfg.credentials.region,
            direction=cfg.direction, recorded_seconds=self._sent_bytes / _CHUNK_BYTES_PER_SECOND, cost=cost,
            estimated_cost=estimated_cost, reported=self._reported,
            sent_bytes=self._sent_bytes, received_bytes=self._received_bytes, error=error,
            input_device=self._bundle_id,
        ))

    def _monitor_level(self, rms: float, duration: float) -> None:
        with self._lock:
            if self.mode == 'monitor':
                self.level = min(1.0, math.sqrt(rms))
                self.seconds += duration
                self.message = '正在收听会议原声 · 仅本机，不上传、不计费'

    async def _worker(self, bundle_id: str, cfg: AppConfig | None, monitor: bool = False) -> None:
        stopped = asyncio.Event()
        self._worker_stopped = stopped
        if self._stop_thread.is_set():
            stopped.set()
        try:
            if monitor:
                from doppelvoice.audio.line_capture import run_monitor
                await asyncio.to_thread(run_monitor, bundle_id, self._monitor_device,
                                        self._stop_thread, self._monitor_level)
                return
            if cfg is None:
                await self._run_local(stopped)
            else:
                await run_until_stopped(self._run_network(cfg, stopped), stopped, cfg.network.tail_limit_s)
            if cfg is not None:
                status = ('success' if self._has_text else 'no_output' if self._sent_bytes else 'cancelled')
                self._record(status)
        except asyncio.CancelledError:
            if cfg is not None:
                self._record("cancelled")
            raise
        except Exception as exc:
            safe = safe_error_message(exc)
            with self._lock:
                self.error = safe or ('原声监听失败' if monitor else '会议字幕会话失败')
                self.message = ('原声监听已停止 · ' if monitor else '会议字幕已停止 · ') + self.error
            if cfg is not None:
                self._record("error", safe)
        finally:
            with self._lock:
                self._accept_audio = False
            while True:
                try:
                    self._audio.get_nowait()
                except queue.Empty:
                    break
            if self._client is not None:
                try:
                    await asyncio.wait_for(self._client.close(), timeout=3.0)
                except Exception:
                    pass
                self._client = None
            self._cfg = None

    def start(self, bundle_id: str, cfg: AppConfig | None, *, source_kind: str = 'app',
              monitor_device: str = '') -> None:
        self._start(bundle_id, cfg, source_kind, monitor_device, False)

    def start_monitor(self, input_name: str, monitor_device: str) -> None:
        """Start a continuous local line-to-headphones route, never a translation session."""
        from doppelvoice.audio.mac_monitor import FOLLOW
        from doppelvoice.audio.routing import is_local_output, is_virtual_device
        if not input_name or not is_virtual_device(input_name):
            raise ValueError('请选择会议虚拟音频输入。')
        if not monitor_device or monitor_device in ('off', FOLLOW) or not is_local_output(monitor_device):
            raise ValueError('请先选择已连接的实体耳机。')
        self._start(input_name, None, 'device', monitor_device, True)

    def _start(self, bundle_id: str, cfg: AppConfig | None, source_kind: str,
               monitor_device: str, monitor: bool) -> None:
        with self._lock:
            if self._closed or self.mode != "idle":
                if monitor:
                    raise ValueError('请先停止当前监听、音频检测或字幕。')
                return
            self._bundle_id = bundle_id
            self._source_kind = source_kind
            self._monitor_device = '' if monitor_device in ('', 'off') else monitor_device
            if cfg is not None:
                # 会议字幕永远是文本输出；不复用发言会话的 s2s/设备路由设置。
                self._cfg = replace(
                    cfg.snapshot(),
                    audio=replace(cfg.audio, input_sample_rate=16000, channels=1, bits=16),
                    translation=replace(cfg.translation, mode="s2t"),
                )
            else:
                self._cfg = None
            self._events = queue.Queue(maxsize=_QUEUE_SIZE)
            self._audio = queue.Queue(maxsize=_QUEUE_SIZE)
            self._stop_thread.clear()
            self._accept_audio = not monitor
            self._recorded = False
            self._generation += 1
            self._has_text = False
            self._reported = False
            self._started_at = datetime.now().astimezone().isoformat(timespec="seconds")
            self._sent_bytes = self._received_bytes = 0
            self._tokens = TokenUsage()
            self.level = self.seconds = 0.0
            self.error = ""
            self.monitor_error = ""
            self._peak = 0.0
            self._test_summary = ""
            if monitor:
                self.message = '正在连接会议原声 · 仅本机'
                self.mode = 'monitor'
            else:
                self.message = "正在启动会议字幕…" if cfg is not None else "正在启动本地电平检测…"
                self.mode = "starting" if cfg is not None else "test"
            self._ensure_loop()
            self._future = asyncio.run_coroutine_threadsafe(self._worker(bundle_id, self._cfg, monitor), self._loop)

    def stop(self) -> None:
        with self._lock:
            if self.mode in ('idle', 'stopping'):
                return
            self._accept_audio = False
            self._stop_thread.set()
            self.message = '正在停止原声监听…' if self.mode == 'monitor' else '正在停止会议字幕…'
            self.mode = "stopping"
            stopped = getattr(self, "_worker_stopped", None)
        if stopped is not None:
            self._loop.call_soon_threadsafe(stopped.set)

    def poll(self, on_event: Callable[[TranslationEvent], None] | None = None) -> None:
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                break
            if on_event is not None:
                on_event(event)
        future = self._future
        if future is not None and future.done() and self._events.empty():
            with self._lock:
                if self.mode != "idle":
                    self.mode = "idle"
                    if self._test_summary and not self.error:
                        self.message = self._test_summary
                    elif not self.error:
                        self.message = "已停止"
                    self._test_summary = ""
                    self._future = None
                    self._bundle_id = ""

    def close(self) -> None:
        if self._closed:
            return
        self.stop()
        future = self._future
        if future is not None:
            try:
                future.result(timeout=20)
            except Exception:
                future.cancel()
        self._closed = True
        if self._thread is None:
            self._loop.close()
            return
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)
