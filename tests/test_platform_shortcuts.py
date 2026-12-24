"""平台快捷键读取的离线测试，不访问真实键盘或 user32。"""
from types import SimpleNamespace

from doppelvoice.gui import platform_shortcuts as shortcuts


def test_windows_right_alt_and_right_ctrl(monkeypatch):
    pressed = {shortcuts.VK_RMENU: True, shortcuts.VK_RCONTROL: False}

    class FakeUser32:
        def GetAsyncKeyState(self, key):
            return shortcuts.KEY_DOWN_MASK if pressed[key] else 0

    monkeypatch.setattr(shortcuts.sys, "platform", "win32")
    monkeypatch.setattr(shortcuts, "_get_user32", lambda: FakeUser32())
    assert shortcuts.get_mode() == "translate"
    pressed[shortcuts.VK_RCONTROL] = True
    assert shortcuts.get_mode() == "raw"
    pressed[shortcuts.VK_RMENU] = False
    assert shortcuts.get_mode() is None


def test_windows_uses_high_order_key_state_bit(monkeypatch):
    class FakeUser32:
        def GetAsyncKeyState(self, key):
            return 1 if key == shortcuts.VK_RMENU else 0

    monkeypatch.setattr(shortcuts.sys, "platform", "win32")
    monkeypatch.setattr(shortcuts, "_get_user32", lambda: FakeUser32())
    assert shortcuts.get_mode() is None


def test_non_windows_does_not_load_user32(monkeypatch):
    monkeypatch.setattr(shortcuts.sys, "platform", "darwin")
    monkeypatch.setattr(shortcuts, "_get_user32", lambda: None)
    assert shortcuts.get_mode() is None


def test_macos_right_option_and_command_flags():
    assert shortcuts.get_mac_mode(0) is None
    assert shortcuts.get_mac_mode(shortcuts.MAC_RIGHT_OPTION_MASK) == "translate"
    assert shortcuts.get_mac_mode(
        shortcuts.MAC_RIGHT_OPTION_MASK | shortcuts.MAC_RIGHT_COMMAND_MASK
    ) == "raw"
    assert shortcuts.get_mac_mode(shortcuts.MAC_RIGHT_COMMAND_MASK) is None
