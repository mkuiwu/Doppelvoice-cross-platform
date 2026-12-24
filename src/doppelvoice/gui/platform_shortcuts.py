"""跨平台修饰键状态读取。

Windows 通过 user32.GetAsyncKeyState 读取右 Alt / 右 Ctrl，避免依赖窗口焦点或
额外全局热键包。macOS 保留一个基于 NSEvent.modifierFlags 的纯函数，供 Cocoa
入口复用；本模块本身不导入 AppKit。
"""
from __future__ import annotations

import sys
from typing import Literal

Mode = Literal["translate", "raw"] | None

# Windows virtual-key codes and the high-order GetAsyncKeyState bit.
VK_RCONTROL = 0xA3
VK_RMENU = 0xA5  # right Alt
KEY_DOWN_MASK = 0x8000

# macOS IOKit device-dependent modifier masks (IOLLEvent.h).
MAC_RIGHT_COMMAND_MASK = 0x10
MAC_RIGHT_OPTION_MASK = 0x40


def _get_user32():
    """Load user32 lazily so importing the GUI remains safe on macOS/Linux."""
    if sys.platform != "win32":
        return None
    import ctypes

    return ctypes.WinDLL("user32", use_last_error=True)


def _pressed(user32, virtual_key: int) -> bool:
    return bool(user32.GetAsyncKeyState(virtual_key) & KEY_DOWN_MASK)


def get_mode() -> Mode:
    """Return the current Windows mode from right-side modifier keys.

    ``right Alt`` selects translation. ``right Ctrl + right Alt`` selects local
    raw passthrough. On non-Windows platforms the platform-specific Cocoa loop
    should call :func:`get_mac_mode` instead, so this function returns ``None``.
    """
    user32 = _get_user32()
    if user32 is None:
        return None
    alt = _pressed(user32, VK_RMENU)
    if not alt:
        return None
    return "raw" if _pressed(user32, VK_RCONTROL) else "translate"


def get_mac_mode(modifier_flags: int) -> Mode:
    """Map macOS right Option / right Command modifier flags to a mode."""
    option = bool(modifier_flags & MAC_RIGHT_OPTION_MASK)
    command = bool(modifier_flags & MAC_RIGHT_COMMAND_MASK)
    if not option:
        return None
    return "raw" if command else "translate"


__all__ = [
    "KEY_DOWN_MASK",
    "MAC_RIGHT_COMMAND_MASK",
    "MAC_RIGHT_OPTION_MASK",
    "Mode",
    "VK_RCONTROL",
    "VK_RMENU",
    "get_mac_mode",
    "get_mode",
]
