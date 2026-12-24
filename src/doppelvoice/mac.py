"""macOS 菜单栏入口：python -m doppelvoice.mac。"""
from __future__ import annotations

import ctypes
import fcntl
import time
from dataclasses import replace
from pathlib import Path

import AppKit as A
import objc
from loguru import logger

from doppelvoice.audio.devices import list_unique_devices
from doppelvoice.audio.routing import is_local_output, preferred_monitor
from doppelvoice.config import AppConfig, Credentials, PROJECT_ROOT
from doppelvoice.gui.mac_session import PressController
from doppelvoice.keychain import mac_credentials
from doppelvoice.utils.log import setup_logging

_RIGHT_COMMAND_MASK = 0x10  # NX_DEVICERCMDKEYMASK
_RIGHT_OPTION_MASK = 0x40   # NX_DEVICERALTKEYMASK
_ROUTES = ('meeting', 'local', 'both')

# CGEventSourceKeyState 对右侧修饰键可能返回左键键码或 false；原始 flags 包含
# 设备相关的左右键位，适合每 40ms 读取。这里只读当前修饰键状态，不监听输入内容。
_flags_state = ctypes.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics').CGEventSourceFlagsState
_flags_state.argtypes = (ctypes.c_int32,)
_flags_state.restype = ctypes.c_uint64


def microphone_permission() -> str:
    # 查询本进程的 AVAuthorizationStatus，不触发授权请求或直接读 TCC 数据库。
    try:
        device = objc.lookUpClass('AVCaptureDevice')
        status = device.authorizationStatusForMediaType_('soun')
    except (objc.error, AttributeError):
        return '状态未知'
    return {0: '待申请', 1: '受限', 2: '未授权', 3: '已授权'}.get(status, '状态未知')


def right_option(flags: int) -> bool:
    """Return whether the right Option modifier is held."""
    return bool(flags & _RIGHT_OPTION_MASK)


def right_command(flags: int) -> bool:
    """Return whether the right Command modifier is held."""
    return bool(flags & _RIGHT_COMMAND_MASK)


