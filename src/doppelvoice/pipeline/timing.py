"""Shared streaming deadlines. Only session setup may retry, never an upload."""
from __future__ import annotations

import asyncio
from collections import Counter

from loguru import logger

from doppelvoice.config import AppConfig
from doppelvoice.engine.base import TranslationEvent


async def timed(operation, seconds, message):
    try:
        return await asyncio.wait_for(operation, seconds)
    except (asyncio.TimeoutError, TimeoutError):
        raise TimeoutError(message) from None


async def upload(client, payload, network):
    try:
        await timed(client.send_audio(payload), network.send_timeout_s, '音频发送超时，未自动重传。')
    except TimeoutError:
        raise
    except OSError:
        raise ConnectionError('音频发送中断，请检查网络。已发送的内容不会重传。') from None


async def run_until_stopped(work, stopped: asyncio.Event, limit: float):
    """A long live session is fine. Bound the whole stop path, including drain."""
    task = asyncio.create_task(work)
    signal = asyncio.create_task(stopped.wait())
    try:
        done, _ = await asyncio.wait((task, signal), return_when=asyncio.FIRST_COMPLETED)
        if task not in done:
            done, _ = await asyncio.wait((task,), timeout=limit)
            if not done:
                raise TimeoutError('会话收尾超过总时限，已停止；部分结果可能不完整。')
        return task.result()
    finally:
        for pending in (task, signal):
            if not pending.done():
                pending.cancel()
        await asyncio.gather(task, signal, return_exceptions=True)


async def open_until_stopped(opening, stopped: asyncio.Event):
    """Cancel setup and retry sleep on stop, closing even a simultaneous success."""
    task = asyncio.create_task(opening)
    signal = asyncio.create_task(stopped.wait())
    claimed = False
    try:
        done, _ = await asyncio.wait((task, signal), return_when=asyncio.FIRST_COMPLETED)
        signal.cancel()
        await asyncio.gather(signal, return_exceptions=True)
        if signal not in done and not stopped.is_set():
            client = task.result()
            claimed = True
            return client
    finally:
        signal.cancel()
        if not claimed:
            task.cancel()
            await asyncio.gather(task, signal, return_exceptions=True)
            if not task.cancelled() and task.exception() is None:
                await task.result().close()
    return None


class StreamProgress:
    """Per-session progress and metadata; never log audio or transcript contents."""
    def __init__(self, cfg: AppConfig):
        self.network = cfg.network
        self.provider = cfg.provider
        self.mode = cfg.translation.mode
        self.started = self.last = asyncio.get_running_loop().time()
        self.counts = Counter()
        self._last_text = {}

    def observe(self, event: TranslationEvent):
        kind = event.kind
        if kind in ('source_text', 'target_text') and event.text and event.text.strip():
            snapshot = (event.text, event.is_definite)
            if self._last_text.get(kind) == snapshot:
                return
            self._last_text[kind] = snapshot
        elif kind in ('usage', 'session_finished'):
            self.counts[kind] += 1
            return
        elif kind != 'audio' or not event.audio:
            return
        self.last = asyncio.get_running_loop().time()
        self.counts[kind] += 1
        if self.counts[kind] == 1:
            logger.debug('First result provider={} kind={} elapsed_ms={}', self.provider,
                         kind, round((self.last - self.started) * 1000))

    def _timeout(self):
        if self.counts['audio'] or (self.mode == 's2t' and self.counts['target_text']):
            return '已收到翻译结果，等待会话结束超时，末段可能不完整。'
        if self.counts['target_text']:
            return '已收到译文，等待译音超时。'
        if self.counts['source_text']:
            return '已收到原文，等待译文超时。'
        return '音频已发送，等待翻译结果超时，未自动重传。'

    async def finish(self, client, receiver: asyncio.Task):
        """Only arm the idle timer after the last audio packet, never on live silence."""
        now = asyncio.get_running_loop().time
        start = now()
        try:
            if not receiver.done():
                await timed(client.finish_session(), self.network.send_timeout_s, '发送会话结束请求超时。')
            self.last = now()
            while not receiver.done():
                remaining = self.last + self.network.tail_idle_s - now()
                if remaining <= 0:
                    raise TimeoutError(self._timeout())
                # A new event can extend the deadline while asleep. Recheck it
                # without cancelling the receiver on the original deadline.
                await asyncio.wait((receiver,), timeout=remaining)
            return receiver.result()
        finally:
            logger.info('Translation tail provider={} mode={} elapsed_ms={} tail_ms={} '
                        'source={} target={} audio={} usage={} terminal={}', self.provider, self.mode,
                        round((now() - self.started) * 1000), round((now() - start) * 1000),
                        self.counts['source_text'], self.counts['target_text'], self.counts['audio'],
                        self.counts['usage'], self.counts['session_finished'])
