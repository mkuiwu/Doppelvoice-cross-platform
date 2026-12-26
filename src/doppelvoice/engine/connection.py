"""Bounded setup only. Once a session is returned, it must never be replayed."""
from __future__ import annotations

import asyncio
import errno
import re
import socket
import ssl
from collections.abc import Awaitable, Callable
from typing import TypeVar

from loguru import logger
from websockets.exceptions import ConnectionClosed, InvalidStatus

from doppelvoice.config import AppConfig
from doppelvoice.engine.base import TranslationClient

Client = TypeVar('Client', bound=TranslationClient)


class _Transient(RuntimeError):
    """Safe to retry, but only before any audio has been sent."""


class _Rejected(ValueError):
    """A safe, local message for a non-retryable service rejection."""


def _rejection(stage: str, detail: str) -> _Rejected | None:
    """A permanent denial takes precedence even inside a generic transport error."""
    text = re.sub(r'[\s_.-]', '', detail.lower())
    if re.search('certificate|证书', text):
        return _Rejected(f'{stage}：安全连接失败，请检查证书和系统时间')
    if re.search(r'(?<!\d)402(?!\d)|quota|balance|arrear|insufficient(fund|credit)|payment|billing|overdue|欠费|余额|配额|额度', text):
        return _Rejected(f'{stage}：请检查账户余额、计费状态和可用配额')
    if re.search(r'(?<!\d)429(?!\d)|ratelimit|toomanyrequests|throttl|concurrenc|限流|频率|并发', text):
        return _Rejected(f'{stage}：请求受限，已触发限流，请稍后再试')
    if re.search(r'(?<!\d)40[13](?!\d)|auth|forbidden|apikey|accesskey|permission|accessdenied|invalidtoken|鉴权|密钥|权限', text):
        return _Rejected(f'{stage}：鉴权失败，请检查密钥、地域和服务权限')
    if re.search(r'(?<!\d)(400|404|422|45000000)(?!\d)|param|invalidrequest|badrequest|参数', text):
        return _Rejected(f'{stage}：请检查模型、语种和请求参数')
    return None


def service_error(stage: str, code: object = None, detail: object = '', *, http: bool = False) -> Exception:
    """Inspect untrusted fields for classification; never interpolate them in a message."""
    key = re.sub(r'[\s_.-]', '', str(code).lower())
    if http and re.fullmatch(r'[1-5][0-9]{2}', key):
        stage += f'（HTTP {key}）'
    rejected = _rejection(stage, f'{key}:{detail}')
    if rejected is not None:
        return rejected
    if key in ('408', '500', '502', '503', '504', 'serviceunavailable', 'internalservererror',
               'gatewaytimeout', 'serveroverloaded', 'requesttimeout'):
        return _Transient(f'{stage}：服务暂时不可用，请稍后再试')
    return _Rejected(f'{stage}：请求未获确认，请检查服务配置')


def connection_error(stage: str, exc: Exception) -> Exception:
    if isinstance(exc, (_Transient, _Rejected)):
        return exc
    if isinstance(exc, InvalidStatus):
        return service_error(stage, exc.response.status_code, http=True)
    if isinstance(exc, ssl.SSLError):
        return _Rejected(f'{stage}：安全连接失败，请检查证书和系统时间')
    if isinstance(exc, ConnectionClosed):
        frame = exc.rcvd or exc.sent
        if frame is not None and frame.code not in (1006, 1012):
            return service_error(stage, frame.code, frame.reason)
        if frame is not None and (rejected := _rejection(stage, frame.reason)):
            return rejected
        return _Transient(f'{stage}：连接中断，请检查网络后重试')
    if rejected := _rejection(stage, str(exc)):
        return rejected
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return _Transient(f'{stage}超时，请检查网络后重试')
    if (isinstance(exc, (ConnectionError, EOFError))
            or isinstance(exc, socket.gaierror) and exc.errno == socket.EAI_AGAIN
            or isinstance(exc, OSError) and exc.errno in (errno.ENETDOWN, errno.ENETUNREACH,
                                                         errno.EHOSTUNREACH, errno.ETIMEDOUT)):
        return _Transient(f'{stage}：网络连接失败，请检查网络后重试')
    if isinstance(exc, ValueError):
        return _Rejected(f'{stage}：请检查服务配置和请求参数')
    return RuntimeError(f'{stage}失败，请检查网络和服务配置')


async def discard_client(client: TranslationClient, deadline: float) -> None:
    # Don't let a stalled close handshake consume another full connection timeout.
    remaining = deadline - asyncio.get_running_loop().time()
    try:
        await asyncio.wait_for(client.close(), max(.001, min(1., remaining)))
    except Exception:
        logger.warning('Failed to close incomplete translation session')


async def open_session(cfg: AppConfig, factory: Callable[[AppConfig], Client], *,
                       take_cached: Callable[[], Awaitable[Client | None]] | None = None) -> Client:
    """One deadline for warm-up, connect, handshake, cleanup and optional backoff."""
    loop = asyncio.get_running_loop()
    network = cfg.network
    start = loop.time()
    deadline = start + network.startup_timeout_s
    provider = '千问' if cfg.provider == 'qwen' else '豆包'
    for attempt in range(1 + network.reconnect_max_retries):
        client = None
        phase = 'connect'
        phase_start = loop.time()
        try:
            if attempt == 0 and take_cached is not None:
                client = await asyncio.wait_for(take_cached(), deadline - loop.time())
            if client is None:
                if loop.time() >= deadline:
                    raise asyncio.TimeoutError
                client = factory(cfg)
                await asyncio.wait_for(client.connect(), min(network.connect_timeout_s, deadline - loop.time()))
            logger.info('Translation connect attempt={} elapsed_ms={:.0f}', attempt + 1,
                        (loop.time() - phase_start) * 1000)
            phase = 'handshake'
            phase_start = loop.time()
            await asyncio.wait_for(client.start_session(), min(network.session_timeout_s, deadline - loop.time()))
            logger.info('Translation handshake attempt={} elapsed_ms={:.0f} startup_ms={:.0f}',
                        attempt + 1, (loop.time() - phase_start) * 1000, (loop.time() - start) * 1000)
            return client
        except asyncio.CancelledError:
            if client is not None:
                await discard_client(client, deadline)
            raise
        except Exception as exc:
            stage = provider + ('连接' if phase == 'connect' else '会话握手')
            error = connection_error(stage, exc)
            if client is not None:
                await discard_client(client, deadline)
            retry = (isinstance(error, _Transient) and attempt < network.reconnect_max_retries
                     and loop.time() + network.reconnect_base_s < deadline)
            logger.warning('Translation {} failed attempt={} elapsed_ms={:.0f} startup_ms={:.0f} retry={}',
                           phase, attempt + 1, (loop.time() - phase_start) * 1000,
                           (loop.time() - start) * 1000, retry)
            if not retry:
                raise error from None
        await asyncio.sleep(network.reconnect_base_s)
