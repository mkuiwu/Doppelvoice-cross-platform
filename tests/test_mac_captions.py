"""Off-screen AppKit checks. No devices, credentials, real defaults or live events."""
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from doppelvoice.engine.base import TranslationEvent

if sys.platform != 'darwin':
    pytest.skip('AppKit only', allow_module_level=True)

import AppKit as A

from doppelvoice.gui import mac_captions as ui


class Defaults(dict):
    def dictionaryForKey_(self, key):
        return self.get(key)

    def setObject_forKey_(self, value, key):
        self[key] = value


@pytest.fixture
def captions(monkeypatch):
    A.NSApplication.sharedApplication()
    session = NS(mode='idle', stats=NS(input_level=.45, output_level=.3), stop=Mock())
    host = NS(cfg=NS(show_source=True, direction='en → zh'), session=session)
    c = ui.MacCaptions.alloc().init()
    c.build(host, Defaults())
    # Exercise the real panel, but keep ordering out of the desktop session.
    monkeypatch.setattr(ui.MacCaptions, 'reveal', ui.MacCaptions.layout)
    yield c
    c.close()


def test_screens_and_detached_monitor():
    primary = (0, 30, 1280, 770)
    second = (-1440, -200, 1440, 900)
    assert ui.fit_frame((-1080, 180), 700, 130, [primary, second]) == (-1080, 180, 700)
    assert ui.fit_frame((-1080, 180), 700, 130, [primary]) == (290, 120, 700)
    assert ui.fit_frame((1000, 740), 1800, 150, [primary]) == (0, 650, 1280)


def test_controls_layout_and_hidden_lifecycle(captions):
    c = captions
    s = c.host.session
    s.mode = 'hold'
    c.sync_mode(s)
    c.feed.accept(TranslationEvent('source_text', text='Let’s test it with a small group.'))
    c.feed.accept(TranslationEvent('target_text', text='我们先小范围测试。'))
    c.update(s)
    assert c.dst.stringValue() == '我们先小范围测试。'
    assert not c.src.isHidden() and c.tools[0].isHidden()
    assert c.panel.level() == A.NSFloatingWindowLevel
    assert c.panel.styleMask() & A.NSWindowStyleMaskNonactivatingPanel
    y = c.panel.frame().origin.y
    c.hover(True)
    assert c.panel.frame().origin.y == y
    view = c.panel.contentView()
    for b in c.tools:
        assert view.hitTest_(b.convertPoint_toView_((15, 15), view.superview())) is b
    assert view.hitTest_(c.dst.convertPoint_toView_((10, 12), view.superview())) is c.glass
    c.tools[0].performClick_(None)
    c.larger.performClick_(None)
    assert not c.slider.isHidden() and c.size == 26
    c.slider.setDoubleValue_(.5)
    c.opacityChanged_(c.slider)
    c.tools[1].performClick_(None)
    assert not c.bilingual and c.src.isHidden()
    c.tools[2].performClick_(None)
    assert c.locked
    c.hover(False)
    assert c.slider.isHidden() and c.tools[-1].isHidden()
    c.hover(True)
    c.tools[-1].performClick_(None)
    assert not c.enabled and s.mode == 'hold'
    s.stop.assert_not_called()
    s.mode, s._finishing_mode = 'finishing', 'hold'
    c.sync_mode(s)
    c.feed.accept(TranslationEvent('target_text', text='周五再正式上线。', is_definite=True))
    s.mode = 'idle'
    c.update(s)
    assert not c.enabled
    c.command('toggle')
    assert c.enabled and c.dst.stringValue() == '周五再正式上线。'
    assert '周五' not in str(c.defaults)
    assert c.defaults['panel']['opacity'] == .5
    assert c.defaults['panel']['locked']
    c.command('pass')
    assert c.panel.ignoresMouseEvents() and not c.toolbar
    menu = c.menu()
    menu.performActionForItemAtIndex_(menu.indexOfItemWithRepresentedObject_('pass'))
    assert not c.panel.ignoresMouseEvents()
    c.command('reset')
    assert not c.locked and c.position is None


