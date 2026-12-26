"""macOS desktop entry point: python -m doppelvoice.mac."""
from __future__ import annotations

import ctypes
import os
import time
from dataclasses import asdict, replace
from datetime import date

import AppKit as A
import objc
from loguru import logger

from doppelvoice.config import AppConfig, Credentials, PROJECT_ROOT, PROVIDERS
from doppelvoice.credential_store import CredentialStore, CredentialStoreError
from doppelvoice.audio import adelvo_drivers
from doppelvoice.audio.devices import find_device, list_unique_devices
from doppelvoice.audio.mac_devices import DeviceWatcher
from doppelvoice.audio.mac_monitor import FOLLOW, bluetooth_warning, refresh_portaudio, resolve_monitor
from doppelvoice.audio.routing import is_local_output, is_virtual_device
from doppelvoice.engine.base import TranslationEvent
from doppelvoice.engine.factory import session_config
from doppelvoice.gui.caption_feed import CaptionFeed
from doppelvoice.gui.env_io import select_provider, write_env
from doppelvoice.gui.mac_captions import MacCaptions
from doppelvoice.gui.mac_caption_keys import CaptionKeys
from doppelvoice.gui.mac_home import SpeechPanel
from doppelvoice.gui.mac_session import ACTIVE_MODES, LOCAL_MODES, PressController
from doppelvoice.gui.mac_setup import SetupGuide
from doppelvoice.gui.mac_usage_window import MacUsageWindowController
from doppelvoice.gui.meeting_options import MeetingOptions
from doppelvoice.gui.meeting_session import MeetingSession
from doppelvoice.gui.preferences import preference_values
from doppelvoice.gui.restart import restart_application
from doppelvoice.gui.usage_history import UsageLedger
from doppelvoice.utils.log import safe_error_message, setup_logging

_RIGHT_COMMAND_MASK = 0x10
_RIGHT_OPTION_MASK = 0x40
_FLAGS = ('hotkeys', 'warm', 'font_size', 'show_source', 'dump_audio_to_disk', 'log_subtitle_text')
# Device-specific bits distinguish the two sides of the keyboard without monitoring text.
_flags_state = ctypes.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics').CGEventSourceFlagsState
_flags_state.argtypes = (ctypes.c_int32,)
_flags_state.restype = ctypes.c_uint64


def microphone_permission() -> str:
    try:
        device = objc.lookUpClass('AVCaptureDevice')
        status = device.authorizationStatusForMediaType_('soun')
    except (objc.error, AttributeError):
        return '状态未知'
    return {0: '待申请', 1: '受限', 2: '未授权', 3: '已授权'}.get(status, '状态未知')


def right_option(flags: int) -> bool:
    return bool(flags & _RIGHT_OPTION_MASK)


def right_command(flags: int) -> bool:
    return bool(flags & _RIGHT_COMMAND_MASK)


