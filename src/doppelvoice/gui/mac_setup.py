"""Read-only preflight for speaking. Never open a stream or authenticate here."""
from __future__ import annotations

from dataclasses import dataclass

import AppKit as A
import sounddevice as sd
from loguru import logger

from doppelvoice.audio.adelvo_drivers import SPEECH_OUTPUT
from doppelvoice.audio.devices import list_devices
from doppelvoice.audio.mac_monitor import resolve_monitor
from doppelvoice.audio.routing import is_local_output, is_virtual_device, preferred_monitor
from doppelvoice.gui.mac_home import BLUE, GREEN, INK, MUTED, color, rect, surface


@dataclass(frozen=True)
class Check:
    ready: bool
    detail: str


def _service(panel):
    names = {'doubao': '豆包', 'qwen': '千问'}
    current = panel.cfg.provider
    if panel.credential_error:
        return Check(False, '无法读取已保存的密钥。请在翻译服务中检查密钥库。')
    if panel._can_translate():
        return Check(True, f'{names[current]} · {panel.key_status_for(current)}，无需重复填写。')
    if panel.cfg.credentials.ready:
        return Check(False, '千问密钥已配置，请在「语言与音色」选择单一目标语言。')
    for provider, label in names.items():
        if provider != current and panel.key_status_for(provider) != '未配置':
            return Check(False, f'{names[current]}未配置。已有{label}密钥，可切换为{label}并保存。')
    return Check(False, '选择豆包或千问，填写对应的服务凭据并保存。')


def _audio(audio):
    # Match the macOS PortAudio order and substring hints used by the speech pipeline.
    devices = list_devices()
    inputs = [d for d in devices if d.max_input_channels]
    outputs = [d.name for d in devices if d.max_output_channels]
    if audio.input_device:
        mic = next((d.name for d in inputs if audio.input_device.lower() in d.name.lower()), None)
    else:
        try:
            default = sd.query_devices(kind='input')['index']
        except sd.PortAudioError:
            default = None
        mic = next((d.name for d in inputs if d.index == default), None)
    errors = []
    if not mic or not is_local_output(mic):
        physical = next((d.name for d in inputs if is_local_output(d.name)), None)
        errors.append(f'输入建议选 {physical}' if physical else '请连接实体麦克风')
    destinations = []
    if audio.output_mode != 'local':
        hint = (audio.output_device or '').lower()
        target = next((name for name in outputs if hint and hint in name.lower()), None)
        if target and is_virtual_device(target):
            destinations.append(target)
        else:
            virtual = next((name for name in outputs if is_virtual_device(name)), None)
            suggested = SPEECH_OUTPUT if SPEECH_OUTPUT in outputs else virtual
            errors.append(f'请使用推荐配置，会议麦克风选 {suggested}' if suggested else '未找到会议设备，可选「只给自己试听」')
    if audio.output_mode != 'meeting':
        try:
            monitor = resolve_monitor(audio.monitor_device)
        except ValueError as exc:
            return Check(False, str(exc))
        if monitor in outputs and is_local_output(monitor):
            destinations.append(monitor)
        else:
            headphones = preferred_monitor(outputs)
            errors.append(f'本地耳机建议选 {headphones}' if headphones else '请连接并选择本地耳机')
    if errors:
        return Check(False, '；'.join(errors) + '。')
    return Check(True, f'{mic}  →  {" + ".join(destinations)}')


def _permission(status):
    if status == '已授权':
        return Check(True, '已授权。发言时可以使用麦克风。')
    if status == '待申请':
        return Check(False, '首次使用麦克风时，点系统提示中的「允许」。可先返回主窗口。')
    if status == '受限':
        return Check(False, '麦克风受系统限制，请检查设备管理或屏幕使用时间设置。')
    return Check(False, f'{status}。请在「隐私与安全性 → 麦克风」中检查 Doppelvoice。')


class DVSetupActions(A.NSObject):
    """Expose only Cocoa button actions to the Objective-C runtime."""

    def preferences_(self, sender):
        guide = self.guide
        panel = guide.panel
        if panel.session.mode != 'idle':
            guide.note.setStringValue_('请先结束当前发言或播放，再修改设置。')
            return
        tab = ('providers', 'audio')[sender.tag()]
        panel._open_preferences(tab)
        settings = panel.settings
        if not settings or not settings.window.isVisible():
            guide.note.setStringValue_('无法打开设置，请返回主窗口重试。')
        elif settings._tab != tab:
            # Navigate the existing draft, never reset unsaved edits by calling show again.
            settings._show_page(tab)

    def privacy_(self, sender):
        url = A.NSURL.URLWithString_('x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone')
        if not A.NSWorkspace.sharedWorkspace().openURL_(url):
            self.guide.note.setStringValue_('请打开「系统设置 → 隐私与安全性 → 麦克风」。')

    def recheck_(self, sender):
        self.guide.refresh()

    def finish_(self, sender):
        self.guide.window.close()
        self.guide.panel.showPanel_(sender)


