"""macOS menu bar entry point: python -m doppelvoice.mac."""
from __future__ import annotations

import ctypes
import fcntl
import os
import queue
import threading
import time
from dataclasses import replace
from datetime import date
from pathlib import Path

import AppKit as A
import objc
from loguru import logger

from doppelvoice.config import AppConfig, Credentials, PROJECT_ROOT, PROVIDERS
from doppelvoice.engine.factory import session_config
from doppelvoice.gui.env_io import select_provider, write_env
from doppelvoice.gui.mac_home import SpeechPanel
from doppelvoice.gui.mac_session import ACTIVE_MODES, LOCAL_MODES, PressController
from doppelvoice.gui.mac_usage_window import MacUsageWindowController
from doppelvoice.gui.preferences import preference_values
from doppelvoice.gui.restart import restart_application
from doppelvoice.gui.usage_history import UsageLedger
from doppelvoice.keychain import mac_credentials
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


def _keychain_job(cred: Credentials):
    result = queue.SimpleQueue()

    def read_key():
        effective = cred
        try:
            found = mac_credentials(cred.provider)
            if found and found.provider == cred.provider:
                effective = replace(cred, api_key=found.api_key, app_key='', access_key='')
        except Exception:
            logger.warning('Keychain unavailable for {}', cred.provider)
        result.put(effective)

    threading.Thread(target=read_key, daemon=True).start()
    return result


