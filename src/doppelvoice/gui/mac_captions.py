"""Non-activating AppKit captions. All rendering and input stay on the main thread."""
from __future__ import annotations

import math
import time
from functools import cache

import AppKit as A
import objc

from doppelvoice.gui.caption_feed import CaptionFeed
from doppelvoice.gui.mac_home import LANGS, color, rect
from doppelvoice.gui.mac_session import LOCAL_MODES


def _clamp(value, low, high):
    return max(low, min(value, high))


def _screen_frames():
    return [(s.origin.x, s.origin.y, s.size.width, s.size.height)
            for s in (screen.visibleFrame() for screen in A.NSScreen.screens())]


def _pointer():
    return A.NSEvent.mouseLocation()


def _screen(position, width, height, screens):
    def overlap(screen):
        x, y, w, h = screen
        left, bottom = position
        return (max(0, min(x + w, left + width) - max(x, left)) *
                max(0, min(y + h, bottom + height) - max(y, bottom)))

    if position:
        screen = max(screens, key=overlap)
        if overlap(screen):
            return screen, False
    return screens[0], True


def fit_frame(position, width, height, screens):
    """Use the largest intersection, or recenter if a display was disconnected."""
    (x, y, w, h), reset = _screen(position, width, height, screens)
    width = min(w, max(320, width))
    left, bottom = (x + (w - width) / 2, y + min(90, h * .12)) if reset else position
    return round(_clamp(left, x, x + w - width)), round(_clamp(bottom, y, y + h - height)), width


def _height(text, font, width):
    if not text:
        return 0
    string = A.NSAttributedString.alloc().initWithString_attributes_(text, {A.NSFontAttributeName: font})
    return math.ceil(string.boundingRectWithSize_options_(
        (width - 6, 1e6), A.NSStringDrawingUsesLineFragmentOrigin).size.height) + 3


def _edges(x, y, width, height):
    # Corners have larger targets than the edges, including on rounded panels.
    corner = min(x, width - x) < 20 and min(y, height - y) < 20
    zone = 20 if corner else 12
    return (-1 if x < zone else 1 if x > width - zone else 0,
            -1 if y < zone else 1 if y > height - zone else 0)


@cache
def _resize_cursor(horizontal, vertical):
    # macOS 15+ supplies real diagonal resize cursors. Use only public APIs.
    native = getattr(A.NSCursor, 'frameResizeCursorFromPosition_inDirections_', None)
    if native:
        side = {-1: A.NSCursorFrameResizePositionLeft, 1: A.NSCursorFrameResizePositionRight}
        end = {-1: A.NSCursorFrameResizePositionBottom, 1: A.NSCursorFrameResizePositionTop}
        return native(side.get(horizontal, 0) | end.get(vertical, 0), A.NSCursorFrameResizeDirectionsAll)
    if not vertical:
        return A.NSCursor.resizeLeftRightCursor()
    if not horizontal:
        return A.NSCursor.resizeUpDownCursor()
    return _diagonal_cursor(horizontal == vertical)


def _diagonal_cursor(rising):
    # Outlined double arrow for macOS 13/14, readable against both light and dark apps.
    image = A.NSImage.alloc().initWithSize_((24, 24))
    image.lockFocus()
    try:
        path = A.NSBezierPath.bezierPath()
        for start, end in (((5, 5), (19, 19)), ((5, 5), (5, 12)), ((5, 5), (12, 5)),
                           ((19, 19), (19, 12)), ((19, 19), (12, 19))):
            for (x, y), draw in ((start, path.moveToPoint_), (end, path.lineToPoint_)):
                draw((x, y if rising else 24 - y))
        path.setLineCapStyle_(A.NSRoundLineCapStyle)
        for ink, width in ((A.NSColor.whiteColor(), 4), (A.NSColor.blackColor(), 2)):
            ink.setStroke()
            path.setLineWidth_(width)
            path.stroke()
    finally:
        image.unlockFocus()
    return A.NSCursor.alloc().initWithImage_hotSpot_(image, (12, 12))


