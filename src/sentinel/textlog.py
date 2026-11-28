"""Turn recorded key events back into the text the intruder typed.

Linux records *physical* keys (evdev codes), so the typed character depends on
the keyboard layout; ``us`` and Turkish Q (``tr``) are built in. macOS/Windows
(pynput) already record the character, which is used as-is.

The result is a list of :class:`Line` — one per Enter or long pause — with the
text after applying Backspace, plus shortcuts shown as ``⟨Ctrl+C⟩``.
"""

from __future__ import annotations

import configparser
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

# physical key name -> (plain, shift, altgr); None = layout default (the name)
_US: dict[str, tuple[str, str, str]] = {
    "1": ("1", "!", ""), "2": ("2", "@", ""), "3": ("3", "#", ""), "4": ("4", "$", ""),
    "5": ("5", "%", ""), "6": ("6", "^", ""), "7": ("7", "&", ""), "8": ("8", "*", ""),
    "9": ("9", "(", ""), "0": ("0", ")", ""), "MINUS": ("-", "_", ""),
    "EQUAL": ("=", "+", ""), "LEFTBRACE": ("[", "{", ""), "RIGHTBRACE": ("]", "}", ""),
    "SEMICOLON": (";", ":", ""), "APOSTROPHE": ("'", '"', ""), "GRAVE": ("`", "~", ""),
    "BACKSLASH": ("\\", "|", ""), "COMMA": (",", "<", ""), "DOT": (".", ">", ""),
    "SLASH": ("/", "?", ""), "102ND": ("<", ">", "|"),
}

_TR: dict[str, tuple[str, str, str]] = {
    "1": ("1", "!", ">"), "2": ("2", "'", "£"), "3": ("3", "^", "#"), "4": ("4", "+", "$"),
    "5": ("5", "%", "½"), "6": ("6", "&", ""), "7": ("7", "/", "{"), "8": ("8", "(", "["),
    "9": ("9", ")", "]"), "0": ("0", "=", "}"), "MINUS": ("*", "?", "\\"),
    "EQUAL": ("-", "_", "|"), "GRAVE": ('"', "é", "<"), "Q": ("q", "Q", "@"),
    "E": ("e", "E", "€"), "I": ("ı", "I", "i"), "LEFTBRACE": ("ğ", "Ğ", "¨"),
    "RIGHTBRACE": ("ü", "Ü", "~"), "SEMICOLON": ("ş", "Ş", "´"),
    "APOSTROPHE": ("i", "İ", ""), "BACKSLASH": (",", ";", "`"), "COMMA": ("ö", "Ö", ""),
    "DOT": ("ç", "Ç", ""), "SLASH": (".", ":", ""), "102ND": ("<", ">", "|"),
}

LAYOUTS = {"us": _US, "tr": _TR}

_KP = {"KP0": "0", "KP1": "1", "KP2": "2", "KP3": "3", "KP4": "4", "KP5": "5",
       "KP6": "6", "KP7": "7", "KP8": "8", "KP9": "9", "KPDOT": ".", "KPPLUS": "+",
       "KPMINUS": "-", "KPASTERISK": "*", "KPSLASH": "/"}

_SHIFT = {"LEFTSHIFT", "RIGHTSHIFT", "shift", "shift_l", "shift_r"}
_CTRL = {"LEFTCTRL", "RIGHTCTRL", "ctrl", "ctrl_l", "ctrl_r"}
_ALT = {"LEFTALT", "alt", "alt_l"}
_ALTGR = {"RIGHTALT", "alt_gr", "alt_r"}
_META = {"LEFTMETA", "RIGHTMETA", "cmd", "cmd_l", "cmd_r", "super"}
_MODS = _SHIFT | _CTRL | _ALT | _ALTGR | _META

_NAMED = {"SPACE": " ", "space": " ", "TAB": "\t", "tab": "\t"}
_ENTER = {"ENTER", "KPENTER", "enter"}
_BACKSPACE = {"BACKSPACE", "backspace"}
_SHOWN = {  # non-text keys worth showing in the transcript
    "ESC": "Esc", "esc": "Esc", "DELETE": "Del", "delete": "Del", "UP": "↑", "up": "↑",
    "DOWN": "↓", "down": "↓", "LEFT": "←", "left": "←", "RIGHT": "→", "right": "→",
    "HOME": "Home", "END": "End", "PAGEUP": "PgUp", "PAGEDOWN": "PgDn",
}

PAUSE_S = 20.0


def _tr_upper(s: str) -> str:
    return s.replace("i", "İ").replace("ı", "I").upper()


def _tr_lower(s: str) -> str:
    return s.replace("İ", "i").replace("I", "ı").lower()