def test_long_captions_scroll_without_losing_text_and_raw_mode(captions):
    c = captions
    c.width, c.size = 380, 42
    c.feed.accept(TranslationEvent('source_text', text='many words ' * 130 + 'last'))
    c.feed.accept(TranslationEvent('target_text', text='很长的句子' * 100 + '结尾。'))
    c.layout()
    assert c.dst.stringValue().endswith('结尾。') and c.src.stringValue().endswith('last')
    assert c.body_height < 250
    c.scroll(90)
    assert c.feed.reviewing and c.dst.frame().origin.y == -90
    c.command('live')
    assert c.dst.frame().origin.y == 0 and not c.feed.reviewing
    c.host.session.mode = 'passthrough'
    c.update(c.host.session)
    assert c.src.isHidden() and '原声直通' in c.dst.stringValue()
    c.feed.step(1)
    c.hover(True)
    assert c.feed.reviewing and '回到实时' in c.direction.title()
    c.direction.performClick_(None)
    assert not c.feed.reviewing
    c.suspend()
    c.host.session.mode = 'finishing'
    c.host.session._finishing_mode = 'hold'
    c.sync_mode(c.host.session)
    c.feed.accept(TranslationEvent('target_text', text='late'))
    c.update(c.host.session)
    assert c.feed.current == ('', '') and not c.dst.stringValue()


def test_render_fade_and_hover_pause(captions, monkeypatch):
    c = captions
    hidden = c.panel
    c.panel = Mock(wraps=hidden)
    try:
        c.panel.isVisible.return_value = True
        c.panel.alphaValue.return_value = 1.
        c.until = 10
        monkeypatch.setattr(ui, 'time', NS(monotonic=lambda: 10.18))
        c.update(c.host.session)
        assert .4 < c.panel.setAlphaValue_.call_args.args[0] < .6
        c.toolbar = True
        c.until = 8
        c.update(c.host.session)
        c.panel.orderOut_.assert_not_called()
        c.toolbar = False
        c.update(c.host.session)
        c.panel.orderOut_.assert_called_once_with(None)
        assert c.enabled
    finally:
        c.panel = hidden


def test_drag_resize_lock_and_restore(captions, monkeypatch):
    c = captions
    g = c.glass
    monkeypatch.setattr(ui, '_screen_frames', lambda: [(0, 0, 1700, 1080)])
    c.position = (400, 150)
    c.layout()

    def drag(x, dx, dy):
        start = A.NSMakePoint(c.panel.frame().origin.x + x, 170)
        monkeypatch.setattr(ui, '_pointer', lambda: start)
        g.mouseDown_(NS(locationInWindow=lambda: A.NSMakePoint(x, 20)))
        monkeypatch.setattr(ui, '_pointer', lambda: A.NSMakePoint(start.x + dx, start.y + dy))
        g.mouseDragged_(None)
        g.mouseUp_(None)

    drag(100, 50, 30)
    assert c.position == (450, 180)
    drag(2, 60, 0)
    assert c.position == (510, 180) and c.width == 680
    drag(678, -100, 0)
    assert c.width == 580 and c.position == (510, 180)
    c.lock_(None)
    drag(100, 50, 30)
    assert c.position == (510, 180)
    other = ui.MacCaptions.alloc().init()
    other.build(c.host, c.defaults)
    try:
        assert other.locked and other.width == c.width and other.position == c.position
    finally:
        other.close()


@pytest.mark.parametrize('hx,vy', [(x, y) for x in (-1, 0, 1) for y in (-1, 0, 1) if x or y])
def test_eight_resize_anchors_and_restore(captions, monkeypatch, hx, vy):
    c = captions
    monkeypatch.setattr(ui, '_screen_frames', lambda: [(0, 0, 1500, 900)])
    c.position, c.width, c.height = (350, 250), 580, 240
    c.hover(True)
    # Use the newly expanded targets, not just the outermost pixels.
    inset = 18 if hx and vy else 10
    x, y = (290 + (290 - inset) * hx, 140 + (140 - inset) * vy)
    start = A.NSMakePoint(350 + x, 250 + y)
    monkeypatch.setattr(ui, '_pointer', lambda: start)
    event = NS(locationInWindow=lambda: A.NSMakePoint(x, y))
    c.glass.cursorUpdate_(event)
    assert c.glass.edge == (hx, vy)
    expected = ui._resize_cursor(hx, vy)
    assert c.glass.feedback(event.locationInWindow()) == expected
    assert expected != A.NSCursor.crosshairCursor()
    c.glass.mouseDown_(event)
    assert c.glass.feedback(A.NSMakePoint(230, 100)) == expected
    monkeypatch.setattr(ui, '_pointer', lambda: A.NSMakePoint(start.x + 75 * hx, start.y + 95 * vy))
    c.glass.mouseDragged_(None)
    c.glass.mouseUp_(None)
    assert c.position == (350 - 75 * (hx < 0), 250 - 95 * (vy < 0))
    assert c.width == 580 + 75 * abs(hx) and c.height == 240 + 95 * abs(vy)
    assert c.defaults['panel']['height'] == c.height
    restored = ui.MacCaptions.alloc().init()
    restored.build(c.host, c.defaults)
    try:
        assert restored.body_height == c.height and restored.position == c.position
    finally:
        restored.close()


