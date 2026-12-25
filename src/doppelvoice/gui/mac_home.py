"""AppKit speech panel. The controls are retained once, only the level view redraws."""
from __future__ import annotations

import math
import time

import AppKit as A
import objc

from doppelvoice.gui.mac_session import ACTIVE_MODES, LOCAL_MODES


def color(rgb, alpha=1.0):
    return A.NSColor.colorWithSRGBRed_green_blue_alpha_(
        (rgb >> 16) / 255, ((rgb >> 8) & 255) / 255, (rgb & 255) / 255, alpha)


INK, MUTED, BLUE, GREEN, RED = 0x17243A, 0x61718B, 0x296BEC, 0x008669, 0xD94454
LANGS = {'auto': '自动识别', 'en': '英语', 'zh': '中文', 'ja': '日语', 'es': '西班牙语',
         'pt': '葡萄牙语', 'fr': '法语', 'de': '德语', 'id': '印尼语', 'zhen': '中英互译'}


def rect(x, y, width, height):
    return ((x, y), (width, height))


def surface(parent, frame, fill, border=None, radius=11):
    view = A.NSBox.alloc().initWithFrame_(frame)
    view.setBoxType_(A.NSBoxCustom)
    view.setTitlePosition_(A.NSNoTitle)
    view.setBorderType_(A.NSLineBorder if border else A.NSNoBorder)
    view.setCornerRadius_(radius)
    view.setTransparent_(False)
    view.setFillColor_(color(fill))
    if border:
        view.setBorderColor_(color(border))
    parent.addSubview_(view)
    return view