class SetupGuide:
    def __init__(self, panel, microphone_permission=None, defaults=None):
        self.panel = panel
        self._permission = microphone_permission or (lambda: panel.permission)
        self._defaults = defaults
        self.window = None
        self._checked = False

    def _checks(self):
        checks = []
        for probe, message in (
            (lambda: _service(self.panel), '无法读取翻译配置，请检查服务设置。'),
            (lambda: _audio(self.panel.cfg.audio), '无法读取音频设备，请检查连接后重新检测。'),
            (lambda: _permission(self._permission()), '无法读取麦克风权限，请检查系统设置。'),
        ):
            try:
                checks.append(probe())
            except Exception:
                # A broken device or profile must not block the other setup steps or startup.
                checks.append(Check(False, message))
        return checks

    def show_if_needed(self):
        if not self._checked:
            self._checked = True
            if self._defaults is not None and self._defaults.boolForKey_('setupGuideShown'):
                return
            checks = self._checks()
            if not all(c.ready for c in checks):
                self._present(checks)
            if self._defaults is not None:
                self._defaults.setBool_forKey_(True, 'setupGuideShown')

    def show(self):
        self._checked = True
        self._present(self._checks())

    def _present(self, checks):
        if self.window is None:
            self._build()
        self._render(checks)
        self.window.makeKeyAndOrderFront_(None)

    def refresh(self):
        # Called from save_preferences: never open a window or fail a completed save.
        try:
            if self.window is not None and self.window.isVisible():
                self._render(self._checks())
        except Exception:
            logger.exception('Failed to refresh macOS setup guide')

    def _build(self):
        window = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect(0, 0, 528, 416), A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable,
            A.NSBackingStoreBuffered, False)
        window.setReleasedWhenClosed_(False)
        window.setTitle_('声亦 · 设置引导')
        window.setAppearance_(A.NSAppearance.appearanceNamed_(A.NSAppearanceNameAqua))
        window.setBackgroundColor_(A.NSColor.whiteColor())
        window.center()
        content = window.contentView()
        self.actions = DVSetupActions.alloc().init()
        self.actions.guide = self

        def label(text, x, y, w, h=20, size=13, bold=False):
            field = A.NSTextField.wrappingLabelWithString_(text)
            field.setFrame_(rect(x, y, w, h))
            field.setFont_((A.NSFont.boldSystemFontOfSize_ if bold else A.NSFont.systemFontOfSize_)(size))
            field.setTextColor_(color(INK if bold else MUTED))
            content.addSubview_(field)
            return field

        def button(text, action, x, y, width=108):
            control = A.NSButton.buttonWithTitle_target_action_(text, self.actions, action)
            control.setFrame_(rect(x, y, width, 32))
            content.addSubview_(control)
            return control

        self.title = label('', 23, 367, 480, 30, 21, True)
        self.note = label('', 23, 341, 482)
        self.rows = []
        for index, (name, action) in enumerate((('翻译服务', '服务设置'), ('发言音频', '音频设置'),
                                               ('麦克风权限', '系统设置'))):
            y = 248 - index * 90
            surface(content, rect(22, y, 484, 80), 0xF5F8FD)
            label(name, 36, y + 48, 100, 21, 14, True)
            status = label('', 144, y + 48, 140)
            detail = label('', 36, y + 6, 339, 39)
            detail.setMaximumNumberOfLines_(2)
            detail.cell().setTruncatesLastVisibleLine_(True)
            self.rows.append((status, detail))
            button(action, 'privacy:' if index == 2 else 'preferences:', 384, y + 24).setTag_(index)
        button('重新检测', 'recheck:', 18, 16)
        button('返回主窗口', 'finish:', 391, 16, 119).setKeyEquivalent_('\r')
        self.window = window

    def _render(self, checks):
        missing = sum(not c.ready for c in checks)
        self.title.setStringValue_(f'发言翻译还需设置 {missing} 项' if missing else '发言翻译的本地设置已就绪')
        self.note.setStringValue_('仅检查本机设置，不录音、不联网。密钥有效性可在服务设置中测试。')
        for (status, detail), check in zip(self.rows, checks):
            status.setStringValue_('✓  已就绪' if check.ready else '●  待处理')
            status.setTextColor_(color(GREEN if check.ready else BLUE))
            detail.setStringValue_(check.detail)
            detail.setToolTip_(check.detail)