def test_nonactivating_hover_and_controls(captions, monkeypatch):
    c = captions
    g = c.glass
    assert not c.panel.isKeyWindow() and c.panel.acceptsMouseMovedEvents()
    flags = A.NSTrackingMouseMoved | A.NSTrackingCursorUpdate | A.NSTrackingActiveAlways
    assert any((a.options() & flags) == flags for a in g.trackingAreas())
    h = g.bounds().size.height
    top = NS(locationInWindow=lambda: A.NSMakePoint(100, h - 5))
    g.mouseEntered_(top)
    assert g.edge == (0, 1) and g.bounds().size.height == h
    center = NS(locationInWindow=lambda: A.NSMakePoint(190, 30))
    g.mouseMoved_(center)
    assert c.toolbar and g.edge == (0, 0)
    assert g.feedback(center.locationInWindow()) == A.NSCursor.openHandCursor()
    monkeypatch.setattr(ui, '_pointer', lambda: c.panel.convertPointToScreen_(center.locationInWindow()))
    g.mouseDown_(center)
    assert g.feedback(top.locationInWindow()) == A.NSCursor.closedHandCursor()
    g.mouseUp_(None)
    close = c.tools[-1]
    pt = close.convertPoint_toView_((32, 24), g)
    assert g.hitTest_(pt) == close and g.feedback(pt) == A.NSCursor.pointingHandCursor()
    g.mouseDown_(NS(locationInWindow=lambda: pt))
    assert not g.drag and not any(g.edge)
    c.style_(None)
    slider = c.slider.convertPoint_toView_((10, 12), g)
    assert g.hitTest_(slider) == c.slider and g.feedback(slider) == A.NSCursor.arrowCursor()
    g.mouseExited_(None)
    assert not c.toolbar and not g.inside and not any(g.edge)


def test_visible_nonkey_panel_dispatches_cursor_without_focus(captions):
    # Exercise the actual setter path without moving or changing the desktop pointer.
    window = Mock()
    window.isVisible.return_value = True
    window.ignoresMouseEvents.return_value = False
    window.isKeyWindow.return_value = False
    cursor = Mock()
    view = NS(owner=captions, window=lambda: window, bounds=captions.glass.bounds,
              drag=None, feedback=Mock(return_value=cursor))
    captions.hover(True)
    point = A.NSMakePoint(7, 35)
    ui.DVCaptionGlass.track(view, point)
    view.feedback.assert_called_once_with(point)
    cursor.set.assert_called_once_with()
    window.makeKeyWindow.assert_not_called()
    window.ignoresMouseEvents.return_value = True
    ui.DVCaptionGlass.track(view, point)
    cursor.set.assert_called_once_with()


