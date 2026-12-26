#!/usr/bin/env python3
"""Render README macOS screenshots from real AppKit views using sample data only.

Usage: PYTHONPATH=src .venv/bin/python scripts/render_macos_docs_images.py

Safety: never loads .env, real credentials or user defaults; never starts audio or
network sessions; windows are placed far off screen and ordered out immediately.
"""
from __future__ import annotations

import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

import AppKit as A
import objc

from doppelvoice.audio.adelvo_drivers import DriverStatus
from doppelvoice.audio.diagnostics import AudioStats
from doppelvoice.config import AppConfig, AudioConfig, Credentials, TranslationConfig
from doppelvoice.engine.base import TranslationEvent
from doppelvoice.gui import mac_preferences as mp_mod
from doppelvoice.gui.mac_captions import MacCaptions
from doppelvoice.gui.mac_home import SpeechPanel
from doppelvoice.gui.mac_preferences import MacPreferences
from doppelvoice.gui.mac_usage_window import MacUsageWindowController
from doppelvoice.gui.meeting_options import MeetingOptions
from doppelvoice.gui.usage_history import UsageLedger, new_record

OUT_DIR = ROOT / 'docs' / 'images' / 'macos'
SCALE = 2


def memory_defaults():
    class Defaults(dict):
        def dictionaryForKey_(self, key):
            return self.get(key)

        def setObject_forKey_(self, value, key):
            self[key] = value
    return Defaults()


def make_window(w, h):
    window = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        ((0, 0), (w, h)), A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable,
        A.NSBackingStoreBuffered, False)
    window.setReleasedWhenClosed_(False)
    window.setAppearance_(A.NSAppearance.appearanceNamed_(A.NSAppearanceNameAqua))
    return window


def draw_view(view, window, offset=0):
    window.setFrameOrigin_((-20000 - offset * 2500, -20000))
    window.orderBack_(None)
    window.makeFirstResponder_(None)
    window.contentView().layoutSubtreeIfNeeded()
    view.displayIfNeeded()
    bounds = view.bounds()
    rep = view.bitmapImageRepForCachingDisplayInRect_(bounds)
    view.cacheDisplayInRect_toBitmapImageRep_(bounds, rep)
    window.orderOut_(None)
    return rep


def save_png(rep, name):
    data = rep.representationUsingType_properties_(A.NSBitmapImageFileTypePNG, {})
    path = OUT_DIR / name
    data.writeToFile_atomically_(str(path), True)
    print(f'saved {path.relative_to(ROOT)} ({rep.pixelsWide()}x{rep.pixelsHigh()})')


def sample_cfg():
    return AppConfig(
        Credentials(provider='qwen', api_key='sample-key', workspace='ws-demo', region='cn-beijing'),
        audio=AudioConfig(input_device='MacBook Pro 麦克风', output_device='MixDesk X WebRTC',
                          monitor_device='外置耳机', output_mode='meeting'),
        translation=TranslationConfig(source_language='auto', target_language='en', mode='s2s'),
        hotkeys=True,
    )


def make_home():
    cfg = sample_cfg()
    target_obj = A.NSObject.alloc().init()
    window = make_window(504, 646)
    window.setTitleVisibility_(A.NSWindowTitleHidden)
    window.setTitlebarAppearsTransparent_(True)
    panel = SpeechPanel(window, target_obj)
    return cfg, window, panel


def render_overview():
    left_cfg, left_win, left = make_home()
    left_session = SimpleNamespace(mode='idle', stats=AudioStats(), source='', target='',
                                   message='待机 · 按住右 Option 说话', error='', _finishing_mode=None,
                                   current_cost=lambda: 0.0)
    left.owner = SimpleNamespace(
        meeting=SimpleNamespace(mode='idle', level=0., seconds=0., message='待机', error='', monitor_error=''),
        meeting_options=MeetingOptions(source_kind='device', input_device='MixDesk X System'),
        meeting_feed=SimpleNamespace(latest=('', '')),
        captions=SimpleNamespace(panel=SimpleNamespace(isVisible=lambda: False)))
    left.render(left_cfg, left_session, True, 0.1285, '已授权', '已加密保存', None, '')
    left_rep = draw_view(left.window.contentView(), left_win, 1)
    left_win.close()

    right_cfg, right_win, right = make_home()
    stats = AudioStats(stage='connected')
    stats.peak_input, stats.peak_output = 0.16, 0.22
    stats._input = (0.16, time.monotonic())
    stats._output = (0.22, time.monotonic())
    stats.sent, stats.received, stats.decoded_seconds = 384000, 264000, 10.1
    stats.recorded_seconds = 12.4
    right_session = SimpleNamespace(
        mode='manual', stats=stats, source='我们周五先找一小组人试用。',
        target='We’ll test with a small group on Friday.',
        message='正在采集 · 已连接翻译服务', error='', _finishing_mode=None, current_cost=lambda: 0.02336)
    right.owner = SimpleNamespace(
        meeting=SimpleNamespace(mode='running', level=.62, seconds=148,
                                message='正在采集 · 会议字幕已连接', error='', monitor_error=''),
        meeting_options=MeetingOptions(source_kind='device', input_device='MixDesk X System'),
        meeting_feed=SimpleNamespace(latest=('Can we review the timeline on Friday?',
                                             '我们周五能对一下时间安排吗？')),
        captions=SimpleNamespace(panel=SimpleNamespace(isVisible=lambda: True)))
    right.render(right_cfg, right_session, True, 0.1285, '已授权', '已加密保存', None, '')
    right_rep = draw_view(right.window.contentView(), right_win, 2)
    right_win.close()

    margin, gap = 48, 44
    w, h = 504, 646
    total_w = margin * 2 + w * 2 + gap
    total_h = h + margin * 2
    rep = composite([(left_rep, margin, margin, w, h), (right_rep, margin + w + gap, margin, w, h)],
                    total_w, total_h, (0xE8, 0xF0, 0xFD), radius=22)
    save_png(rep, 'overview.png')


