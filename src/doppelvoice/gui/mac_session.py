"""Cocoa / Qt 共用单次发言控制；历史模块名保留以兼容 Mac 入口。"""
from __future__ import annotations

import asyncio
import queue
import sys
import threading
import time
from dataclasses import replace

import numpy as np
import sounddevice as sd
from loguru import logger

from doppelvoice.audio.devices import list_devices
from doppelvoice.audio.diagnostics import AudioStats
from doppelvoice.audio.selfcheck import run_selfcheck
from doppelvoice.config import AppConfig, Credentials
from doppelvoice.engine.doubao import TranslationEvent
from doppelvoice.engine.usage import TokenUsage
from doppelvoice.engine.warm import WarmConnection
from doppelvoice.gui.env_io import has_credentials
from doppelvoice.pipeline.ptt import _devices, run_press
from doppelvoice.pipeline.raw import run_raw
from doppelvoice.utils.log import safe_error_message

OUTPUT = 'BlackHole 2ch'
MAX_HOLD = 180  # 防止键盘断连或误触导致长期开麦


def play_test_tone():
    """只在指定虚拟设备上发出两声提示音，绝不回落到默认扬声器。"""
    dev = next((d for d in list_devices() if d.name == OUTPUT and d.max_output_channels >= 2), None)
    if dev is None:
        raise RuntimeError('未找到 BlackHole 2ch，请确认已安装并重启工具')
    rate = int(dev.default_samplerate)
    t = np.arange(rate // 2) / rate
    notes = [0.2 * np.sin(2 * np.pi * hz * t) * np.hanning(len(t)) for hz in (440, 660)]
    stereo = np.repeat(np.concatenate(notes)[:, None], 2, axis=1).astype('float32')
    with sd.OutputStream(device=dev.index, samplerate=rate, channels=2, dtype='float32') as out:
        out.write(stereo)


class PressController:
    def __init__(self, output_device: str | None = None):
        self.output_device = output_device
        self._idle_message = '待机 · 按住右 Alt 说话' if sys.platform == 'win32' else '待机 · 按住右 Option 说话'
        self.mode = 'idle'
        self.message = self._idle_message
        self.error = ''
        self.source = self.target = ''
        self.seconds_in = self.seconds_out = 0.0
        self.raw_seconds = 0.0
        self.stats = AudioStats()
        self._cancel_check = threading.Event()
        self.tokens = TokenUsage()
        self.reports = self.unreported = 0
        self._reported = False
        self._estimated = 0.0
        self._warm = WarmConnection()
        self._preheat = None
        self.reuse = False
        self._blocked_until_up = False
        self._events = queue.SimpleQueue()
        self._future = None
        self._finishing_mode = None
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name='Doppelvoice', daemon=True)
        self._thread.start()

    def _run(self):
        try:
            self._loop.run_forever()
        finally:
            pending = asyncio.all_tasks(self._loop)
            for task in pending:
                task.cancel()
            if pending:
                self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self._loop.close()

    @property
    def cost(self):
        return self.tokens.price + self._estimated

    def prepare(self, cfg: AppConfig | None, enabled: bool):
        """只预热传输层，不创建翻译会话，也不发送静音。"""
        self.reuse = enabled
        if self._preheat:
            self._preheat.cancel()
            self._preheat = None
        if enabled and cfg and has_credentials(cfg.credentials):
            self.message = '正在预热连接 · 未开麦'
            self._preheat = asyncio.run_coroutine_threadsafe(self._warm.prepare(cfg.snapshot()), self._loop)
        else:
            asyncio.run_coroutine_threadsafe(self._warm.close(), self._loop)

    def check_connection(self, cfg: AppConfig):
        if self.mode != 'idle':
            return
        self.stats = AudioStats()
        self.mode = 'check'
        self.error = ''
        self._finishing_mode = None
        self.message = '正在验证豆包同传 · 不开麦'
        self._future = asyncio.run_coroutine_threadsafe(self._check(cfg.snapshot()), self._loop)

    async def _check(self, cfg):
        start = time.monotonic()
        client = await self._warm.start(cfg)
        try:
            elapsed = round((time.monotonic() - start) * 1000)
            await asyncio.wait_for(client.finish_session(), 3)
            # 无音频时服务器可能返回空音频错误。鉴权只以 SessionStarted 为准。
            async def ended():
                async for event in client.iter_events():
                    if event.kind in ('session_finished', 'error'):
                        return event.kind == 'session_finished'
            try:
                if await asyncio.wait_for(ended(), timeout=2) and self.reuse:
                    self._warm.keep(client)
                    client = None
            except asyncio.TimeoutError:
                pass
            return elapsed
        finally:
            if client is not None:
                await client.close()

    def key(self, translation: bool, raw: bool, cfg: AppConfig | None, *, enabled: bool = True):
        """只响应新按下。组合键变化、对话框或收尾期间不自动切换或重新开麦。"""
        desired = 'raw' if raw else ('hold' if translation else None)
        if self.mode in ('hold', 'raw') and (not enabled or desired != self.mode):
            self.stop()
        if desired and not self._blocked_until_up and enabled and self.mode == 'idle':
            if raw or (cfg is not None and has_credentials(cfg.credentials)):
                self.start(cfg, desired)
            else:
                self.message = '按键已识别 · 请先载入豆包同传密钥'
        self._blocked_until_up = bool(desired)
        if self.mode in ('hold', 'raw', 'manual', 'preview') and time.monotonic() >= self._deadline:
            self.stop()

    def selfcheck(self, cfg: AppConfig):
        if self.mode != 'idle':
            return
        self.mode = 'selfcheck'
        self.error = self.source = self.target = ''
        self._finishing_mode = None
        self.message = '准备录制 5 秒 · 本机回放，不上传'
        self.stats = AudioStats(stage='opening')
        self._cancel_check = threading.Event()
        # 只传设备配置；录制前再次强制本地路由，不能触碰虚拟输出和翻译凭据。
        audio = replace(cfg.audio, output_mode='local', output_device=None, stats=self.stats)
        self._future = asyncio.run_coroutine_threadsafe(
            self._selfcheck(audio, self._cancel_check), self._loop)

    async def _selfcheck(self, audio, stopped):
        mic, output = _devices(audio)
        if not stopped.is_set():
            await run_selfcheck(mic, output, stopped, audio.stats)

    def start(self, cfg: AppConfig | None, mode: str):
        if self.mode != 'idle':
            return
        local_voice = mode in ('raw', 'preview')
        if local_voice:
            # 本地直通根本不需要凭据，连会话快照也不传入密钥。
            cfg = AppConfig(credentials=Credentials()) if cfg is None else replace(cfg, credentials=Credentials())
            if mode == 'preview':
                cfg = replace(cfg, audio=replace(cfg.audio, output_mode='local'))
        elif cfg is None or not has_credentials(cfg.credentials):
            return
        output = self.output_device or (cfg.audio.output_device if sys.platform == 'win32' else OUTPUT)
        self.stats = AudioStats(stage='opening')
        cfg = replace(cfg, audio=replace(cfg.audio, output_device=output, stats=self.stats),
                      translation=replace(cfg.translation, mode='s2s'))
        self.source = self.target = ''
        self.error = ''
        self.mode = mode
        self._finishing_mode = None
        self.message = '正在打开麦克风（原声直通）…' if local_voice else '正在打开麦克风…'
        self._deadline = time.monotonic() + MAX_HOLD
        self._release = asyncio.Event()
        self._reported = False
        if local_voice:
            task = self._raw(cfg, self._release)
        elif self.reuse:
            task = run_press(cfg, self._release, self._event, warm=self._warm)
        else:
            task = run_press(cfg, self._release, self._event)
        self._future = asyncio.run_coroutine_threadsafe(task, self._loop)

    async def _raw(self, cfg: AppConfig, released: asyncio.Event):
        # 设备枚举和失败都在后台处理，确保缺少虚拟声卡时也能恢复到待机。
        mic, output = _devices(cfg.audio)
        return await run_raw(cfg, released, mic, output)

    def _event(self, event: TranslationEvent):
        if event.kind in ('capture_started', 'session_started', 'source_text', 'target_text', 'usage'):
            self._events.put(event)

    def stop(self):
        if self.mode == 'selfcheck':
            self._cancel_check.set()
            self.message = '正在取消自检…'
            return
        if self.mode in ('hold', 'raw', 'manual', 'preview'):
            finishing_mode = self.mode
            was_raw = self.mode in ('raw', 'preview')
            if self.mode in ('hold', 'raw'):
                self._blocked_until_up = True
            self.mode = 'finishing'
            self._finishing_mode = finishing_mode
            self.message = '已松麦 · 正在排空原声尾帧…' if was_raw else '已松麦 · 正在接收并播放剩余译音…'
            self._loop.call_soon_threadsafe(self._release.set)

    def tone(self):
        if self.mode == 'idle':
            self.stats = AudioStats()
            self.mode = 'tone'
            self.error = ''
            self._finishing_mode = None
            self.message = '正在向 BlackHole 发送两声测试音…'
            self._future = asyncio.run_coroutine_threadsafe(asyncio.to_thread(play_test_tone), self._loop)

    def poll(self, on_event=None):
        if self._preheat and self._preheat.done():
            preheat, self._preheat = self._preheat, None
            if not preheat.cancelled():
                failed = preheat.exception() is not None
                if self.mode == 'idle':
                    self.message = ('预热失败 · 发言时重新连接' if failed else
                                    '预热成功 · 空闲 60 秒后自动释放')
        if self._future is None:
            return
        if self.mode == 'selfcheck' and not self._cancel_check.is_set():
            if self.stats.stage == 'recording':
                self.message = '请正常说话 · 录满 5 秒后自动回放'
            elif self.stats.stage == 'replay':
                self.message = '录音结束 · 请听耳机里的回放'
        elif self.mode in ('raw', 'preview') and self.stats.recorded_seconds:
            self.message = ('正在试听原声 · 点击「停止试听」结束' if self.mode == 'preview'
                            else '原声直通 · 不经过豆包')
        done = self._future.done()
        while not self._events.empty():
            ev = self._events.get_nowait()
            if ev.kind == 'usage' and ev.usage is not None:
                self._reported = True
                self.reports += 1
                self.tokens = self.tokens + ev.usage
            if on_event is not None:
                on_event(ev)
            if ev.text and ev.kind == 'source_text':
                self.source = ev.text
            if ev.text and ev.kind == 'target_text':
                self.target = ev.text
            if self.mode in ('hold', 'manual'):
                if ev.kind == 'capture_started':
                    self.message = '正在采集 · 正在连接豆包'
                elif ev.kind == 'session_started':
                    self.message = '正在采集 · 已连接豆包'
        if not done:
            return
        try:
            result = self._future.result()
            completed_mode = self._finishing_mode or self.mode
            if completed_mode == 'selfcheck':
                if self._cancel_check.is_set():
                    self.stats.stage = 'cancelled'
                    self.message = '自检已取消'
                elif self.stats.quiet:
                    self.message = '录音接近静音 · 请换一个麦克风并检查输入音量'
                elif self.stats.peak_output > .001:
                    self.message = '已送出回放 · 若没听到，请检查所选耳机和音量'
                else:
                    self.message = '没有检测到有效回放信号，请检查输入和输出设备'
            elif completed_mode == 'check':
                self.message = f'同传鉴权成功 · 会话就绪 {result} ms · 未发送音频'
            elif completed_mode == 'tone':
                self.message = '测试音已发送 · 请检查 Zoom 麦克风电平或回放'
            elif completed_mode in ('raw', 'preview'):
                self.raw_seconds += float(result)
                self.message = ('原声输入接近静音 · 请换麦克风再试' if self.stats.quiet else
                                '待机 · 原声直通已结束')
            else:
                sent, played = result
                self.seconds_in += sent
                self.seconds_out += played
                if not self._reported and (sent or played):
                    self.unreported += 1
                    self._estimated += TokenUsage(sent * 6.25, 0, played * 25).price
                self.message = (self._idle_message if played else
                                '输入接近静音 · 请换麦克风再试' if self.stats.quiet else
                                '已上传但未收到译音 · 请用完整短句再试' if sent else
                                '未上传音频 · 请等显示采集中后再说话')
        except Exception as exc:
            self.stats.stage = 'error'
            logger.exception('Audio session failed, mode={}', self.mode)
            self.error = safe_error_message(exc) or '请检查网络、密钥和音频设备'
            self.message = '失败 · ' + self.error
        finally:
            if self.stats.stage not in ('idle', 'cancelled', 'error'):
                self.stats.stage = 'done'
            if self.stats.stage != 'idle':
                logger.info('Audio diagnostics: mode={} stage={} captured_s={:.2f} input_peak={:.5f} '
                            'output_peak={:.5f} sent_bytes={} received_bytes={}',
                            self._finishing_mode or self.mode, self.stats.stage, self.stats.recorded_seconds,
                            self.stats.peak_input, self.stats.peak_output, self.stats.sent, self.stats.received)
            self._future = None
            self.mode = 'idle'

    def close(self):
        if not self._thread.is_alive():
            return
        self.stop()
        # 退出时不让后台线程继续采集，正常停止请使用 stop() 并等待排空。
        cleanup = asyncio.run_coroutine_threadsafe(self._warm.close(), self._loop)
        cleanup.add_done_callback(lambda _: self._loop.call_soon_threadsafe(self._loop.stop))
        self._thread.join(timeout=1)
