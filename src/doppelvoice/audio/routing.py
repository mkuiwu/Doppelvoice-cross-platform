"""按会话选择输出。试听设备缺失时必须报错，不能改投虚拟麦或系统默认。"""
from __future__ import annotations

import re

from doppelvoice.audio.devices import DeviceInfo, list_devices
from doppelvoice.config import AudioConfig


def is_virtual_device(name: str) -> bool:
    # VB-CABLE 的播放和录音端使用不同索引。兼容 MME 截断、CABLE-A/B 及 MixDesk 虚拟总线。
    return bool(re.search(r'\b(?:BlackHole|MixDesk|CABLE(?:-[A-D])?\s+(?:Input|Output|In|Out))\b',
                          name, re.IGNORECASE))


def is_local_output(name: str) -> bool:
    # 不向常见虚拟设备、多输出聚合设备或会随系统设置变化的别名发送试听音频。
    return bool(name.strip()) and not is_virtual_device(name) and not re.search(
        r'virtual|loopback|voicemeeter|miaowa|qianyan|aggregate|multi.output|soundflower|'
        r'system default|primary sound|sound mapper|虚拟|聚集|聚合|多输出|主声音|声音映射',
        name, re.IGNORECASE)


def preferred_monitor(names: list[str]) -> str | None:
    # 没有耳机时不自动开启外放，避免啸叫。
    return next((name for name in names if is_local_output(name) and
                 re.search(r'耳机|耳機|headphones?|headset|earbuds?|airpods', name, re.I)), None)


def monitor(audio: AudioConfig) -> DeviceInfo:
    name = audio.monitor_device
    if not name or not is_local_output(name):
        raise RuntimeError('请先选择本地试听耳机')
    matches = [d for d in list_devices() if d.name == name and d.max_output_channels > 0]
    if not matches:
        raise RuntimeError('找不到所选试听设备，请连接耳机后重新选择')
    return min(matches, key=lambda d: d.hostapi_name != 'Windows WASAPI')


def output_targets(audio: AudioConfig, primary: DeviceInfo) -> tuple[DeviceInfo, ...]:
    if audio.output_mode == 'local':
        if primary.name != audio.monitor_device or not is_local_output(primary.name):
            raise RuntimeError('本地试听只能使用选定的耳机或扬声器')
        return (primary,)
    if not is_virtual_device(primary.name) or primary.max_output_channels < 1:
        raise RuntimeError('请选择虚拟输出设备（MixDesk X WebRTC、BlackHole 2ch 或 CABLE Input）')
    if audio.output_mode == 'both':
        return primary, monitor(audio)
    return (primary,)
