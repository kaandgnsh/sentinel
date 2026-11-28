"""Typed-text reconstruction from physical (evdev) and character (pynput) keys."""

from sentinel import textlog


def _keys(seq, physical=True, t0=100.0):
    evs, t = [], t0
    for name, action in seq:
        d = {"name": name, "action": action}
        if physical:
            d["code"] = 1
        evs.append({"ts": t, "kind": "key", "data": d})
        t += 0.1
    return evs


def press(*names):
    out = []
    for n in names:
        out += [(n, "down"), (n, "up")]
    return out


def test_us_shift_and_backspace():
    seq = press("H", "E", "L", "L", "X") + press("BACKSPACE") + press("O")
    seq = [("LEFTSHIFT", "down"), ("H", "down"), ("H", "up"), ("LEFTSHIFT", "up")] + seq[2:]
    lines = textlog.reconstruct(_keys(seq), "us")
    assert lines[0].text == "Hello"


def test_turkish_q_letters():
    # physical I -> ı, APOSTROPHE -> i, SEMICOLON -> ş, LEFTBRACE -> ğ, COMMA -> ö
    seq = press("SEMICOLON", "I", "LEFTBRACE", "APOSTROPHE", "COMMA")
    assert textlog.reconstruct(_keys(seq), "tr")[0].text == "şığiö"


def test_turkish_shift_i_dotted():
    seq = [("LEFTSHIFT", "down"), ("APOSTROPHE", "down"), ("APOSTROPHE", "up"),
           ("LEFTSHIFT", "up")]
    assert textlog.reconstruct(_keys(seq), "tr")[0].text == "İ"


def test_altgr_and_enter_splits_lines():
    seq = [("RIGHTALT", "down"), ("Q", "down"), ("Q", "up"), ("RIGHTALT", "up")]
    seq += press("ENTER") + press("A")
    lines = textlog.reconstruct(_keys(seq), "tr")
    assert lines[0].text == "@⏎" and lines[1].text == "a"


def test_shortcut_is_shown_not_typed():
    seq = [("LEFTCTRL", "down"), ("C", "down"), ("C", "up"), ("LEFTCTRL", "up")]
    line = textlog.reconstruct(_keys(seq), "us")[0]
    assert line.text == "⟨Ctrl+C⟩" and line.shortcuts == ["Ctrl+C"]


def test_pause_starts_new_line():
    evs = _keys(press("A")) + _keys(press("B"), t0=500.0)
    assert [ln.text for ln in textlog.reconstruct(evs, "us")] == ["a", "b"]


def test_pynput_characters_pass_through():
    seq = press("ş", "A", "!") + press("space")
    assert textlog.reconstruct(_keys(seq, physical=False))[0].text == "şA! "


def test_caps_lock_turkish():
    seq = press("CAPSLOCK", "I", "APOSTROPHE")
    assert textlog.reconstruct(_keys(seq), "tr")[0].text == "Iİ"
