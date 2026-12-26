"""macOS monitor choices. Bind each new stream to a concrete device, never index -1."""
import sounddevice as sd

from doppelvoice.audio.devices import list_unique_devices
from doppelvoice.audio.mac_devices import bluetooth_input, default_output
from doppelvoice.audio.routing import is_local_output, preferred_monitor

FOLLOW = '跟随系统默认输出'


def bluetooth_warning(audio, meeting=None):
    """Warn before a duplex profile switch; never change the user's device."""
    mic = bluetooth_input(audio.input_device)
    if not mic:
        return ''
    listening = {default_output()[0]}
    if audio.output_mode != 'meeting':
        listening.add(audio.monitor_device)
    if meeting and meeting.source_kind == 'device':
        listening.add(meeting.monitor_device)
    if mic not in listening:
        return ''
    return '蓝牙耳机同时收音和播放，可能断音。建议改用电脑内置麦克风。'


def refresh_portaudio():
    # query_devices() alone reuses the table built by Pa_Initialize. The panel
    # only calls this on the main thread with both audio controllers idle.
    if sd._initialized > 1:
        raise RuntimeError('Audio library has other owners')
    if sd._initialized:
        sd._terminate()
    sd._initialize()


def monitor_choices(names, selected, *, meeting=False, suggest=True):
    name, headphones = default_output()
    available = headphones and name in names and is_local_output(name)
    current = name if available else '未检测到默认耳机'
    first = ('不监听原声（仅字幕）', 'off') if meeting else ('请选择耳机…', None)
    items = [first, (f'{FOLLOW}（{current}）', FOLLOW)] + [(v, v) for v in names]
    if not selected and suggest:
        selected = (name if available else preferred_monitor(names)) or first[1]
    return items, selected


def resolve_monitor(selected):
    if selected != FOLLOW:
        return selected
    name, headphones = default_output()
    if not headphones or not is_local_output(name):
        raise ValueError('系统默认输出不是已识别的耳机。为防外放，请连接耳机或在设置中手动选择输出。')
    try:
        outputs = [d for d in list_unique_devices('output') if d.name == name]
    except (sd.PortAudioError, OSError) as exc:
        raise ValueError('读取默认耳机失败，请在音频空闲后刷新设备。') from exc
    if len(outputs) != 1 or len(outputs[0].all_indices) != 1:
        raise ValueError('无法唯一确定默认耳机，请在音频空闲后刷新设备。')
    return name