class MacPanel(A.NSObject):
    @objc.python_method
    def build(self):
        self.session = PressController()
        A.NSBundle.bundleWithPath_('/System/Library/Frameworks/AVFoundation.framework').load()
        self.permission = microphone_permission()
        self.next_permission_check = time.monotonic() + 1
        self.key_status = '等待快捷键'
        keychain = mac_credentials()
        try:
            self.cfg = AppConfig.load(credentials=keychain)
        except RuntimeError:
            self.cfg = None
            self.session.message = '无需密钥即可试听原声 · 翻译需填入豆包语音 API Key'
        self.last_view = None
        self.window = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (480, 676)), A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable,
            A.NSBackingStoreBuffered, False)
        self.window.setReleasedWhenClosed_(False)
        self.window.setDelegate_(self)
        self.window.setTitle_('Doppelvoice  ·  Zoom 同传')
        self.window.center()
        content = self.window.contentView()

        def place(view, x, y, width, height=26):
            view.setFrame_(((x, y), (width, height)))
            content.addSubview_(view)
            return view

        def label(text, y, height=20, size=13, bold=False):
            view = A.NSTextField.wrappingLabelWithString_(text)
            view.setFont_((A.NSFont.boldSystemFontOfSize_ if bold else A.NSFont.systemFontOfSize_)(size))
            if size < 13:
                view.setTextColor_(A.NSColor.secondaryLabelColor())
            return place(view, 22, y, 436, height)

        def button(text, action, x, y, width):
            return place(A.NSButton.buttonWithTitle_target_action_(text, self, action), x, y, width, 30)

        label('右 Option 翻译 · 右 ⌘ + 右 Option 原声', 630, 26, 19, True)
        label('原声先按右 ⌘。请戴耳机、调低音量，避免麦克风回授。', 605)
        self.route = place(A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
            ((0, 0), (160, 26)), False), 18, 571, 168)
        self.route.addItemsWithTitles_(['仅会议输出', '仅本地试听', '会议 + 耳返'])
        self.route.setTarget_(self)
        self.route.setAction_('routeChanged:')
        self.monitor = place(A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
            ((0, 0), (240, 26)), False), 190, 571, 272)
        names = [dev.name for dev in list_unique_devices('output') if is_local_output(dev.name)]
        self.monitor.addItemWithTitle_('请选择试听耳机…')
        self.monitor.addItemsWithTitles_(names)
        preferred = preferred_monitor(names)
        if preferred:
            self.monitor.selectItemWithTitle_(preferred)
        self.route_hint = label('', 540, 24, 12)
        self.mic = place(A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
            ((0, 0), (240, 26)), False), 18, 500, 272)
        self.mic.addItemWithTitle_('系统默认麦克风')
        for dev in list_unique_devices('input'):
            if 'blackhole' not in dev.name.lower():
                self.mic.addItemWithTitle_(dev.name)
        if self.cfg and self.cfg.audio.input_device:
            self.mic.selectItemWithTitle_(self.cfg.audio.input_device)
        self.test = button('发送 Zoom 测试音', 'testAudio:', 295, 499, 168)
        self.mic_info = place(A.NSTextField.labelWithString_(''), 22, 464, 272, 22)
        self.mic_info.setFont_(A.NSFont.systemFontOfSize_(12))
        self.selfcheck_btn = button('录 5 秒并回放', 'selfcheck:', 295, 460, 168)
        self.selfcheck_btn.setToolTip_('切到「仅本地试听」后使用。自动关麦再回放，不上传、不存文件。')

        def meter(title, x):
            place(A.NSTextField.labelWithString_(title), x, 432, 36, 20)
            bar = place(A.NSProgressIndicator.alloc().init(), x + 37, 434, 166, 16)
            bar.setIndeterminate_(False)
            bar.setMaxValue_(1.)
            return bar

        self.input_meter = meter('输入', 22)
        self.output_meter = meter('输出', 250)
        self.diagnostics = label('', 404, 22, 12)
        self.secret = place(A.NSSecureTextField.alloc().init(), 22, 365, 306)
        self.secret.setPlaceholderString_('豆包语音 API Key · 仅本次使用')
        self.apply = button('使用密钥', 'applyKey:', 332, 363, 131)
        self.key_source = '钥匙串' if keychain else '本机配置'
        self.warm = place(A.NSButton.checkboxWithTitle_target_action_(
            '预热并复用连接（空闲 60 秒后释放）', self, 'toggleWarm:'), 22, 319, 305)
        self.warm.setState_(A.NSControlStateValueOn)
        self.check = button('测试连接', 'checkConnection:', 332, 317, 131)
        self.hotkey = place(A.NSButton.checkboxWithTitle_target_action_(
            '启用全局发言快捷键', self, 'toggleKey:'), 22, 283, 304)
        self.hotkey.setState_(A.NSControlStateValueOn)
        self.manual = button('手动开始', 'toggleMic:', 332, 281, 131)
        self.state = label('', 229, 44, 14, True)
        self.source = label('', 171, 52)
        self.target = label('', 110, 58, 15, True)
        self.usage = label('', 52, 53, 12)
        label('仅翻译上传豆包，原声不上传。关闭面板后仍运行。', 18, 20, 12)
        button('退出', 'quitApp:', 386, 14, 77)
        self.window.makeFirstResponder_(self.mic)
        if self.cfg:
            self.session.prepare(self.cfg, True)
        self.render()

    @objc.python_method
    def install(self):
        # 为密钥输入框提供标准的 ⌘V、⌘A 操作。
        bar = A.NSMenu.alloc().init()
        for title, commands in [('Doppelvoice', [('退出', 'terminate:', 'q')]),
                                ('编辑', [('粘贴', 'paste:', 'v'), ('全选', 'selectAll:', 'a')])]:
            sub = A.NSMenu.alloc().initWithTitle_(title)
            for text, action, key in commands:
                sub.addItemWithTitle_action_keyEquivalent_(text, action, key)
            bar.addItemWithTitle_action_keyEquivalent_(title, None, '').setSubmenu_(sub)
        A.NSApp().setMainMenu_(bar)
        self.item = A.NSStatusBar.systemStatusBar().statusItemWithLength_(A.NSVariableStatusItemLength)
        self.item.button().setTarget_(self)
        self.item.button().setAction_('showPanel:')
        self.last_view = None
        self.render()
        self.timer = A.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            0.04, self, 'tick:', None, True)
        A.NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, A.NSRunLoopCommonModes)
        center = A.NSWorkspace.sharedWorkspace().notificationCenter()
        for name in (A.NSWorkspaceWillSleepNotification, A.NSWorkspaceSessionDidResignActiveNotification):
            center.addObserver_selector_name_object_(self, 'suspend:', name, None)

    def showPanel_(self, sender):
        A.NSApp().activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)
        # 窗口真正成为 key window 后再指定初始焦点；未激活启动时文本框可能意外
        # 继承 field editor，导致快捷键看起来被“暂停”。用户仍可点击密钥框编辑。
        self.window.makeFirstResponder_(self.mic)

    def quitApp_(self, sender):
        A.NSApp().terminate_(None)

    def windowWillClose_(self, notification):
        # 按钮开启的试听不应在隐藏面板后继续占用麦克风。
        if self.session.mode in ('preview', 'selfcheck'):
            self.session.stop()

    def suspend_(self, notification):
        self.session.stop()
        self.session.prepare(None, False)
        self.warm.setState_(A.NSControlStateValueOff)
        self.hotkey.setState_(A.NSControlStateValueOff)
        self.render()

    def applyKey_(self, sender):
        key = self.secret.stringValue().strip()
        if not key or not key.isascii() or not key.isprintable() or ' ' in key:
            self.session.message = '请输入有效的豆包语音 API Key，不要带空格'
        else:
            # 不写磁盘或环境变量。
            self.cfg = AppConfig.load(credentials=Credentials(api_key=key))
            self.key_source = '临时密钥'
            self.secret.setStringValue_('')
            self.window.makeFirstResponder_(self.mic)
            self.session.message = '已载入密钥 · 可点击测试连接'
            self.session.prepare(self.cfg, bool(self.warm.state()))
        self.render()

    def toggleWarm_(self, sender):
        self.session.message = '按需连接 · 每次翻译结束即断开'
        self.session.prepare(self.cfg, bool(self.warm.state()))
        self.render()

    def checkConnection_(self, sender):
        if self.cfg:
            self.session.check_connection(self.config())
        self.render()

    @objc.python_method
    def config(self):
        mic = self.mic.titleOfSelectedItem() if self.mic.indexOfSelectedItem() > 0 else None
        monitor = self.monitor.titleOfSelectedItem() if self.monitor.indexOfSelectedItem() > 0 else None
        base = self.cfg or AppConfig(credentials=Credentials())
        return replace(base, audio=replace(base.audio, input_device=mic, monitor_device=monitor,
                                           output_mode=_ROUTES[self.route.indexOfSelectedItem()]))

    def routeChanged_(self, sender):
        self.session.message = '待机 · 翻译需要密钥，原声无需密钥'
        self.render()

    def toggleKey_(self, sender):
        if not self.hotkey.state() and self.session.mode in ('hold', 'raw'):
            self.session.stop()
        self.render()

    def toggleMic_(self, sender):
        if self.session.mode in ('manual', 'hold', 'raw', 'preview'):
            self.session.stop()
        elif self.cfg:
            self.session.start(self.config(), 'manual')
        self.render()

    def testAudio_(self, sender):
        if self.session.mode == 'preview':
            self.session.stop()
        elif self.config().audio.output_mode == 'local':
            self.session.start(self.config(), 'preview')
        else:
            self.session.tone()
        self.render()

    def selfcheck_(self, sender):
        if self.session.mode == 'selfcheck':
            self.session.stop()
        elif self.config().audio.output_mode == 'local':
            self.session.selfcheck(self.config())
        self.render()

    def tick_(self, timer):
        flags = int(A.NSEvent.modifierFlags()) | int(_flags_state(1))
        option = right_option(flags)
        command = right_command(flags)
        ready = self.hotkey.state() and not self.secret.currentEditor()
        status = ('快捷键暂停' if not ready else '识别到原声组合键' if option and command
                  else '识别到右 Option' if option else '右 ⌘ 已按下' if command else '等待快捷键')
        if status != self.key_status:
            logger.debug('Hotkey status changed: {} (raw_flags={:#x}, enabled={}, toggle={}, editing={})',
                         status, flags, ready, self.hotkey.state(), bool(self.secret.currentEditor()))
            logger.info('Hotkey status: {}', status)
            self.key_status = status
        if self.window.isVisible() and time.monotonic() >= self.next_permission_check:
            self.permission = microphone_permission()
            self.next_permission_check = time.monotonic() + 1
        cfg = self.config() if option and ready else None
        self.session.key(option and not command, option and command, cfg, enabled=bool(ready))
        self.session.poll()
        self.render()

    @objc.python_method
    def render(self):
        s = self.session
        route = _ROUTES[self.route.indexOfSelectedItem()]
        stats = s.stats
        self.input_meter.setDoubleValue_(stats.input_level)
        self.output_meter.setDoubleValue_(stats.output_level)
        summary = stats.summary()
        if summary != self.diagnostics.stringValue():
            self.diagnostics.setStringValue_(summary)
        info = f'麦克风：{self.permission}  ·  {self.key_status}'
        if info != self.mic_info.stringValue():
            self.mic_info.setStringValue_(info)
        view = (s.mode, s.message, s.source, s.target, s.seconds_in, s.seconds_out,
                bool(self.cfg), bool(self.hotkey.state()), route, self.key_source, s.tokens, s.reports, s.unreported)
        if view == self.last_view:
            return
        self.last_view = view
        idle = s.mode == 'idle'
        active = s.mode in ('hold', 'raw', 'manual', 'preview')
        for widget in (self.mic, self.route, self.secret, self.apply):
            widget.setEnabled_(idle)
        self.check.setEnabled_(idle and bool(self.cfg))
        self.warm.setEnabled_(idle and bool(self.cfg))
        self.monitor.setEnabled_(idle and route != 'meeting')
        self.route_hint.setStringValue_({
            'local': '只送所选耳机，不写 BlackHole。翻译仍需联网。',
            'meeting': '只送 BlackHole 2ch，请在 Zoom 中选择它作为麦克风。',
            'both': '同时送耳机和 BlackHole 2ch，Zoom 也能收到。',
        }[route])
        self.test.setTitle_(('停止试听' if s.mode == 'preview' else '试听原声')
                            if route == 'local' else '发送 Zoom 测试音')
        self.test.setEnabled_(idle or s.mode == 'preview')
        self.selfcheck_btn.setTitle_('取消自检' if s.mode == 'selfcheck' else '录 5 秒并回放')
        self.selfcheck_btn.setEnabled_((idle and route == 'local') or s.mode == 'selfcheck')
        self.manual.setEnabled_((bool(self.cfg) and idle) or (active and s.mode != 'preview'))
        self.manual.setTitle_('停止采集' if active and s.mode != 'preview' else '手动翻译')
        self.secret.setPlaceholderString_(f'已载入：{self.key_source} · 可替换' if self.cfg else '豆包语音 API Key · 仅本次使用')
        msg = s.message
        if idle and not self.hotkey.state() and msg.startswith('待机'):
            msg = '快捷键已暂停 · 可手动开始'
        self.state.setStringValue_(msg)
        self.source.setStringValue_(s.source[-84:] or '原文将在这里显示')
        self.target.setStringValue_(s.target[-138:] or 'Translated speech will appear here.')
        u = s.tokens
        detail = (f'已回报 Token：输入音频 {u.input_audio:g} · 输出文本 {u.output_text:g} · 输出音频 {u.output_audio:g}'
                  if s.reports else '暂无服务端 Token 回报')
        if s.unreported:
            detail += f'\n{s.unreported} 次未回报，按音频时长估算，不含文字。'
        self.usage.setStringValue_(f'本次启动 · 输入 {s.seconds_in:.1f} 秒 / 译音 {s.seconds_out:.1f} 秒 · 标价约 ¥{s.cost:.5f}\n{detail}')
        if hasattr(self, 'item'):
            recording = '准备中' if msg.startswith('正在打开') else '● 收音'
            title = {'hold': recording, 'raw': '● 原声', 'preview': '● 试听', 'manual': recording,
                     'selfcheck': '● 自检', 'finishing': '译 ···', 'tone': '♫ 测试'}.get(s.mode)
            default = {'meeting': 'DV 译', 'local': 'DV 试听', 'both': 'DV 双路'}[route]
            self.item.button().setTitle_(title or ('译 !' if msg.startswith('失败') else default))
            self.item.button().setToolTip_(msg)


def main():
    # 防止重复双击产生两路音频和重复计费。锁随进程退出自动释放。
    with Path(__file__).open('rb') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('Doppelvoice 已运行，请点击菜单栏的 DV 译。')
            return
        setup_logging(PROJECT_ROOT / 'logs')
        app = A.NSApplication.sharedApplication()
        app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
        panel = MacPanel.alloc().init()
        panel.build()
        panel.install()
        panel.showPanel_(None)
        try:
            app.run()
        finally:
            panel.session.close()


if __name__ == '__main__':
    main()