class DVCaptionGlass(A.NSView):
    """The labels are transparent to pointer input; only controls intercept clicks."""
    drag = None
    zoom = 0.0
    edge = (0, 0)
    inside = False

    def acceptsFirstMouse_(self, event):
        return True

    def hitTest_(self, point):
        hit = objc.super(DVCaptionGlass, self).hitTest_(point)
        if not hit:
            return None
        # Buttons and the opacity slider take priority over the resize zone.
        return self if hit == self.owner.viewport or isinstance(hit, A.NSTextField) else hit

    @objc.python_method
    def feedback(self, point):
        """Use the same hit test for hover, cursor updates and the first click."""
        edge = (0, 0)
        cursor = A.NSCursor.arrowCursor()
        if self.drag:
            edge = self.drag[2]
            cursor = A.NSCursor.closedHandCursor()
        elif point is not None and not self.owner.passthrough:
            hit = self.hitTest_(point)
            if isinstance(hit, A.NSButton) and hit.isEnabled():
                cursor = A.NSCursor.pointingHandCursor()
            elif hit == self and not self.owner.locked:
                edge = _edges(*point, *self.bounds().size)
                cursor = A.NSCursor.openHandCursor()
        if edge != self.edge:
            self.edge = edge
            self.setNeedsDisplay_(True)
        return _resize_cursor(*edge) if any(edge) else cursor

    @objc.python_method
    def track(self, point):
        if not self.owner or self.owner.passthrough or self.window().ignoresMouseEvents():
            return
        self.inside = A.NSPointInRect(point, self.bounds())
        if self.inside and not self.drag and not self.owner.toolbar:
            # Entering from above must not grow a toolbar under the pointer,
            # moving the very edge the user is about to grab by 40 points.
            if self.owner.locked or _edges(*point, *self.bounds().size)[1] != 1:
                self.owner.hover(True)
        cursor = self.feedback(point)
        if self.window().isVisible() and (self.inside or self.drag):
            cursor.set()

    @objc.python_method
    def leave(self):
        owned = self.inside or self.drag
        self.inside = False
        self.drag = None
        cursor = self.feedback(None)
        if owned and self.window().isVisible():
            cursor.set()

    def cursorUpdate_(self, event):
        self.track(event.locationInWindow())

    def mouseMoved_(self, event):
        self.track(event.locationInWindow())

    def mouseEntered_(self, event):
        self.track(event.locationInWindow())

    def mouseExited_(self, event):
        if self.owner and not self.drag:
            self.leave()
            self.owner.hover(False)

    def mouseDown_(self, event):
        if self.owner.locked or self.owner.passthrough:
            return
        frame = self.window().frame()
        point = event.locationInWindow()
        if self.hitTest_(point) != self:
            return
        x, y = point
        edges = _edges(x, y, *frame.size)
        if not any(edges) and y > self.owner.body_height and event.clickCount() == 2:
            self.owner.command('expand')
            return
        self.drag = (_pointer(), frame, edges, self.owner.body_height)
        self.track(point)
        self.setNeedsDisplay_(True)

    def mouseDragged_(self, event):
        if not self.drag:
            return
        start, frame, (horizontal, vertical), body = self.drag
        point = _pointer()
        dx, dy = point.x - start.x, point.y - start.y
        x, y = frame.origin
        if horizontal or vertical:
            w, h = frame.size
            (sx, sy, sw, sh), _ = _screen((x, y), w, h, _screen_frames())
            max_w = x + w - sx if horizontal < 0 else sx + sw - x
            max_h = y + h - sy if vertical < 0 else sy + sh - y
            width = round(_clamp(w + horizontal * dx, 320, max_w))
            height = round(_clamp(body + vertical * dy, 58, max_h - (h - body)))
            self.owner.width, self.owner.height = width, height
            self.owner.position = (x + w - width if horizontal < 0 else x,
                                   y + body - height if vertical < 0 else y)
            self.owner.layout()
        else:
            self.window().setFrameOrigin_((round(x + dx), round(y + dy)))

    def mouseUp_(self, event):
        if self.drag:
            self.drag = None
            self.owner.position = tuple(self.window().frame().origin)
            self.owner.layout()
            self.owner.save()
            if A.NSPointInRect(_pointer(), self.window().frame()):
                self.track(self.window().convertPointFromScreen_(_pointer()))
            else:
                self.leave()
                self.owner.hover(False)

    def rightMouseDown_(self, event):
        A.NSMenu.popUpContextMenu_withEvent_forView_(self.owner.menu(), event, self)

    def scrollWheel_(self, event):
        if self.drag:
            return
        delta = event.scrollingDeltaY()
        precise = event.hasPreciseScrollingDeltas()
        if event.modifierFlags() & A.NSEventModifierFlagCommand:
            if not event.momentumPhase():
                self._scale(delta / 8 if precise else delta * 2)
        else:
            self.owner.scroll(delta if precise else delta * 45)

    def magnifyWithEvent_(self, event):
        if not self.drag:
            self._scale(event.magnification() * self.owner.size)

    @objc.python_method
    def _scale(self, delta):
        self.zoom += delta
        steps = int(self.zoom)
        if steps:
            self.zoom -= steps
            self.owner.adjust_font(steps)

    def drawRect_(self, dirty):
        c = self.owner
        radius = c.panel.contentView().layer().cornerRadius()
        outline = A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            A.NSInsetRect(self.bounds(), .5, .5), radius, radius)
        color(0x191D2D, c.opacity).setFill()
        outline.fill()
        color(0xFFFFFF, .19).setStroke()
        outline.stroke()
        if any(self.edge) and not c.locked and not c.passthrough:
            # Clip a concentric outline so curved corners follow the panel exactly.
            w, h = self.bounds().size
            dx, dy = self.edge
            length = 39 if dx and dy else 7
            x = w - length if dx > 0 else 0
            y = h - length if dy > 0 else 0
            A.NSGraphicsContext.saveGraphicsState()
            try:
                A.NSBezierPath.clipRect_(rect(x, y, length if dx else w, length if dy else h))
                color(0x85C5FF, 1 if self.drag else .9).setStroke()
                outline.setLineWidth_(6 if self.drag else 4)
                outline.stroke()
            finally:
                A.NSGraphicsContext.restoreGraphicsState()
        if c.toolbar or c.feed.reviewing:
            color(0xFFFFFF, .14).setFill()
            A.NSBezierPath.fillRect_(rect(14, c.body_height, self.bounds().size.width - 28, 1))
        if c.toolbar and not c.locked:
            color(0xD0D9F7, .65).setStroke()
            w = self.bounds().size.width
            for d in (6, 11):
                A.NSBezierPath.strokeLineFromPoint_toPoint_((w - 9 - d, 9), (w - 9, 9 + d))
        for y in c.separators:
            color(0xFFFFFF, .12).setFill()
            A.NSBezierPath.fillRect_(rect(20, y, self.bounds().size.width - 40, 1))
        if c.wave_y:
            for i, base in enumerate((9, 19, 29, 17, 8)):
                h = base * (1 + c.level * .62 * math.sin(c.phase + i * 1.4))
                color(0x63E9C8 if c.raw and not c.meeting_focus else (0x90B6FF if i < 3 else 0xB39AFF)).setFill()
                A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    rect(24 + i * 6, c.wave_y - h / 2, 3.4, h), 1.7, 1.7).fill()


