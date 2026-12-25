"""跨平台按住说话：一次按键对应一次采集、一次会话，不重连。"""
from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Callable

import sounddevice as sd
from loguru import logger

from doppelvoice.audio.capture import MicCapture
from doppelvoice.audio.debug_output import translated_wav
from doppelvoice.audio.devices import DeviceInfo, find_device, list_devices
from doppelvoice.audio.opus_decoder import OggOpusDecoder
from doppelvoice.audio.playback import RoutedPlayback
from doppelvoice.audio.routing import monitor
from doppelvoice.config import AppConfig, AudioConfig
from doppelvoice.engine.base import TranslationClient, TranslationEvent
from doppelvoice.engine.factory import create_client, session_config
from doppelvoice.engine.warm import WarmConnection
from doppelvoice.pipeline.raw import is_virtual_device, validate_route

_CAPTURE_MS = 20  # 缩小松键时未交付的最后一个硬件块；上行仍按 80ms 组包。
_TAIL_TIMEOUT = 15.0


def _devices(audio: AudioConfig) -> tuple[DeviceInfo, DeviceInfo]:
    if audio.output_mode == 'local':
        output = monitor(audio)
    else:
        output = find_device(audio.output_device, need_output=True) if audio.output_device else None
    if not output:
        raise RuntimeError("未找到所选虚拟输出设备，请检查 CABLE Input 或 BlackHole 2ch")
    if audio.input_device:
        mic = find_device(audio.input_device, need_input=True)
    else:
        # 解析后把索引固定到本次采集，不能在默认输入切换后悄悄录到虚拟麦。
        index = sd.query_devices(kind="input")["index"]
        mic = next((d for d in list_devices() if d.index == index and d.max_input_channels), None)
    if not mic:
        raise RuntimeError("未找到所选麦克风，请重新选择输入设备")
    validate_route(mic, output, audio)
    return mic, output


async def _send(client: TranslationClient, chunks: asyncio.Queue[bytes], first: bytes,
                cfg: AppConfig, finishing: asyncio.Event) -> float:
    # 建连时积压的音频也按实时节奏发送，不突发补发；空字节串表示采集已结束。
    bytes_per_second = cfg.audio.input_sample_rate * 2
    packet_size = bytes_per_second * 80 // 1000
    loop = asyncio.get_running_loop()
    next_send = loop.time()
    sent = 0
    packet = bytearray(first)
    done = False
    while not done or packet:
        while len(packet) < packet_size and not done:
            chunk = await asyncio.wait_for(chunks.get(), timeout=3)
            if chunk:
                packet.extend(chunk)
            else:
                done = True
        if not packet:
            break
        payload = bytes(packet[:packet_size])
        del packet[:packet_size]
        await asyncio.sleep(max(0, next_send - loop.time()))
        next_send = loop.time() + len(payload) / bytes_per_second
        if cfg.audio.stats is not None:
            cfg.audio.stats.mark_send()
        await asyncio.wait_for(client.send_audio(payload), timeout=5)
        sent += len(payload)
        if cfg.audio.stats is not None:
            cfg.audio.stats.sent = sent
    finishing.set()
    await asyncio.wait_for(client.finish_session(), timeout=5)
    return sent / bytes_per_second


async def _receive(client: TranslationClient, playback: RoutedPlayback, cfg: AppConfig,
                   finishing: asyncio.Event, on_event: Callable[[TranslationEvent], None]) -> float:
    decoder = OggOpusDecoder() if cfg.audio.output_format == "ogg_opus" else None
    rate = playback.device_sample_rate if decoder else cfg.audio.output_sample_rate
    with translated_wav(cfg, rate) as save:
        return await _receive_stream(client, playback, cfg, finishing, on_event, decoder, save)