class MacPanel(A.NSObject):
    @objc.python_method
    def build(self):
        self.cfg = AppConfig.load(allow_missing=True)
        self.ledger = UsageLedger()
        self.session = PressController(ledger=self.ledger, on_record=self._recorded)
        self._store = CredentialStore()
        self._load_credentials()
        self._probe = None
        self._selfcheck_audio = None
        self._after_stop = None
        self._message = ''
        self._day = None
        self.settings = self.usage_controller = None
        A.NSBundle.bundleWithPath_('/System/Library/Frameworks/AVFoundation.framework').load()
        self.permission = microphone_permission()
        self.next_permission_check = time.monotonic() + 1
        self.key_status = '等待快捷键'
        self.window = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ((0, 0), (504, 646)), A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable,
            A.NSBackingStoreBuffered, False)
        self.window.setReleasedWhenClosed_(False)
        self.window.setDelegate_(self)
        self.window.setTitle_('Doppelvoice · 实时同传')
        self.window.center()
        self.captions = MacCaptions.alloc().init()
        self.captions.build(self)
        self.meeting = MeetingSession(self.ledger)
        self.meeting_options = MeetingOptions.load(self.captions.defaults)
        self._bluetooth_hint = bluetooth_warning(self.cfg.audio, self.meeting_options)
        self.meeting_feed = CaptionFeed()
        self._driver_status_cache = (0.0, None)
        self._audio_pending = False
        self._device_watcher = DeviceWatcher()
        self._preview = None
        self._confirming = False
        self._suspended = False
        self._closed = False
        self.home = SpeechPanel(self.window, self)
        self.guide = SetupGuide(self, microphone_permission, A.NSUserDefaults.standardUserDefaults())
        self._apply_connection()
        self.render()

    @objc.python_method
    def _load_credentials(self):
        self.credential_error = ''
        try:
            self._saved = self._store.load()
        except CredentialStoreError as exc:
            # Never switch to a different billing identity on a decryption failure.
            self.credential_error = str(exc)
            self._saved = {}
        name = self.cfg.provider
        self._profiles = {k: v for k, v in self._saved.items() if k in PROVIDERS}
        self._profiles.setdefault(name, Credentials(provider=name) if self.credential_error else self.cfg.credentials)
        self.cfg = replace(self.cfg, credentials=self._profiles[name])

    @objc.python_method
    def _profile(self, provider):
        if provider not in self._profiles:
            self._profiles[provider] = (Credentials(provider=provider) if self.credential_error
                                        else select_provider(self.cfg, provider))
        return self._profiles[provider]

    @objc.python_method
    def meeting_profile(self, provider):
        return self._saved.get('meeting:' + provider)

    @objc.python_method
    def key_status_for(self, provider, meeting=False):
        key = 'meeting:' + provider if meeting else provider
        if key in self._saved and self._saved[key].ready:
            return '已加密保存'
        if not meeting and self._profile(provider).ready:
            return '环境配置'
        return '未配置'

    @objc.python_method
    def _save_key(self, slot, cred):
        if self.credential_error:
            raise CredentialStoreError(self.credential_error)
        self._store.update({slot: cred})
        if cred is None:
            self._saved.pop(slot, None)
        else:
            self._saved[slot] = cred

    @objc.python_method
    def reset_credentials(self):
        if not self.credential_error:
            return False
        if self.session.mode != 'idle' or self.meeting.mode != 'idle':
            raise ValueError('请结束发言和会议字幕后重置。')
        alert = A.NSAlert.alloc().init()
        alert.setMessageText_('重置所有本机加密密钥？')
        alert.setInformativeText_('将删除本机保存的豆包、千问及独立字幕密钥，无法撤销。'
                                  '请确认可以重新填写。不会删除外部环境配置。')
        alert.addButtonWithTitle_('取消')
        alert.addButtonWithTitle_('重置所有密钥')
        if alert.runModal() != A.NSAlertSecondButtonReturn:
            return False
        self._cancel_probe()
        self._store.reset()
        self._profiles = {k: Credentials(provider=k) for k in PROVIDERS}
        self._saved = {}
        self.credential_error = ''
        self.cfg = replace(self.cfg, credentials=self._profiles[self.cfg.provider])
        self._apply_connection()
        self.render()
        self.guide.refresh()
        return True

    @objc.python_method
    def install(self):
        bar = A.NSMenu.alloc().init()
        for title, commands in [('Doppelvoice', [('显示主窗口', 'showPanel:', '1'),
                                                ('配置向导与自检…', 'showSetup:', ''),
                                                ('设置…', 'showPreferences:', ','), ('退出', 'terminate:', 'q')]),
                                ('窗口', [('关闭窗口', 'performClose:', 'w')]),
                                ('编辑', [('剪切', 'cut:', 'x'), ('复制', 'copy:', 'c'),
                                        ('粘贴', 'paste:', 'v'), ('全选', 'selectAll:', 'a')])]:
            sub = A.NSMenu.alloc().initWithTitle_(title)
            for text, action, key in commands:
                item = sub.addItemWithTitle_action_keyEquivalent_(text, action, key)
                if action in ('showPanel:', 'showSetup:', 'showPreferences:'):
                    item.setTarget_(self)
            bar.addItemWithTitle_action_keyEquivalent_(title, None, '').setSubmenu_(sub)
        A.NSApp().setMainMenu_(bar)
        self.item = A.NSStatusBar.systemStatusBar().statusItemWithLength_(A.NSVariableStatusItemLength)
        self._status_active = None
        self.item.button().setTarget_(self)
        self.item.button().setAction_('statusClick:')
        self.item.button().sendActionOn_(A.NSEventMaskLeftMouseUp | A.NSEventMaskRightMouseUp)
        self.captions.keys = CaptionKeys(self.captions.command)
        self.captions.keys.start()
        try:
            if not self._device_watcher.start():
                logger.warning('CoreAudio notifications unavailable; use manual rescan')
        except Exception:
            logger.exception('Could not watch CoreAudio devices; manual rescan is still available')
        A.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self, 'willTerminate:', A.NSApplicationWillTerminateNotification, None)
        self.render()
        self.timer = A.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            0.04, self, 'tick:', None, True)
        A.NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, A.NSRunLoopCommonModes)
        center = A.NSWorkspace.sharedWorkspace().notificationCenter()
        for name in (A.NSWorkspaceWillSleepNotification, A.NSWorkspaceSessionDidResignActiveNotification):
            center.addObserver_selector_name_object_(self, 'suspend:', name, None)

    def statusClick_(self, sender):
        event = A.NSApp().currentEvent()
        if event and (event.type() == A.NSEventTypeRightMouseUp or
                      event.modifierFlags() & A.NSEventModifierFlagControl):
            menu = self.captions.menu()
            action = ('停止收听原声' if self.meeting.mode == 'monitor' else
                      '停止会议字幕' if self.meeting.mode != 'idle' else '开始会议字幕…')
            menu.insertItem_atIndex_(A.NSMenuItem.separatorItem(), 0)
            for title, selector in [('会议字幕设置…', 'meetingPreferences:'), (action, 'meetingToggle:')]:
                item = menu.insertItemWithTitle_action_keyEquivalent_atIndex_(title, selector, '', 0)
                item.setTarget_(self)
            menu.popUpMenuPositioningItem_atLocation_inView_(None, (0, 0), sender)
        else:
            self.showPanel_(sender)

    def toggleCaptions_(self, sender):
        self.captions.toggle_(sender)

    @objc.python_method
    def caption_style(self):
        c = self.captions
        return dict(bilingual=c.bilingual, size=c.size, source_size=c.source_size,
                    opacity=c.opacity, delay=c.delay if c.autohide else 0, time_mode=c.time_mode)

    @objc.python_method
    def preview_captions(self, style):
        # A separate, read-only preview never borrows the live feed or changes saved preferences.
        if self._preview is None:
            preview = MacCaptions.alloc().init()
            preview.build(self)
            preview.panel.setIgnoresMouseEvents_(True)
            preview.feed.accept(TranslationEvent('source_text', text='Let’s go over the plan for Friday.'))
            preview.feed.accept(TranslationEvent('target_text', text='我们来过一下周五的计划。'))
            self._preview = preview
        self._preview.set_style(style)
        self._preview.reveal()

    @objc.python_method
    def end_caption_preview(self):
        if self._preview is not None:
            self._preview.close()
            self._preview = None

    @objc.python_method
    def meeting_apps(self):
        from doppelvoice.audio.mac_meeting import running_apps
        return running_apps()

    @objc.python_method
    def save_meeting(self, options, secret, style, *, clear_key=False):
        old = self.meeting_options
        options.validate()
        if self.meeting.mode != 'idle' and (old != options or secret or clear_key):
            raise ValueError('请先停止会议字幕或音频检测，再修改音频和翻译配置。')
        slot = 'meeting:' + options.provider
        if clear_key:
            self._save_key(slot, None)
        elif options.own_key and (secret or options != old):
            previous = self.meeting_profile(options.provider)
            cred = options.independent_credentials(secret.strip(), previous)
            if cred != previous:
                self._save_key(slot, cred)
        self.captions.set_style(style)
        self.captions.save()
        self.captions.defaults.setObject_forKey_(asdict(options), 'meeting')
        self.meeting_options = options
        self._bluetooth_hint = bluetooth_warning(self.cfg.audio, options)
        if options != old:
            self.meeting_feed.clear()
            if self.captions.meeting_focus:
                self.captions.layout()
        if self.meeting.mode == 'idle':
            self.meeting.error = ''
            self.meeting.message = ''
        self.render()
        self.guide.refresh()

    @objc.python_method
    def test_meeting(self, bundle_id, source_kind='app', monitor_device=''):
        if self.meeting.mode == 'test':
            self.cancel_meeting_test()
            return
        if self.meeting.mode != 'idle':
            raise ValueError('请先停止会议字幕。')
        if source_kind == 'device':
            dev = find_device(bundle_id, need_input=True)
            if dev is None:
                raise ValueError('未找到所选虚拟音频设备，请先安装音频组件或点击刷新。')
            self._assert_no_loop(dev.name)
            self.meeting.start(dev.name, None, source_kind='device', monitor_device=resolve_monitor(monitor_device))
            return
        if not bundle_id or not any(b == bundle_id for _, b in self.meeting_apps()):
            raise ValueError('请先选择正在运行的会议应用。')
        self.meeting.start(bundle_id, None)

    @objc.python_method
    def monitor_outputs(self):
        try:
            return [d.name for d in list_unique_devices('output') if is_local_output(d.name)]
        except OSError:
            return []

    @objc.python_method
    def rescan_audio(self):
        # PortAudio indexes are process-wide. Never invalidate a running stream,
        # including self-check, meeting test or the tail of a previous utterance.
        self._audio_pending = self.session.mode != 'idle' or self.meeting.mode != 'idle'
        if self._audio_pending:
            return False
        refresh_portaudio()
        self._bluetooth_hint = bluetooth_warning(self.cfg.audio, getattr(self, 'meeting_options', None))
        self._driver_status_cache = (0.0, None)
        if self.settings and self.settings.window.isVisible():
            self.settings.devices_changed()
        self.guide.refresh()
        if self.cfg.audio.output_mode != 'meeting' and self.cfg.audio.monitor_device == FOLLOW:
            try:
                name = resolve_monitor(FOLLOW)
                self._message = '' if self._bluetooth_hint else f'系统默认耳机：{name}'
            except ValueError as exc:
                self._message = str(exc)
        return True

    @objc.python_method
    def meeting_line_devices(self):
        try:
            return [d.name for d in list_unique_devices('input') if is_virtual_device(d.name)]
        except OSError:
            return []

    @objc.python_method
    def _assert_no_loop(self, input_name: str):
        source = find_device(input_name, need_input=True)
        if self.cfg.audio.output_mode != 'local' and self.cfg.audio.output_device:
            out = find_device(self.cfg.audio.output_device, need_output=True)
            if source is not None and out is not None and (out.name == source.name or out.index == source.index):
                raise ValueError('会议输入与发言输出不能选同一条虚拟音频线，会形成译音回环。'
                                 f'建议发言输出用 {adelvo_drivers.SPEECH_OUTPUT}，会议输入用 {adelvo_drivers.MEETING_INPUT}。')

    @objc.python_method
    def driver_status(self, force=False):
        now = time.monotonic()
        if force or self._driver_status_cache[1] is None or now - self._driver_status_cache[0] > 3:
            self._driver_status_cache = (now, adelvo_drivers.device_status())
        return self._driver_status_cache[1]

    @objc.python_method
    def _driver_guard_idle(self):
        if self.session.mode != 'idle' or self.meeting.mode != 'idle':
            raise ValueError('安装或卸载音频驱动会重启系统音频，请先停止发言翻译和会议字幕。')

    @objc.python_method
    def install_drivers(self):
        self._driver_guard_idle()
        status = self.driver_status(force=True)
        alert = A.NSAlert.alloc().init()
        alert.setMessageText_('安装声亦虚拟音频组件')
        detail = ('将打开 Adelvo Audio Drivers 2.0.1 官方安装器（已通过 Apple 签名与公证，原封不动）。\n\n'
                  '• 声亦需要默认已勾选的 MixDesk X System 和 MixDesk X WebRTC，请勿在「自定」中取消这两项。\n'
                  '• 需要输入 Mac 管理员密码。安装脚本会重启 CoreAudio，系统声音会短暂中断。\n'
                  '• 官方脚本会移除旧版 MixDeskEQ 1.x 驱动，不会影响 BlackHole 2ch。\n'
                  '• 安装器完成后可能提示重启 Mac，重启后所有会议软件都能识别。')
        if any('MixDeskEQ' in b or b.startswith('MixDeskEQ') for b in self._mixdeskeq_bundles()):
            detail += '\n\n注意：检测到你装有旧版 MixDeskEQ 驱动，安装后需改用新的 MixDesk X 设备名。'
        if status.ready:
            detail += '\n\n当前已检测到两个声亦所需设备，可选择取消。'
        alert.setInformativeText_(detail)
        alert.addButtonWithTitle_('取消')
        alert.addButtonWithTitle_('打开官方安装器')
        alert.addButtonWithTitle_('打开官方下载页')
        response = alert.runModal()
        if response == A.NSAlertFirstButtonReturn:
            return '已取消安装音频组件'
        if response == A.NSAlertThirdButtonReturn:
            adelvo_drivers.open_release_page()
            return '已打开官方下载页'
        adelvo_drivers.open_official_installer('install')
        self.driver_status(force=True)
        return '已打开官方安装器，完成安装后请点击刷新'

    @objc.python_method
    def uninstall_drivers(self):
        self._driver_guard_idle()
        alert = A.NSAlert.alloc().init()
        alert.setAlertStyle_(A.NSAlertStyleWarning)
        alert.setMessageText_('卸载全部 MixDesk X 虚拟音频驱动？')
        alert.setInformativeText_(
            '将打开 Adelvo 官方卸载包（已签名并公证）。它会删除系统中全部 MixDesk X 设备'
            '（System、WebRTC、Mix 3–8、16ch）及旧 MixDeskEQ 设备，并重启 CoreAudio。\n\n'
            '如果你还在用 MixDesk X 调音台或其他软件，请勿卸载。不会删除 BlackHole 2ch。')
        alert.addButtonWithTitle_('取消')
        alert.addButtonWithTitle_('打开官方卸载器')
        if alert.runModal() != A.NSAlertSecondButtonReturn:
            return '已取消卸载'
        adelvo_drivers.open_official_installer('uninstall')
        self.driver_status(force=True)
        return '已打开官方卸载器'

    @objc.python_method
    def _mixdeskeq_bundles(self):
        return [p.name for p in adelvo_drivers.HAL_DIR.glob('MixDeskEQ_*.driver')] if adelvo_drivers.HAL_DIR.is_dir() else []

    @objc.python_method
    def cancel_meeting_test(self):
        if self.meeting.mode == 'test':
            self.meeting.stop()

    def meetingPreferences_(self, sender):
        self._open_preferences('meeting')

    @objc.python_method
    def _stop_meeting(self):
        if self.meeting.mode != 'idle':
            self.meeting.stop()

    def listenToggle_(self, sender):
        if self.meeting.mode == 'monitor':
            self._stop_meeting()
        elif self.meeting.mode == 'idle' and not self._confirming:
            if self.settings and self.settings.window.isVisible():
                self.audioPreferences_(None)
                return
            opts = self.meeting_options
            try:
                if opts.source_kind != 'device' or not opts.input_device:
                    raise ValueError('请在「音频与设备」使用推荐配置，或在会议软件直接选耳机。')
                self._assert_no_loop(opts.input_device)
                target = opts.monitor_device
                if target in ('', 'off'):
                    target = self.cfg.audio.monitor_device or FOLLOW
                self.meeting.start_monitor(opts.input_device, resolve_monitor(target))
            except (ValueError, OSError, RuntimeError) as exc:
                self.meeting.error = safe_error_message(exc) or '请检查会议的扬声器和本地耳机。'
        self.render()

    def meetingToggle_(self, sender):
        if self.meeting.mode != 'idle':
            self._stop_meeting()
            self.render()
            return
        if self._confirming:
            return
        opts = self.meeting_options
        missing_source = not opts.input_device if opts.source_kind == 'device' else not opts.bundle_id
        if missing_source or (self.settings and self.settings.window.isVisible()):
            self.meetingPreferences_(None)
            return
        self.meeting.error = self.meeting.message = ''
        try:
            if self.credential_error:
                raise ValueError(self.credential_error)
            cred = self.meeting_profile(opts.provider) if opts.own_key else self._profile(opts.provider)
            source_label = opts.input_device
            resolved_name = opts.input_device
            if opts.source_kind == 'device':
                dev = find_device(opts.input_device, need_input=True)
                if dev is None:
                    raise ValueError(f'未找到会议音频输入设备「{opts.input_device}」，请先安装音频组件，安装后如未识别请重启 Mac。')
                self._assert_no_loop(dev.name)
                resolved_name = dev.name
                source_label = f'虚拟音频设备「{dev.name}」'
            else:
                apps = {bundle: name for name, bundle in self.meeting_apps()}
                if opts.bundle_id not in apps:
                    raise ValueError('未找到指定应用，请启动应用或重新选择字幕来源。')
                source_label = apps[opts.bundle_id]
            cfg = opts.config(self.cfg, cred)
            if opts.source_kind == 'device':
                cfg = replace(cfg, audio=replace(cfg.audio, input_device=resolved_name))
            self._suspended = False
            self._confirming = True
            try:
                if not self._confirm_upload(source_label, opts.provider) or self._suspended:
                    return
            finally:
                self._confirming = False
            self._begin_meeting(cfg, resolved_name)
        except (ValueError, OSError, RuntimeError) as exc:
            self.meeting.error = safe_error_message(exc) or '请检查会议字幕配置。'
            self.showPanel_(None)
        self.render()

    @objc.python_method
    def _confirm_upload(self, app_name, provider):
        service = '阿里云千问' if provider == 'qwen' else '豆包同传'
        alert = A.NSAlert.alloc().init()
        alert.setMessageText_(f'开始翻译 {app_name} 的声音？')
        alert.setInformativeText_(f'来自「{app_name}」的音频（可能包含其他应用声音或提示音）将持续发送给{service}，'
                                  '可能按用量计费。请先征得参会者同意。\n\n隐藏浮窗不会停止上传。'
                                  '可在主面板或右键菜单栏声波图标停止字幕。')
        alert.addButtonWithTitle_('取消')
        alert.addButtonWithTitle_('同意并开始字幕')
        return alert.runModal() == A.NSAlertSecondButtonReturn

    @objc.python_method
    def _begin_meeting(self, cfg, source_name=None):
        if self.meeting_options.source_kind != 'device':
            self.meeting.start(self.meeting_options.bundle_id, cfg)
            self.meeting_feed.clear()
            self.meeting_feed.begin()
            self.captions.use_meeting(True)
            return
        source = source_name or self.meeting_options.bundle_id
        self.meeting.start(source, cfg, source_kind=self.meeting_options.source_kind,
                           monitor_device=resolve_monitor(self.meeting_options.monitor_device))
        self.meeting_feed.clear()
        self.meeting_feed.begin()
        self.captions.use_meeting(True)

    @objc.python_method
    def _poll_meeting(self):
        mode = self.meeting.mode
        if mode != 'idle':
            self.meeting.poll(self.meeting_feed.accept)
            if self.meeting.mode == 'idle' and self.captions._meeting_active:
                self.meeting_feed.finish()
                self.captions.use_meeting(False)
                self._recorded(None)
        if self.settings and self.settings.window.isVisible():
            self.settings.refresh_meeting()

    def showPanel_(self, sender):
        A.NSApp().activateIgnoringOtherApps_(True)
        if self.window.isMiniaturized():
            self.window.deminiaturize_(None)
        self.window.makeKeyAndOrderFront_(None)
        self.window.makeFirstResponder_(None)

    def showSetup_(self, sender):
        self.guide.show()

    def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
        # A floating caption may still be visible after the main window closes.
        self.showPanel_(None)
        return False

    def applicationShouldTerminateAfterLastWindowClosed_(self, app):
        return False

    def quitApp_(self, sender):
        A.NSApp().terminate_(None)

    def willTerminate_(self, notification):
        self.shutdown()

    @objc.python_method
    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        self.timer.invalidate()
        self._device_watcher.close()
        self._stop_meeting()
        self.session.stop()
        self.captions.keys.close()
        self.end_caption_preview()
        self.captions.close()
        self.session.close()
        self.meeting.close()

    def restartApp_(self, sender):
        if self.session.mode == self.meeting.mode == 'idle':
            try:
                restart_application()
            except OSError:
                self._message = '重启失败，请检查启动脚本。'
                return
            A.NSApp().terminate_(None)

    def more_(self, sender):
        menu = A.NSMenu.alloc().initWithTitle_('更多')
        menu.setAutoenablesItems_(False)
        item = menu.addItemWithTitle_action_keyEquivalent_('悬浮字幕', None, '')
        item.setSubmenu_(self.captions.menu())
        for title, action in [('配置向导与自检…', 'showSetup:'),
                              ('音频与设备…', 'audioPreferences:'), ('高级设置…', 'advancedPreferences:'),
                              ('发送 BlackHole 测试音', 'testAudio:'), ('重新启动', 'restartApp:'),
                              ('退出 Doppelvoice', 'quitApp:')]:
            item = menu.addItemWithTitle_action_keyEquivalent_(title, action, '')
            item.setTarget_(self)
            item.setEnabled_(action == 'quitApp:' or self.session.mode == 'idle')
            if action == 'testAudio:' and self.cfg.audio.output_mode == 'local':
                item.setEnabled_(False)
            if action == 'restartApp:' and self.meeting.mode != 'idle':
                item.setEnabled_(False)
        menu.popUpMenuPositioningItem_atLocation_inView_(None, (0, 30), sender)

    def showUsage_(self, sender):
        try:
            if self.usage_controller is None:
                controller = MacUsageWindowController.alloc().init()
                controller.build(self.ledger)
                self.usage_controller = controller
            self.usage_controller.show()
        except Exception:
            logger.exception('Failed to show macOS usage window')
            self._message = '无法打开运行统计，请查看诊断日志。'

    @objc.python_method
    def _recorded(self, record):
        self._day = None
        if self.usage_controller and self.usage_controller.window.isVisible():
            self.usage_controller.refresh_view()

    def windowWillClose_(self, notification):
        self._after_stop = None
        if self.session.mode in ('preview', 'passthrough', 'selfcheck', 'manual'):
            self.session.stop()

    def suspend_(self, notification):
        self._after_stop = None
        self._suspended = True
        self._stop_meeting()
        self.meeting_feed.clear()
        self.meeting_feed.finish()
        self.end_caption_preview()
        self.captions.suspend()
        self.session.stop()
        self.session.prepare(None, False)
        self.cfg = replace(self.cfg, hotkeys=False, warm=False)
        if self.settings:
            self.settings.window.close()
        self._message = '已暂停快捷键和预热，可在设置中重新启用。'
        self.render()

    @objc.python_method
    def _apply_connection(self):
        self.session.prepare(self.cfg, self.cfg.warm and self.cfg.provider == 'doubao' and self._can_translate())
        self.session.message = self.credential_error or ('待机 · 请戴耳机，避免麦克风回授' if self._can_translate()
                                                        else '先配置翻译服务，原声直通无需密钥。')

    @objc.python_method
    def _can_translate(self):
        return (not self.credential_error and self.cfg.credentials.ready and
                not (self.cfg.provider == 'qwen' and 'zhen' in (self.cfg.translation.source_language,
                                                               self.cfg.translation.target_language)))

    @objc.python_method
    def _open_preferences(self, tab):
        if self.session.mode != 'idle' and tab != 'meeting':
            return
        try:
            if not self.settings:
                from doppelvoice.gui.mac_preferences import MacPreferences
                controller = MacPreferences.alloc().init()
                controller.build(self)
                self.settings = controller
            if self.settings.window.isVisible():
                if self.settings._tab != tab:
                    self.settings._show_page(tab)
                self.settings.window.makeKeyAndOrderFront_(None)
                return
            self._cancel_probe()
            self.settings.show(tab)
        except Exception:
            logger.exception('Failed to open preferences')
            self._message = '设置暂时不可用，请检查本机配置。'

    def showPreferences_(self, sender):
        self._open_preferences('providers')

    def audioPreferences_(self, sender):
        self._open_preferences('audio')

    def advancedPreferences_(self, sender):
        self._open_preferences('advanced')

    @objc.python_method
    def preferences(self):
        return dict(provider=self.cfg.provider, profiles={k: self._profile(k) for k in PROVIDERS}, audio=self.cfg.audio,
                    translation=self.cfg.translation, **{key: getattr(self.cfg, key) for key in _FLAGS})

    @objc.python_method
    def _candidate(self, draft):
        if self.session.mode != 'idle':
            raise ValueError('请等发言和播放结束后再修改设置。')
        name = draft['provider']
        cred = draft['profiles'][name]
        if name not in PROVIDERS or cred.provider != name:
            raise ValueError('服务商凭据不匹配')
        previous = self._profile(name)
        if draft.get('clear_key'):
            cred = replace(cred, api_key='', app_key='', access_key='')
        if name == 'qwen' and (cred.workspace, cred.region) != (previous.workspace, previous.region):
            if previous.api_key and cred.api_key == previous.api_key:
                raise ValueError('切换工作空间或地域后，请填写对应的 API Key。')
        cfg = replace(self.cfg, credentials=cred, audio=draft['audio'], translation=draft['translation'],
                      **{key: draft[key] for key in _FLAGS})
        if name == 'qwen' and 'zhen' in cfg.direction:
            raise ValueError('千问需要指定单一的目标语言。')
        return cfg

    @objc.python_method
    def save_preferences(self, draft):
        updated = self._candidate(draft)
        routes = self.meeting_options
        if draft.get('use_meeting_line'):
            routes = replace(routes, source_kind='device', input_device=adelvo_drivers.MEETING_INPUT)
        if draft.get('link_monitor') and routes.source_kind == 'device':
            routes = replace(routes, monitor_device=updated.audio.monitor_device or 'off')
        if routes != self.meeting_options:
            routes.validate()
            if self.meeting.mode != 'idle':
                raise ValueError('请先停止收听、检测或字幕，再更换会议设备。')
        if (routes.source_kind == 'device' and updated.audio.output_mode != 'local'
                and updated.audio.output_device == routes.input_device):
            raise ValueError('两条线路不能相同。请点「音频与设备 → 使用推荐配置」。')
        name, cred = updated.provider, updated.credentials
        old = self._profiles[name]
        changed_key = (old.api_key, old.app_key, old.access_key) != (cred.api_key, cred.app_key, cred.access_key)
        values = preference_values(updated)
        values.update(QWEN_TRIM_DB=str(updated.audio.qwen_trim_db), DOUBAO_TRIM_DB=str(updated.audio.doubao_trim_db))
        persist = changed_key or draft.get('entered_key') or draft.get('clear_key') or (
            name in self._saved and self._saved[name] != cred)
        if name == 'qwen' and name not in self._saved and not old.api_key and not persist:
            values.update(DASHSCOPE_WORKSPACE=cred.workspace, QWEN_REGION=cred.region)
        if persist:
            if self.meeting.mode != 'idle' and not self.meeting_options.own_key and self.meeting_options.provider == name:
                raise ValueError('会议字幕正在使用该密钥，请先停止字幕。')
            prior = self._saved.get(name)
            # An empty profile deliberately masks a legacy environment key after clearing.
            self._save_key(name, cred)
        try:
            write_env(values)
        except (OSError, ValueError):
            if persist:
                self._save_key(name, prior)
            raise
        os.environ.update(values)
        if routes != self.meeting_options:
            self.captions.defaults.setObject_forKey_(asdict(routes), 'meeting')
            self.meeting_options = routes
        self._cancel_probe()
        self.session.prepare(None, False)
        self.session.error = self.session.source = self.session.target = ''
        self.captions.speech_feed.clear()
        self._message = ''
        self.cfg = updated
        self._bluetooth_hint = bluetooth_warning(updated.audio, self.meeting_options)
        self.captions.layout()
        self._profiles[name] = cred
        self._apply_connection()
        self.render()
        self.guide.refresh()

    @objc.python_method
    def probe_preferences(self, draft):
        cfg = self._candidate(draft)
        self._cancel_probe()
        if not cfg.credentials.ready:
            raise ValueError('请先配置所选服务商的凭据。')
        self._probe = self.session.probe(session_config(cfg))

    @objc.python_method
    def _cancel_probe(self):
        if self._probe:
            self._probe.cancel()
        self._probe = None

    @objc.python_method
    def _poll_probe(self):
        if not self._probe:
            return
        if not self.settings or not self.settings.window.isVisible():
            self._cancel_probe()
            return
        try:
            if not self._probe.done():
                return
            future, self._probe = self._probe, None
            elapsed = future.result()
        except Exception as exc:
            self.settings.probe_result(safe_error_message(exc) or '请检查网络或密钥', False)
        else:
            self.settings.probe_result(f'鉴权通过 · {elapsed} ms · 未发送音频', True)

    @objc.python_method
    def test_preferences(self, draft):
        if self.session.mode != 'idle' or not draft['audio'].monitor_device:
            raise ValueError('请先停止发言并选择本地耳机。')
        self._selfcheck_audio = replace(draft['audio'], output_mode='local', output_device=None,
                                        monitor_device=resolve_monitor(draft['audio'].monitor_device))
        self._message = ''
        self._cancel_probe()
        self.session.selfcheck(replace(self.cfg, audio=self._selfcheck_audio))
        self.showPanel_(None)
        self.render()

    def toggleMic_(self, sender):
        if self.session.mode in (*ACTIVE_MODES, 'selfcheck'):
            self.session.stop()
        elif self.session.mode == 'idle':
            if not self._can_translate():
                self.showPreferences_(None)
                return
            if self.settings and self.settings.window.isVisible():
                self.settings.window.makeKeyAndOrderFront_(None)
                return
            self._message = ''
            self.session.start(self.cfg, 'manual')
        self.render()

    def secondary_(self, sender):
        if self.session.mode in (*LOCAL_MODES, 'selfcheck'):
            self._after_stop = 'audio' if self.session.mode == 'selfcheck' else 'translate'
            self.session.stop()
        elif self.session.mode != 'idle':
            self.showUsage_(None)
        elif self.settings and self.settings.window.isVisible():
            self.settings.window.makeKeyAndOrderFront_(None)
        else:
            self._message = ''
            self.session.start(self.cfg, 'passthrough')
        self.render()

    def testAudio_(self, sender):
        if self.cfg.audio.output_mode != 'local':
            self._message = ''
            self.session.tone()

    def tick_(self, timer):
        self._poll_probe()
        self._poll_meeting()
        watcher = getattr(self, '_device_watcher', None)
        if watcher and (watcher.consume() or (self._audio_pending and self.session.mode == self.meeting.mode == 'idle')):
            try:
                self.rescan_audio()
            except Exception:
                logger.exception('Could not refresh audio devices after CoreAudio change')
                self._message = '音频设备刷新失败，请在「音频与设备」中手动刷新。'
        flags = int(A.NSEvent.modifierFlags()) | int(_flags_state(1))
        option, command = right_option(flags), right_command(flags)
        editing = self.settings is not None and self.settings.window.isVisible()
        guide = getattr(self, 'guide', None)
        editing = editing or bool(guide and guide.window and guide.window.isKeyWindow())
        ready = self.cfg.hotkeys and not editing and not self._confirming
        self.key_status = ('快捷键暂停' if not ready else '识别到原声组合键' if option and command
                           else '识别到右 Option' if option else '等待快捷键')
        if (self.window.isVisible() or editing) and time.monotonic() >= self.next_permission_check:
            self.permission = microphone_permission()
            self.next_permission_check = time.monotonic() + 1
        cfg = self.cfg if command or self._can_translate() else None
        self.session.key(option and not command, option and command, cfg, enabled=ready)
        if self.session.mode != 'idle':
            self._message = ''
        # A quick press can start and finish between two ticks. Begin before
        # draining events, finish only after the last translation has arrived.
        self.captions.sync_mode(self.session)
        self.session.poll(self.captions.speech_feed.accept)
        if self.session.mode == 'idle' and self._after_stop:
            action, self._after_stop = self._after_stop, None
            if not self.session.error:
                if action == 'audio':
                    self.audioPreferences_(None)
                elif self.window.isVisible():
                    self.toggleMic_(None)
        self.render()

    @objc.python_method
    def render(self):
        if self._day != date.today():
            self._today_cost = self.ledger.summary('today')['cost']
            self._day = date.today()
        s = self.session
        self.captions.update(s)
        ready = self._can_translate()
        self.home.render(self.cfg, s, ready,
                         self._today_cost, self.permission, self.key_status, self._selfcheck_audio,
                         self._message or (self._bluetooth_hint if ready else ''))
        if hasattr(self, 'item'):
            default = {'meeting': '会议输出', 'local': '本地试听', 'both': '双路输出'}[self.cfg.audio.output_mode]
            title = ('原声' if s.mode in LOCAL_MODES else '翻译中' if s.mode in ('hold', 'manual')
                     else '收尾中' if s.mode == 'finishing' else '自检中' if s.mode == 'selfcheck' else default)
            meeting_status = {'test': '测音', 'monitor': '收听原声', 'starting': '字幕连接中',
                              'running': '字幕中', 'stopping': '停止中'}
            tag = meeting_status.get(self.meeting.mode)
            if tag:
                title = tag if s.mode == 'idle' else f'{title} · {tag}'
            active = s.mode != 'idle' or bool(tag)
            button = self.item.button()
            if self._status_active != active:
                symbol = 'waveform.circle.fill' if active else 'waveform'
                image = A.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, '声亦')
                if image:
                    image.setTemplate_(True)
                    button.setImage_(image)
                else:
                    button.setTitle_('●' if active else '声')
                self._status_active = active
            tip = f'声亦 · {title}\n{s.message}\n左键打开主面板 · 右键管理悬浮字幕'
            if self.meeting.error or tag:
                tip += '\n' + (self.meeting.error or self.meeting.message or tag)
            if button.toolTip() != tip:
                button.setToolTip_(tip)
                button.setAccessibilityLabel_(f'声亦 · {title}')


def run_panel(app):
    panel = MacPanel.alloc().init()
    panel.build()
    app.setDelegate_(panel)
    panel.install()
    try:
        panel.showPanel_(None)
        panel.guide.show_if_needed()
        app.run()
    finally:
        panel.shutdown()


def main():
    from doppelvoice.mac_startup import instance_lock
    with instance_lock() as acquired:
        if not acquired:
            return
        setup_logging(PROJECT_ROOT / 'logs')
        app = A.NSApplication.sharedApplication()
        app.setActivationPolicy_(A.NSApplicationActivationPolicyRegular)
        run_panel(app)


if __name__ == '__main__':
    main()