class MacCaptions(A.NSObject):
    @objc.python_method
    def build(self, host, defaults=None):
        self.host = host
        self.defaults = defaults if defaults is not None else A.NSUserDefaults.alloc().initWithSuiteName_(
            'com.doppelvoice.captions')
        prefs = dict(self.defaults.dictionaryForKey_('panel') or {})
        self.enabled = bool(prefs.get('enabled', True))
        self.locked = bool(prefs.get('locked', False))
        self.bilingual = bool(prefs.get('bilingual', host.cfg.show_source))
        self.autohide = bool(prefs.get('autohide', True))
        self.delay = int(prefs.get('delay', 6)) or 6
        self.source_size = _clamp(int(prefs.get('source_size', 16)), 12, 30)
        self.private = bool(prefs.get('private', False))
        self.size = _clamp(int(prefs.get('size', 24)), 16, 42)
        self.opacity = _clamp(float(prefs.get('opacity', .78)), .35, 1)
        self.width = max(320, int(prefs.get('width', 740)))
        self.height = max(0, int(prefs.get('height', 0)))  # 0: grow up to three entries
        self.expanded = max(180, int(prefs.get('expanded', 350)))
        self.time_mode = prefs.get('time_mode', 'clock')
        if self.time_mode not in ('clock', 'elapsed', 'off'):
            self.time_mode = 'clock'
        self.separators = []
        self.wave_y = 0
        self.position = (prefs['x'], prefs['y']) if 'x' in prefs and 'y' in prefs else None
        self.speech_feed = self.feed = CaptionFeed()
        self.meeting_focus = False
        self._meeting_active = False
        self.passthrough = self.toolbar = self.styling = self.raw = False
        self.phase = self.level = self.until = 0.0
        self._version = -1
        self._mode = 'idle'
        self._discard_tail = False
        self.keys = None
        self.panel = p = A.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0, 0, 740, 100), A.NSWindowStyleMaskNonactivatingPanel | A.NSWindowStyleMaskBorderless,
            A.NSBackingStoreBuffered, False)
        p.setTitle_('声亦 · 字幕')
        p.setReleasedWhenClosed_(False)
        p.setOpaque_(False)
        p.setBackgroundColor_(A.NSColor.clearColor())
        p.setHasShadow_(True)
        p.setHidesOnDeactivate_(False)
        p.setFloatingPanel_(True)
        p.setAcceptsMouseMovedEvents_(True)
        p.setLevel_(A.NSFloatingWindowLevel)
        p.setCollectionBehavior_(A.NSWindowCollectionBehaviorCanJoinAllSpaces |
                                 A.NSWindowCollectionBehaviorFullScreenAuxiliary |
                                 A.NSWindowCollectionBehaviorIgnoresCycle)
        p.setAppearance_(A.NSAppearance.appearanceNamed_(A.NSAppearanceNameDarkAqua))
        p.setSharingType_(A.NSWindowSharingNone if self.private else A.NSWindowSharingReadOnly)
        base = A.NSVisualEffectView.alloc().initWithFrame_(p.contentView().bounds())
        base.setMaterial_(A.NSVisualEffectMaterialHUDWindow)
        base.setBlendingMode_(A.NSVisualEffectBlendingModeBehindWindow)
        base.setState_(A.NSVisualEffectStateActive)
        base.setWantsLayer_(True)
        base.layer().setMasksToBounds_(True)
        p.setContentView_(base)
        self.glass = g = DVCaptionGlass.alloc().initWithFrame_(base.bounds())
        g.owner = self
        g.setWantsLayer_(True)
        g.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
        base.addSubview_(g)
        options = (A.NSTrackingMouseEnteredAndExited | A.NSTrackingActiveAlways | A.NSTrackingInVisibleRect |
                   A.NSTrackingMouseMoved | A.NSTrackingCursorUpdate)
        g.addTrackingArea_(A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(g.bounds(), options, g, None))
        self.viewport = A.NSView.alloc().initWithFrame_(g.bounds())
        self.viewport.setWantsLayer_(True)
        self.viewport.layer().setMasksToBounds_(True)
        g.addSubview_(self.viewport)
        self.labels = []
        self.src, self.dst, self.stamp = self._labels(0)
        self.direction = self._button('', 'language:', '待机时打开语言与音色设置')
        self.tools = [self._button(*args) for args in (
            ('Aa', 'style:', '字号和透明度'), ('双', 'dual:', '切换双语 / 仅译文', 'captions.bubble'),
            ('锁', 'lock:', '锁定位置和尺寸', 'pin'), ('···', 'more:', '更多选项', 'ellipsis'),
            ('×', 'hide:', '隐藏字幕，不停止翻译', 'xmark'))]
        self.smaller = self._button('A−', 'smaller:', '缩小字号')
        self.larger = self._button('A+', 'larger:', '放大字号')
        self.value = A.NSTextField.labelWithString_('')
        self.value.setTextColor_(color(0xE1E7F4))
        self.slider = A.NSSlider.sliderWithValue_minValue_maxValue_target_action_(
            self.opacity, .35, 1., self, 'opacityChanged:')
        self.slider.setToolTip_('背景不透明度')
        g.addSubview_(self.value)
        g.addSubview_(self.slider)
        self.layout()
        A.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self, 'screensChanged:', A.NSApplicationDidChangeScreenParametersNotification, None)

    @objc.python_method
    def _button(self, title, action, hint, symbol=None):
        b = A.NSButton.buttonWithTitle_target_action_(title, self, action)
        b.setBordered_(False)
        b.setFont_(A.NSFont.systemFontOfSize_weight_(14, A.NSFontWeightMedium))
        b.setContentTintColor_(color(0xEDF1FA))
        b.setToolTip_(hint)
        b.setAccessibilityLabel_(hint)
        if symbol:
            image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, hint)
            if image:
                b.setImage_(image)
                b.setImagePosition_(A.NSImageOnly)
        self.glass.addSubview_(b)
        return b

    @objc.python_method
    def _labels(self, index):
        if index == len(self.labels):
            fields = tuple(A.NSTextField.wrappingLabelWithString_('') for _ in range(3))
            for field, rgb in zip(fields, (0xCFD6E6, 0xFFFFFF, 0xABBFE9)):
                field.setTextColor_(color(rgb))
                field.setMaximumNumberOfLines_(0)
                self.viewport.addSubview_(field)
            self.labels.append(fields)
        return self.labels[index]

    @objc.python_method
    def save(self):
        prefs = {k: getattr(self, k) for k in ('enabled', 'locked', 'bilingual', 'autohide', 'source_size', 'delay',
                                              'private', 'opacity', 'size', 'width', 'height', 'expanded', 'time_mode')}
        if self.position:
            prefs.update(x=self.position[0], y=self.position[1])
        self.defaults.setObject_forKey_(prefs, 'panel')

    @objc.python_method
    def adjust_font(self, steps):
        size = _clamp(self.size + steps, 16, 42)
        if size == self.size:
            return
        # A pinch supplies many small deltas. Keep the original ratio rather
        # than rounding it afresh at each 1 pt step.
        if getattr(self, '_last_zoom', None) != (self.size, self.source_size):
            self._zoom_ratio = self.source_size / self.size
        self.source_size = _clamp(round(self._zoom_ratio * size), 12, 30)
        self.size = size
        self._last_zoom = size, self.source_size
        self.layout()
        self.save()

    @objc.python_method
    def _measure(self, entry, first):
        src = entry.source if self.bilingual else ''
        dst = entry.target
        if first and not dst:
            if self.raw and not self.meeting_focus and not self.feed.reviewing:
                dst = '原声直通 · 不进行翻译'
            elif entry.source or self._mode == 'translation' and not self.meeting_focus:
                dst = '等待译文…'
            elif self.meeting_focus:
                dst = '等待会议字幕…' if self._meeting_active else '会议字幕已停止'
            else:
                dst = '等待发言…'
        stamp = entry.clock if self.time_mode == 'clock' else entry.elapsed if self.time_mode == 'elapsed' else ''
        sh = _height(src, self.small, self.span)
        dh = _height(dst, self.large, self.span)
        h = max(20, sh + dh + (3 if sh and dh else 0))
        return h, sh, dh, src, dst, stamp

    @objc.python_method
    def scroll(self, delta):
        # Anchor to the bottom record, not an absolute document offset. New
        # arrivals cannot move the text being read. Long lines scroll in pixels.
        feed = self.feed
        offset = feed.offset + delta
        while offset < 0:
            if not feed.step(-1):
                offset = 0
                break
            offset += self._measure(next(feed.history()), True)[0] + 24
        while offset > 0:
            rows = feed.history()
            stride = self._measure(next(rows), True)[0] + 24
            extent = stride - 24
            for row in rows:
                if extent >= self.view_height + min(offset, stride):
                    break
                extent += self._measure(row, False)[0] + 24
            if extent < self.view_height + min(offset, stride):
                offset = max(0, extent - self.view_height)
            if offset < stride or not feed.step(1):
                break
            offset -= stride
        feed.offset = offset
        self.layout()

    @objc.python_method
    def layout(self):
        screens = _screen_frames()
        if not screens:
            return
        p = self.panel
        header = self.toolbar or self.feed.reviewing
        extra = (40 if header else 0) + (37 if self.styling else 0)
        screen, _ = _screen(self.position, self.width, (self.height or 100) + extra, screens)
        width = min(self.width, screen[2])
        left = 88 if self.time_mode != 'off' else 66 if self.bilingual else 18
        self.span = width - left - 18
        self.small = A.NSFont.systemFontOfSize_(self.source_size)
        self.large = A.NSFont.systemFontOfSize_weight_(self.size, A.NSFontWeightSemibold)
        clock = A.NSFont.monospacedDigitSystemFontOfSize_weight_(12, A.NSFontWeightMedium)
        rows = []
        used = 0
        maximum = min(self.height or (self.body_height if self.feed.reviewing else 244), screen[3] - extra)
        for entry in self.feed.history():
            if rows and (used >= maximum - 24 + self.feed.offset or
                         not self.height and not self.feed.reviewing and len(rows) >= 3):
                break
            line = self._measure(entry, not rows)
            if rows and not self.feed.reviewing and used + 48 + line[0] > maximum:
                break
            used += line[0] + (24 if rows else 0)
            rows.append(line)
        body = maximum if self.height or self.feed.reviewing else used + 24
        self.body_height = body = _clamp(body, 58, maximum)
        self.view_height = body - 24
        self.feed.offset = min(self.feed.offset, max(0, used - self.view_height))
        total = body + extra
        x, y, width = fit_frame(self.position, width, total, screens)
        frame = rect(x, y, width, total)
        if not A.NSEqualRects(p.frame(), frame):
            p.setFrame_display_(frame, True)
        radius = 19 if self.bilingual or self.toolbar else min(32, body / 2)
        p.contentView().layer().setCornerRadius_(radius)
        self.viewport.setFrame_(rect(0, 12, width, self.view_height))
        self.separators = []
        self.wave_y = 0
        bottom = -round(self.feed.offset)
        if len(rows) == 1 and used < self.view_height:
            bottom = (self.view_height - used) // 2
        for i, (h, sh, dh, src, dst, stamp) in enumerate(rows):
            fields = self._labels(i)
            top = bottom + h
            stamp_y = min(self.view_height - 18, max(0, top - 18)) if not i and h > self.view_height else top - 18
            for field, text, font, box in zip(fields, (src, dst, stamp), (self.small, self.large, clock), (
                    rect(left, top - sh, self.span, sh), rect(left, bottom, self.span, dh),
                    rect(15, stamp_y, 71, 18))):
                field.setHidden_(not text)
                field.setFont_(font)
                field.setAlphaValue_(.72 if i else 1.)
                field.setFrame_(box)
                if field.stringValue() != text:
                    field.setStringValue_(text)
            if not i and self.bilingual and not self.feed.reviewing:
                if not stamp:
                    self.wave_y = 12 + min(h, self.view_height) / 2 + bottom
                elif stamp_y >= 34:
                    self.wave_y = stamp_y - 6
            if i and 12 < bottom < body - 12:
                self.separators.append(bottom)
            bottom = top + 24
        for fields in self.labels[len(rows):]:
            for field in fields:
                field.setHidden_(True)
                field.setStringValue_('')
        pair = self.host.cfg.direction
        if self.meeting_focus:
            opts = self.host.meeting_options
            pair = f'{opts.source} → {opts.target}'
        direction = ' → '.join(LANGS.get(k, k) for k in pair.split(' → '))
        if pair == 'zhen → zhen':
            direction = '中英互译'
        count = self.feed.unread if self.feed.reviewing else 0
        back = f'↓ {count} 条新字幕 · 回到实时' if count else '↓ 回到实时'
        self.direction.setTitle_(back if self.feed.reviewing else direction)
        self.direction.setFont_(A.NSFont.systemFontOfSize_(12 if count else 14))
        self.direction.setContentTintColor_(color(0xAACEFF if self.feed.reviewing else 0xEDF1FA))
        self.direction.setToolTip_('回到实时' if self.feed.reviewing else '会议字幕设置' if self.meeting_focus else '语言与音色设置')
        self.direction.setEnabled_(self.feed.reviewing or self.meeting_focus or self.host.session.mode == 'idle')
        self.direction.setFrame_(rect(20, total - 39, min(width - 232, 230), 27))
        if count and width < 370:
            self.direction.setTitle_(f'↓ {count} 条 · 实时')
        self.direction.setAlignment_(A.NSTextAlignmentLeft)
        self.direction.setHidden_(not header)
        for i, button in enumerate(self.tools):
            button.setHidden_(not self.toolbar)
            button.setFrame_(rect(width - 208 + i * 38, total - 39, 36, 27))
        for button, active in zip(self.tools, (self.styling, self.bilingual, self.locked)):
            button.setContentTintColor_(color(0x99B8FF if active else 0xEDF1FA))
        for view in (self.smaller, self.larger, self.slider, self.value):
            view.setHidden_(not self.styling)
        self.smaller.setFrame_(rect(12, body + 4, 38, 30))
        self.larger.setFrame_(rect(56, body + 4, 38, 30))
        self.value.setFrame_(rect(106, body + 9, 134, 21))
        self.value.setStringValue_(f'{self.size} pt   ·   背景 {self.opacity:.0%}')
        self.slider.setFrame_(rect(238, body + 7, width - 258, 24))
        self.glass.setNeedsDisplay_(True)

    @objc.python_method
    def hover(self, show):
        if show == self.toolbar or self.passthrough:
            return
        self.toolbar = show
        if not show:
            self.styling = False
            self.until = max(self.until, time.monotonic() + 2)
        self.layout()

    @objc.python_method
    def reveal(self):
        self.until = time.monotonic() + self.delay
        # While moving, keep the user's pointer as the anchor, not the last
        # saved frame. The newest text is laid out on mouseUp.
        if not self.glass.drag:
            self.layout()
        self.panel.setAlphaValue_(1)
        if not self.panel.isVisible():
            self.panel.orderFrontRegardless()

    @objc.python_method
    def use_meeting(self, active):
        # Keep the last sentence after stop. An active speaker immediately
        # gets the overlay back; otherwise the next utterance takes it back.
        self._meeting_active = active
        self.meeting_focus = active or self._mode == 'idle'
        self.feed = self.host.meeting_feed if self.meeting_focus else self.speech_feed
        self._version = self.feed.version
        if self.enabled and (active or self.panel.isVisible()):
            self.reveal()

    @objc.python_method
    def set_style(self, style):
        self.bilingual = bool(style['bilingual'])
        self.source_size = _clamp(int(style['source_size']), 12, 30)
        self.size = _clamp(int(style['size']), 16, 42)
        self.opacity = _clamp(float(style['opacity']), .35, 1.)
        self.time_mode = style.get('time_mode', self.time_mode)
        self.autohide = bool(style['delay'])
        self.delay = int(style['delay']) or 6
        self.layout()

    @objc.python_method
    def sync_mode(self, session):
        if self._discard_tail:
            self._discard_tail = session.mode != 'idle'
            return
        mode = session._finishing_mode if session.mode == 'finishing' else session.mode
        kind = ('raw' if mode in LOCAL_MODES else 'translation' if mode in ('manual', 'hold') else 'idle')
        if kind != self._mode:
            if self._mode == 'translation':
                self.speech_feed.finish()
            if kind != 'idle':
                self.speech_feed.begin()
                if not self._meeting_active and self.meeting_focus:
                    self.meeting_focus = False
                    self.feed = self.speech_feed
                    self._version = -1
            self._mode = kind
            self.raw = kind == 'raw'
            if self.enabled and not self.meeting_focus and (kind != 'idle' or self.panel.isVisible()):
                self.reveal()

    @objc.python_method
    def update(self, session):
        self.sync_mode(session)
        if not self.enabled:
            return
        if self.feed.version != self._version:
            self._version = self.feed.version
            if any(self.feed.current):
                self.reveal()
        if not self.panel.isVisible():
            return
        now = time.monotonic()
        if (self.autohide and not self.toolbar and not self.feed.reviewing and not self.glass.drag
                and not self.glass.inside and now > self.until):
            alpha = max(0., 1 - (now - self.until) / .35)
            if not alpha:
                self.panel.orderOut_(None)
                return
            self.panel.setAlphaValue_(alpha)
        elif self.panel.alphaValue() < 1:
            self.panel.setAlphaValue_(1)
        if self.meeting_focus:
            level = self.host.meeting.level if self._meeting_active else 0
        else:
            level = 0 if self._mode == 'idle' else max(session.stats.input_level, session.stats.output_level)
        if self.feed.reviewing:
            level = 0
        if self.bilingual and (level or self.level):
            self.level, self.phase = _clamp(level, 0, 1), now * 12
            self.glass.setNeedsDisplay_(True)

    def screensChanged_(self, notification):
        self.layout()

    def hide_(self, sender):
        self.enabled = self.toolbar = self.styling = self.passthrough = False
        self.glass.leave()
        self.panel.setIgnoresMouseEvents_(False)
        self.panel.orderOut_(None)
        self.feed.live()
        self.save()

    def toggle_(self, sender):
        if self.panel.isVisible():
            self.hide_(sender)
        else:
            self.enabled = True
            self.passthrough = False
            self.panel.setIgnoresMouseEvents_(False)
            self.feed.live()
            self.reveal()
            self.save()

    def language_(self, sender):
        if self.feed.reviewing:
            self.feed.live()
            self.reveal()
        elif self.meeting_focus:
            self.host.meetingPreferences_(sender)
        else:
            self.host._open_preferences('language')

    def style_(self, sender):
        self.styling = not self.styling
        self.layout()

    def opacityChanged_(self, sender):
        self.opacity = sender.doubleValue()
        self.layout()
        self.save()

    def smaller_(self, sender):
        self.command('smaller')

    def larger_(self, sender):
        self.command('larger')

    def dual_(self, sender):
        self.command('bilingual')

    def lock_(self, sender):
        self.command('lock')

    @objc.python_method
    def command(self, name):
        if name == 'toggle':
            self.toggle_(None)
            return
        if name == 'bilingual':
            self.bilingual = not self.bilingual
        elif name in ('clock', 'elapsed', 'off'):
            self.time_mode = name
        elif name == 'expand' and not self.locked:
            if self.body_height >= 180:
                self.expanded = self.body_height
                self.height = _clamp(self._measure(next(self.feed.history()), True)[0] + 24, 70, 145)
            else:
                self.height = self.expanded
        elif name == 'lock':
            self.locked = not self.locked
            self.glass.drag = None
        elif name in ('larger', 'smaller'):
            self.size = _clamp(self.size + (2 if name == 'larger' else -2), 16, 42)
        elif name == 'reset':
            self.position, self.width, self.locked = None, 740, False
            self.height, self.expanded = 0, 350
            self.passthrough = False
            self.enabled = True
        elif name == 'autohide':
            self.autohide = not self.autohide
        elif name == 'private':
            self.private = not self.private
            self.panel.setSharingType_(A.NSWindowSharingNone if self.private else A.NSWindowSharingReadOnly)
        elif name == 'pass':
            self.feed.live()
            self.glass.leave()
            self.passthrough = not self.passthrough
            self.enabled = True
            self.toolbar = self.styling = False
        elif name == 'clear':
            self.feed.clear()
            self.layout()
        elif name == 'live':
            self.feed.live()
        elif name in ('src', 'dst'):
            text = self.feed.current[int(name == 'dst')]
            if text:
                paste = A.NSPasteboard.generalPasteboard()
                paste.clearContents()
                paste.setString_forType_(text, A.NSPasteboardTypeString)
            return
        self.panel.setIgnoresMouseEvents_(self.passthrough)
        self.save()
        if self.enabled:
            self.reveal()
        if name == 'lock' and self.glass.inside:
            self.glass.track(self.panel.convertPointFromScreen_(_pointer()))

    def menuAction_(self, sender):
        self.command(sender.representedObject())

    def more_(self, sender):
        self.menu().popUpMenuPositioningItem_atLocation_inView_(None, (0, 0), sender)

    @objc.python_method
    def menu(self):
        menu = A.NSMenu.alloc().initWithTitle_('悬浮字幕')
        menu.setAutoenablesItems_(False)
        def add(title, name, checked=False, enabled=True):
            item = menu.addItemWithTitle_action_keyEquivalent_(title, 'menuAction:', '')
            item.setTarget_(self)
            item.setRepresentedObject_(name)
            item.setState_(int(checked))
            item.setEnabled_(enabled)
        add('隐藏字幕（不停止翻译）' if self.panel.isVisible() else '显示悬浮字幕', 'toggle')
        if self.enabled and not self.panel.isVisible():
            item = menu.addItemWithTitle_action_keyEquivalent_('关闭字幕自动显示', 'hide:', '')
            item.setTarget_(self)
        add('双语字幕', 'bilingual', self.bilingual)
        add('展开字幕' if self.body_height < 180 else '紧凑字幕', 'expand', enabled=not self.locked)
        add('锁定位置和尺寸', 'lock', self.locked)
        menu.addItem_(A.NSMenuItem.separatorItem())
        for title, mode in (('显示本地时间', 'clock'), ('显示相对时间', 'elapsed'), ('隐藏时间', 'off')):
            add(title, mode, self.time_mode == mode)
        menu.addItem_(A.NSMenuItem.separatorItem())
        add('鼠标穿透（右键菜单栏声波图标可解除）', 'pass', self.passthrough)
        add('无新字幕时自动隐藏', 'autohide', self.autohide)
        add('尝试从共享中隐藏（不保证有效）', 'private', self.private)
        add('恢复默认位置并解除穿透', 'reset')
        if self.keys:
            item = menu.addItemWithTitle_action_keyEquivalent_('字幕快捷键', None, '')
            item.setSubmenu_(self.keys.menu())
        menu.addItem_(A.NSMenuItem.separatorItem())
        src, dst = self.feed.current
        add('复制原文', 'src', enabled=bool(src))
        add('复制译文', 'dst', enabled=bool(dst))
        add('回到实时', 'live', enabled=self.feed.reviewing)
        add('清空字幕历史', 'clear')
        return menu

    @objc.python_method
    def suspend(self):
        self._discard_tail = self.host.session.mode != 'idle'
        self.glass.leave()
        self._meeting_active = self.meeting_focus = False
        self.feed = self.speech_feed
        self.feed.clear()
        self.feed.finish()
        self._mode = 'idle'
        self.raw = False
        self.panel.orderOut_(None)
        self.toolbar = self.styling = False
        for fields in self.labels:
            for field in fields:
                field.setStringValue_('')

    @objc.python_method
    def close(self):
        A.NSNotificationCenter.defaultCenter().removeObserver_(self)
        self.suspend()
        self.panel.close()
        self.glass.owner = None
