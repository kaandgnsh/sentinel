from sentinel import keymap


def test_known_keys():
    assert keymap.key_name(30) == "A"
    assert keymap.key_name(28) == "ENTER"
    assert keymap.key_name(57) == "SPACE"


def test_unknown_key_degrades():
    assert keymap.key_name(9999) == "KEY_9999"


def test_buttons():
    assert keymap.button_name(0x110) == "BTN_LEFT"
    assert keymap.button_name(0x111) == "BTN_RIGHT"
    assert keymap.button_name(0x999) == "BTN_2457"


def test_is_button():
    assert keymap.is_button(0x110)
    assert keymap.is_button(0x117)
    assert not keymap.is_button(0x118)
    assert not keymap.is_button(30)


def test_canonical_cross_backend():
    # evdev names and pynput names collapse to the same canonical token
    assert keymap.canonical("LEFTCTRL") == keymap.canonical("ctrl_l") == "CTRL"
    assert keymap.canonical("RIGHTALT") == keymap.canonical("alt_gr") == "ALT"
    assert keymap.canonical("leftshift") == keymap.canonical("shift") == "SHIFT"
    assert keymap.canonical("LEFTMETA") == keymap.canonical("cmd") == "META"
    assert keymap.canonical("K") == keymap.canonical("k") == "K"
    assert keymap.canonical("F1") == "F1"
    assert keymap.canonical("key_space") == "SPACE"
