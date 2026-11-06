"""Tiny message catalog for English/Turkish output.

Resolution order for the active language:
    SENTINEL_LANG env  >  configured language  >  "en"

Use ``t(key, **kwargs)`` to fetch a localized, formatted string. Missing keys
or languages fall back to English, then to the raw key, so output is never
blank.
"""

from __future__ import annotations

import os

DEFAULT = "en"
SUPPORTED = ("en", "tr")

_lang = DEFAULT

MESSAGES: dict[str, dict[str, str]] = {
    # generic values
    "val.on": {"en": "on", "tr": "açık"},
    "val.off": {"en": "off", "tr": "kapalı"},
    "val.yes": {"en": "yes", "tr": "evet"},
    "val.no": {"en": "no", "tr": "hayır"},
    "val.none": {"en": "(none)", "tr": "(yok)"},

    # passphrase prompts
    "pass.prompt": {"en": "Disarm passphrase: ", "tr": "Kapatma parolası: "},
    "pass.confirm": {"en": "Confirm passphrase: ", "tr": "Parolayı doğrula: "},
    "pass.mismatch": {"en": "Passphrases did not match.",
                      "tr": "Parolalar eşleşmedi."},
    "pass.empty": {"en": "Passphrase must not be empty.",
                   "tr": "Parola boş olamaz."},

    # elevation
    "err.needs_elevation_arm": {
        "en": "Arming needs elevation. {hint}",
        "tr": "Devreye almak yönetici hakkı ister. {hint}"},
    "err.needs_elevation_disarm": {
        "en": "Disarming needs elevation. {hint}",
        "tr": "Kapatmak yönetici hakkı ister. {hint}"},
    "err.needs_elevation_report": {
        "en": "Reading evidence needs elevation. {hint}",
        "tr": "Kayıtları okumak yönetici hakkı ister. {hint}"},
    "hint.posix": {
        "en": "Re-run with elevated rights, e.g. `sudo sentinel ...`.",
        "tr": "Yönetici haklarıyla tekrar çalıştır, örn. `sudo sentinel ...`."},
    "hint.win": {
        "en": "Run this command from an Administrator PowerShell/Command Prompt.",
        "tr": "Bu komutu Yönetici PowerShell/Komut İstemi'nden çalıştır."},

    # setup
    "setup.header": {
        "en": "sentinel setup — configure guard mode for THIS (your own) computer.\n",
        "tr": "sentinel kurulumu — BU (kendi) bilgisayarın için nöbet modunu ayarla.\n"},
    "setup.ask_domains": {
        "en": "Private domains to log out on arm (comma-separated, blank=none): ",
        "tr": "Devrede çıkış yapılacak özel alan adları (virgülle, boş=yok): "},
    "setup.saved": {"en": "\nSaved config to {path}",
                    "tr": "\nAyarlar kaydedildi: {path}"},
    "setup.line_domains": {"en": "  private domains : {v}",
                           "tr": "  özel alan adları : {v}"},
    "setup.line_webcam": {"en": "  webcam          : {v}",
                          "tr": "  webcam           : {v}"},
    "setup.line_secrets": {"en": "  lock secrets    : {v}",
                           "tr": "  kasa kilidi      : {v}"},
    "setup.line_screen": {"en": "  lock screen     : {v}",
                          "tr": "  ekran kilidi     : {v}"},
    "setup.line_lang": {"en": "  language        : {v}",
                        "tr": "  dil              : {v}"},
    "setup.line_mode": {"en": "  unlock mode     : {v}",
                        "tr": "  kilit modu       : {v}"},
    "mode.auto": {"en": "hands-free (admin only)",
                  "tr": "otomatik (sadece yönetici)"},
    "mode.manual": {"en": "passphrase required", "tr": "parola gerekli"},
    "setup.auto_note": {
        "en": "\nHands-free: run `sudo sentinel` to arm, `sudo sentinel --off` to disarm.",
        "tr": "\nOtomatik: devreye almak için `sudo sentinel`, kapatmak için "
              "`sudo sentinel --off`."},
    "setup.arm_hint": {
        "en": "\nArm with:  sudo sentinel on     (Windows: run as Administrator)",
        "tr": "\nDevreye al:  sudo sentinel on   (Windows: Yönetici olarak çalıştır)"},

    # on
    "on.not_configured": {
        "en": "Not configured yet. Run `sentinel setup` first.",
        "tr": "Henüz ayarlanmadı. Önce `sentinel setup` çalıştır."},
    "on.could_not": {"en": "Could not arm: {e}", "tr": "Devreye alınamadı: {e}"},
    "on.armed": {"en": "sentinel ARMED.", "tr": "sentinel DEVREDE."},
    "on.session": {"en": "  session        : {v}", "tr": "  oturum         : {v}"},
    "on.stashed": {"en": "  hidden sessions: {c} cookies, {d} data stores",
                   "tr": "  gizlenen oturum: {c} çerez, {d} veri deposu"},
    "on.secrets": {"en": "  secrets locked : {v}", "tr": "  kasa kilitlendi: {v}"},
    "on.screen": {"en": "  screen locked  : {v}", "tr": "  ekran kilitlendi: {v}"},
    "on.disarm_hint": {"en": "\nDisarm with:  sudo sentinel off",
                       "tr": "\nKapatmak için:  sudo sentinel off"},

    # off
    "off.could_not": {"en": "Could not disarm: {e}", "tr": "Kapatılamadı: {e}"},
    "off.disarmed": {"en": "sentinel DISARMED. Recorded session: {v}",
                     "tr": "sentinel KAPANDI. Kayıtlı oturum: {v}"},
    "off.review_hint": {"en": "Review with:  sudo sentinel report",
                        "tr": "İncelemek için:  sudo sentinel report"},

    # status
    "status.armed": {"en": "sentinel: ARMED", "tr": "sentinel: DEVREDE"},
    "status.session": {"en": "  session   : {v}", "tr": "  oturum    : {v}"},
    "status.since": {"en": "  since     : {v}", "tr": "  başlangıç : {v}"},
    "status.pid": {"en": "  daemon pid: {v}", "tr": "  servis pid: {v}"},
    "status.platform": {"en": "  platform  : {v}", "tr": "  platform  : {v}"},
    "status.not_armed": {"en": "sentinel: not armed", "tr": "sentinel: devrede değil"},

    # report
    "report.could_not": {"en": "Could not read report: {e}",
                         "tr": "Rapor okunamadı: {e}"},
    "report.session": {"en": "Session {v}", "tr": "Oturum {v}"},
    "report.started": {"en": "  started : {v}", "tr": "  başladı : {v}"},
    "report.stopped": {"en": "  stopped : {v}", "tr": "  bitti   : {v}"},
    "report.events": {"en": "  events  :", "tr": "  olaylar :"},
    "report.snapshots": {"en": "  webcam snapshots decrypted to: {v}",
                         "tr": "  webcam fotoğrafları çözülüp buraya yazıldı: {v}"},

    # setup wizard prompts
    "wiz.lang": {"en": "Language [en/tr] [{d}]: ", "tr": "Dil [en/tr] [{d}]: "},
    "wiz.webcam": {"en": "Take webcam snapshots of whoever uses the machine? [Y/n]: ",
                   "tr": "Makineyi kullananın webcam fotoğrafını çek? [E/h]: "},
    "wiz.hotkey": {"en": "Enable a secret disarm hotkey? [y/N]: ",
                   "tr": "Gizli kapatma kısayolu olsun mu? [e/H]: "},
    "wiz.hotkey_combo": {
        "en": "Hotkey keys joined by '+' [{d}]: ",
        "tr": "Kısayol tuşları '+' ile [{d}]: "},
    "wiz.hotkey_mode": {
        "en": "Hotkey mode — (d)irect disarm or (p)assword prompt? [{d}]: ",
        "tr": "Kısayol modu — (d) direkt kapat / (p) parola sor? [{d}]: "},
    "wiz.lock": {"en": "Lock the screen when armed (not decoy mode)? [y/N]: ",
                 "tr": "Devredeyken ekranı kilitle (tuzak modu değil)? [e/H]: "},
    "wiz.manual": {
        "en": "Require a typed passphrase instead of hands-free? [y/N]: ",
        "tr": "Otomatik yerine elle parola iste? [e/H]: "},
    "wiz.combo_hint": {
        "en": "   (key names like LEFTCTRL, LEFTALT, LEFTSHIFT, RIGHTCTRL, A..Z, F1..F12)",
        "tr": "   (tuş adları: LEFTCTRL, LEFTALT, LEFTSHIFT, RIGHTCTRL, A..Z, F1..F12)"},
    "setup.line_hotkey": {"en": "  disarm hotkey   : {v}",
                          "tr": "  kapatma kısayolu : {v}"},

    # argparse help
    "help.desc": {
        "en": "Guard mode for your own computer. Arm it when you step away.",
        "tr": "Kendi bilgisayarın için nöbet modu. Masadan kalkarken devreye al."},
    "help.epilog": {
        "en": "Shortcuts: `sentinel` alone arms; `sentinel --off` disarms "
              "(both need elevation, e.g. `sudo sentinel`).",
        "tr": "Kısayol: tek başına `sentinel` devreye alır; `sentinel --off` "
              "kapatır (ikisi de yönetici ister, örn. `sudo sentinel`)."},
    "help.setup": {"en": "set passphrase and options",
                   "tr": "parola ve seçenekleri ayarla"},
    "help.on": {"en": "arm (needs elevation)",
                "tr": "devreye al (yönetici gerekir)"},
    "help.off": {"en": "disarm (needs elevation + passphrase)",
                 "tr": "kapat (yönetici + parola gerekir)"},
    "help.status": {"en": "show armed state", "tr": "devrede mi göster"},
    "help.report": {"en": "decrypt and summarize a session",
                    "tr": "bir oturumu çöz ve özetle"},
    "help.lang": {"en": "interface language", "tr": "arayüz dili"},
}


_ALIASES = {
    "tr": {"tr", "tur", "turkish", "türkçe", "turkce", "türkce"},
    "en": {"en", "eng", "english", "ingilizce", "İngilizce".lower()},
}


def normalize(lang: str | None) -> str | None:
    if not lang:
        return None
    lang = lang.strip().lower()
    for code, names in _ALIASES.items():
        if lang in names:
            return code
    if lang.startswith("tr"):
        return "tr"
    if lang.startswith("en"):
        return "en"
    return lang if lang in SUPPORTED else None


def resolve(config_lang: str | None) -> str:
    """Pick the active language from env, then config, then default."""
    return (normalize(os.environ.get("SENTINEL_LANG"))
            or normalize(config_lang)
            or DEFAULT)


def set_language(lang: str | None) -> None:
    global _lang
    _lang = normalize(lang) or DEFAULT


def get_language() -> str:
    return _lang


def t(key: str, **kwargs) -> str:
    entry = MESSAGES.get(key, {})
    template = entry.get(_lang) or entry.get(DEFAULT) or key
    try:
        return template.format(**kwargs) if kwargs else template
    except (KeyError, IndexError):
        return template
