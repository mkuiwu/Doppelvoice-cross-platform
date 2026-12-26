"""System-wide macOS caption shortcuts backed by Carbon hot keys.

This module registers key combinations with ``RegisterEventHotKey`` rather than
watching keyboard text or synthesising input.  It therefore does not require
Accessibility permission (the app still needs the ordinary permissions for any
other feature it uses).
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import POINTER, Structure, byref, c_int32, c_uint32, c_void_p
from typing import Callable

if sys.platform == "darwin":
    import AppKit as A
    import Foundation as F
    import objc
else:  # pragma: no cover - the public module remains importable off macOS.
    A = F = objc = None


COMMANDS = ("toggle", "lock", "bilingual", "larger", "smaller")
PREFERENCE_SUITE = "com.doppelvoice.captions"
PREFERENCE_KEY = "shortcut_preset"
PRESET_OFF = "off"

# Carbon virtual key codes.  The arrow values are the values used by HIToolbox.
KEY_CODES = {"s": 1, "l": 37, "b": 11, "up": 126, "down": 125}
KEYS = dict(zip(COMMANDS, (KEY_CODES["s"], KEY_CODES["l"], KEY_CODES["b"],
                           KEY_CODES["up"], KEY_CODES["down"])))

# Carbon modifier bits (cmdKey, shiftKey, controlKey).  Option is deliberately
# absent: right Option is commonly reserved for microphone push-to-talk.
CMD = 1 << 8
SHIFT = 1 << 9
CONTROL = 1 << 12
DEFAULT_MODIFIERS = CONTROL | SHIFT | CMD
PRESETS = {
    "control-shift-command": ("Control + Shift + Command（默认）", DEFAULT_MODIFIERS),
    "control-command": ("Control + Command", CONTROL | CMD),
    "shift-command": ("Shift + Command", SHIFT | CMD),
}

_EVENT_CLASS_KEYBOARD = int.from_bytes(b"keyb", "big")
_EVENT_HOT_KEY_PRESSED = 6
_EVENT_PARAM_DIRECT_OBJECT = int.from_bytes(b"----", "big")
_EVENT_PARAM_HOT_KEY_ID = int.from_bytes(b"hkid", "big")
_TYPE_HOT_KEY_ID = int.from_bytes(b"hkid", "big")
_SIGNATURE = int.from_bytes(b"DVCK", "big")
_EVENT_NOT_HANDLED = -9874


class _EventHotKeyID(Structure):
    _fields_ = (("signature", c_uint32), ("id", c_uint32))


class _EventTypeSpec(Structure):
    _fields_ = (("eventClass", c_uint32), ("eventKind", c_uint32))


class _CarbonBackend:
    """Small ctypes bridge for the Carbon APIs absent from current PyObjC."""

    def __init__(self):
        self._lib = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        self._register = self._lib.RegisterEventHotKey
        self._register.argtypes = [c_uint32, c_uint32, _EventHotKeyID, c_void_p, c_uint32,
                                   POINTER(c_void_p)]
        self._register.restype = c_int32
        self._unregister = self._lib.UnregisterEventHotKey
        self._unregister.argtypes = [c_void_p]
        self._unregister.restype = c_int32
        self._target = self._lib.GetApplicationEventTarget
        self._target.argtypes = []
        self._target.restype = c_void_p
        self._install = self._lib.InstallEventHandler
        self._install.argtypes = [c_void_p, c_void_p, c_uint32, POINTER(_EventTypeSpec), c_void_p,
                                  POINTER(c_void_p)]
        self._install.restype = c_int32
        self._remove = self._lib.RemoveEventHandler
        self._remove.argtypes = [c_void_p]
        self._remove.restype = c_int32
        self._get_parameter = self._lib.GetEventParameter
        self._get_parameter.argtypes = [c_void_p, c_uint32, c_uint32, POINTER(c_uint32), c_uint32,
                                        POINTER(c_uint32), c_void_p]
        self._get_parameter.restype = c_int32
        self._handler_ref = c_void_p()
        self._handler_callback = None

    def install(self, callback: Callable[[int], bool]):
        if self._handler_ref:
            return

        @ctypes.CFUNCTYPE(c_int32, c_void_p, c_void_p, c_void_p)
        def handler(_call_ref, event, _user_data):
            hotkey_id = _EventHotKeyID()
            actual_type = c_uint32()
            actual_size = c_uint32()
            status = self._get_parameter(
                event, _EVENT_PARAM_DIRECT_OBJECT, _TYPE_HOT_KEY_ID, byref(actual_type),
                ctypes.sizeof(hotkey_id), byref(actual_size), byref(hotkey_id))
            if status != 0 or hotkey_id.signature != _SIGNATURE or not callback(int(hotkey_id.id)):
                return _EVENT_NOT_HANDLED
            return 0

        event_types = (_EventTypeSpec * 1)(_EventTypeSpec(_EVENT_CLASS_KEYBOARD,
                                                           _EVENT_HOT_KEY_PRESSED))
        self._handler_callback = handler
        status = self._install(self._target(), handler, 1, event_types, None,
                               byref(self._handler_ref))
        if status != 0:
            self._handler_callback = None
            self._handler_ref = c_void_p()
            raise OSError(status, "InstallEventHandler failed")

    def register(self, key_code: int, modifiers: int, identifier: int):
        ref = c_void_p()
        hotkey_id = _EventHotKeyID(_SIGNATURE, identifier)
        status = self._register(key_code, modifiers, hotkey_id, self._target(), 0, byref(ref))
        return int(status), ref

    def unregister(self, ref):
        if ref:
            self._unregister(ref)

    def close(self):
        if self._handler_ref:
            self._remove(self._handler_ref)
            self._handler_ref = c_void_p()
        self._handler_callback = None


_carbon = _CarbonBackend() if sys.platform == "darwin" else None


class _CaptionKeys(A.NSObject):
    """Manage the caption hotkeys and their NSMenu preference control."""

    def initWithCallback_(self, callback):
        self = objc.super(_CaptionKeys, self).init()
        if self is not None:
            self.callback = callback
            self._defaults = F.NSUserDefaults.alloc().initWithSuiteName_(PREFERENCE_SUITE)
            self._selected = self._load_selection()
            self._active = None
            self._refs = []
            self._conflict = False
        return self

    def _load_selection(self):
        value = self._defaults.stringForKey_(PREFERENCE_KEY)
        if value == PRESET_OFF:
            return PRESET_OFF
        return value if value in PRESETS else next(iter(PRESETS))

    def _save_selection(self, selection):
        self._defaults.setObject_forKey_(selection, PREFERENCE_KEY)

    def _remove_hotkeys(self):
        if _carbon:
            for ref in self._refs:
                _carbon.unregister(ref)
        self._refs = []
        self._active = None

    def _register_selection(self, selection):
        if selection == PRESET_OFF:
            return True
        if _carbon is None:
            return False
        try:
            _carbon.install(self._handle_hotkey)
            modifiers = PRESETS[selection][1]
            refs = []
            for identifier, command in enumerate(COMMANDS, 1):
                status, ref = _carbon.register(KEYS[command], modifiers, identifier)
                if status != 0:
                    for old_ref in refs:
                        _carbon.unregister(old_ref)
                    return False
                refs.append(ref)
            self._refs = refs
            self._active = selection
            return True
        except (OSError, KeyError):
            return False

    def _handle_hotkey(self, identifier):
        if 1 <= identifier <= len(COMMANDS):
            self.callback(COMMANDS[identifier - 1])
            return True
        return False

    def _show_conflict(self):
        if A is None:
            return
        alert = A.NSAlert.alloc().init()
        alert.setMessageText_("字幕快捷键冲突")
        alert.setInformativeText_("这组快捷键已被其它应用占用，已恢复上次设置。")
        alert.addButtonWithTitle_("恢复上次设置")
        alert.runModal()

    def start(self):
        """Register the persisted preset; return whether registration succeeded."""
        if self._active == self._selected:
            return True
        self._remove_hotkeys()
        if self._register_selection(self._selected):
            self._conflict = False
            return True
        self._conflict = True
        return False

    def close(self):
        """Unregister all Carbon hotkeys and release the event handler."""
        self._remove_hotkeys()
        if _carbon:
            _carbon.close()

    def _refresh_menu(self, menu):
        for index in range(menu.numberOfItems()):
            item = menu.itemAtIndex_(index)
            if item.representedObject() is not None:
                item.setState_(1 if item.representedObject() == self._selected else 0)

    def selectPreset_(self, sender):
        selection = sender.representedObject()
        if selection == self._selected and not self._conflict:
            return
        previous = self._selected
        self._remove_hotkeys()
        if self._register_selection(selection):
            self._selected = selection
            self._conflict = False
            self._save_selection(selection)
            return
        self._conflict = not self._register_selection(previous)
        self._show_conflict()

    def menu(self):
        """Return an NSMenu containing preset groups and a disable option."""
        menu = A.NSMenu.alloc().initWithTitle_("字幕快捷键")
        for preset, (title, _modifiers) in PRESETS.items():
            if preset == self._selected and self._conflict:
                title += "（冲突，未启用）"
            item = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title,
                                                                            "selectPreset:", "")
            item.setTarget_(self)
            item.setRepresentedObject_(preset)
            menu.addItem_(item)
        menu.addItem_(A.NSMenuItem.separatorItem())
        off = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("关闭全部快捷键",
                                                                        "selectPreset:", "")
        off.setTarget_(self)
        off.setRepresentedObject_(PRESET_OFF)
        menu.addItem_(off)
        menu.addItem_(A.NSMenuItem.separatorItem())
        for hint in ('S 显隐 · L 锁定 · B 双语', '↑ 放大 · ↓ 缩小'):
            menu.addItemWithTitle_action_keyEquivalent_(hint, None, '').setEnabled_(False)
        self._refresh_menu(menu)
        return menu


def CaptionKeys(callback: Callable[[str], None]):
    """Create a caption shortcut controller with the requested callback."""
    return _CaptionKeys.alloc().initWithCallback_(callback)
