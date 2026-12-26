"""Offline tests for the Carbon caption shortcut controller."""
from __future__ import annotations

import sys

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS-only")


class FakeDefaults:
    def __init__(self):
        self.values = {}

    def stringForKey_(self, key):
        return self.values.get(key)

    def setObject_forKey_(self, value, key):
        self.values[key] = value


class FakeCarbon:
    def __init__(self, fail=False):
        self.fail = fail
        self.callback = None
        self.refs = []

    def install(self, callback):
        self.callback = callback

    def register(self, key_code, modifiers, identifier):
        if self.fail and identifier == 2:
            return 1, None
        ref = (key_code, modifiers, identifier)
        self.refs.append(ref)
        return 0, ref

    def unregister(self, ref):
        if ref in self.refs:
            self.refs.remove(ref)

    def close(self):
        self.callback = None


def make_controller(monkeypatch, *, fail=False):
    import doppelvoice.gui.mac_caption_keys as keys

    defaults = FakeDefaults()
    carbon = FakeCarbon(fail=fail)
    monkeypatch.setattr(keys.F, "NSUserDefaults", type("Defaults", (), {
        "alloc": classmethod(lambda cls: cls()),
        "initWithSuiteName_": lambda self, suite: defaults,
    }))
    monkeypatch.setattr(keys, "_carbon", carbon)
    controller = keys.CaptionKeys(lambda command: None)
    return keys, controller, defaults, carbon


def test_default_is_control_shift_command_and_callback_names(monkeypatch):
    keys, controller, defaults, carbon = make_controller(monkeypatch)
    assert controller._selected == "control-shift-command"
    assert keys.DEFAULT_MODIFIERS == keys.CONTROL | keys.SHIFT | keys.CMD
    assert not (keys.DEFAULT_MODIFIERS & (1 << 11))  # no Option modifier
    assert controller.start() is True
    assert [ref[2] for ref in carbon.refs] == [1, 2, 3, 4, 5]
    received = []
    controller.callback = received.append
    carbon.callback(3)
    assert received == ["bilingual"]
    controller.close()


def test_menu_selection_persists_in_private_suite_and_off_unregisters(monkeypatch):
    keys, controller, defaults, carbon = make_controller(monkeypatch)
    menu = controller.menu()
    assert controller.menu() is not menu
    assert menu.numberOfItems() == 8  # presets, off, separators and hints
    off = menu.itemAtIndex_(4)
    controller.performSelector_withObject_("selectPreset:", off)
    assert controller._selected == keys.PRESET_OFF
    assert defaults.values[keys.PREFERENCE_KEY] == keys.PRESET_OFF
    assert carbon.refs == []
    controller.close()


def test_conflict_restores_previous_selection(monkeypatch):
    keys, controller, defaults, carbon = make_controller(monkeypatch, fail=True)
    controller._show_conflict = lambda: pytest.fail("startup conflict must not open a modal alert")
    assert controller.start() is False
    assert controller._selected == "control-shift-command"
    assert "冲突" in controller.menu().itemAtIndex_(0).title()
    assert carbon.refs == []
    carbon.fail = False
    controller.selectPreset_(controller.menu().itemAtIndex_(0))
    assert len(carbon.refs) == 5 and not controller._conflict
    controller.close()
