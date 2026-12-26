"""Exercise the two native cards offscreen, with no live sessions or defaults."""
import sys
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(sys.platform != 'darwin', reason='AppKit only')


@pytest.fixture
def home():
    import AppKit as A
    from doppelvoice.audio.diagnostics import AudioStats
    from doppelvoice.config import AppConfig, Credentials
    from doppelvoice.gui.mac_home import SpeechPanel
    from doppelvoice.gui.meeting_options import MeetingOptions

    A.NSApplication.sharedApplication()
    window = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        ((0, 0), (504, 646)), A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable,
        A.NSBackingStoreBuffered, False)
    window.setReleasedWhenClosed_(False)
    owner = A.NSObject.alloc().init()
    # Keep all mutable state in a plain Python controller, including the fake floating panel.
    controller = SimpleNamespace(
        meeting=SimpleNamespace(mode='idle', level=0., seconds=0., message='待机', error=''),
        meeting_options=MeetingOptions(app_name='Zoom', bundle_id='us.zoom.xos', source_kind='app'),
        meeting_feed=SimpleNamespace(latest=('', '')),
        captions=SimpleNamespace(panel=SimpleNamespace(isVisible=lambda: False)))
    cfg = AppConfig(Credentials(), warm=False)
    speech = SimpleNamespace(mode='idle', stats=AudioStats(), source='', target='',
                             message='待机 · 按住右 Option 说话', error='', current_cost=lambda: 0.)
    panel = SpeechPanel(window, owner)
    panel.owner = controller

    def render(permission='已授权', override=None):
        panel.render(cfg, speech, True, .03248, permission, '等待快捷键', override, '')

    try:
        yield panel, controller, speech, render
    finally:
        window.close()


def test_speech_and_meeting_controls_are_independent(home):
    panel, owner, speech, render = home
    speech.mode, speech.source, speech.target = 'manual', '我的发言', 'My speech'
    render()
    assert panel.manual.title() == '停止翻译' and panel.meeting_toggle.isEnabled()
    assert panel.meeting_toggle.title().strip() == '开始字幕'
    assert not panel.settings.isEnabled() and panel.meeting_settings.isEnabled()
    view = panel.window.contentView()
    assert view.bounds().size == (504, 646)
    for btn, action in ((panel.manual, 'toggleMic:'), (panel.secondary, 'secondary:'),
                        (panel.meeting_toggle, 'meetingToggle:'), (panel.captions, 'toggleCaptions:'),
                        (panel.meeting_app, 'meetingPreferences:'), (panel.meeting_settings, 'meetingPreferences:')):
        assert btn.action() == action
        point = btn.convertPoint_toView_((20, 15), view.superview())
        assert view.hitTest_(point) is btn

    owner.meeting.mode = 'running'
    owner.meeting_feed.latest = ('This Friday', '本周五')
    render()
    assert panel.meeting_toggle.title().strip() == '停止字幕'
    assert panel.source.stringValue() == '我的发言' and panel.target.stringValue() == 'My speech'
    assert panel.meeting_source.stringValue() == 'This Friday' and panel.meeting_target.stringValue() == '本周五'
    assert '千问' in panel.meeting_direction.stringValue() and '豆包' in panel.provider.title()
    assert panel.captions.title().strip() == '显示浮窗' and '计费' in panel.meeting_info.stringValue()
    owner.meeting.seconds, owner.meeting.level = 768, .7
    render()
    assert panel.meeting_clock.stringValue() == '12:48' and panel.meeting_wave.levels == (.7,)
    owner.captions.panel.isVisible = lambda: True
    render()
    assert panel.captions.title().strip() == '隐藏浮窗'
    owner.meeting_feed.latest = ('A very long sentence ' * 20 + 'today', '连续字幕' * 100 + '结束')
    render()
    assert panel.meeting_source.stringValue().endswith('today')
    assert panel.meeting_target.stringValue().endswith('结束') and panel.meeting_target.stringValue().startswith('…')
    image = view.bitmapImageRepForCachingDisplayInRect_(view.bounds())
    view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), image)
    assert image.pixelsWide() >= 504 and not panel.window.isVisible()


def test_start_test_and_stop_do_not_disable_speech(home):
    panel, owner, _, render = home
    for mode, title in [('starting', '取消启动'), ('test', '停止测试'),
                        ('stopping', '正在停止…'), ('idle', '开始字幕')]:
        owner.meeting.mode = mode
        render()
        assert panel.meeting_toggle.title().strip() == title
        assert panel.meeting_toggle.isEnabled() == (mode != 'stopping')
        assert panel.manual.isEnabled() and panel.secondary.isEnabled() and panel.captions.isEnabled()
        if mode == 'test':
            assert '不计费' in panel.meeting_info.stringValue()


def test_audio_selfcheck_and_errors_stay_on_their_own_cards(home):
    from doppelvoice.config import AudioConfig

    panel, owner, speech, render = home
    owner.meeting.error = '请打开会议应用'
    speech.mode, speech.stats.stage = 'selfcheck', 'replay'
    render(override=AudioConfig(input_device='测试麦克风', monitor_device='测试耳机'))
    assert panel.manual.title() == '取消自检' and '回放' in panel.status.stringValue()
    assert '测试麦克风' in panel.device_buttons[0].title() and '测试耳机' in panel.device_buttons[1].title()
    assert panel.meeting_info.stringValue() == owner.meeting.error
    speech.mode = 'idle'
    render('未授权')
    assert '麦克风未授权' in panel.info.stringValue()
    assert panel.meeting_info.stringValue() == owner.meeting.error
