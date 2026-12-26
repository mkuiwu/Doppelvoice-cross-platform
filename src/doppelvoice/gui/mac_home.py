"""AppKit home: independent speech and meeting controls on the same render tick."""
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
    """One meeting waveform or two compact speech meters, driven by live RMS."""
    levels = ()
    raw = False
    phase = 0.0

    @objc.python_method
    def update_levels(self, *readings, raw=False):
        levels = tuple(round(value, 2) for value in readings)
        if levels == self.levels and not any(levels) and raw == self.raw:
            return
        self.levels, self.raw = levels, raw
        self.phase = time.monotonic() * 4 if any(levels) else 0
        self.setNeedsDisplay_(True)

    def drawRect_(self, dirty):
        w = self.bounds().size.width
        h = self.bounds().size.height
        bar = A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_
        if len(self.levels) == 1:
            level = self.levels[0]
            for i in range(73):
                t = i / 72
                envelope = math.sin(math.pi*t) ** .5 * math.cos(t*15 + self.phase) ** 4
                height = 3 + (h-3) * level * envelope * (.85 + .15*math.sin(t*50 + self.phase))
                color(BLUE if t < .5 else 0x705CF1, .82 if level else .23).setFill()
                bar(rect((w-3)*t, (h-height)/2, 3, height), 1.5, 1.5).fill()
        else:
            for index, level in enumerate(self.levels):
                for i in range(10):
                    ink = GREEN if self.raw else BLUE
                    color(ink if i < round(level * 10) else 0xCFDBED).setFill()
                    bar(rect(index*w/2 + i*5, 0, 3, h), 1.5, 1.5).fill()