def test_highlight_paints_only_hovered_side_and_clears(captions):
    c = captions
    c.hover(True)
    g = c.glass
    left = NS(locationInWindow=lambda: A.NSMakePoint(4, 32))

    def sides():
        rep = g.bitmapImageRepForCachingDisplayInRect_(g.bounds())
        g.cacheDisplayInRect_toBitmapImageRep_(g.bounds(), rep)
        return tuple(rep.colorAtX_y_(x, rep.pixelsHigh() // 2).blueComponent()
                     for x in (1, rep.pixelsWide() - 2))

    before = sides()
    g.mouseMoved_(left)
    after = sides()
    assert after[0] > before[0] and after[1] == before[1]
    c.lock_(None)
    assert g.feedback(left.locationInWindow()) == A.NSCursor.arrowCursor()
    assert not any(g.edge) and sides() == before
    c.lock_(None)
    g.mouseMoved_(left)
    assert g.edge == (-1, 0)
    c.command('pass')
    assert not g.inside and not any(g.edge)
    g.mouseEntered_(left)
    assert not any(g.edge)
    c.command('pass')
    g.mouseMoved_(left)
    c.hide_(None)
    assert not any(g.edge) and not g.inside


def test_older_macos_diagonal_cursors_have_distinct_arrows(captions):
    rising, falling = (ui._diagonal_cursor(v) for v in (True, False))
    assert rising.hotSpot() == falling.hotSpot() == (12, 12)
    assert rising.image().TIFFRepresentation() != falling.image().TIFFRepresentation()


def test_pinch_wheel_and_toggle_size(captions):
    c = captions
    c.hover(True)
    dbl = NS(locationInWindow=lambda: A.NSMakePoint(290, c.body_height + 16), clickCount=lambda: 2)
    c.glass.mouseDown_(dbl)
    assert c.body_height == 350
    c.glass.mouseDown_(dbl)
    assert c.body_height < 150
    c.glass.magnifyWithEvent_(NS(magnification=lambda: .25))
    assert (c.size, c.source_size) == (30, 20)
    c.glass.scrollWheel_(NS(modifierFlags=lambda: A.NSEventModifierFlagCommand,
                            hasPreciseScrollingDeltas=lambda: False,
                            scrollingDeltaY=lambda: -1, momentumPhase=lambda: 0))
    assert c.size == 28 and c.defaults['panel']['size'] == 28


def test_multiple_rows_time_and_stable_history(captions):
    c = captions
    def add(i):
        c.feed.accept(TranslationEvent('source_text', text=f'Line {i}', is_definite=True))
        c.feed.accept(TranslationEvent('target_text', text=f'译文 {i}', is_definite=True))
    for n in range(12):
        add(n)
    c.hover(True)
    assert [dst.stringValue() for _, dst, _ in c.labels] == ['译文 11', '译文 10', '译文 9']
    assert c.stamp.stringValue().count(':') == 2
    c.command('elapsed')
    assert c.stamp.stringValue() == '00:00:00'
    c.height = 380
    c.command('off')
    assert c.stamp.isHidden() and len(c.labels) > 3
    c.glass.scrollWheel_(NS(modifierFlags=lambda: 0, hasPreciseScrollingDeltas=lambda: True,
                            scrollingDeltaY=lambda: 105))
    before = c.dst.stringValue(), c.dst.frame().origin.y
    assert c.feed.reviewing and c.feed.unread == 1
    add(12)
    c.update(c.host.session)
    assert (c.dst.stringValue(), c.dst.frame().origin.y) == before
    assert '2 条新字幕' in c.direction.title()
    c.hover(False)
    assert not c.direction.isHidden()
    c.direction.performClick_(None)
    assert not c.feed.reviewing and c.dst.stringValue() == '译文 12'
    assert '译文 12' not in str(c.defaults)
    c.command('clear')
    assert all(not stamp.stringValue() for _, _, stamp in c.labels)
    assert all('译文 ' not in dst.stringValue() for _, dst, _ in c.labels)


def test_main_tick_drains_tail_before_idle(captions, monkeypatch):
    from doppelvoice import mac

    events = [TranslationEvent('source_text', text='Hello', is_definite=True),
              TranslationEvent('target_text', text='你好', is_definite=True)]
    s = captions.host.session
    s.mode, s._finishing_mode = 'finishing', 'hold'
    s.key = Mock()

    def poll(on_event):
        for ev in events:
            on_event(ev)
        s.mode = 'idle'

    s.poll = poll
    owner = NS(session=s, captions=captions, window=NS(isVisible=lambda: False), settings=None,
               cfg=NS(hotkeys=False), _poll_probe=Mock(), _poll_meeting=Mock(),
               _after_stop=None, _confirming=False,
               _can_translate=lambda: False, render=lambda: captions.update(s))
    monkeypatch.setattr(mac, '_flags_state', lambda _: 0)
    monkeypatch.setattr(mac, 'A', NS(NSEvent=NS(modifierFlags=lambda: 0)))
    mac.MacPanel.tick_.callable(owner, None)
    assert captions.feed.current == ('Hello', '你好')
    assert captions.dst.stringValue() == '你好'
    assert captions._mode == 'idle'
    captions.feed.accept(TranslationEvent('target_text', text='late'))
    assert captions.feed.current == ('Hello', '你好')
