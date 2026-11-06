"""Linux evdev keycode -> readable name.

These are *physical* key codes from ``linux/input-event-codes.h`` (not the typed
character, which depends on the active layout). Unknown codes degrade to
``KEY_<n>`` / ``BTN_<n>`` so a log is never lossy.
"""

from __future__ import annotations

# Keyboard keys (EV_KEY). Covers the standard set; extend as needed.
KEY_NAMES: dict[int, str] = {
    1: "ESC", 2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8",
    10: "9", 11: "0", 12: "MINUS", 13: "EQUAL", 14: "BACKSPACE", 15: "TAB",
    16: "Q", 17: "W", 18: "E", 19: "R", 20: "T", 21: "Y", 22: "U", 23: "I",
    24: "O", 25: "P", 26: "LEFTBRACE", 27: "RIGHTBRACE", 28: "ENTER",
    29: "LEFTCTRL", 30: "A", 31: "S", 32: "D", 33: "F", 34: "G", 35: "H",
    36: "J", 37: "K", 38: "L", 39: "SEMICOLON", 40: "APOSTROPHE", 41: "GRAVE",
    42: "LEFTSHIFT", 43: "BACKSLASH", 44: "Z", 45: "X", 46: "C", 47: "V",
    48: "B", 49: "N", 50: "M", 51: "COMMA", 52: "DOT", 53: "SLASH",
    54: "RIGHTSHIFT", 55: "KPASTERISK", 56: "LEFTALT", 57: "SPACE",
    58: "CAPSLOCK", 59: "F1", 60: "F2", 61: "F3", 62: "F4", 63: "F5", 64: "F6",
    65: "F7", 66: "F8", 67: "F9", 68: "F10", 69: "NUMLOCK", 70: "SCROLLLOCK",
    71: "KP7", 72: "KP8", 73: "KP9", 74: "KPMINUS", 75: "KP4", 76: "KP5",
    77: "KP6", 78: "KPPLUS", 79: "KP1", 80: "KP2", 81: "KP3", 82: "KP0",
    83: "KPDOT", 87: "F11", 88: "F12", 96: "KPENTER", 97: "RIGHTCTRL",
    98: "KPSLASH", 100: "RIGHTALT", 102: "HOME", 103: "UP", 104: "PAGEUP",
    105: "LEFT", 106: "RIGHT", 107: "END", 108: "DOWN", 109: "PAGEDOWN",
    110: "INSERT", 111: "DELETE", 113: "MUTE", 114: "VOLUMEDOWN",
    115: "VOLUMEUP", 116: "POWER", 125: "LEFTMETA", 126: "RIGHTMETA",
    127: "COMPOSE",
}

# Mouse buttons (EV_KEY, 0x110+).
BTN_NAMES: dict[int, str] = {
    0x110: "BTN_LEFT", 0x111: "BTN_RIGHT", 0x112: "BTN_MIDDLE",
    0x113: "BTN_SIDE", 0x114: "BTN_EXTRA", 0x115: "BTN_FORWARD",
    0x116: "BTN_BACK", 0x117: "BTN_TASK",
}


def key_name(code: int) -> str:
    if code in KEY_NAMES:
        return KEY_NAMES[code]
    return f"KEY_{code}"


def button_name(code: int) -> str:
    if code in BTN_NAMES:
        return BTN_NAMES[code]
    return f"BTN_{code}"


def is_button(code: int) -> bool:
    return 0x110 <= code <= 0x117


# Canonical, backend- and side-agnostic key names, so a hotkey combo works the
# same whether events come from evdev (Linux: LEFTCTRL, K) or pynput
# (macOS/Windows: ctrl_l, 'k'). Modifiers collapse left/right into one token.
_CANON = {
    "leftctrl": "CTRL", "rightctrl": "CTRL", "ctrl_l": "CTRL", "ctrl_r": "CTRL",
    "ctrl": "CTRL", "control": "CTRL",
    "leftalt": "ALT", "rightalt": "ALT", "alt_l": "ALT", "alt_r": "ALT",
    "alt_gr": "ALT", "altgr": "ALT", "alt": "ALT",
    "leftshift": "SHIFT", "rightshift": "SHIFT", "shift_l": "SHIFT",
    "shift_r": "SHIFT", "shift": "SHIFT",
    "leftmeta": "META", "rightmeta": "META", "cmd": "META", "cmd_l": "META",
    "cmd_r": "META", "super": "META", "super_l": "META", "super_r": "META",
    "meta": "META", "win": "META",
}


def canonical(name: str) -> str:
    """Normalize a key name from any backend to a canonical token."""
    k = str(name).strip().lower()
    if k in _CANON:
        return _CANON[k]
    if k.startswith("key_"):
        k = k[4:]
    return k.upper()