async def _receive_stream(client, playback, cfg, finishing, on_event, decoder, save) -> float:
    seconds = 0.0

    def add_duration(duration: float):
        nonlocal seconds
        seconds += duration
        if cfg.audio.stats is not None:
            cfg.audio.stats.add_decoded(duration)

    async for ev in client.iter_events():
        if ev.kind == "error":
            raise RuntimeError(f"{cfg.provider} 同传错误 {ev.status_code or ''}: {ev.message}")
        if ev.kind == "audio" and ev.audio:
            if cfg.audio.stats is not None:
                cfg.audio.stats.received += len(ev.audio)
            if decoder is None:
                playback.push_pcm(ev.audio)
                save(ev.audio)
                add_duration(len(ev.audio) / 2 / cfg.audio.output_sample_rate)
            else:
                decoder.feed(ev.audio)
        if ev.kind in ("sentence_start", "sentence_end", "tts_ended", "session_finished"):
            if decoder is not None and decoder.has_data():
                pcm = await asyncio.to_thread(decoder.drain, playback.device_sample_rate)
                if not pcm:
                    raise RuntimeError("译音解码失败")
                playback.push_pcm_at_device_rate(pcm)
                save(pcm)
                add_duration(len(pcm) / 2 / playback.device_sample_rate)
        if ev.kind in ("source_text", "target_text", "usage"):
            if cfg.log_subtitle_text and ev.kind != 'usage' and ev.text and ev.is_definite:
                logger.info('Subtitle {}: {}', ev.kind, ev.text)
            on_event(ev)
        if ev.kind == "session_finished":
            if not finishing.is_set():
                raise RuntimeError("同传会话提前结束")
            on_event(ev)
            return seconds
    raise RuntimeError("连接在收到 SessionFinished 前断开")


async def run_press(cfg: AppConfig, released: asyncio.Event,
                    on_event: Callable[[TranslationEvent], None], *,
                    warm: WarmConnection | None = None) -> tuple[float, float]:
    """返回实际发送的单声道输入和解码的译音秒数；出错交给调用方提示。"""
    if released.is_set():
        return 0.0, 0.0
    cfg = session_config(cfg)
    if cfg.provider != 'doubao':
        warm = None
    if cfg.audio.channels != 1 or cfg.audio.bits != 16:
        raise ValueError("按住说话需要 16 位单声道采集")
    mic, output = _devices(cfg.audio)
    # 最多缓冲 25 秒（默认连接与会话握手超时之和为 20 秒）。
    chunks: asyncio.Queue[bytes] = asyncio.Queue(maxsize=25_000 // _CAPTURE_MS)
    capture_cfg = replace(cfg.audio, chunk_ms=_CAPTURE_MS, silence_rms_threshold=0.0)
    capture = MicCapture(capture_cfg, chunks, asyncio.get_running_loop())
    playback = RoutedPlayback(cfg.audio)
    client = None if warm else create_client(cfg)
    tasks: list[asyncio.Task] = []

    async def stop_on_release() -> None:
        await released.wait()
        await capture.finish()
        await chunks.put(b"")

    try:
        playback.start(output)
        await asyncio.sleep(0)  # 处理设备打开期间从 UI 线程投递的松键通知
        if released.is_set():
            return 0.0, 0.0
        capture.start(device=mic)
        await asyncio.sleep(0)
        if released.is_set():
            return 0.0, 0.0
        on_event(TranslationEvent(kind="capture_started"))
        stopper = asyncio.create_task(stop_on_release())
        tasks.append(stopper)
        try:
            first = await asyncio.wait_for(chunks.get(), timeout=3)
        except asyncio.TimeoutError as exc:
            raise RuntimeError('麦克风未返回音频帧，请检查输入设备或权限') from exc
        if not first:
            return 0.0, 0.0

        if cfg.audio.stats is not None:
            cfg.audio.stats.stage = 'connecting'
        if warm:
            client = await warm.start(cfg)
        else:
            await client.connect()
            await client.start_session()
        if cfg.audio.stats is not None:
            cfg.audio.stats.stage = 'connected'
        on_event(TranslationEvent(kind="session_started"))
        finishing = asyncio.Event()
        receiver = asyncio.create_task(_receive(client, playback, cfg, finishing, on_event))

        async def send_and_finish() -> float:
            duration = await _send(client, chunks, first, cfg, finishing)
            # 只限制尾音等待时间，不把按住时间或建连期间缓存的补发时间算进去。
            await asyncio.wait_for(asyncio.shield(receiver), timeout=_TAIL_TIMEOUT)
            return duration

        sender = asyncio.create_task(send_and_finish())
        tasks.extend((receiver, sender))
        # 同时监听三方，任一失败立即退出（即使用户还在按键）。
        input_s, output_s, _ = await asyncio.gather(sender, receiver, stopper)
        await playback.drain()
        if warm:
            warm.keep(client)
            client = None
        return input_s, output_s
    except asyncio.TimeoutError as exc:
        raise TimeoutError(str(exc) or "同传会话超时，请检查网络和音频设备") from exc
    finally:
        capture.stop()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        playback.stop()
        if client is not None:
            await client.close()