class DVLevelView(A.NSView):
    """Decorative curves driven by live RMS levels. No sample history or extra timer."""
    levels = (0, 0)
    raw = False
    phase = 0.0

    @objc.python_method
    def update_levels(self, mic, output, raw):
        levels = (round(mic, 2), round(output, 2))
        if levels == self.levels and not any(levels) and raw == self.raw:
            return
        self.levels, self.raw = levels, raw
        self.phase = time.monotonic() * 4 if any(levels) else 0
        self.setNeedsDisplay_(True)

    def drawRect_(self, dirty):
        inks = (GREEN, 0x13B7AB) if self.raw else (BLUE, 0x8462FF)
        w = self.bounds().size.width
        a = max(self.levels)
        for j in range(10):
            path = A.NSBezierPath.bezierPath()
            path.moveToPoint_((0, 92))
            for k in range(1, 101):
                t = k / 100
                amp = (13 + 36 * a) * math.sin(math.pi*t) * (.64 + .36*math.cos(9*t + j*.05))
                dy = amp * (.75*math.sin(21*t + j*.26 + self.phase) + .37*math.sin(34*t - j*.12))
                path.lineToPoint_((w*t, 92 - dy))
            path.setLineWidth_(1.6 if j in (0, 9) else 1)
            color(inks[j // 5], .82 if j in (0, 9) else .34).setStroke()
            path.stroke()
        for start, level in zip((54, 323), self.levels):
            for i in range(14):
                color(inks[0] if i < round(level * 14) else 0xCFDBED).setFill()
                A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    rect(start + i*8, 18, 5, 10), 2, 2).fill()


class SpeechPanel:
    def __init__(self, window, owner):
        self.window = window
        content = window.contentView()
        window.setAppearance_(A.NSAppearance.appearanceNamed_(A.NSAppearanceNameAqua))
        window.setBackgroundColor_(A.NSColor.whiteColor())
        window.setTitlebarAppearsTransparent_(True)
        window.setTitleVisibility_(A.NSWindowTitleHidden)
        surface(content, rect(0, 0, 504, 646), 0xFFFFFF, radius=0)

        def place(view, x, y, w, h):
            view.setFrame_(rect(x, y, w, h))
            content.addSubview_(view)
            return view

        def label(text, x, y, w, h=20, size=13, rgb=INK, bold=False, align='left'):
            field = A.NSTextField.wrappingLabelWithString_(text)
            field.setTextColor_(color(rgb))
            field.setFont_((A.NSFont.boldSystemFontOfSize_ if bold else A.NSFont.systemFontOfSize_)(size))
            field.setAlignment_({'center': A.NSTextAlignmentCenter, 'right': A.NSTextAlignmentRight,
                                 'left': A.NSTextAlignmentLeft}[align])
            return place(field, x, y, w, h)

        def button(title, action, x, y, w, h=32, rgb=MUTED, size=13, symbol=None):
            btn = A.NSButton.buttonWithTitle_target_action_(title, owner, action)
            btn.setBordered_(False)
            btn.setContentTintColor_(color(rgb))
            btn.setFont_(A.NSFont.systemFontOfSize_weight_(size, A.NSFontWeightMedium))
            if symbol:
                image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, None)
                if image:
                    btn.setImage_(image)
                    btn.setImagePosition_(A.NSImageLeft)
            return place(btn, x, y, w, h)

        self.settings = button(' 设置', 'showPreferences:', 399, 610, 85, symbol='gearshape')
        surface(content, rect(24, 567, 35, 35), BLUE, radius=10)
        mark = A.NSImageView.alloc().init()
        mark.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_('waveform', None))
        mark.setContentTintColor_(A.NSColor.whiteColor())
        mark.setImageScaling_(A.NSImageScaleProportionallyUpOrDown)
        place(mark, 30, 573, 23, 23)
        label('Doppelvoice', 69, 567, 167, 31, 21, INK, True)
        self.provider = button('', 'showPreferences:', 265, 568, 120)
        self.badge = surface(content, rect(392, 572, 88, 26), 0xE6F8F1, radius=13)
        self.status = label('', 392, 573, 88, 20, 12, GREEN, True, 'center')
        self.hero = surface(content, rect(24, 367, 456, 180), 0xEEF5FF, 0xDFEAFB, 16)
        self.wave = place(DVLevelView.alloc().init(), 25, 368, 454, 178)
        self.direction = label('', 43, 507, 278, 24, 15, INK, True)
        self.clock = label('', 308, 508, 152, 22, 14, BLUE, True, 'right')
        for x, text in ((43, '输入'), (312, '输出')):
            label(text, x, 378, 35, 20, 12, MUTED)
        self.shortcuts = []
        for x, title, keys, ink in [(24, '按住翻译', '右 Option', BLUE),
                                     (258, '按住说原声', '右 ⌘  +  右 Option', GREEN)]:
            self.shortcuts.extend((surface(content, rect(x, 254, 222, 92), 0xFAFBFD, 0xE4E9F1),
                                   label(title, x, 301, 222, 23, 14, ink, True, 'center'),
                                   surface(content, rect(x + (54 if ink == BLUE else 38), 269,
                                                         114 if ink == BLUE else 146, 27), 0xFFFFFF, 0xDDE5F0, 6),
                                   label(keys, x, 266, 222, 25, 13, MUTED, False, 'center')))
        self.source = label('', 70, 314, 410, 39, 14, MUTED)
        self.target = label('', 70, 246, 410, 68, 21, INK, True)
        self.caption_tags = []
        for y, text, ink, bg in [(332, '原文', MUTED, 0xEFF2F6), (293, '译文', BLUE, 0xE9F2FF)]:
            self.caption_tags.append((surface(content, rect(25, y, 36, 20), bg, radius=5),
                                      label(text, 25, y, 36, 18, 11, ink, True, 'center')))
        self.info = label('', 25, 218, 454, 28, 11, MUTED, False, 'center')
        surface(content, rect(24, 132, 456, 86), 0xFFFFFF, 0xE1E7EF)
        self.device_buttons = []
        for y, name, symbol in ((175, '麦克风', 'mic'), (133, '输出至', 'headphones')):
            msg = button('  '+name, 'audioPreferences:', 33, y, 86, 42, symbol=symbol)
            device = button('', 'audioPreferences:', 126, y, 344, 42, INK)
            device.setAlignment_(A.NSTextAlignmentRight)
            device.cell().setLineBreakMode_(A.NSLineBreakByTruncatingMiddle)
            self.device_buttons.extend((msg, device))
        surface(content, rect(40, 174, 424, 1), 0xEAEFF5, radius=0)
        self.primary = surface(content, rect(24, 69, 256, 45), BLUE)
        self.manual = button('开始翻译', 'toggleMic:', 24, 69, 256, 45, 0xFFFFFF, 15)
        surface(content, rect(292, 69, 188, 45), 0xFFFFFF, 0xD9E1EC)
        self.secondary = button('原声直通', 'secondary:', 292, 69, 188, 45, INK, 14)
        surface(content, rect(0, 0, 504, 51), 0xF8FAFD, radius=0)
        button(' 运行统计', 'showUsage:', 14, 9, 101, symbol='chart.bar')
        self.cost = label('', 119, 12, 266, 22, 13, INK, True, 'center')
        self.more = button(' 更多', 'more:', 392, 9, 87, symbol='ellipsis')
        self.previous = None
        self._caption_until = 0.0

    def render(self, cfg, session, ready, loading, today, permission, key_status, override, message):
        mode = session.mode
        idle = mode == 'idle'
        raw = mode in LOCAL_MODES or (mode == 'finishing' and session._finishing_mode in LOCAL_MODES)
        test = mode == 'selfcheck'
        translating = mode in ('manual', 'hold', 'finishing') and not raw
        if translating and (session.target or session.source):
            self._caption_until = time.monotonic() + 8
        recent = idle and bool(session.target or session.source) and time.monotonic() < self._caption_until
        stats = session.stats
        self.wave.update_levels(0 if idle else stats.input_level, 0 if idle else stats.output_level, raw)
        seconds = int(stats.recorded_seconds) if not idle else 0
        clock = f'{seconds // 60:02d}:{seconds % 60:02d}' + (' / 00:05' if test else '')
        if self.clock.stringValue() != clock:
            self.clock.setStringValue_(clock)
        cost = (f'今日约  ¥{today:.5f}' if idle else f'本次约  ¥{session.current_cost():.5f}'
                if translating else '本地处理 · 免费' if raw or test else '不上传发言')
        if self.cost.stringValue() != cost:
            self.cost.setStringValue_(cost)
        summary = stats.summary() if not idle else ''
        key = (mode, ready, loading, cfg, raw, recent, session.source, session.target, session.message, session.error,
               summary, permission, key_status, override, message)
        if self.previous == key:
            return
        self.previous = key
        state = ('读取中' if loading else '已就绪' if ready else '待配置')
        if not idle:
            state = ('收尾中' if mode == 'finishing' else '原声中' if raw else '回放中' if test and stats.stage == 'replay'
                     else '录音中' if test else '翻译中' if translating else '检测中')
        failed = idle and bool(session.error)
        ink, bg = ((RED, 0xFFEFEE) if failed else (GREEN, 0xE6F8F1) if raw or idle and ready
                   else (BLUE, 0xE8F1FF))
        self.badge.setFillColor_(color(bg))
        self.status.setTextColor_(color(ink))
        self.status.setStringValue_('●  ' + ('失败' if failed else state))
        self.provider.setTitle_('阿里云千问  ›' if cfg.provider == 'qwen' else '豆包同传  ›')
        self.provider.setToolTip_(cfg.model)
        self.hero.setFillColor_(color(0xE8FAF5 if raw else 0xEEF5FF))
        self.clock.setTextColor_(color(GREEN if raw else BLUE))
        direction = '  →  '.join(LANGS.get(k, k) for k in cfg.direction.split(' → '))
        self.direction.setStringValue_('本地录音自检' if test else '本地直通' if raw else
                                       '中英互译' if cfg.direction == 'zhen → zhen' else direction)
        for v in self.shortcuts:
            v.setHidden_(not idle or recent)
        self.target.setHidden_(idle and not recent)
        src = session.source if (translating or recent) and cfg.show_source else ''
        dst = session.target if translating or recent else ''
        for controls, value in zip(self.caption_tags, (src, dst)):
            for v in controls:
                v.setHidden_(not value)
        self.source.setHidden_(not src)
        self.target.setFrame_(rect(70, 246, 410, 73) if dst else rect(26, 246, 452, 68))
        self.source.setStringValue_(src[-54:])
        self.source.setToolTip_(src)
        self.target.setToolTip_(dst)
        self.target.setFont_(A.NSFont.boldSystemFontOfSize_(cfg.font_size if dst else 17))
        self.target.setAlignment_(A.NSTextAlignmentLeft if dst else A.NSTextAlignmentCenter)
        # Fit by rendered height, not character count: CJK and Latin wrap differently.
        tail = self._fit_caption(dst) if dst else ''
        self.target.setStringValue_(tail or (
            '正在直通原声，不进行翻译' if raw else session.message if test or not translating else '等待译文…'))
        info = message or session.message
        if not idle:
            info = summary if not test else '关麦后仅通过耳机回放，不上传、不保存录音。'
        elif not cfg.hotkeys:
            info = '快捷键已暂停 · ' + info
        if permission in ('受限', '未授权'):
            info = f'麦克风{permission}，请检查系统隐私设置。'
        self.info.setStringValue_(info)
        self.info.setToolTip_(f'{info} · 麦克风{permission} · {key_status}')
        self.info.setTextColor_(color(RED if failed or permission in ('未授权', '受限') else MUTED))
        audio = override if test and override else cfg.audio
        local = audio.monitor_device or '未选择耳机'
        virtual = audio.output_device or '未选择虚拟麦'
        out = local + ' · 本地' if test or audio.output_mode == 'local' else virtual
        if not test and audio.output_mode == 'both':
            out += ' + ' + local
        for view, text in ((self.device_buttons[1], audio.input_device or '系统默认麦克风'),
                           (self.device_buttons[3], out)):
            view.setTitle_(text + '   ›')
            view.setToolTip_(text)
        for v in (self.provider, self.settings, *self.device_buttons):
            v.setEnabled_(idle)
        label = ('开始翻译' if ready else '配置翻译服务') if idle else (
            '取消自检' if test else '正在收尾…' if mode == 'finishing' else '停止直通' if raw
            else '停止翻译' if translating else '检测中…')
        self.primary.setFillColor_(color(BLUE if idle else RED))
        self.manual.setTitle_(label)
        self.manual.setEnabled_(idle or test or mode in ACTIVE_MODES)
        self.secondary.setTitle_('原声直通' if idle else '切换到翻译' if raw else '音频与设备' if test else '查看统计')
        self.secondary.setEnabled_(mode != 'finishing')

    def _fit_caption(self, text):
        text = text.replace('\n', ' ')
        font = self.target.font()
        bounds = self.target.bounds().size

        def fits(value):
            string = A.NSAttributedString.alloc().initWithString_attributes_(value, {A.NSFontAttributeName: font})
            measured = string.boundingRectWithSize_options_((bounds.width - 6, 1000), A.NSStringDrawingUsesLineFragmentOrigin)
            return measured.size.height <= bounds.height - 1

        if len(text) <= 240 and fits(text):
            return text
        lo, hi = 0, min(len(text), 240)
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if fits('…' + text[-mid:]):
                lo = mid
            else:
                hi = mid
        tail = text[-lo:]
        if ' ' in tail[:12]:
            tail = tail.split(' ', 1)[1]
        return '…' + tail