@dataclass
class Line:
    start: float
    end: float
    text: str = ""
    raw_keys: int = 0
    shortcuts: list[str] = field(default_factory=list)


class _Builder:
    def __init__(self, layout: str):
        self.table = LAYOUTS.get(layout, _US)
        self.turkish = layout == "tr"
        self.shift = self.ctrl = self.alt = self.altgr = self.meta = False
        self.caps = False
        self.lines: list[Line] = []
        self.cur: Line | None = None

    def _line(self, ts: float) -> Line:
        if self.cur is None or ts - self.cur.end > PAUSE_S:
            self._close()
            self.cur = Line(start=ts, end=ts)
        self.cur.end = ts
        return self.cur

    def _close(self) -> None:
        if self.cur and (self.cur.text or self.cur.shortcuts):
            self.lines.append(self.cur)
        self.cur = None

    def _char_for(self, name: str, physical: bool) -> str | None:
        if not physical and len(name) == 1:
            return name  # pynput already delivers the final character (incl. shift)
        if name in _NAMED:
            return _NAMED[name]
        if name in _KP:
            return _KP[name]
        if name in self.table:
            plain, shifted, altgr = self.table[name]
            if self.altgr:
                return altgr or None
            ch = shifted if self.shift else plain
            if ch.isalpha() and self.caps:
                ch = (_tr_lower(ch) if ch.isupper() else _tr_upper(ch)) if self.turkish \
                    else ch.swapcase()
            return ch
        if len(name) == 1 and name.isalnum():  # evdev letter
            if name.isdigit():
                return name
            ch = name.lower()
            upper = self.shift != self.caps
            if self.altgr:
                return None
            return (_tr_upper(ch) if self.turkish else ch.upper()) if upper else ch
        return None

    def feed(self, ts: float, name: str, action: str, physical: bool = True) -> None:
        if name in _MODS:
            on = action != "up"
            if name in _SHIFT:
                self.shift = on
            elif name in _CTRL:
                self.ctrl = on
            elif name in _ALTGR:
                self.altgr = on
            elif name in _ALT:
                self.alt = on
            else:
                self.meta = on
            return
        if action == "up":
            return
        if name in ("CAPSLOCK", "caps_lock"):
            self.caps = not self.caps
            return
        line = self._line(ts)
        line.raw_keys += 1
        if self.ctrl or self.alt or self.meta:
            mods = [m for m, on in (("Ctrl", self.ctrl), ("Alt", self.alt),
                                    ("Meta", self.meta), ("Shift", self.shift)) if on]
            key = _SHOWN.get(name, name if len(name) != 1 else name.upper())
            tok = "+".join([*mods, key])
            line.shortcuts.append(tok)
            line.text += f"⟨{tok}⟩"
            return
        if name in _ENTER:
            line.text += "⏎"
            self._close()
            return
        if name in _BACKSPACE:
            if line.text and not line.text.endswith("⟩"):
                line.text = line.text[:-1]
            return
        ch = self._char_for(name, physical)
        if ch is not None:
            line.text += ch
        elif name in _SHOWN:
            line.text += f"⟨{_SHOWN[name]}⟩"


def reconstruct(events, layout: str = "us") -> list[Line]:
    """Rebuild typed text from decrypted events (dicts with ts/kind/data)."""
    b = _Builder(layout)
    for ev in events:
        if ev.get("kind") != "key":
            continue
        d = ev.get("data") or {}
        b.feed(float(ev.get("ts", 0)), str(d.get("name", "")), str(d.get("action", "down")),
               physical="code" in d)
    b._close()
    return b.lines


def detect_layout(home: Path | None = None) -> str:
    """Best guess of the operator's first keyboard layout: 'tr' or 'us'."""
    candidates: list[str] = []
    if home:
        kx = home / ".config" / "kxkbrc"
        cp = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            cp.read(kx)
            candidates.append(cp["Layout"].get("LayoutList", ""))
        except (KeyError, configparser.Error, OSError):
            pass
    try:
        out = subprocess.run(["localectl", "status"], capture_output=True, text=True,
                             timeout=5, check=False).stdout
        for line in out.splitlines():
            if "Layout" in line or "Keymap" in line:
                candidates.append(line.split(":", 1)[-1])
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        for line in Path("/etc/vconsole.conf").read_text().splitlines():
            if line.startswith("KEYMAP="):
                candidates.append(line.split("=", 1)[1])
    except OSError:
        pass
    candidates.append(os.environ.get("LANG", ""))
    for c in candidates:
        first = c.strip().strip('"').split(",")[0].strip().lower()
        if not first:
            continue
        if first.startswith("tr"):
            return "tr"
        if first:
            return "us"
    return "us"
