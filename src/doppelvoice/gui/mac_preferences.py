"""Reusable AppKit preferences. Read a draft on open and apply it only on Save."""
from __future__ import annotations

from dataclasses import replace

import AppKit as A
import objc
from loguru import logger

from doppelvoice.audio.devices import list_unique_devices
from doppelvoice.audio.adelvo_drivers import MEETING_INPUT, SPEECH_OUTPUT
from doppelvoice.audio.mac_devices import built_in_input
from doppelvoice.audio.mac_monitor import FOLLOW, bluetooth_warning, monitor_choices
from doppelvoice.audio.routing import is_local_output, is_virtual_device
from doppelvoice.config import Credentials, QWEN_REGIONS, valid_workspace
from doppelvoice.gui.mac_home import BLUE, GREEN, INK, LANGS, MUTED, RED, color, rect, surface
from doppelvoice.gui.mac_meeting_preferences import MacMeetingPreferences

_TABS = ('providers', 'audio', 'language', 'meeting', 'advanced')
_PROVIDERS = ('qwen', 'doubao')
_ROUTES = ('meeting', 'local', 'both')
_LINE, _SOFT, _TINT = 0xE4E9F1, 0xF6F8FB, 0xEEF5FF


class MacPreferences(A.NSObject):
    @objc.python_method
    def build(self, owner):
        self.owner = owner
        self._draft = None
        self._popup_values = {}
        self._clear_key = False
        self._tab = 'providers'
        self._keep = []
        size = A.NSScreen.mainScreen().visibleFrame().size
        scale = min(1., (size.width - 20) / 1010, (size.height - 54) / 628)
        frame = rect(0, 0, round(1010*scale), round(628*scale))
        self.window = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            frame, A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable, A.NSBackingStoreBuffered, False)
        self.window.setReleasedWhenClosed_(False)
        self.window.setDelegate_(self)
        self.window.setTitle_('Doppelvoice · 设置')
        self.window.setAppearance_(A.NSAppearance.appearanceNamed_(A.NSAppearanceNameAqua))
        self.window.center()
        self.canvas = A.NSView.alloc().initWithFrame_(frame)
        self.canvas.setBoundsSize_((1010, 628))
        self.window.contentView().addSubview_(self.canvas)
        self._build_shell()
        self._pages = {}
        self.meeting_page = MacMeetingPreferences.alloc().init()
        for key, build in zip(_TABS, (self._providers, self._audio, self._language,
                                      lambda: self.meeting_page.build(self), self._advanced)):
            page = A.NSView.alloc().initWithFrame_(rect(241, 71, 738, 554))
            self._pages[key] = page
            self.canvas.addSubview_(page)
            self._parent = page
            build()
        # The page's transparent header otherwise intercepts clicks over these buttons.
        self._parent = self.canvas
        self.cancel_button = self._button('取消', 'cancel:', 803, 562, 65, flat=True, ink=MUTED)
        self._box(880, 562, 99, 36, BLUE, None, 9)
        self.save_button = self._button('保存设置', 'save:', 880, 562, 99, 36, flat=True, ink=0xFFFFFF)
        self._show_page('providers', load=False)

    @objc.python_method
    def _place(self, view, x, y, w, h):
        view.setFrame_(rect(x, y, w, h))
        self._parent.addSubview_(view)
        self._keep.append(view)
        return view

    @objc.python_method
    def _box(self, x, y, w, h, bg=0xFFFFFF, border=_LINE, radius=12):
        box = surface(self._parent, rect(x, y, w, h), bg, border, radius)
        self._keep.append(box)
        return box

    @objc.python_method
    def _label(self, text, x, y, width=355, size=14, ink=INK, bold=False):
        field = A.NSTextField.labelWithString_(text)
        field.setTextColor_(color(ink))
        field.setFont_(A.NSFont.systemFontOfSize_weight_(size, A.NSFontWeightSemibold if bold else A.NSFontWeightRegular))
        field.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        return self._place(field, x, y, width, round(size * 1.6))

    @objc.python_method
    def _button(self, title, action, x, y, width, height=34, *, symbol=None, ink=INK, flat=False, target=None):
        b = A.NSButton.buttonWithTitle_target_action_(title, target or self, action)
        b.setBordered_(not flat)
        b.setContentTintColor_(color(ink))
        b.setFont_(A.NSFont.systemFontOfSize_weight_(13, A.NSFontWeightMedium))
        if symbol:
            b.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, None))
            b.setImagePosition_(A.NSImageLeft)
        return self._place(b, x, y, width, height)

    @objc.python_method
    def _row(self, y, title, detail='', line=True):
        self._label(title, 19, y + (30 if detail else 19), 353, bold=True)
        if detail:
            self._label(detail, 19, y+10, 390, 12, MUTED)
        if line:
            self._box(18, y, 702, 1, _LINE, None, 0)

    @objc.python_method
    def _switch(self, y, name):
        control = self._place(A.NSSwitch.alloc().init(), 676, y+17, 42, 26)
        control.setAccessibilityLabel_(name)
        return control

    @objc.python_method
    def _entry(self, x, y, w, secret=False):
        field = (A.NSSecureTextField if secret else A.NSTextField).alloc().init()
        field.setBezelStyle_(A.NSTextFieldRoundedBezel)
        field.setFont_(A.NSFont.systemFontOfSize_(13))
        field.setUsesSingleLineMode_(True)
        field.setDelegate_(self)
        return self._place(field, x, y, w, 25)

    @objc.python_method
    def _popup(self, x, y, w, items=()):
        control = A.NSPopUpButton.alloc().initWithFrame_pullsDown_(rect(x, y, w, 32), False)
        self._replace_items(control, items, None)
        return self._place(control, x, y, w, 32)

    @objc.python_method
    def _segments(self, x, y, w, labels, action=None):
        seg = self._place(A.NSSegmentedControl.alloc().init(), x, y, w, 34)
        seg.setSegmentCount_(len(labels))
        for i, text in enumerate(labels):
            seg.setLabel_forSegment_(text, i)
            seg.setWidth_forSegment_((w-12)/len(labels), i)
        if action:
            seg.setTarget_(self)
            seg.setAction_(action)
        return seg

    @objc.python_method
    def _heading(self, title, description):
        self._label(title, 0, 498, 420, 24, bold=True)
        self._label(description, 0, 473, 486, 13, MUTED)

    @objc.python_method
    def _build_shell(self):
        self._parent = self.canvas
        self._box(0, 0, 1010, 628, 0xFFFFFF, None, 0)
        self._box(0, 0, 210, 628, 0xF4F7FB, None, 0)
        self._box(209, 0, 1, 628, _LINE, None, 0)
        self._box(21, 568, 34, 34, BLUE, None, 10)
        mark = A.NSImageView.alloc().init()
        mark.setImage_(A.NSImage.imageWithSystemSymbolName_accessibilityDescription_('waveform', None))
        mark.setContentTintColor_(A.NSColor.whiteColor())
        mark.setImageScaling_(A.NSImageScaleProportionallyUpOrDown)
        self._place(mark, 27, 574, 22, 22)
        self._label('Doppelvoice', 65, 568, 135, 18, bold=True)
        self._label('偏好设置', 25, 524, 155, 12, MUTED)
        self._tabs = []
        for i, (title, symbol) in enumerate((('翻译服务商', 'cloud'), ('音频与设备', 'headphones'),
                                             ('语言与音色', 'character.bubble'), ('会议字幕', 'captions.bubble'),
                                             ('高级设置', 'slider.horizontal.3'))):
            y = 473-i*48
            bg = self._box(13, y, 183, 42, 0xE0EBFF, None, 9)
            button = self._button('   '+title, 'tab:', 25, y, 166, 42, symbol=symbol, flat=True)
            button.setAlignment_(A.NSTextAlignmentLeft)
            button.setTag_(i)
            self._tabs.append((bg, button))
        self._box(15, 119, 181, 1, _LINE, None, 0)
        for i, (name, action, symbol) in enumerate((('运行统计', 'showUsage:', 'chart.bar'),
                                                    ('返回主面板', 'cancel:', 'chevron.left'))):
            nav = self._button('   '+name, action, 26, 65-i*43, 155, 39, symbol=symbol, ink=MUTED, flat=True)
            nav.setAlignment_(A.NSTextAlignmentLeft)
        self._notice = self._box(241, 19, 738, 42, _TINT, None, 10)
        self._status_label = self._label('', 258, 28, 700, 13, MUTED)

    @objc.python_method
    def _providers(self):
        self._heading('翻译服务商', '管理翻译服务和凭据，待机时可切换。')
        self._label('选择服务商', 0, 430, 240, 16, bold=True)
        self._label('可分别配置，每次只使用一家', 556, 431, 182, 12, MUTED)
        self.cards = []
        for i, (title, model, mark, ink, bg) in enumerate((
                ('阿里云千问', 'Qwen LiveTranslate 3.8', 'Q', 0x714BE0, 0xEDE8FF),
                ('豆包同传', 'Seed LiveInterpret 2.0', '豆', BLUE, 0xE5F1FF))):
            x = 375*i
            card = self._box(x, 338, 363, 84)
            self._box(x+17, 360, 40, 40, bg, None, 11)
            self._label(mark, x+17, 363, 40, 19, ink, True).setAlignment_(A.NSTextAlignmentCenter)
            self._label(title, x+71, 380, 220, 15, bold=True)
            self._label(model, x+71, 358, 235, 12, MUTED)
            radio = self._label('', x+322, 359, 32, 22, BLUE)
            click = self._button('', 'providerChanged:', x, 338, 363, 84, flat=True)
            click.setTag_(i)
            click.setTransparent_(True)
            click.setAccessibilityLabel_(title)
            self.cards.append((card, radio, click))
        self._label('连接配置', 0, 285, 220, 16, bold=True)
        self._connection = self._label('', 441, 285, 295, 13, GREEN, True)
        self._connection.setAlignment_(A.NSTextAlignmentRight)
        self._box(0, 13, 738, 260)
        self._qwen = []
        self._doubao = []
        for objects, labels in ((self._qwen, [('地域', '与业务空间和密钥保持一致'), ('业务空间 ID', '只填 ID，无需填写完整域名'),
                                               ('连接方式', '开始发言后建立会话，结束后断开')]),
                                (self._doubao, [('认证方式', '可使用语音 API Key 或本机已配置的旧版双密钥'), ('资源 ID', '使用豆包同传 2.0 资源'),
                                                 ('预热并复用连接', '仅预热连接，不开麦；空闲 60 秒后释放')])):
            for y, (title, detail) in zip((208, 143, 13), labels):
                objects.append(self._label(title, 19, y+33, 320, bold=True))
                objects.append(self._label(detail, 19, y+11, 390, 12, MUTED))
        for y in (208, 143, 78):
            self._box(18, y, 702, 1, _LINE, None, 0)
        self.region = self._popup(438, 224, 283, [('北京（cn-beijing）', QWEN_REGIONS[0]), ('新加坡（ap-southeast-1）', QWEN_REGIONS[1])])
        self.region.setTarget_(self)
        self.region.setAction_('regionChanged:')
        self.workspace = self._entry(442, 163, 275)
        self.workspace.setPlaceholderString_('Workspace ID')
        self._qwen.extend((self.region, self.workspace, self._label('按需连接', 648, 33, 75, 13, MUTED)))
        self.auth = self._label('', 441, 227, 270, 13, MUTED)
        self.model = self._label('', 441, 162, 270, 13)
        self.warm = self._switch(14, '预热并复用连接')
        self._doubao.extend((self.auth, self.model, self.warm))
        self.key_label = self._label('', 19, 111, 300, bold=True)
        self._label('新密钥加密保存在本机，留空则不更改', 19, 89, 315, 12, MUTED)
        self.secret = self._entry(391, 98, 225, True)
        self.test_button = self._button('测试连接', 'testConnection:', 623, 94, 101, ink=BLUE)
        self.clear_key_button = self._button('清除密钥', 'clearKey:', 299, 97, 84,
                                             height=26, flat=True, ink=RED)
        self.reset_credentials_button = self._button('重置存储', 'resetCredentials:', 299, 97, 84,
                                                      height=26, flat=True, ink=RED)
        self.clear_key_button.setHidden_(True)
        self.reset_credentials_button.setHidden_(True)

    @objc.python_method
    def _audio(self):
        self._heading('音频与设备', '选好麦克风和耳机，再按下方提示设置会议软件。')
        self._button('刷新设备', 'refreshDevices:', 277, 491, 108, symbol='arrow.clockwise', flat=True, ink=BLUE)
        self.recommend = self._button('使用推荐配置', 'recommendAudio:', 399, 491, 150, ink=BLUE)
        self._box(0, 325, 738, 126)
        self._label('我说话 · 麦克风', 19, 420, 330, bold=True)
        self.mic_hint = self._label('', 19, 398, 337, 12, MUTED)
        self._box(18, 387, 702, 1, _LINE, None, 0)
        self._row(326, '我听会 · 耳机', '接收对方原声；需要时也听自己的译音', line=False)
        self.mic = self._popup(350, 402, 369)
        self.monitor = self._popup(350, 341, 369)
        self._label('我的译音发给谁？', 0, 285, 344, 16, bold=True)
        self.route = self._segments(0, 245, 738, ('只发给对方', '只给自己试听', '对方和我都听'), 'routeChanged:')
        self._box(0, 91, 738, 134, _TINT, 0xD8E4FD)
        self._label('腾讯会议 / 飞书 / Zoom 里这样选', 18, 188, 397, 15, BLUE, True)
        self._label('麦克风（输入） · 我的发言', 20, 155, 331, 13, MUTED)
        self._label('扬声器（输出） · 对方的声音', 384, 155, 331, 13, MUTED)
        self._box(366, 108, 1, 65, 0xD8E4FD, None, 0)
        self.speech_line = self._label('', 19, 112, 332, 17, INK, True)
        self.listen_line = self._label('', 382, 112, 335, 17, INK, True)
        self.audio_help = self._label('', 3, 58, 731, 13, MUTED)
        self._button('录 5 秒并回放', 'selfcheck:', 0, 7, 150, symbol='mic')
        self._button('高级音频设置  ›', 'audioAdvanced:', 571, 7, 165, flat=True, ink=BLUE)
        for control in (self.mic, self.monitor):
            control.setTarget_(self)
            control.setAction_('audioSelectionChanged:')

    @objc.python_method
    def _language(self):
        self._heading('语言与音色', '设置翻译方向和译音的呈现方式。')
        self._label('翻译方向', 0, 426, size=16, bold=True)
        self._box(0, 318, 738, 100)
        self._label('源语言', 19, 379, 200, 12, MUTED)
        self._label('目标语言', 424, 379, 200, 12, MUTED)
        self._label('→', 356, 327, 33, 24, BLUE, True)
        self.source = self._popup(14, 334, 305)
        self.target = self._popup(419, 334, 305)
        for control in (self.source, self.target):
            control.setTarget_(self)
            control.setAction_('languageChanged:')
        self._label('声音', 0, 269, size=16, bold=True)
        self._box(0, 141, 738, 120)
        self._row(201, '保留我的音色', '使用本次发言中的声音特征，无需预录')
        self.voice_clone = self._switch(201, '保留我的音色')
        self.voice_clone.setTarget_(self)
        self.voice_clone.setAction_('cloneChanged:')
        self.voice_hint = self._label('', 19, 157, 424, 13, MUTED)
        self.speaker = self._entry(440, 158, 277)
        self.speaker.setPlaceholderString_('豆包预设音色 ID')
        self._label('发言字幕', 0, 119, size=16, bold=True)
        self._box(0, 0, 738, 121)
        self._row(60, '同时显示原文和译文')
        self.source_text = self._switch(60, '同时显示原文和译文')
        self._row(0, '译文字号', line=False)
        self.font_size = self._segments(512, 13, 210, ('小', '标准', '大'))

    @objc.python_method
    def _advanced(self):
        self._heading('高级设置', '译音会自动均衡音量。下方微调只影响译音，不改变会议原声。')
        self._box(0, 327, 738, 126)
        self._row(392, '我的发言 · 虚拟麦克风', '会议软件的麦克风要选同一个设备')
        self.output = self._popup(348, 406, 372)
        self.output.setTarget_(self)
        self.output.setAction_('audioSelectionChanged:')
        self._label('译音音量微调', 19, 347, 174, bold=True)
        self.trims = {}
        for key, title, x in [('qwen', '千问', 244), ('doubao', '豆包', 501)]:
            self._label(title, x, 347, 53, 14, MUTED)
            options = [(f'{i:+d} dB' if i else '标准 · 0 dB', i) for i in range(-6, 7)]
            self.trims[key] = self._popup(x + 48, 341, 166, options)
            self.trims[key].selectItemAtIndex_(6)
        self._box(0, 230, 738, 77)
        self._label('启用全局快捷键', 19, 271, 325, bold=True)
        self._label('按住右 Option 翻译  ·  先按右 ⌘ 再按右 Option 直通原声', 19, 244, 600, 13, MUTED)
        self.hotkeys = self._switch(238, '启用全局快捷键')
        self._label('隐私与诊断', 0, 183, size=16, bold=True)
        self._box(0, 0, 738, 177)
        self._row(117, '保存译音文件', '仅用于本机排查，默认关闭')
        self.dump_audio = self._switch(117, '保存译音文件')
        self._row(58, '将字幕写入日志', '开启后将保存发言内容，请谨慎使用')
        self.log_subtitle = self._switch(58, '将字幕写入日志')
        self._row(0, '运行记录', '记录设备、时长、服务商和用量等信息', False)
        self._button('查看统计  ›', 'showUsage:', 614, 14, 108, ink=BLUE, flat=True)

    @objc.python_method
    def show(self, tab='providers'):
        self.load_draft(tab)
        A.NSApp().activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)

    @objc.python_method
    def load_draft(self, tab='providers'):
        self._clear_drafts()
        self._show_page(tab)

    @objc.python_method
    def _load_speech(self):
        self._draft = self.owner.preferences()
        self._draft['profiles'] = dict(self._draft['profiles'])
        self._recommended = False
        self._link_monitor = False
        for provider, popup in self.trims.items():
            popup.selectItemAtIndex_(getattr(self._draft['audio'], provider + '_trim_db') + 6)
        self._refresh_devices(self._draft['audio'])
        self.route.setSelectedSegment_(_ROUTES.index(self._draft['audio'].output_mode))
        self.routeChanged_(None)
        self.font_size.setSelectedSegment_((18, 21, 24).index(self._draft['font_size']))
        for control, key in ((self.source_text, 'show_source'), (self.warm, 'warm'), (self.hotkeys, 'hotkeys'),
                             (self.dump_audio, 'dump_audio_to_disk'), (self.log_subtitle, 'log_subtitle_text')):
            control.setState_(int(self._draft[key]))
        self._set_provider(self._draft['provider'])

    @objc.python_method
    def _replace_items(self, popup, items, selected):
        popup.removeAllItems()
        items = list(items)
        if selected and selected not in (v for _, v in items):
            items.append((f'未找到：{selected}', selected))
        popup.addItemsWithTitles_([title for title, _ in items])
        self._popup_values[id(popup)] = values = [value for _, value in items]
        if selected in values:
            popup.selectItemAtIndex_(values.index(selected))

    @objc.python_method
    def _value(self, popup):
        values, index = self._popup_values[id(popup)], popup.indexOfSelectedItem()
        return values[index] if 0 <= index < len(values) else None

    @objc.python_method
    def _refresh_devices(self, audio):
        try:
            microphones = [d.name for d in list_unique_devices('input')]
            self._lines = {n for n in microphones if is_virtual_device(n)}
            inputs = [(n, n) for n in microphones if not is_virtual_device(n)]
            outputs = [d.name for d in list_unique_devices('output')]
            self._devices_available = True
        except Exception:
            logger.exception('Could not enumerate audio devices')
            inputs, outputs, self._lines = [], [], set()
            self._devices_available = False
        monitors = [name for name in outputs if is_local_output(name)]
        self._replace_items(self.mic, [('系统默认麦克风', None)] + inputs, audio.input_device)
        self._virtual = [name for name in outputs if is_virtual_device(name)]
        virtual = [('我的发言 · ' + name if name == SPEECH_OUTPUT else name, name) for name in self._virtual]
        self._replace_items(self.output, [('请选择虚拟麦…', None)] + virtual, audio.output_device)
        items, preferred = monitor_choices(monitors, audio.monitor_device, suggest=audio.output_mode == 'meeting')
        self._replace_items(self.monitor, items, preferred)
        self._mic_hint(audio)
        self._guide_routes(audio)

    @objc.python_method
    def _guide_routes(self, audio):
        opts = getattr(self.owner, 'meeting_options', None)
        recommended = getattr(self, '_recommended', False)
        line = MEETING_INPUT if recommended else getattr(opts, 'input_device', MEETING_INPUT)
        by_app = not recommended and getattr(opts, 'source_kind', None) == 'app'
        local = audio.output_mode == 'local'
        mic = '仅试听，不发送' if local else (audio.output_device or '请选择发言设备')
        speaker = '系统默认耳机' if by_app else (line or '请设置会议来源')
        for field, name in ((self.speech_line, mic), (self.listen_line, speaker)):
            field.setStringValue_(str(name))
            field.setToolTip_(str(name))
        if (not by_app and line not in self._lines) or (not local and mic not in self._virtual):
            note = '未找到对应设备。请刷新设备，或到「会议字幕」安装音频组件。'
        elif by_app:
            note = '正在使用指定应用采集。请在会议软件中直接选择耳机收听。'
        else:
            note = '选好扬声器后，回主窗口点「只听原声」即可听会；需要翻译时点「开始字幕」。'
        self.audio_help.setStringValue_(note)

    def audioAdvanced_(self, sender):
        self._show_page('advanced')

    def recommendAudio_(self, sender):
        if not self._draft:
            return
        if MEETING_INPUT not in self._lines or SPEECH_OUTPUT not in self._virtual:
            self.probe_result('未检测到两条会议线路。请在「会议字幕」安装音频组件，再刷新设备。', False)
            return
        mic = built_in_input(self._popup_values[id(self.mic)])
        if not mic:
            self.probe_result('未找到内置麦克风，请手动选择收音设备。当前选择未改变。', False)
            return
        self._recommended = self._link_monitor = True
        for control, value in ((self.mic, mic), (self.output, SPEECH_OUTPUT), (self.monitor, FOLLOW)):
            control.selectItemAtIndex_(self._popup_values[id(control)].index(value))
        self.route.setSelectedSegment_(0)
        self.routeChanged_(None)
        self.probe_result('已填入推荐配置。点「保存设置」同时更新发言和会议收听，不会自动开麦或启动字幕。', True)

    @objc.python_method
    def _mic_hint(self, audio):
        warning = bluetooth_warning(audio, getattr(self.owner, 'meeting_options', None))
        self.mic_hint.setStringValue_('蓝牙收听可能断音，建议选电脑内置麦克风' if warning else '选择用来收录你说话声的设备')
        self.mic_hint.setTextColor_(color(0xAA5200 if warning else MUTED))
        self.mic_hint.setToolTip_(warning or None)

    def audioSelectionChanged_(self, sender):
        if self._draft is not None:
            if sender is self.monitor:
                self._link_monitor = True
            audio = self._audio_draft()
            self._mic_hint(audio)
            self._guide_routes(audio)

    @objc.python_method
    def _set_provider(self, name):
        self._draft['provider'] = name
        self._clear_key = False
        qwen = name == 'qwen'
        cred = self._draft['profiles'].get(name, Credentials(provider=name))
        for i, (bg, radio, _) in enumerate(self.cards):
            selected = _PROVIDERS[i] == name
            bg.setFillColor_(color(0xF3F8FF if selected else 0xFFFFFF))
            bg.setBorderColor_(color(BLUE if selected else _LINE))
            radio.setStringValue_('◉' if selected else '○')
            radio.setTextColor_(color(BLUE if selected else MUTED))
        for c in self._doubao:
            c.setHidden_(qwen)
        for c in self._qwen:
            c.setHidden_(not qwen)
        self.auth.setStringValue_('旧版双密钥' if cred.app_key and not cred.api_key else 'API Key')
        self.model.setStringValue_(cred.resource_id)
        self.workspace.setStringValue_(cred.workspace if qwen else '')
        self.region.selectItemAtIndex_(QWEN_REGIONS.index(cred.region) if cred.region in QWEN_REGIONS else 0)
        self.key_label.setStringValue_('DashScope API Key' if qwen else '语音 API Key')
        self.secret.setStringValue_('')
        status = self.owner.key_status_for(name)
        self.secret.setPlaceholderString_('已配置 · 留空保留' if status in ('已加密保存', '环境配置')
                                          else '请输入 API Key')
        self._connection.setStringValue_(f'●  {status}')
        self._connection.setTextColor_(color(GREEN if status in ('已加密保存', '环境配置') else MUTED))
        error = self.owner.credential_error
        self.clear_key_button.setHidden_(bool(error) or status == '未配置')
        self.clear_key_button.setTitle_('停用密钥' if status == '环境配置' else '清除密钥')
        self.clear_key_button.setToolTip_('仅停用本应用中的密钥，不修改外部环境配置。' if status == '环境配置'
                                          else '保存设置后清除本机密钥，不撤销云端密钥。')
        self.reset_credentials_button.setHidden_(not error)
        if error:
            self._connection.setStringValue_(error)
            self._connection.setTextColor_(color(RED))
        tr = self._draft['translation']
        source = tr.source_language if tr.source_language != 'auto' else 'zh'
        target = tr.target_language if not qwen or tr.target_language != 'zhen' else 'en'
        if not qwen and 'zhen' in (source, target):
            source = target = 'zhen'
        codes = [(v, k) for k, v in LANGS.items() if k != 'auto' and not (qwen and k == 'zhen')]
        self._replace_items(self.source, [('自动识别', 'auto')] if qwen else codes, 'auto' if qwen else source)
        self._replace_items(self.target, codes, target)
        self.source.setEnabled_(not qwen)
        self.speaker.setStringValue_(tr.speaker_id)
        self.voice_clone.setState_(int(tr.voice_clone if qwen else not tr.speaker_id))
        self.cloneChanged_(None)

    @objc.python_method
    def _audio_draft(self):
        return replace(self._draft['audio'], input_device=self._value(self.mic), output_device=self._value(self.output),
                       doubao_trim_db=self._value(self.trims['doubao']), qwen_trim_db=self._value(self.trims['qwen']),
                       monitor_device=self._value(self.monitor), output_mode=_ROUTES[self.route.selectedSegment()])

    @objc.python_method
    def _collect(self, *, probe=False):
        if not self._draft:
            raise ValueError('请重新打开设置')
        result = dict(self._draft, profiles=dict(self._draft['profiles']))
        name = result['provider']
        cred = result['profiles'].get(name, Credentials(provider=name))
        key = self.secret.stringValue().strip()
        clear_key = self._clear_key and not key
        if key and (not key.isascii() or not key.isprintable() or ' ' in key):
            raise ValueError('密钥格式不正确，请检查是否包含空格。')
        qwen = name == 'qwen'
        if qwen:
            workspace, region = self.workspace.stringValue().strip(), self._value(self.region)
            if not valid_workspace(workspace) and (workspace or key or probe or cred.workspace):
                raise ValueError('请填写有效的百炼业务空间 ID，不含完整域名。')
            if cred.api_key and (workspace, region) != (cred.workspace, cred.region) and not key:
                raise ValueError('工作空间或地域已变化，请重新输入对应的 API Key。')
            cred = replace(cred, workspace=workspace, region=region)
        if key:
            cred = replace(cred, api_key=key, app_key='', access_key='')
        if clear_key:
            cred = replace(cred, api_key='', app_key='', access_key='')
        result['profiles'][name] = cred
        # A missing microphone route must not block configuring a key for
        # captions, nor erase the user's saved output when clearing one.
        key_only = self._tab == 'providers' and (clear_key or key)
        audio = self._draft['audio'] if key_only and not self._devices_available else self._audio_draft()
        if key_only and ((audio.output_mode != 'local' and not is_virtual_device(audio.output_device or '')) or
                         (audio.output_mode != 'meeting' and not audio.monitor_device)):
            audio = self._draft['audio']
        if not probe and not key_only and audio.output_mode != 'local' and not is_virtual_device(audio.output_device or ''):
            raise ValueError('请在「音频与设备」使用推荐配置，或选择「只给自己试听」。')
        if not probe and not key_only and audio.output_mode != 'meeting' and not audio.monitor_device:
            raise ValueError('请在音频与设备中选择耳机。')
        clone = bool(self.voice_clone.state())
        speaker = result['translation'].speaker_id if qwen else '' if clone else self.speaker.stringValue().strip()
        if not qwen and not clone and not speaker:
            raise ValueError('关闭音色复刻时，请在语言与音色中填写豆包预设音色 ID。')
        result.update(audio=audio, translation=replace(result['translation'], source_language=self._value(self.source),
                      target_language=self._value(self.target),
                      voice_clone=clone if qwen else result['translation'].voice_clone, speaker_id=speaker),
                      warm=bool(self.warm.state()), hotkeys=bool(self.hotkeys.state()),
                      show_source=bool(self.source_text.state()), dump_audio_to_disk=bool(self.dump_audio.state()),
                      log_subtitle_text=bool(self.log_subtitle.state()), font_size=(18, 21, 24)[self.font_size.selectedSegment()])
        result['clear_key'] = clear_key
        result['entered_key'] = bool(key)
        if not probe and self._link_monitor:
            if self._recommended and (MEETING_INPUT not in self._lines or audio.output_device not in self._virtual):
                raise ValueError('推荐设备已断开，请刷新后重试。')
            result['link_monitor'] = True
            result['use_meeting_line'] = self._recommended
        return result

    @objc.python_method
    def _show_page(self, tab, *, load=True):
        self.window.makeFirstResponder_(None)
        if self._tab == 'meeting' and tab != 'meeting':
            self.meeting_page.leave()
        self._tab = tab if tab in _TABS else 'providers'
        if self._tab == 'meeting':
            self.meeting_page.open_draft()
        elif load and self._draft is None:
            self._load_speech()
        for i, key in enumerate(_TABS):
            active = key == self._tab
            self._pages[key].setHidden_(not active)
            bg, button = self._tabs[i]
            bg.setHidden_(not active)
            button.setContentTintColor_(color(BLUE if active else MUTED))
        self.reset_probe_state()

    @objc.python_method
    def refresh_meeting(self):
        if self._tab == 'meeting' and self.meeting_page.options is not None:
            self.meeting_page.refresh()

    def tab_(self, sender):
        self._show_page(_TABS[sender.tag()])

    def providerChanged_(self, sender):
        name = _PROVIDERS[sender.tag()]
        if name != self._draft['provider']:
            self.window.makeFirstResponder_(None)
            self._set_provider(name)
            self.reset_probe_state()

    def clearKey_(self, sender):
        self.window.makeFirstResponder_(None)
        self.reset_probe_state()
        self._clear_key = True
        self.secret.setStringValue_('')
        self.secret.setPlaceholderString_('保存时清除；取消不会改变')
        self._connection.setStringValue_('●  保存时清除密钥')
        self._connection.setTextColor_(color(RED))

    def resetCredentials_(self, sender):
        try:
            if self.owner.reset_credentials():
                self.discard_draft()
        except (ValueError, OSError, RuntimeError) as exc:
            self.probe_result(str(exc), False)

    def routeChanged_(self, sender):
        mode = _ROUTES[self.route.selectedSegment()]
        self.output.setEnabled_(mode != 'local')
        self.audioSelectionChanged_(sender)

    def languageChanged_(self, sender):
        self.pair_languages(sender, self.source, self.target)

    @objc.python_method
    def pair_languages(self, sender, source, target):
        other = source if sender == target else target
        if self._value(sender) == 'zhen':
            other.selectItemAtIndex_(self._popup_values[id(other)].index('zhen'))
        elif self._value(other) == 'zhen':
            value = 'zh' if self._value(sender) == 'en' else 'en'
            other.selectItemAtIndex_(self._popup_values[id(other)].index(value))

    def cloneChanged_(self, sender):
        qwen = self._draft['provider'] == 'qwen'
        clone = bool(self.voice_clone.state())
        self.speaker.setHidden_(qwen or clone)
        self.voice_hint.setStringValue_('每次会话提取一次音色' if qwen and clone else '使用千问默认音色' if qwen
                                        else '使用豆包默认实时音色复刻' if clone else '使用指定的豆包预设音色')

    @objc.python_method
    def devices_changed(self):
        # Do not reload the draft or discard unsaved service, language or monitor choices.
        if self._draft is not None:
            self._refresh_devices(self._audio_draft())
        if self.meeting_page.options is not None:
            self.meeting_page.refresh_routes()

    def refreshDevices_(self, sender):
        try:
            if not self.owner.rescan_audio():
                self.probe_result('正在使用音频，结束发言或字幕后将自动刷新。', False)
            elif self._devices_available:
                self.probe_result('已刷新设备列表；缺失的设备不会自动替换。', True)
            else:
                self.probe_result('刷新设备失败，请检查系统音频设置。', False)
        except Exception:
            logger.exception('Device refresh failed')
            self.probe_result('刷新设备失败，请检查系统音频设置。', False)

    def save_(self, sender):
        try:
            self.window.makeFirstResponder_(None)
            if self._tab == 'meeting':
                self.meeting_page.save()
            else:
                self.owner.save_preferences(self._collect())
        except (ValueError, OSError) as exc:
            self.probe_result(str(exc), False)
            return
        self.discard_draft()

    def cancel_(self, sender):
        self.discard_draft()

    def controlTextDidChange_(self, notification):
        if self._tab == 'providers':
            if notification.object() is self.secret and self.secret.stringValue().strip():
                self._clear_key = False
            self.regionChanged_(None)
        elif self._tab == 'meeting' and notification.object() is self.meeting_page.secret:
            if self.meeting_page.secret.stringValue().strip():
                self.meeting_page._clear_key = False
                self.meeting_page.refresh()

    def regionChanged_(self, sender):
        self.reset_probe_state()
        self._connection.setStringValue_('配置已更改 · 待验证')
        self._connection.setTextColor_(color(MUTED))

    def testConnection_(self, sender):
        try:
            self.owner.probe_preferences(self._collect(probe=True))
            self.test_button.setEnabled_(False)
            self._connection.setStringValue_('正在连接…')
            self._connection.setTextColor_(color(BLUE))
        except (ValueError, OSError) as exc:
            self.probe_result(str(exc), False)

    @objc.python_method
    def probe_result(self, message, ok):
        self.test_button.setEnabled_(True)
        self._status_label.setTextColor_(color(GREEN if ok else RED))
        self._notice.setFillColor_(color(0xE6F8F1 if ok else 0xFFF0EF))
        self._status_label.setStringValue_(message)
        self._status_label.setToolTip_(message)
        if self._tab == 'providers':
            self._connection.setStringValue_('●  已验证' if ok else '●  请检查配置')
            self._connection.setTextColor_(color(GREEN if ok else RED))

    @objc.python_method
    def reset_probe_state(self):
        if hasattr(self.owner, '_cancel_probe'):
            self.owner._cancel_probe()
        if not self.test_button.isEnabled():
            self._connection.setStringValue_('待验证')
            self._connection.setTextColor_(color(MUTED))
        self.test_button.setEnabled_(True)
        self._notice.setFillColor_(color(_TINT))
        self._status_label.setTextColor_(color(MUTED))
        self._status_label.setToolTip_(None)
        message = {
            'providers': '只有保存后才会切换服务商。测试连接不会打开麦克风。',
            'audio': '更换耳机会同步会议收听。录音自检仅本地回放，会放弃未保存的修改。',
            'language': '语言和音色设置仅影响实时翻译，不影响原声直通。',
            'meeting': ('预览使用示例文字，不会采集音频。' if self.meeting_page.sections.selectedSegment() else
                        '仅在开始字幕后上传所选来源的音频，云服务按用量计费；本地检测不计费。'),
            'advanced': '调试保存可能包含敏感内容。运行账本本身不包含录音、字幕或密钥。',
        }[self._tab]
        if self._tab == 'meeting' and self._draft is not None:
            message += '  仅保存会议字幕，其他页草稿将丢弃。'
        elif self._tab != 'meeting' and self.meeting_page.options is not None:
            message += '  未保存的字幕草稿将丢弃。'
        self._status_label.setStringValue_(message)

    @objc.python_method
    def _clear_drafts(self):
        self.window.makeFirstResponder_(None)
        self.secret.setStringValue_('')
        self._clear_key = False
        self._draft = None
        self.meeting_page.discard()

    @objc.python_method
    def discard_draft(self):
        self._clear_drafts()
        self.reset_probe_state()
        self.window.orderOut_(None)

    def selfcheck_(self, sender):
        try:
            self.owner.test_preferences(dict(self._draft, audio=self._audio_draft()))
            self.discard_draft()
        except (ValueError, OSError) as exc:
            self.probe_result(str(exc), False)

    def showUsage_(self, sender):
        if self._tab == 'meeting':
            self.meeting_page.leave()
        self.owner.showUsage_(None)

    def windowWillClose_(self, notification):
        self._clear_drafts()
        self.reset_probe_state()
