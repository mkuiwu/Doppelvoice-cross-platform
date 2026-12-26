"""在发言控制器的事件循环中暂存一个空闲 WebSocket，不缓存翻译会话。"""
from __future__ import annotations

import asyncio

from doppelvoice.config import AppConfig
from doppelvoice.engine.connection import connection_error, discard_client, open_session
from doppelvoice.engine.doubao import DoubaoClient


class WarmConnection:
    def __init__(self, idle_seconds: float = 60):
        self.idle_seconds = idle_seconds
        self._idle: DoubaoClient | None = None
        self._expiry: asyncio.TimerHandle | None = None
        self._opening: asyncio.Task | None = None
        self._enabled = True

    def _pop(self):
        if self._expiry:
            self._expiry.cancel()
            self._expiry = None
        client, self._idle = self._idle, None
        return client

    def _expire(self):
        client = self._pop()
        if client:
            asyncio.create_task(client.close())

    async def close(self):
        self._enabled = False
        opening = self._opening
        if opening is not None:
            opening.cancel()
            await asyncio.gather(opening, return_exceptions=True)
        client = self._pop()
        if client:
            await client.close()

    def keep(self, client: DoubaoClient):
        # 只在尚未开始会话或收到 SessionFinished 之后调用。不能把最后一帧留在模板里。
        client.reset_session()
        if not self._enabled:
            asyncio.create_task(client.close())
            return
        self._expire()
        self._idle = client
        self._expiry = asyncio.get_running_loop().call_later(self.idle_seconds, self._expire)

    async def prepare(self, cfg: AppConfig):
        await self.close()
        if cfg.provider != 'doubao':
            return
        self._enabled = True
        client = DoubaoClient(cfg)
        self._opening = asyncio.current_task()
        deadline = asyncio.get_running_loop().time() + cfg.network.startup_timeout_s
        try:
            await asyncio.wait_for(client.connect(), min(cfg.network.connect_timeout_s, cfg.network.startup_timeout_s))
            self.keep(client)
        except asyncio.CancelledError:
            await discard_client(client, deadline)
            raise
        except Exception as exc:
            await discard_client(client, deadline)
            raise connection_error('豆包预热连接', exc) from None
        finally:
            self._opening = None

    async def start(self, cfg: AppConfig) -> DoubaoClient:
        if cfg.provider != 'doubao':
            raise ValueError('Only Doubao supports connection reuse')
        return await open_session(cfg, DoubaoClient, take_cached=lambda: self._take_cached(cfg))

    async def _take_cached(self, cfg: AppConfig) -> DoubaoClient | None:
        # Waiting for an in-flight preheat and starting a cached session both count
        # towards the first attempt. A cancelled background preheat is not an error.
        if self._opening is not None:
            result, = await asyncio.gather(self._opening, return_exceptions=True)
            if isinstance(result, Exception):
                raise result
        cached = self._pop()
        if cached is not None:
            if (cached.cfg.credentials == cfg.credentials and cached.cfg.network == cfg.network
                    and cached.ws is not None and cached.ws.close_code is None):
                cached.cfg = cfg
                return cached
            await cached.close()
        return None