def composite(items, width_pt, height_pt, rgb, radius=0):
    rep = A.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, int(width_pt * SCALE), int(height_pt * SCALE), 8, 4, True, False,
        'NSDeviceRGBColorSpace', int(width_pt * SCALE * 4), 32)
    ctx = A.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    A.NSGraphicsContext.saveGraphicsState()
    A.NSGraphicsContext.setCurrentContext_(ctx)
    path = A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
        ((0, 0), (width_pt * SCALE, height_pt * SCALE)), radius * SCALE, radius * SCALE)
    top = A.NSColor.colorWithSRGBRed_green_blue_alpha_(rgb[0]/255, rgb[1]/255, rgb[2]/255, 1)
    bottom = A.NSColor.colorWithSRGBRed_green_blue_alpha_(
        min(1, rgb[0]/255 + .025), min(1, rgb[1]/255 + .015), min(1, rgb[2]/255 + .01), 1)
    A.NSGradient.alloc().initWithStartingColor_endingColor_(bottom, top).drawInBezierPath_angle_(path, 90)
    for item, x, y, w_pt, h_pt in items:
        iw, ih = w_pt * SCALE, h_pt * SCALE
        rect = A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            ((x * SCALE, y * SCALE), (iw, ih)), radius * SCALE, radius * SCALE)
        A.NSGraphicsContext.saveGraphicsState()
        rect.addClip()
        item.drawInRect_(((x * SCALE, y * SCALE), (iw, ih)))
        A.NSGraphicsContext.restoreGraphicsState()
        rect.setLineWidth_(1)
        A.NSColor.colorWithSRGBRed_green_blue_alpha_(.78, .83, .92, 1).setStroke()
        rect.stroke()
    A.NSGraphicsContext.restoreGraphicsState()
    return rep


class DocOwner:
    credential_error = ''

    def __init__(self):
        self.cfg = sample_cfg()
        self.profiles = {'qwen': self.cfg.credentials, 'doubao': Credentials(provider='doubao')}
        self.meeting_options = MeetingOptions(source_kind='device', input_device='MixDesk X System',
                                              monitor_device='外置耳机', provider='qwen', source='auto', target='zh')
        self.meeting = SimpleNamespace(mode='idle', level=0, message='待机', error='', monitor_error='')

    def preferences(self):
        c = self.cfg
        return dict(provider=c.provider, profiles=self.profiles, audio=c.audio, translation=c.translation,
                    warm=False, hotkeys=True, show_source=True, dump_audio_to_disk=False,
                    log_subtitle_text=False, font_size=21)

    def key_status_for(self, provider, meeting=False):
        return '已加密保存'

    def meeting_profile(self, provider):
        return None

    def meeting_apps(self):
        return [('Zoom', 'us.zoom.xos')]

    def caption_style(self):
        return dict(bilingual=True, size=24, source_size=16, opacity=.78, delay=6, time_mode='clock')

    def monitor_outputs(self):
        return ['外置耳机', 'MacBook Pro 扬声器']

    def meeting_line_devices(self):
        return ['MixDesk X System', 'MixDesk X WebRTC', 'BlackHole 2ch']

    def driver_status(self):
        return DriverStatus(True, True, True, True)

    def reset_credentials(self):
        return True

    def save_preferences(self, draft):
        pass

    def probe_preferences(self, draft):
        pass

    def test_preferences(self, draft):
        pass

    def save_meeting(self, *args, **kw):
        pass

    def test_meeting(self, *args, **kw):
        pass

    def cancel_meeting_test(self):
        pass

    def preview_captions(self, style):
        pass

    def end_caption_preview(self):
        pass

    def _cancel_probe(self):
        pass

    def showUsage_(self, sender):
        pass


