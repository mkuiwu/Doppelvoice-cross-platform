"""Independent AppKit draft for meeting capture and caption appearance."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace

import AppKit as A
import objc

from doppelvoice.config import QWEN_REGIONS
from doppelvoice.gui.mac_home import BLUE, GREEN, LANGS, MUTED, RED, color, rect

_DEFAULT = dict(bilingual=True, size=24, source_size=16, opacity=.78, delay=6, time_mode='clock')
_DELAYS = (0, 3, 6, 10, 15)
_TIMES = (('本地时间', 'clock'), ('相对时间', 'elapsed'), ('不显示', 'off'))


class DVMeetingSample(A.NSView):
    """Local sample only: no panel, session or defaults are touched by sliders."""
    style = _DEFAULT

    def drawRect_(self, dirty):
        s = self.style
        rounded = A.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_
        gradient = A.NSGradient.alloc().initWithColors_([color(c) for c in (0xB8C4FF, 0xECE7FF, 0xC0D6FF)])
        gradient.drawInBezierPath_angle_(rounded(self.bounds(), 14, 14), 22)
        dual = s['bilingual']
        lines = [('我们来过一下周五的计划。', s['size'], A.NSFontWeightSemibold, 0xFFFFFF)]
        if dual:
            lines.append(('Let’s go over the plan for Friday.', s['source_size'], A.NSFontWeightRegular, 0xDFE4F3))
        text = [A.NSAttributedString.alloc().initWithString_attributes_(value, {
            A.NSFontAttributeName: A.NSFont.systemFontOfSize_weight_(size, weight),
            A.NSForegroundColorAttributeName: color(rgb)}) for value, size, weight, rgb in lines]
        stamp = {'clock': '16:24:32', 'elapsed': '00:02:16', 'off': ''}[s['time_mode']]
        inset = 88 if stamp else 64 if dual else 22
        width = max(502 if dual else 300, max(line.size().width for line in text) + inset + 22)
        height = sum(line.size().height for line in text) + 24 + (4 if dual else 0)
        left, bottom = (738-width)/2, (144-height)/2
        radius = 18 if dual else height/2
        color(0x191D2D, s['opacity']).setFill()
        rounded(rect(left, bottom, width, height), radius, radius).fill()
        if stamp:
            clock = A.NSAttributedString.alloc().initWithString_attributes_(stamp, {
                A.NSFontAttributeName: A.NSFont.monospacedDigitSystemFontOfSize_weight_(12, A.NSFontWeightMedium),
                A.NSForegroundColorAttributeName: color(0xB9CEF8)})
            clock.drawAtPoint_((left+17, bottom+height-29 if dual else 64))
        if dual and (not stamp or height > 70):
            for i, h in enumerate((9, 19, 29, 17, 8)):
                color(0x90B6FF if i < 3 else 0xB39AFF).setFill()
                rounded(rect(left+24+i*6, (61 if stamp else 72)-h/2, 3.4, h), 1.7, 1.7).fill()
        y = bottom + 12
        for line in text:
            line.drawAtPoint_((left+inset, y))
            y += line.size().height + 4


class MacMeetingPreferences(A.NSObject):
    @objc.python_method
    def build(self, shell):
        self.shell, self.owner = shell, shell.owner
        self.options = None
        self.previewing = False
        self._clear_key = False
        self._controls_state = self._level = None
        shell._heading('会议字幕', '翻译对方的声音，不使用你的麦克风。')
        self.sections = self._bind(shell._segments(0, 414, 348, ('音频与翻译', '浮窗样式')), 'sectionChanged:')
        self.sections.setControlSize_(A.NSControlSizeLarge)
        self.sections.setSelectedSegment_(0)
        page = shell._parent
        self.audio = shell._place(A.NSView.alloc().init(), 0, 0, 738, 406)
        self.style = shell._place(A.NSView.alloc().init(), 0, 0, 738, 406)
        shell._parent = self.audio
        self._build_audio(shell)
        shell._parent = self.style
        self._build_style(shell)
        shell._parent = page
        self.style.setHidden_(True)

    @objc.python_method
    def _bind(self, view, action):
        view.setTarget_(self)
        view.setAction_(action)
        return view

    @objc.python_method
    def _build_audio(self, p):
        p._label('音频来源', 0, 368, size=17, bold=True)
        self.source_kind = self._bind(p._segments(105, 364, 236, ('虚拟音频设备', '指定应用')), 'sourceKindChanged:')
        self.source_kind.setAccessibilityLabel_('字幕音频来源')
        self.status = p._label('', 350, 369, 335, 12, MUTED)
        self.status.setAlignment_(A.NSTextAlignmentRight)
        self.reload = p._button('', 'reloadApps:', 699, 364, 39, symbol='arrow.clockwise',
                                flat=True, ink=MUTED, target=self)
        self.reload.setAccessibilityLabel_('刷新音频来源列表')
        p._box(0, 286, 738, 68)
        p._box(19, 303, 34, 34, BLUE, None, 10)
        icon = A.NSImageView.alloc().init()
        icon.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_('waveform', None))
        icon.setContentTintColor_(A.NSColor.whiteColor())
        p._place(icon, 24, 308, 24, 24)
        self.app = self._bind(p._popup(62, 304, 325), 'appChanged:')
        self.app.setAccessibilityLabel_('听哪个应用')
        self.app.setBordered_(False)
        self.app.setFont_(A.NSFont.systemFontOfSize_(16))
        self.device = self._bind(p._popup(62, 304, 325), 'deviceChanged:')
        self.device.setAccessibilityLabel_('会议音频输入设备')
        self.device.setBordered_(False)
        self.device.setFont_(A.NSFont.systemFontOfSize_(16))
        self.source_hint = p._label('', 62, 286, 386, 11, MUTED)
        self.bars = [p._box(459+i*11, 313, 5, 14, 0xDFE5EF, None, 2.5) for i in range(12)]
        self.test = p._button('检测音频', 'testAudio:', 615, 303, 108, target=self)
        self.monitor_label = p._label('我听会', 0, 241, 82, bold=True)
        self.monitor = self._bind(p._popup(86, 235, 222), 'monitorChanged:')
        self.monitor.setAccessibilityLabel_('会议原声监听设备')
        self.monitor.setToolTip_('把会议输入设备收到的原声实时播放到耳机，让你不用改 macOS 多输出设备。')
        self.install_btn = p._button('安装驱动', 'installDrivers:', 318, 235, 96, 32, target=self)
        self.install_btn.setAccessibilityLabel_('安装官方虚拟音频驱动')
        self.uninstall_btn = p._button('卸载', 'uninstallDrivers:', 422, 235, 64, 32,
                                       flat=True, ink=MUTED, target=self)
        self.driver_status_label = p._label('', 496, 241, 242, 12, MUTED)
        self.driver_status_label.setAlignment_(A.NSTextAlignmentRight)
        p._label('字幕翻译', 0, 205, size=17, bold=True)
        p._box(0, 0, 738, 191)
        for i, title in enumerate(('翻译方向', '翻译服务商', 'API Key')):
            p._row(143-i*48, title)
        self.source = self._bind(p._popup(429, 149, 128), 'languageChanged:')
        self.target = self._bind(p._popup(591, 149, 130), 'languageChanged:')
        p._label('→', 563, 151, 29, 17, MUTED)
        self.provider = self._bind(p._popup(429, 101, 292, [('阿里云千问', 'qwen'), ('豆包同传', 'doubao')]),
                                   'providerChanged:')
        self.keys = self._bind(p._segments(429, 52, 292, ('复用已有密钥', '单独配置')), 'keyChanged:')
        self.keys.setToolTip_('复用同一家服务商已保存的配置，不会修改发言密钥、地域或业务空间。')
        self.output = (p._label('输出方式', 19, 15, 100, bold=True), p._label('仅文字字幕', 437, 15, 260))
        self.hint = p._label('独立密钥 · 本机加密保存', 19, 15, 149, 12, MUTED)
        self.region = p._popup(163, 10, 120, [('北京', QWEN_REGIONS[0]), ('新加坡', QWEN_REGIONS[1])])
        self.workspace = p._entry(290, 10, 175)
        self.workspace.setPlaceholderString_('业务空间 ID')
        self.secret = p._entry(475, 10, 180, secret=True)
        self.clear_key_button = p._button('清除', 'clearKey:', 660, 10, 61, height=28,
                                          flat=True, ink=RED, target=self)
        for field, title in ((self.source, '原文语言'), (self.target, '译文语言'), (self.provider, '字幕翻译服务商'),
                             (self.secret, '独立 API Key'), (self.region, '地域'), (self.workspace, '业务空间 ID'),
                             (self.driver_status_label, '音频组件状态')):
            field.setAccessibilityLabel_(title)

    @objc.python_method
    def _build_style(self, p):
        self.sample = p._place(DVMeetingSample.alloc().init(), 0, 261, 738, 144)
        p._box(0, 40, 738, 207)
        for i, title in enumerate(('显示模式', '译文字号', '原文字号', '背景不透明度', '自动隐藏')):
            y = 211-i*41
            p._label(title, 19, y+5, 195, bold=True)
            if i:
                p._box(18, y+36, 702, 1, 0xE4E9F1, None, 0)
        self.dual = self._bind(p._segments(449, 209, 272, ('双语', '仅译文')), 'styleChanged:')
        self.sliders = {}
        for key, title, low, high, y in (('size', '译文字号', 16, 42, 174), ('source_size', '原文字号', 12, 30, 133),
                                         ('opacity', '背景不透明度', 35, 100, 92)):
            slider = A.NSSlider.sliderWithValue_minValue_maxValue_target_action_(low, low, high, self, 'styleChanged:')
            slider.setContinuous_(True)
            slider.setAccessibilityLabel_(title)
            p._place(slider, 408, y, 246, 24)
            value = p._label('', 657, y, 61, 14, MUTED)
            value.setAlignment_(A.NSTextAlignmentRight)
            self.sliders[key] = slider, value
        self.delay = p._popup(139, 44, 190, [(f'{n} 秒后' if n else '常显', n) for n in _DELAYS])
        self._bind(self.delay, 'styleChanged:')
        self.delay.setAccessibilityLabel_('自动隐藏')
        p._label('发言时间', 400, 52, 115, bold=True)
        self.time_mode = self._bind(p._popup(531, 44, 190, _TIMES), 'styleChanged:')
        self.time_mode.setAccessibilityLabel_('发言时间')
        self.time_mode.setToolTip_('按每句首次收到字幕的时间显示。相对时间从本次字幕记录开始计算。')
        p._button('恢复默认样式', 'resetStyle:', 0, 0, 99, flat=True, ink=BLUE, target=self)
        self.preview = p._button('预览浮窗', 'showSample:', 626, 0, 112, target=self)

    @objc.python_method
    def open_draft(self):
        if self.options is None:
            self.options = getattr(self.owner, 'meeting_options', None)
            if self.options is None:
                self.status.setStringValue_('此版本暂不支持会议字幕')
                self.sections.setEnabled_(False)
                for view in self.audio.subviews():
                    if isinstance(view, A.NSControl):
                        view.setEnabled_(False)
                return
            o = self.options
            self.sections.setSelectedSegment_(0)
            self.provider.selectItemAtIndex_(int(o.provider == 'doubao'))
            self.keys.setSelectedSegment_(int(o.own_key))
            self._clear_key = False
            profile = self.owner.meeting_profile(o.provider) if o.own_key else None
            self.workspace.setStringValue_((profile.workspace if profile else o.workspace) or '')
            region = (profile.region if profile else o.region) or QWEN_REGIONS[0]
            self.region.selectItemAtIndex_(QWEN_REGIONS.index(region) if region in QWEN_REGIONS else 0)
            self._languages(o.source, o.target)
            self._set_style(self.owner.caption_style())
            self._devices_list(o.input_device)
            self._monitors_list(o.monitor_device)
            self.source_kind.setSelectedSegment_(0 if o.source_kind == 'device' else 1)
            self._apps(o.bundle_id, o.app_name)
            self.sourceKindChanged_(None)
        self.sectionChanged_(None)

    @objc.python_method
    def _device_mode(self):
        return self.source_kind.selectedSegment() == 0

    @objc.python_method
    def _devices_list(self, selected):
        getter = getattr(self.owner, 'meeting_line_devices', None)
        names = list(getter()) if getter else []
        self.line_names = set(names)
        items = []
        for name in names:
            alias = ('对方的声音' if name == 'MixDesk X System' else
                     '我的发言' if name == 'MixDesk X WebRTC' else '其他设备')
            items.append((f'{alias} · {name}', name))
        self.shell._replace_items(self.device, items or [('未检测到虚拟音频设备，请先安装驱动', '')], selected)

    @objc.python_method
    def _monitors_list(self, selected):
        from doppelvoice.audio.mac_monitor import monitor_choices
        getter = getattr(self.owner, 'monitor_outputs', None)
        names = list(getter()) if getter else []
        items, chosen = monitor_choices(names, selected, meeting=True)
        self.shell._replace_items(self.monitor, items, chosen)

    @objc.python_method
    def _apps(self, selected, name):
        try:
            self.names = {bundle: title for title, bundle in self.owner.meeting_apps()}
            self._apps_error = ''
        except (OSError, ValueError, RuntimeError):
            self.names = {}
            self._apps_error = '无法读取应用列表，请刷新重试。'
        self.running = set(self.names)
        counts = Counter(self.names.values())
        items = [('请选择应用…', '')]
        for bundle, title in self.names.items():
            items.append((title if counts[title] == 1 else f'{title} · {bundle}', bundle))
        if selected and selected not in self.names:
            items.append((f'未运行：{name or selected}', selected))
            self.names[selected] = name
        self.shell._replace_items(self.app, items, selected)
        self.appChanged_(None)

    @objc.python_method
    def refresh_routes(self):
        self._devices_list(self.shell._value(self.device))
        self._monitors_list(self.shell._value(self.monitor))
        self._controls_state = None
        self.refresh()

    def reloadApps_(self, sender):
        selected = self.shell._value(self.app)
        try:
            if not self.owner.rescan_audio():
                self.shell.probe_result('正在使用音频，结束发言或字幕后将自动刷新。', False)
        except Exception:
            self.shell.probe_result('刷新音频设备失败，请检查系统音频设置。', False)
        self._apps(selected, self.names.get(selected, ''))
        self.refresh()

    def appChanged_(self, sender):
        self.app.setToolTip_(self.shell._value(self.app) or None)
        self.refresh()

    def deviceChanged_(self, sender):
        self.refresh()

    def monitorChanged_(self, sender):
        self.refresh()

    def sourceKindChanged_(self, sender):
        self.refresh()

    def installDrivers_(self, sender):
        self.shell.window.makeFirstResponder_(None)
        try:
            message = self.owner.install_drivers()
            self.shell.probe_result(message, True)
        except (OSError, ValueError, RuntimeError) as exc:
            self.shell.probe_result(str(exc), False)
        self._controls_state = None
        self.refresh()

    def uninstallDrivers_(self, sender):
        self.shell.window.makeFirstResponder_(None)
        try:
            message = self.owner.uninstall_drivers()
            self.shell.probe_result(message, True)
        except (OSError, ValueError, RuntimeError) as exc:
            self.shell.probe_result(str(exc), False)
        self._controls_state = None
        self.refresh()

    @objc.python_method
    def _languages(self, source, target):
        qwen = self.shell._value(self.provider) == 'qwen'
        codes = [(v, k) for k, v in LANGS.items() if k != 'auto' and not (qwen and k == 'zhen')]
        if qwen:
            source, target = 'auto', 'zh' if target == 'zhen' else target
        elif source == 'auto':
            source = 'zh' if target == 'en' else 'en'
        self.shell._replace_items(self.source, [('自动识别', 'auto')] if qwen else codes, source)
        self.shell._replace_items(self.target, codes, target)

    def languageChanged_(self, sender):
        if self.shell._value(self.provider) == 'doubao':
            self.shell.pair_languages(sender, self.source, self.target)

    def providerChanged_(self, sender):
        self._languages(self.shell._value(self.source), self.shell._value(self.target))
        self.keyChanged_(None)

    def keyChanged_(self, sender):
        self.shell.window.makeFirstResponder_(None)
        self._clear_key = False
        self.secret.setStringValue_('')
        if self.keys.selectedSegment():
            provider = self.shell._value(self.provider)
            profile = self.owner.meeting_profile(provider)
            self.workspace.setStringValue_(profile.workspace if profile else '')
            region = profile.region if profile else QWEN_REGIONS[0]
            self.region.selectItemAtIndex_(QWEN_REGIONS.index(region) if region in QWEN_REGIONS else 0)
        self.refresh()

    def clearKey_(self, sender):
        self.shell.window.makeFirstResponder_(None)
        self._clear_key = True
        self.secret.setStringValue_('')
        self.refresh()

    def sectionChanged_(self, sender):
        self.shell.window.makeFirstResponder_(None)
        styling = bool(self.sections.selectedSegment())
        if sender is not None:
            self.leave()
            self.shell.reset_probe_state()
        self.audio.setHidden_(styling)
        self.style.setHidden_(not styling)
        self.refresh()

    def testAudio_(self, sender):
        try:
            if self._device_mode():
                self.owner.test_meeting(self.shell._value(self.device), source_kind='device',
                                        monitor_device=self.shell._value(self.monitor))
            else:
                self.owner.test_meeting(self.shell._value(self.app))
        except (OSError, ValueError) as exc:
            self.shell.probe_result(str(exc), False)
        self.refresh()

    @objc.python_method
    def _mode(self):
        return self.owner.meeting.mode

    @objc.python_method
    def refresh(self):
        session = self.owner.meeting
        mode = self._mode()
        testing = mode == 'test'
        idle = mode == 'idle'
        level = round(session.level * len(self.bars)) if not idle else 0
        if level != self._level:
            self._level = level
            for i, bar in enumerate(self.bars):
                bar.setFillColor_(color(BLUE if i < level else 0xDFE5EF))
        # Tick updates the meter, but must not interrupt text editing or rebuild controls.
        own = bool(self.keys.selectedSegment())
        qwen = self.shell._value(self.provider) == 'qwen'
        device_mode = self._device_mode()
        available = (self.shell._value(self.device) in self.line_names if device_mode
                     else self.shell._value(self.app) in self.running)
        credential_error = self.owner.credential_error
        error = self._apps_error or session.error or credential_error
        monitor_error = getattr(session, 'monitor_error', '')
        state = (mode, own, qwen, available, error, session.message, self._clear_key, device_mode,
                 self.shell._value(self.monitor) if device_mode else None, monitor_error)
        if state == self._controls_state:
            return
        self._controls_state = state
        for control in (self.reload, self.source_kind, self.app, self.device, self.monitor,
                        self.provider, self.target, self.keys, self.install_btn):
            control.setEnabled_(idle)
        self.uninstall_btn.setEnabled_(idle)
        self.app.setHidden_(device_mode)
        self.device.setHidden_(not device_mode)
        for control in (self.monitor_label, self.monitor):
            control.setHidden_(not device_mode)
        self.source_hint.setStringValue_(
            '会议软件「扬声器」选这个设备；声亦只读取前 2 声道' if device_mode else '按应用进程采集，无需虚拟音频驱动')
        self.source.setEnabled_(idle and not qwen)
        for control in self.output:
            control.setHidden_(own)
        self.hint.setHidden_(not own)
        status = self.owner.key_status_for(self.shell._value(self.provider), meeting=True) if own else '复用发言密钥'
        if self._clear_key and own:
            status = '保存时清除密钥'
        self.hint.setStringValue_('保存后本机加密' if status == '未配置' else status)
        self.clear_key_button.setEnabled_(idle)
        self.clear_key_button.setHidden_(not own or status in ('未配置', '复用发言密钥', '保存时清除密钥'))
        for control in (self.secret, self.workspace, self.region):
            active = own and (qwen or control is self.secret)
            control.setHidden_(not active)
            control.setEnabled_(active and idle)
        self.secret.setPlaceholderString_('DashScope API Key' if qwen else '语音 API Key')
        self.preview.setEnabled_(idle)
        self.test.setEnabled_(testing or (idle and available))
        self.test.setTitle_('停止检测' if testing else '检测 5 秒')
        if mode == 'monitor':
            message = error or monitor_error or '正在本地收听，请回主窗口停止收听后修改设备'
        elif not idle and not testing:
            message = error or '字幕使用中，可修改浮窗样式'
        else:
            message = error or monitor_error or session.message or ''
        self.status.setStringValue_(message)
        self.status.setToolTip_(message or None)
        self.status.setTextColor_(color(RED if error else MUTED))
        getter = getattr(self.owner, 'driver_status', None)
        dstatus = getter() if getter else None
        self.driver_status_label.setStringValue_(dstatus.summary if dstatus else '')
        self.driver_status_label.setTextColor_(color(GREEN if dstatus and dstatus.ready else MUTED))
        self.driver_status_label.setToolTip_(
            '发言输出选 MixDesk X WebRTC（会议软件麦克风选它）；会议输入选 MixDesk X System（会议软件扬声器选它）。')

    @objc.python_method
    def _set_style(self, style):
        self.dual.setSelectedSegment_(int(not style['bilingual']))
        self.delay.selectItemAtIndex_(_DELAYS.index(style['delay']))
        self.time_mode.selectItemAtIndex_([key for _, key in _TIMES].index(style['time_mode']))
        for key, (slider, _) in self.sliders.items():
            slider.setDoubleValue_(style[key] * (100 if key == 'opacity' else 1))
        self.styleChanged_(None)

    @objc.python_method
    def _style(self):
        values = {key: round(slider.doubleValue()) for key, (slider, _) in self.sliders.items()}
        values['opacity'] /= 100
        return dict(values, bilingual=not self.dual.selectedSegment(), delay=self.shell._value(self.delay),
                    time_mode=self.shell._value(self.time_mode))

    def styleChanged_(self, sender):
        style = self._style()
        self.sample.style = style
        self.sample.setNeedsDisplay_(True)
        self.sliders['source_size'][0].setEnabled_(style['bilingual'])
        for key, (_, label) in self.sliders.items():
            label.setStringValue_(f'{style[key]:.0%}' if key == 'opacity' else f'{style[key]} pt')
        if self.previewing:
            self._preview()

    def resetStyle_(self, sender):
        self._set_style(_DEFAULT)

    def showSample_(self, sender):
        if self.previewing:
            self.leave()
        else:
            self._preview()

    @objc.python_method
    def _preview(self):
        try:
            self.owner.preview_captions(self._style())
            self.previewing = True
            self.preview.setTitle_('结束预览')
        except (OSError, ValueError) as exc:
            self.shell.probe_result(str(exc), False)

    @objc.python_method
    def leave(self):
        if self.options is not None:
            self.owner.cancel_meeting_test()
            self.owner.end_caption_preview()
            self.previewing = False
            self.preview.setTitle_('预览浮窗')

    @objc.python_method
    def discard(self):
        self.leave()
        self.options = None
        self._clear_key = False
        self.secret.setStringValue_('')

    @objc.python_method
    def save(self):
        if self.options is None:
            raise ValueError('请重新打开会议字幕设置。')
        mode = self._mode()
        if mode == 'test':
            self.owner.cancel_meeting_test()
        if mode in ('test', 'stopping') and self.owner.meeting.mode != 'idle':
            raise ValueError('正在停止检测或字幕，请稍后再保存。')
        if mode in ('starting', 'running'):
            self.owner.save_meeting(self.options, '', self._style())
            return
        value = self.shell._value
        device_mode = self._device_mode()
        kind = 'device' if device_mode else 'app'
        bundle = value(self.app) if not device_mode else self.options.bundle_id
        own = bool(self.keys.selectedSegment())
        independent = own and value(self.provider) == 'qwen'
        options = replace(self.options,
                          app_name=(self.names.get(bundle, '') if not device_mode else value(self.device) or ''),
                          bundle_id=bundle, source_kind=kind,
                          input_device=value(self.device) if device_mode else self.options.input_device,
                          monitor_device=(value(self.monitor) or 'off') if device_mode else self.options.monitor_device,
                          provider=value(self.provider), source=value(self.source), target=value(self.target),
                          own_key=own, workspace=self.workspace.stringValue().strip() if independent else self.options.workspace,
                          region=value(self.region) if independent else self.options.region)
        secret = self.secret.stringValue().strip() if own else ''
        if self._clear_key and own and not secret:
            self.owner.save_meeting(options, '', self._style(), clear_key=True)
        else:
            self.owner.save_meeting(options, secret, self._style())