class MacPanel(A.NSObject):
    @objc.python_method
    def build(self):
        self.cfg = AppConfig.load(allow_missing=True)
        self.ledger = UsageLedger()
        self.session = PressController(ledger=self.ledger, on_record=self._recorded)
        self._profiles = {self.cfg.provider: self.cfg.credentials}
        self._resolved = set()
        self._key_result = _keychain_job(self.cfg.credentials)
        self._probe = self._probe_key = None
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
        self.home = SpeechPanel(self.window, self)
        self.session.message = '正在读取所选服务商凭据…'
        self.render()

    @objc.python_method
    def install(self):
        bar = A.NSMenu.alloc().init()
        for title, commands in [('Doppelvoice', [('设置…', 'showPreferences:', ','), ('退出', 'terminate:', 'q')]),
                                ('编辑', [('剪切', 'cut:', 'x'), ('复制', 'copy:', 'c'),
                                        ('粘贴', 'paste:', 'v'), ('全选', 'selectAll:', 'a')])]:
            sub = A.NSMenu.alloc().initWithTitle_(title)
            for text, action, key in commands:
                item = sub.addItemWithTitle_action_keyEquivalent_(text, action, key)
                if action == 'showPreferences:':
                    item.setTarget_(self)
            bar.addItemWithTitle_action_keyEquivalent_(title, None, '').setSubmenu_(sub)
        A.NSApp().setMainMenu_(bar)
        self.item = A.NSStatusBar.systemStatusBar().statusItemWithLength_(A.NSVariableStatusItemLength)
        self.item.button().setTarget_(self)
        self.item.button().setAction_('showPanel:')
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
        self.window.makeFirstResponder_(None)

    def quitApp_(self, sender):
        A.NSApp().terminate_(None)

    def restartApp_(self, sender):
        if self.session.mode == 'idle':
            try:
                restart_application()
            except OSError:
                self._message = '重启失败，请检查启动脚本。'
                return
            A.NSApp().terminate_(None)

    def more_(self, sender):
        menu = A.NSMenu.alloc().initWithTitle_('更多')
        menu.setAutoenablesItems_(False)
        for title, action in [('音频与设备…', 'audioPreferences:'), ('高级设置…', 'advancedPreferences:'),
                              ('发送 BlackHole 测试音', 'testAudio:'), ('重新启动', 'restartApp:'),
                              ('退出 Doppelvoice', 'quitApp:')]:
            item = menu.addItemWithTitle_action_keyEquivalent_(title, action, '')
            item.setTarget_(self)
            item.setEnabled_(action == 'quitApp:' or self.session.mode == 'idle')
            if action == 'testAudio:' and self.cfg.audio.output_mode == 'local':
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
        self.session.stop()
        self.session.prepare(None, False)
        self.cfg = replace(self.cfg, hotkeys=False, warm=False)
        if self.settings:
            self.settings.window.close()
        self._message = '已暂停快捷键和预热，可在设置中重新启用。'
        self.render()

    @objc.python_method
    def _poll_keychain(self):
        if self._key_result is None:
            return
        try:
            cred = self._key_result.get_nowait()
        except queue.Empty:
            return
        self._key_result = None
        if cred.provider == self.cfg.provider:
            self._resolved.add(cred.provider)
            self._profiles[cred.provider] = cred
            self.cfg = replace(self.cfg, credentials=cred)
            if self.session.mode == 'idle':
                self._apply_connection()

    @objc.python_method
    def _apply_connection(self):
        self.session.prepare(self.cfg, self.cfg.warm and self.cfg.provider == 'doubao' and self._can_translate())
        self.session.message = ('待机 · 请戴耳机，避免麦克风回授' if self._can_translate()
                                else '先配置翻译服务，原声直通无需密钥。')

    @objc.python_method
    def _can_translate(self):
        return (self._key_result is None and self.cfg.credentials.ready and
                not (self.cfg.provider == 'qwen' and 'zhen' in (self.cfg.translation.source_language,
                                                               self.cfg.translation.target_language)))

    @objc.python_method
    def _open_preferences(self, tab):
        if self.session.mode != 'idle':
            return
        try:
            if not self.settings:
                from doppelvoice.gui.mac_preferences import MacPreferences
                controller = MacPreferences.alloc().init()
                controller.build(self)
                self.settings = controller
            if self.settings.window.isVisible():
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
        for name in PROVIDERS:
            if name not in self._profiles:
                self._profiles[name] = select_provider(self.cfg, name)
        return dict(provider=self.cfg.provider, profiles=dict(self._profiles), audio=self.cfg.audio,
                    translation=self.cfg.translation, **{key: getattr(self.cfg, key) for key in _FLAGS})

    @objc.python_method
    def _candidate(self, draft):
        if self.session.mode != 'idle':
            raise ValueError('请等发言和播放结束后再修改设置。')
        name = draft['provider']
        cred = draft['profiles'][name]
        if name not in PROVIDERS or cred.provider != name:
            raise ValueError('服务商凭据不匹配')
        previous = self._profiles[name]
        # A pending Keychain read can complete while a preferences draft is open.
        if not cred.api_key and previous.api_key and not cred.app_key:
            cred = replace(cred, api_key=previous.api_key)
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
        name, cred = updated.provider, updated.credentials
        old = self._profiles[name]
        changed_key = (old.api_key, old.app_key, old.access_key) != (cred.api_key, cred.app_key, cred.access_key)
        values = preference_values(updated)
        # A temporary API key never overwrites or rebinds an existing key on disk.
        if name == 'qwen' and not old.api_key and not changed_key:
            values.update(DASHSCOPE_WORKSPACE=cred.workspace, QWEN_REGION=cred.region)
        write_env(values)
        os.environ.update(values)
        self._cancel_probe()
        self.session.prepare(None, False)
        self.session.error = self.session.source = self.session.target = ''
        self._message = ''
        self.cfg = updated
        self._profiles[name] = cred
        if changed_key:
            self._resolved.add(name)
        self._key_result = None
        if name not in self._resolved:
            self._key_result = _keychain_job(cred)
            self.session.message = '正在读取所选服务商凭据…'
        else:
            self._apply_connection()
        self.render()

    @objc.python_method
    def probe_preferences(self, draft):
        cfg = self._candidate(draft)
        self._cancel_probe()
        if cfg.provider not in self._resolved and cfg.credentials.api_key == self._profiles[cfg.provider].api_key:
            self._probe_key = (cfg, _keychain_job(cfg.credentials))
        else:
            self._start_probe(cfg)

    @objc.python_method
    def _start_probe(self, cfg):
        if not cfg.credentials.ready:
            raise ValueError('请先配置所选服务商的凭据。')
        self._probe = self.session.probe(session_config(cfg))

    @objc.python_method
    def _cancel_probe(self):
        if self._probe:
            self._probe.cancel()
        self._probe = self._probe_key = None

    @objc.python_method
    def _poll_probe(self):
        if not self._probe_key and not self._probe:
            return
        if not self.settings or not self.settings.window.isVisible():
            self._cancel_probe()
            return
        try:
            if self._probe_key:
                cfg, results = self._probe_key
                try:
                    cred = results.get_nowait()
                except queue.Empty:
                    return
                self._probe_key = None
                self._start_probe(replace(cfg, credentials=cred))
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
        self._selfcheck_audio = replace(draft['audio'], output_mode='local', output_device=None)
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
        self._poll_keychain()
        self._poll_probe()
        flags = int(A.NSEvent.modifierFlags()) | int(_flags_state(1))
        option, command = right_option(flags), right_command(flags)
        editing = self.settings is not None and self.settings.window.isVisible()
        ready = self.cfg.hotkeys and not editing
        self.key_status = ('快捷键暂停' if not ready else '识别到原声组合键' if option and command
                           else '识别到右 Option' if option else '等待快捷键')
        if self.window.isVisible() and time.monotonic() >= self.next_permission_check:
            self.permission = microphone_permission()
            self.next_permission_check = time.monotonic() + 1
        cfg = self.cfg if command or self._can_translate() else None
        self.session.key(option and not command, option and command, cfg, enabled=ready)
        if self.session.mode != 'idle':
            self._message = ''
        self.session.poll()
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
        self.home.render(self.cfg, s, self._can_translate(), self._key_result is not None,
                         self._today_cost, self.permission, self.key_status, self._selfcheck_audio, self._message)
        if hasattr(self, 'item'):
            default = {'meeting': 'DV 译', 'local': 'DV 试听', 'both': 'DV 双路'}[self.cfg.audio.output_mode]
            title = ('DV 原' if s.mode in LOCAL_MODES else 'DV 译中' if s.mode in ('hold', 'manual')
                     else 'DV 收尾' if s.mode == 'finishing' else 'DV 自检' if s.mode == 'selfcheck' else default)
            if self.item.button().title() != title:
                self.item.button().setTitle_(title)
            if self.item.button().toolTip() != s.message:
                self.item.button().setToolTip_(s.message)


def main():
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
