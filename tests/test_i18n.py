from sentinel import i18n


def teardown_function():
    i18n.set_language("en")


def test_normalize():
    assert i18n.normalize("tr") == "tr"
    assert i18n.normalize("Türkçe") == "tr"
    assert i18n.normalize("EN") == "en"
    assert i18n.normalize("english") == "en"
    assert i18n.normalize("de") is None
    assert i18n.normalize(None) is None


def test_resolve_prefers_env(monkeypatch):
    monkeypatch.setenv("SENTINEL_LANG", "tr")
    assert i18n.resolve("en") == "tr"


def test_resolve_falls_back_to_config(monkeypatch):
    monkeypatch.delenv("SENTINEL_LANG", raising=False)
    assert i18n.resolve("tr") == "tr"
    assert i18n.resolve(None) == "en"


def test_translation_switches():
    i18n.set_language("tr")
    assert i18n.t("status.not_armed") == "sentinel: devrede değil"
    i18n.set_language("en")
    assert i18n.t("status.not_armed") == "sentinel: not armed"


def test_formatting_and_fallback():
    i18n.set_language("tr")
    assert "açık" in i18n.t("setup.line_webcam", v=i18n.t("val.on"))
    # Unknown key degrades to the key itself.
    assert i18n.t("no.such.key") == "no.such.key"
