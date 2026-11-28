"""Shared pynput-based input capture for macOS and Windows.

Linux does not use this (it reads evdev directly). pynput is imported lazily so
the package imports fine on machines without it installed.
"""

from __future__ import annotations

from .base import EmitFn, Handle


class PynputCapture(Handle):
    def __init__(self, emit: EmitFn):
        from pynput import keyboard, mouse  # lazy: optional dependency

        self._emit = emit
        self._last_pos: tuple[int, int] | None = None

        self._kb = keyboard.Listener(on_press=self._on_press,
                                     on_release=self._on_release)
        self._mouse = mouse.Listener(on_move=self._on_move,
                                     on_click=self._on_click,
                                     on_scroll=self._on_scroll)
        self._kb.start()
        self._mouse.start()

    def _key_name(self, key) -> str:
        char = getattr(key, "char", None)
        if char is not None and char.isprintable():
            return char
        # With Ctrl held pynput reports a control character ('\x0b' for Ctrl+K);
        # canonical() strips modifiers so hotkeys and shortcuts still match.
        try:
            canon = self._kb.canonical(key)
            c = getattr(canon, "char", None)
            if c and c.isprintable():
                return c
        except Exception:
            pass
        vk = getattr(key, "vk", None)
        if isinstance(vk, int) and (0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39):
            return chr(vk)  # Windows virtual-key codes for A-Z / 0-9 are ASCII
        name = getattr(key, "name", None)
        return name if name else str(key)

    def _on_press(self, key):
        self._emit("key", {"name": self._key_name(key), "action": "down"})

    def _on_release(self, key):
        self._emit("key", {"name": self._key_name(key), "action": "up"})

    def _on_move(self, x, y):
        if self._last_pos is None:
            self._last_pos = (x, y)
            return
        dx, dy = x - self._last_pos[0], y - self._last_pos[1]
        self._last_pos = (x, y)
        self._emit("move", {"dx": dx, "dy": dy})

    def _on_click(self, x, y, button, pressed):
        self._emit("button", {"name": str(button),
                              "action": "down" if pressed else "up"})

    def _on_scroll(self, x, y, dx, dy):
        self._emit("wheel", {"delta": dy or dx})

    def stop(self) -> None:
        try:
            self._kb.stop()
        finally:
            self._mouse.stop()