def render_preferences():
    devices = {
        'input': [SimpleNamespace(name=n) for n in ('MacBook Pro 麦克风', '外置麦克风')],
        'output': [SimpleNamespace(name=n) for n in ('MixDesk X WebRTC', 'MixDesk X System',
                                                    'BlackHole 2ch', '外置耳机', 'MacBook Pro 扬声器')],
    }
    original = mp_mod.list_unique_devices
    mp_mod.list_unique_devices = lambda kind: devices[kind]
    try:
        prefs = MacPreferences.alloc().init()
        prefs.build(DocOwner())
        prefs.window.setFrameOrigin_((-20000, -20000))
        for tab, name in (('audio', 'audio.png'), ('meeting', 'meeting.png'), ('providers', 'providers.png')):
            prefs.load_draft(tab)
            rep = draw_view(prefs.canvas, prefs.window, 3)
            save_png(rep, name)
        prefs.window.close()
    finally:
        mp_mod.list_unique_devices = original


def render_usage():
    with tempfile.TemporaryDirectory() as tmp:
        ledger = UsageLedger(Path(tmp) / 'sample-usage.json')
        now = datetime.now().astimezone()
        rows = []
        for i, days in enumerate((0, 1, 1, 2, 3, 5, 6)):
            started = (now - timedelta(days=days, hours=i % 4, minutes=15)).isoformat(timespec='seconds')
            provider = 'qwen' if i % 3 else 'doubao'
            rows.append(new_record(
                mode='translation', status='success', started_at=started, provider=provider,
                model='qwen3.8-livetranslate-flash-realtime' if provider == 'qwen' else 'seed-liveinterpret-2',
                region='cn-beijing', direction='auto → en' if provider == 'qwen' else 'zh → en',
                recorded_seconds=8 + i * 3, output_seconds=7 + i * 2, sent_bytes=(8 + i * 3) * 32000,
                received_bytes=(7 + i * 2) * 48000, cost=0.0224 + i * 0.006, reported=(i % 2 == 1),
                input_device='MacBook Pro 麦克风', output_device='MixDesk X WebRTC'))
        rows.insert(0, new_record(
            mode='captions', status='success', started_at=(now - timedelta(minutes=2)).isoformat(timespec='seconds'),
            provider='qwen', model='qwen3.8-livetranslate-flash-realtime', region='cn-beijing', direction='auto → zh',
            recorded_seconds=68, sent_bytes=68 * 32000, received_bytes=0, cost=0.0312, reported=True,
            input_device='MixDesk X System'))
        rows.insert(1, new_record(
            mode='translation', status='error', started_at=(now - timedelta(minutes=6)).isoformat(timespec='seconds'),
            provider='qwen', model='qwen3.8-livetranslate-flash-realtime', region='cn-beijing', direction='auto → en',
            recorded_seconds=22.2, output_seconds=10.08, received_bytes=483840, sent_bytes=711680,
            cost=0.03102, reported=True, input_device='MacBook Pro 麦克风', output_device='MixDesk X WebRTC',
            error='译音播放缓存超过 30 秒上限，请暂停发言并检查输出设备。'))
        for r in rows:
            ledger.record(r)

        controller = MacUsageWindowController.alloc().init()
        controller.build(ledger)
        controller.window.setFrameOrigin_((-20000, -20000))
        controller.refresh_view()
        failed_index = next((i for i, (_, row) in enumerate(controller.rows) if row.status == 'error'), 0)
        controller._select(failed_index)
        rep = draw_view(controller.canvas, controller.window, 4)
        save_png(rep, 'usage.png')
        controller.window.close()


def render_floating_captions():
    cfg = sample_cfg()
    captions = MacCaptions.alloc().init()
    host = SimpleNamespace(
        cfg=cfg, session=SimpleNamespace(mode='hold', stats=AudioStats()),
        meeting_options=MeetingOptions(source_kind='device'), meeting=SimpleNamespace(level=.4))
    captions.build(host, defaults=memory_defaults())
    captions.width = 780
    captions.autohide = False
    captions.delay = 0
    captions.sync_mode(host.session)
    feed = captions.speech_feed
    samples = [
        ('We’ll test it with a small group first, then roll it out on Friday.',
         '我们先在小范围测试，周五再正式发布。'),
        ('Please make sure the meeting notes are shared afterwards.',
         '会后请记得把会议纪要同步给大家。'),
        ('Any questions about the release timeline?',
         '关于发布时间，大家还有什么问题吗？'),
    ]
    for src, dst in samples:
        feed.accept(TranslationEvent('source_text', text=src, is_definite=True))
        feed.accept(TranslationEvent('target_text', text=dst, is_definite=True))
    captions.layout()
    content = captions.panel.contentView()
    rep_view = draw_view(content, captions.panel, 5)
    w_pt, h_pt = captions.panel.contentView().bounds().size
    pad = 44
    composed = composite([(rep_view, pad, pad, w_pt, h_pt)], w_pt + pad * 2, h_pt + pad * 2, (0x1B, 0x22, 0x36), radius=22)
    save_png(composed, 'captions.png')
    captions.panel.close()


def main():
    if sys.platform != 'darwin':
        raise SystemExit('This renderer requires macOS AppKit.')
    app = A.NSApplication.sharedApplication()
    app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with objc.autorelease_pool():
        render_overview()
        render_preferences()
        render_usage()
        render_floating_captions()
    return 0


if __name__ == '__main__':
    sys.exit(main())