class SpeechPanel:
    def __init__(self, window, owner):
        self.window = window
        self.owner = owner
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
                    btn.setImageHugsTitle_(True)
            return place(btn, x, y, w, h)

        def icon(symbol, x, y, size, tint):
            mark = A.NSImageView.alloc().init()
            mark.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, None))
            mark.setContentTintColor_(color(tint))
            mark.setImageScaling_(A.NSImageScaleProportionallyUpOrDown)
            return place(mark, x, y, size, size)

        surface(content, rect(22, 592, 39, 39), BLUE, radius=11)
        icon('waveform', 28, 598, 27, 0xFFFFFF)
        label('声亦 Doppelvoice', 71, 594, 211, 33, 22, INK, True)
        self.setup = button(' 自检', 'showSetup:', 284, 596, 81, size=14, symbol='checkmark.circle')
        self.setup.setToolTip_('配置向导与自检')
        self.more = button('', 'more:', 369, 596, 35, symbol='ellipsis.circle')
        self.more.setToolTip_('更多')
        self.settings = button(' 设置', 'showPreferences:', 409, 596, 77, size=14, symbol='gearshape')

        surface(content, rect(17, 344, 470, 232), 0xFFFFFF, 0xDDE3EA, 14)
        icon('mic', 34, 542, 23, MUTED)
        label('发言翻译', 69, 537, 112, 30, 19, INK, True)
        self.wave = place(DVLevelView.alloc().init(), 186, 549, 115, 9)
        self.wave.setToolTip_('麦克风输入 / 发言输出')
        self.clock = label('', 301, 541, 94, 22, 13, MUTED, False, 'right')
        self.status = label('', 397, 541, 74, 23, 14, MUTED, True, 'right')
        surface(content, rect(34, 531, 436, 1), 0xE5E9EF, radius=0)
        self.direction = label('', 32, 500, 289, 25, 15, INK, True)
        self.provider = button('', 'showPreferences:', 326, 498, 143, 33, INK, 14)
        self.provider.setAlignment_(A.NSTextAlignmentRight)
        self.source = label('', 32, 474, 440, 20, 13, MUTED)
        self.target = label('', 32, 441, 440, 33, 21, INK, True)
        self.primary = surface(content, rect(34, 404, 212, 87), 0xFAFBFD, 0xD5DDE9)
        self.secondary_bg = surface(content, rect(258, 404, 212, 87), 0xFAFBFD, 0xD5DDE9)
        self.shortcuts = []
        for x, width, keys in [(34, 112, '按住  右 Option'), (258, 160, '按住  右 ⌘ + 右 Option')]:
            self.shortcuts.extend((surface(content, rect(x + (212-width)/2, 418, width, 23),
                                                   0xF4F6F9, 0xDDE3EC, 5),
                                   label(keys, x, 418, 212, 21, 12, MUTED, False, 'center')))
        self.manual = button('开始翻译', 'toggleMic:', 34, 404, 212, 87, INK, 16)
        self.secondary = button('原声直通', 'secondary:', 258, 404, 212, 87, INK, 16)
        self.device_buttons = []
        for x, symbol in ((34, 'mic'), (258, 'headphones')):
            device = button('', 'audioPreferences:', x, 371, 212, 30, MUTED, 12, symbol)
            device.cell().setLineBreakMode_(A.NSLineBreakByTruncatingMiddle)
            self.device_buttons.append(device)
        self.info = label('', 32, 349, 440, 22, 12, MUTED, False, 'center')
        self.info.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        surface(content, rect(17, 52, 470, 278), 0xF0F5FF, 0xCADAF6, 14)
        surface(content, rect(34, 294, 30, 24), BLUE, radius=7)
        label('CC', 34, 294, 30, 22, 14, 0xFFFFFF, True, 'center')
        label('会议字幕', 73, 289, 112, 30, 19, INK, True)
        self.meeting_status = label('', 215, 293, 163, 23, 14, GREEN, True, 'right')
        surface(content, rect(388, 298, 1, 15), 0xCBD6E8, radius=0)
        icon('clock', 398, 298, 15, MUTED)
        self.meeting_clock = label('', 413, 293, 60, 23, 14, MUTED, True, 'right')
        surface(content, rect(34, 282, 436, 1), 0xD6E0EF, radius=0)
        surface(content, rect(34, 247, 26, 25), BLUE, radius=7)
        icon('video.fill', 39, 251, 17, 0xFFFFFF)
        self.meeting_app = button('', 'meetingPreferences:', 65, 242, 165, 35, INK, 14)
        self.meeting_app.setAlignment_(A.NSTextAlignmentLeft)
        self.meeting_app.cell().setLineBreakMode_(A.NSLineBreakByTruncatingMiddle)
        self.meeting_direction = label('', 231, 247, 241, 22, 13, MUTED, False, 'right')
        self.meeting_direction.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        self.meeting_wave = place(DVLevelView.alloc().init(), 45, 208, 414, 29)
        self.meeting_source = label('', 32, 181, 440, 23, 14, MUTED)
        self.meeting_target = label('', 32, 129, 440, 52, 19, INK, True)
        self.meeting_primary = surface(content, rect(34, 87, 142, 41), 0xFFFFFF, BLUE, 9)
        self.meeting_toggle = button('', 'meetingToggle:', 34, 87, 142, 41, BLUE, 15, 'play.fill')
        surface(content, rect(185, 87, 138, 41), 0xFFFFFF, 0xCAD3E1, 9)
        self.listen = button('  只听原声', 'listenToggle:', 185, 87, 138, 41, INK, 15, 'headphones')
        self.listen.setToolTip_('仅在耳机播放会议原声，不翻译、不上传。切换到字幕前先停止收听。')
        surface(content, rect(332, 87, 138, 41), 0xFFFFFF, 0xCAD3E1, 9)
        self.captions = button('', 'toggleCaptions:', 332, 87, 138, 41, INK, 15, 'eye')
        self.captions.setToolTip_('显示或隐藏悬浮字幕 · 右键菜单栏声波图标可解除鼠标穿透')
        self.meeting_info = label('', 32, 57, 440, 23, 13, MUTED, False, 'center')
        self.meeting_info.setLineBreakMode_(A.NSLineBreakByTruncatingTail)

        surface(content, rect(20, 40, 464, 1), 0xE5E9EF, radius=0)
        button(' 运行统计', 'showUsage:', 16, 4, 100, size=14, symbol='chart.bar')
        self.cost = label('', 117, 8, 270, 21, 12, MUTED, False, 'center')
        self.meeting_settings = button(' 字幕设置', 'meetingPreferences:', 388, 4, 100,
                                       size=14, symbol='slider.horizontal.3')
        self.previous = None
        self._previous_meeting = None
        self._caption_until = 0.0

    def render(self, cfg, session, ready, today, permission, key_status, override, message):
        self._render_meeting()
        mode = session.mode
        idle = mode == 'idle'
        raw = mode in LOCAL_MODES or (mode == 'finishing' and session._finishing_mode in LOCAL_MODES)
        test = mode == 'selfcheck'
        translating = mode in ('manual', 'hold', 'finishing') and not raw
        if translating and (session.target or session.source):
            self._caption_until = time.monotonic() + 8
        recent = idle and bool(session.target or session.source) and time.monotonic() < self._caption_until
        stats = session.stats
        self.wave.update_levels(0 if idle else stats.input_level, 0 if idle else stats.output_level, raw=raw)
        seconds = int(stats.recorded_seconds) if not idle else 0
        clock = f'{seconds // 60:02d}:{seconds % 60:02d}' + (' / 00:05' if test else '')
        if self.clock.stringValue() != clock:
            self.clock.setStringValue_(clock)
        cost = (f'今日约  ¥{today:.5f}' if idle else f'本次约  ¥{session.current_cost():.5f}'
                if translating else '本地处理 · 免费' if raw or test else '不上传发言')
        if self.cost.stringValue() != cost:
            self.cost.setStringValue_(cost)
        summary = stats.summary() if not idle else ''
        key = (mode, ready, cfg, raw, recent, session.source, session.target, session.message, session.error,
               summary, permission, key_status, override, message)
        if self.previous == key:
            return
        self.previous = key
        state = '待机' if ready else '待配置'
        if not idle:
            state = ('收尾中' if mode == 'finishing' else '原声中' if raw else '回放中' if test and stats.stage == 'replay'
                     else '录音中' if test else '翻译中' if translating else '检测中')
        failed = idle and bool(session.error)
        ink = RED if failed else GREEN if raw else MUTED if idle else BLUE
        self.wave.setHidden_(idle)
        self.clock.setHidden_(idle)
        self.status.setTextColor_(color(ink))
        self.status.setStringValue_('●  ' + ('失败' if failed else state))
        self.provider.setTitle_('阿里云千问  ›' if cfg.provider == 'qwen' else '豆包同传  ›')
        self.provider.setToolTip_(cfg.model)
        self.clock.setTextColor_(color(GREEN if raw else BLUE))
        direction = '  →  '.join(LANGS.get(k, k) for k in cfg.direction.split(' → '))
        self.direction.setStringValue_('本地录音自检' if test else '本地直通' if raw else
                                       '中英互译' if cfg.direction == 'zhen → zhen' else direction)
        hints = idle and not recent and cfg.hotkeys
        for v in self.shortcuts:
            v.setHidden_(not hints)
        self.target.setHidden_(idle and not recent)
        src = session.source if (translating or recent) and cfg.show_source else ''
        dst = session.target if translating or recent else ''
        self.source.setHidden_(not src)
        self.target.setFrame_(rect(32, 441, 440, 33 if src else 52))
        self.source.setStringValue_(self._fit_caption(self.source, src))
        self.source.setToolTip_(src)
        self.target.setToolTip_(dst)
        self.target.setFont_(A.NSFont.boldSystemFontOfSize_(min(cfg.font_size, 24) if dst else 16))
        self.target.setAlignment_(A.NSTextAlignmentLeft if dst else A.NSTextAlignmentCenter)
        # Fit by rendered height, not character count: CJK and Latin wrap differently.
        tail = self._fit_caption(self.target, dst)
        self.target.setStringValue_(tail or (
            '正在直通原声，不进行翻译' if raw else session.message if test or not translating else '等待译文…'))
        info = session.error or message or session.message
        if not idle:
            info = summary if not test else '关麦后仅通过耳机回放，不上传、不保存录音。'
        else:
            if info == '待机 · 按住右 Option 说话':
                info = ''
            if not cfg.hotkeys:
                info = '快捷键已暂停' + (' · ' + info if info else '')
        if permission in ('受限', '未授权'):
            info = f'麦克风{permission}，请检查系统隐私设置。'
        self.info.setStringValue_(info)
        self.info.setToolTip_(f'{info} · 麦克风{permission} · {key_status}')
        self.info.setTextColor_(color(RED if failed or permission in ('未授权', '受限') else MUTED))
        audio = override if test and override else cfg.audio
        local = audio.monitor_device or '未选择耳机'
        virtual = ('我的发言 · 发送到会议' if audio.output_device == 'MixDesk X WebRTC'
                   else audio.output_device or '请设置发言设备')
        out = local + ' · 本地' if test or audio.output_mode == 'local' else virtual
        if not test and audio.output_mode == 'both':
            out += ' + ' + local
        for view, text in zip(self.device_buttons, (audio.input_device or '系统默认麦克风', out)):
            view.setFrameOrigin_((view.frame().origin.x, 371 if info else 359))
            view.setTitle_(' ' + text + '   ›')
            view.setToolTip_(text)
        if not test and audio.output_mode != 'local' and audio.output_device:
            self.device_buttons[1].setToolTip_(f'会议软件的麦克风选 {audio.output_device} · 点击查看设置')
        for v in (self.provider, self.settings, *self.device_buttons):
            v.setEnabled_(idle)
        label = ('开始翻译' if ready else '配置翻译服务') if idle else (
            '取消自检' if test else '正在收尾…' if mode == 'finishing' else '停止直通' if raw
            else '停止翻译' if translating else '检测中…')
        self.primary.setBorderColor_(color(0xD5DDE9 if idle else RED))
        secondary = '原声直通' if idle else '切换到翻译' if raw else '音频与设备' if test else '查看统计'
        for x, btn, bg, title, tint in ((34, self.manual, self.primary, label, INK if idle else RED),
                                        (258, self.secondary, self.secondary_bg, secondary, INK)):
            frame = rect(x, 404, 212, 87 if idle and not recent else 37)
            bg.setFrame_(frame)
            btn.setFrame_(frame)
            btn.setAttributedTitle_(A.NSAttributedString.alloc().initWithString_attributes_(title, {
                A.NSFontAttributeName: A.NSFont.boldSystemFontOfSize_(16 if idle else 14),
                A.NSForegroundColorAttributeName: color(tint), A.NSBaselineOffsetAttributeName: 25 if hints else 0}))
        self.manual.setEnabled_(idle or test or mode in ACTIVE_MODES)
        self.secondary.setEnabled_(mode != 'finishing')

    def _render_meeting(self):
        owner = self.owner
        meeting, options = owner.meeting, owner.meeting_options
        mode = meeting.mode
        active = mode != 'idle'
        visible = owner.captions.panel.isVisible()
        source, target = owner.meeting_feed.latest if mode in ('running', 'stopping') else ('', '')
        self.meeting_wave.update_levels(meeting.level if mode in ('running', 'test', 'monitor') else 0)
        seconds = int(meeting.seconds) if active else 0
        clock = f'{seconds // 60:02d}:{seconds % 60:02d}'
        if self.meeting_clock.stringValue() != clock:
            self.meeting_clock.setStringValue_(clock)
        key = (mode, visible, source, target, meeting.message, meeting.error,
               getattr(meeting, 'monitor_error', ''), options.app_name, options.bundle_id,
               options.provider, options.source, options.target,
               getattr(options, 'source_kind', 'app'), getattr(options, 'input_device', ''))
        if key == self._previous_meeting:
            return
        self._previous_meeting = key
        state, action = {
            'idle': ('待机', '开始字幕'),
            'monitor': ('本地收听', '开始字幕'),
            'test': ('测试中', '停止测试'), 'starting': ('启动中', '取消启动'),
            'running': ('运行中', '停止字幕'), 'stopping': ('停止中', '正在停止…'),
        }[mode]
        failed = bool(meeting.error) and not active
        ink = RED if failed else GREEN if mode == 'running' else BLUE if active else MUTED
        self.meeting_status.setTextColor_(color(ink))
        self.meeting_status.setStringValue_('●  ' + ('失败' if failed else state))
        is_line = getattr(options, 'source_kind', 'app') == 'device'
        app = (options.input_device if is_line else (options.app_name or options.bundle_id)) or '选择会议应用'
        self.meeting_app.setTitle_(('对方的声音' if is_line else app) + '  ›')
        self.meeting_app.setToolTip_(
            f'字幕输入：{options.input_device}（会议软件扬声器选它）' if is_line else (options.bundle_id or app))
        provider = '阿里云千问' if options.provider == 'qwen' else '豆包同传'
        direction = ('中英互译' if options.source == options.target == 'zhen' else
                     ' → '.join(LANGS.get(k, k) for k in (options.source, options.target)))
        self.meeting_direction.setStringValue_('本地播放 · 不上传' if mode == 'monitor' else f'{provider}  ·  {direction}')
        self.meeting_direction.setToolTip_(self.meeting_direction.stringValue())

        hint = meeting.message if meeting.message not in ('待机', '已停止') else ''
        if failed:
            hint = '请检查会议应用和字幕设置后重试'
        elif not active and not (options.input_device if is_line else options.bundle_id):
            hint = '请先在字幕设置中选择会议应用'
        preview = target or ('等待译文…' if source else hint)
        if not preview:
            preview = '等待会议音频…' if active else '开始后在这里预览双语字幕'
        self.meeting_source.setStringValue_(self._fit_caption(self.meeting_source, source))
        self.meeting_source.setToolTip_(source)
        self.meeting_target.setAlignment_(A.NSTextAlignmentLeft if source or target else A.NSTextAlignmentCenter)
        self.meeting_target.setTextColor_(color(INK if target else MUTED))
        self.meeting_target.setFont_(A.NSFont.boldSystemFontOfSize_(19 if target else 15))
        self.meeting_target.setStringValue_(self._fit_caption(self.meeting_target, preview))
        self.meeting_target.setToolTip_(preview)
        listening = mode == 'monitor'
        stopping = active and not listening
        self.meeting_primary.setBorderColor_(color(RED if stopping else BLUE))
        self.meeting_toggle.setContentTintColor_(color(RED if stopping else BLUE))
        self.meeting_toggle.setEnabled_(not listening and mode != 'stopping')
        self.listen.setEnabled_(is_line and (not active or listening))
        self.listen.setContentTintColor_(color(RED if listening else INK))
        for btn, title, symbol in ((self.meeting_toggle, action, 'stop.fill' if stopping else 'play.fill'),
                                   (self.listen, '停止收听' if listening else '只听原声', 'stop.fill' if listening else 'headphones'),
                                   (self.captions, '隐藏浮窗' if visible else '显示浮窗', 'eye.slash' if visible else 'eye')):
            if btn.title().strip() != title:
                btn.setTitle_('  ' + title)
                btn.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, None))
        info = ('仅本地收听，不计费。要看字幕，请先停止收听。' if listening else
                '正在停止音频…' if mode == 'stopping' else
                '隐藏浮窗不会停止翻译和计费' if mode in ('running', 'starting') else
                '仅测试会议音频，不翻译、不计费' if mode == 'test' else
                '只听原声免费 · 开启字幕会上传会议音频并计费' if is_line else '指定应用模式请在会议软件直接选择耳机')
        note = meeting.error if failed else (getattr(meeting, 'monitor_error', '') or info)
        self.meeting_info.setStringValue_(note)
        self.meeting_info.setToolTip_(note)
        self.meeting_info.setTextColor_(color(RED if failed else MUTED))

    @staticmethod
    def _fit_caption(field, text):
        if not text:
            return ''
        text = text.replace('\n', ' ')
        font = field.font()
        bounds = field.bounds().size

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
        tail = text[-lo:] if lo else ''
        if ' ' in tail[:12]:
            tail = tail.split(' ', 1)[1]
        return '…' + tail
