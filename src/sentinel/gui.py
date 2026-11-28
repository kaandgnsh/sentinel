"""sentinel tray app and window (PySide6).

Looks and behaves like a native KDE app (Dolphin is the reference): no own
theme or colours — the system style and palette draw everything, so it follows
the desktop's light/dark scheme and accent colour live. Layout: one toolbar
(location bar on the left, actions on the right, hamburger menu), a Places-like
sidebar, the page, a status bar.

The app runs as the normal user. It reads the world-readable status/settings
mirrors and runs privileged actions through the CLI with pkexec (Linux), an
administrator prompt (macOS) or UAC (Windows).

SENTINEL_GUI_SAMPLE=1 shows sample data without a backend (for screenshots).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QFileSystemWatcher, QProcess, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import __version__, i18n, paths
from . import config as config_mod

SAMPLE = os.environ.get("SENTINEL_GUI_SAMPLE") == "1"

S = {
    "tr": {
        "app": "sentinel", "status": "Durum", "sessions": "Oturumlar", "auto": "Otomatik",
        "settings": "Ayarlar", "places": "Sayfalar",
        "arm": "Devreye al", "disarm": "Kapat", "open_report": "Raporu aç",
        "show": "Pencereyi göster", "quit": "Çık", "about": "Hakkında",
        "armed": "Devrede", "not_armed": "Devrede değil",
        "stale": "Devrede, ama kayıt servisi çalışmıyor",
        "armed_sub": "Bilgisayarı kullanan kaydediliyor. Özel siteler çıkış yapılmış "
                     "görünüyor.",
        "not_armed_sub": "Masadan kalkarken devreye al: özel siteler çıkış yapılmış "
                         "görünür, kullanan kişi şifreli olarak kaydedilir.",
        "since": "Başlangıç:", "by": "Devreye alan:", "session": "Oturum:",
        "last": "Son oturum", "no_sessions": "Henüz kayıtlı oturum yok.",
        "keys": "tuş", "photos": "webcam", "screens": "ekran", "programs": "program",
        "usb": "USB", "auth": "yanlış parola",
        "nobody": "Bu oturumda kimse bilgisayarı kullanmadı.",
        "somebody": "Bu oturumda biri bilgisayarı kullandı.",
        "col_session": "Oturum", "col_start": "Başladı", "col_dur": "Süre",
        "col_by": "Devreye alan", "col_act": "Etkinlik", "delete": "Sil",
        "delete_q": "{v} oturumu ve bütün kayıtları silinsin mi? Geri alınamaz.",
        "idle": "Boşta kalınca devreye al", "idle_min": "Bekleme:", "min": " dk",
        "inhibit": "Video oynarken (boşta kalma engelliyken) bekle",
        "sleep": "Kapak kapanınca / uykuya geçerken devreye al",
        "bt": "Telefonum uzaklaşınca devreye al", "bt_mac": "Telefon:",
        "bt_pick": "Eşleşmiş aygıtlar", "bt_away": "Uzakta kalma:", "sec": " sn",
        "bt_disarm": "Telefon geri gelince kapat",
        "bt_disarm_warn": "Bluetooth adresi taklit edilebilir; bunu yalnız riski "
                          "kabul ediyorsan aç.",
        "bt_linux": "Bluetooth yalnız Linux'ta destekleniyor.",
        "reboot": "Devredeyken yeniden başlatılırsa kaydı sürdür",
        "service": "Nöbet servisi:", "svc_on": "kurulu, çalışıyor",
        "svc_off": "kurulu değil — otomatik devreye alma çalışmaz",
        "svc_install": "Servisi kur",
        "auto_note": "Otomatik devreye alma yalnız boşta kalma süresini izler; devrede "
                     "değilken yazılanlara bakılmaz.",
        "save": "Kaydet", "saved": "Ayarlar kaydedildi.",
        "sites": "Özel siteler", "sites_hint": "Her satıra bir alan adı. Devredeyken bu "
                                               "siteler çıkış yapılmış görünür; kapatınca "
                                               "oturumların geri gelir.",
        "record": "Kayıt", "rec_keys": "Klavye", "rec_mouse": "Fare",
        "rec_procs": "Açılan programlar", "rec_dev": "USB aygıtları",
        "rec_win": "Etkin pencere başlıkları",
        "cam": "Webcam", "cam_on": "Webcam fotoğrafı çek", "cam_act": "İlk etkinlikte",
        "cam_fail": "Yanlış parolada", "cam_every": "Ayrıca her:",
        "scr": "Ekran görüntüsü", "scr_on": "Ekran görüntüsü al",
        "scr_every": "Kullanılırken her:",
        "hotkey": "Gizli kapatma kısayolu", "hk_on": "Kısayolla kapat",
        "hk_combo": "Tuşlar:", "hk_direct": "Doğrudan", "hk_pass": "Parola sor",
        "behaviour": "Davranış", "lock_screen": "Ekranı da kilitle (tuzak modu kapanır)",
        "lock_secrets": "Parola kasasını kilitle", "quit_browsers":
            "Tarayıcıları kapat (oturumları gizlemek için gerekli)",
        "cover": "Terminalden kapatınca ekranı temizle",
        "lang": "Dil:", "layout": "Klavye düzeni:", "keep": "Oturumları sakla:",
        "keep_forever": "süresiz", "days": " gün",
        "mode": "Kapatma:", "mode_auto": "Yönetici hakkı yeter (otomatik parola)",
        "mode_manual": "Yönetici hakkı + parola",
        "mode_hint": "Değiştirmek için: sentinel setup --manual / --auto",
        "pass_q": "Kapatma parolası:", "working": "Çalışıyor…",
        "failed": "İşlem başarısız", "cancelled": "Vazgeçildi",
        "armed_msg": "sentinel devrede", "disarmed_msg": "sentinel kapandı",
        "none_act": "Etkinlik yok",
        "r.manual": "sen", "r.gui": "sen (tepsi)", "r.idle": "boşta kalma",
        "r.sleep": "uyku / kapak", "r.bluetooth": "telefon uzaklaştı",
        "r.reboot": "yeniden başlatma",
        "sum_on": "Korunuyor", "sum_off": "Korunmuyor", "sum_auto": "otomatik: {v}",
        "n_sessions": "{n} oturum", "about_text":
            "sentinel {v}\nKendi bilgisayarın için nöbet modu.\nMIT lisansı.",
    },
    "en": {
        "app": "sentinel", "status": "Status", "sessions": "Sessions", "auto": "Automatic",
        "settings": "Settings", "places": "Pages",
        "arm": "Arm", "disarm": "Disarm", "open_report": "Open report",
        "show": "Show window", "quit": "Quit", "about": "About",
        "armed": "Armed", "not_armed": "Not armed",
        "stale": "Armed, but the recorder is not running",
        "armed_sub": "Whoever uses this computer is being recorded. Private sites look "
                     "logged out.",
        "not_armed_sub": "Arm it when you step away: private sites look logged out and "
                         "whoever uses the computer is recorded, encrypted.",
        "since": "Since:", "by": "Armed by:", "session": "Session:",
        "last": "Last session", "no_sessions": "No recorded sessions yet.",
        "keys": "keys", "photos": "webcam", "screens": "screen", "programs": "programs",
        "usb": "USB", "auth": "wrong passwords",
        "nobody": "Nobody used the computer during this session.",
        "somebody": "Someone used the computer during this session.",
        "col_session": "Session", "col_start": "Started", "col_dur": "Duration",
        "col_by": "Armed by", "col_act": "Activity", "delete": "Delete",
        "delete_q": "Delete session {v} and all its evidence? This cannot be undone.",
        "idle": "Arm when idle", "idle_min": "After:", "min": " min",
        "inhibit": "Wait while a video plays (idle inhibited)",
        "sleep": "Arm when the lid closes / before sleep",
        "bt": "Arm when my phone leaves", "bt_mac": "Phone:",
        "bt_pick": "Paired devices", "bt_away": "Away for:", "sec": " s",
        "bt_disarm": "Disarm when the phone comes back",
        "bt_disarm_warn": "Bluetooth addresses can be spoofed; only enable this if you "
                          "accept that risk.",
        "bt_linux": "Bluetooth is supported on Linux only.",
        "reboot": "Resume recording after a restart while armed",
        "service": "Guard service:", "svc_on": "installed, running",
        "svc_off": "not installed — automatic arming won't work",
        "svc_install": "Install service",
        "auto_note": "Automatic arming only watches how long you've been idle; nothing "
                     "you type is looked at while not armed.",
        "save": "Save", "saved": "Settings saved.",
        "sites": "Private sites", "sites_hint": "One domain per line. While armed these "
                                                "sites look logged out; disarming brings "
                                                "your sessions back.",
        "record": "Recording", "rec_keys": "Keyboard", "rec_mouse": "Mouse",
        "rec_procs": "Programs started", "rec_dev": "USB devices",
        "rec_win": "Active window titles",
        "cam": "Webcam", "cam_on": "Take webcam photos", "cam_act": "On first activity",
        "cam_fail": "On a wrong password", "cam_every": "Also every:",
        "scr": "Screenshots", "scr_on": "Take screenshots", "scr_every": "While in use, every:",
        "hotkey": "Secret disarm hotkey", "hk_on": "Disarm with a hotkey",
        "hk_combo": "Keys:", "hk_direct": "Direct", "hk_pass": "Ask passphrase",
        "behaviour": "Behaviour", "lock_screen": "Also lock the screen (no decoy)",
        "lock_secrets": "Lock the password store", "quit_browsers":
            "Close browsers (needed to hide sessions)",
        "cover": "Clear the terminal after disarming from it",
        "lang": "Language:", "layout": "Keyboard layout:", "keep": "Keep sessions:",
        "keep_forever": "forever", "days": " days",
        "mode": "Disarm needs:", "mode_auto": "Admin rights (stored passphrase)",
        "mode_manual": "Admin rights + passphrase",
        "mode_hint": "To change: sentinel setup --manual / --auto",
        "pass_q": "Disarm passphrase:", "working": "Working…",
        "failed": "Failed", "cancelled": "Cancelled",
        "armed_msg": "sentinel armed", "disarmed_msg": "sentinel disarmed",
        "none_act": "No activity",
        "r.manual": "you", "r.gui": "you (tray)", "r.idle": "idle timer",
        "r.sleep": "sleep / lid", "r.bluetooth": "phone out of range",
        "r.reboot": "restart",
        "sum_on": "Protected", "sum_off": "Not protected", "sum_auto": "auto: {v}",
        "n_sessions": "{n} sessions", "about_text":
            "sentinel {v}\nGuard mode for your own computer.\nMIT licence.",
    },
}

_lang = "en"


def tr(key: str, **kw) -> str:
    s = S.get(_lang, S["en"]).get(key) or S["en"].get(key, key)
    return s.format(**kw) if kw else s


# ------------------------------------------------------------------ palette helpers

def _lum(c: QColor) -> float:
    def f(v):
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = c.getRgbF()[:3]
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contrast(a: QColor, b: QColor) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable(c: QColor, *bgs: QColor, need: float = 4.5) -> QColor:
    """Same hue, nudged until it reads on every background."""
    toward = QColor("white") if _lum(bgs[0]) < 0.4 else QColor("black")
    out, t = QColor(c), 0.0
    while t < 1 and any(contrast(out, bg) < need for bg in bgs):
        t += 0.04
        out = QColor.fromRgbF(*(x + (y - x) * t
                                for x, y in zip(c.getRgbF()[:3], toward.getRgbF()[:3],
                                                strict=True)))
    return out


def fit_palette() -> None:
    app = QApplication.instance()
    pal = app.palette()
    changed = False
    for grp in (QPalette.Active, QPalette.Inactive):
        ph = pal.color(grp, QPalette.PlaceholderText)
        fit = readable(ph, pal.color(grp, QPalette.Window), pal.color(grp, QPalette.Base))
        if fit.rgb() != ph.rgb():
            pal.setColor(grp, QPalette.PlaceholderText, fit)
            changed = True
    if changed:
        app.setPalette(pal)


def status_color(kind: str) -> QColor:
    """Negative/positive text colour from the KDE scheme, made readable."""
    import configparser
    pal = QApplication.palette()
    name = {"bad": "ForegroundNegative", "ok": "ForegroundPositive",
            "warn": "ForegroundNeutral"}[kind]
    c = None
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read(Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
                / "kdeglobals")
        v = cp["Colors:View"][name]
        c = QColor(*[int(x) for x in v.split(",")[:3]])
    except (KeyError, ValueError, OSError, configparser.Error):
        c = QColor({"bad": "#da4453", "ok": "#27ae60", "warn": "#f67400"}[kind])
    return readable(c, pal.color(QPalette.Window), pal.color(QPalette.Base))


def set_font(w, scale=1.0, weight=None, tnum=False):
    f = w.font()
    f.setPointSizeF(QApplication.font().pointSizeF() * scale)
    if weight is not None:
        f.setWeight(weight)
    if tnum and hasattr(QFont, "Tag"):
        f.setFeature(QFont.Tag("tnum"), 1)
    w.setFont(f)
    return w


def heading(text):
    return set_font(QLabel(text), 1.08, QFont.DemiBold)


def muted(text=""):
    lb = QLabel(text)
    lb.setForegroundRole(QPalette.PlaceholderText)
    lb.setWordWrap(True)
    return lb


def form():
    f = QFormLayout()
    f.setHorizontalSpacing(12)
    f.setVerticalSpacing(6)
    f.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
    f.setFormAlignment(Qt.AlignLeft | Qt.AlignTop)
    f.setFieldGrowthPolicy(QFormLayout.FieldsStayAtSizeHint)
    return f


class Stat(QWidget):
    """Big number with a muted label under it, no frame."""

    def __init__(self, label):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.v = set_font(QLabel("–"), 1.6, QFont.DemiBold, tnum=True)
        lay.addWidget(self.v)
        lay.addWidget(muted(label))

    def set(self, v):
        self.v.setText(str(v))


def app_icon(armed: bool | None = None) -> QIcon:
    name = {True: "security-high", False: "security-low", None: "security-medium"}[armed]
    ic = QIcon.fromTheme(name)
    if not ic.isNull():
        return ic
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    col = status_color("ok" if armed else "warn")
    p.setBrush(col)
    p.setPen(Qt.NoPen)
    from PySide6.QtGui import QPainterPath
    path = QPainterPath()
    path.moveTo(32, 4)
    path.lineTo(56, 14)
    path.cubicTo(56, 40, 44, 54, 32, 60)
    path.cubicTo(20, 54, 8, 40, 8, 14)
    path.closeSubpath()
    p.drawPath(path)
    p.end()
    return QIcon(pm)


# ------------------------------------------------------------------ backend

def _read(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def sample_data():
    now = time.time()
    status = {"armed": False, "session_id": None, "started_at": None, "reason": None,
              "pid": None}
    sessions = [
        {"id": "20261127-221504", "started_at": now - 86400 * 1.2,
         "stopped_at": now - 86400 * 1.1, "reason": "idle", "counts": {}},
        {"id": "20261128-131022", "started_at": now - 3 * 3600, "stopped_at": now - 2 * 3600,
         "reason": "bluetooth",
         "counts": {"key": 412, "button": 37, "webcam": 3, "screen": 9, "process": 4,
                    "device": 2, "auth": 2}},
    ]
    return status, sessions


class Backend:
    """Reads public mirrors; runs privileged CLI commands without blocking the UI."""

    def status(self) -> dict:
        if SAMPLE:
            return sample_data()[0]
        st = _read(paths.public_status_file()) or {}
        pid = st.get("pid")
        st["alive"] = bool(st.get("armed") and pid and _alive(pid))
        return st

    def sessions(self) -> list[dict]:
        if SAMPLE:
            return sample_data()[1]
        rows = _read(paths.state_dir() / "sessions.json")
        return rows if isinstance(rows, list) else []

    def settings(self) -> config_mod.Config:
        if SAMPLE:
            c = config_mod.Config()
            c.private_domains = ["web.whatsapp.com", "mail.google.com", "bank.example"]
            c.auto.idle_enabled = True
            c.auto.bluetooth_enabled = True
            c.auto.bluetooth_mac = "A4:C1:38:00:11:22"
            c.hotkey.enabled = True
            c.language = _lang
            return c
        return config_mod.load()

    @staticmethod
    def command(args: list[str]) -> tuple[str, list[str]]:
        """Program + arguments that run `sentinel <args>` with admin rights."""
        from .privilege import is_elevated
        exe = shutil.which("sentinel")
        if is_elevated():
            return (exe, args) if exe else (sys.executable, ["-m", "sentinel", *args])
        if sys.platform.startswith("linux"):
            target = exe if exe and exe.startswith("/usr") else "/usr/local/bin/sentinel"
            return "pkexec", [target, *args]
        if sys.platform == "darwin":
            target = exe or "/usr/local/bin/sentinel"
            line = " ".join([target, *args]).replace('"', '\\"')
            return "osascript", ["-e", f'do shell script "{line}" with administrator '
                                       'privileges']
        if exe:
            prog, plist = exe, args
        else:
            prog, plist = sys.executable, ["-m", "sentinel", *args]
        arglist = subprocess.list2cmdline(plist).replace("'", "''")
        ps = (f"$p = Start-Process -FilePath '{prog}' -ArgumentList '{arglist}' -Verb RunAs "
              "-Wait -PassThru -WindowStyle Hidden; exit $p.ExitCode")
        return "powershell", ["-NoProfile", "-NonInteractive", "-Command", ps]


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        from .engine import _pid_alive
        return _pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def service_installed() -> bool:
    if SAMPLE:
        return True
    try:
        from . import guard
        return guard.service_installed()
    except Exception:
        return False


# ------------------------------------------------------------------ pages

class Page(QWidget):
    key = ""
    icon = ""

    def __init__(self, win):
        super().__init__()
        self.win = win
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        inner.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        self.lay = QVBoxLayout(inner)
        self.lay.setContentsMargins(20, 16, 20, 16)
        self.lay.setSpacing(8)
        scroll.setWidget(inner)
        outer.addWidget(scroll)

    def refresh(self):
        pass


def _dur(a, b) -> str:
    if not a:
        return "–"
    s = int((b or time.time()) - a)
    h, m = divmod(s // 60, 60)
    return f"{h} sa {m} dk" if _lang == "tr" and h else f"{h} h {m} min" if h else \
        (f"{m} dk" if _lang == "tr" else f"{m} min")


def _when(ts) -> str:
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts)) if ts else "–"


def activity_text(c: dict) -> str:
    c = c or {}
    keys = c.get("key", 0) // 2
    parts = []
    for n, k in ((keys, "keys"), (c.get("webcam", 0), "photos"),
                 (c.get("screen", 0), "screens"), (c.get("process", 0), "programs"),
                 (c.get("device", 0), "usb"), (c.get("auth", 0), "auth")):
        if n:
            parts.append(f"{n} {tr(k)}")
    return ", ".join(parts) or tr("none_act")


def used(c: dict) -> bool:
    c = c or {}
    return any(c.get(k) for k in ("key", "button", "move", "process", "device", "auth"))


class StatusPage(Page):
    key, icon = "status", "security-high"

    def __init__(self, win):
        super().__init__(win)
        top = QHBoxLayout()
        top.setSpacing(16)
        self.big_icon = QLabel()
        top.addWidget(self.big_icon, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.title = set_font(QLabel(), 1.5, QFont.DemiBold)
        self.sub = muted()
        col.addWidget(self.title)
        col.addWidget(self.sub)
        self.info = form()
        self.since, self.by, self.sess = QLabel(), QLabel(), QLabel()
        for lb in (self.since, self.by, self.sess):
            set_font(lb, tnum=True)
            lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.info.addRow(tr("since"), self.since)
        self.info.addRow(tr("by"), self.by)
        self.info.addRow(tr("session"), self.sess)
        col.addLayout(self.info)
        top.addLayout(col, 1)
        self.lay.addLayout(top)

        self.primary = QPushButton()
        self.primary.setDefault(True)
        self.primary.clicked.connect(win.toggle_arm)
        row = QHBoxLayout()
        row.addWidget(self.primary)
        row.addStretch()
        self.lay.addSpacing(8)
        self.lay.addLayout(row)

        self.lay.addSpacing(16)
        self.lay.addWidget(heading(tr("last")))
        self.last_line = QLabel()
        self.last_line.setWordWrap(True)
        self.lay.addWidget(self.last_line)
        stats = QHBoxLayout()
        stats.setSpacing(32)
        self.stats = {}
        for k in ("keys", "photos", "screens", "programs", "usb", "auth"):
            self.stats[k] = Stat(tr(k))
            stats.addWidget(self.stats[k])
        stats.addStretch()
        self.stats_box = QWidget()
        self.stats_box.setLayout(stats)
        self.lay.addWidget(self.stats_box)
        self.report_btn = QPushButton(QIcon.fromTheme("document-preview"), tr("open_report"))
        self.report_btn.clicked.connect(lambda: win.open_report(None))
        row2 = QHBoxLayout()
        row2.addWidget(self.report_btn)
        row2.addStretch()
        self.lay.addLayout(row2)
        self.lay.addStretch()

    def refresh(self):
        st = self.win.st
        armed = bool(st.get("armed"))
        stale = armed and not st.get("alive")
        self.big_icon.setPixmap(app_icon(armed).pixmap(64, 64))
        self.title.setText(tr("stale") if stale else tr("armed") if armed else tr("not_armed"))
        pal = self.title.palette()
        if stale:
            pal.setColor(QPalette.WindowText, status_color("warn"))
        else:
            pal.setColor(QPalette.WindowText, QApplication.palette().color(QPalette.WindowText))
        self.title.setPalette(pal)
        self.sub.setText(tr("armed_sub") if armed else tr("not_armed_sub"))
        for lb, v in ((self.since, _when(st.get("started_at"))),
                      (self.by, tr("r." + (st.get("reason") or "manual"))),
                      (self.sess, st.get("session_id") or "–")):
            lb.setText(v)
        for i in range(self.info.rowCount()):
            self.info.setRowVisible(i, armed)
        self.primary.setText(tr("disarm") if armed else tr("arm"))
        self.primary.setIcon(QIcon.fromTheme("security-low" if armed else "security-high"))

        rows = self.win.sessions
        last = next((r for r in reversed(rows) if r.get("id") != st.get("session_id")
                     or not armed), None)
        self.stats_box.setVisible(bool(last))
        self.report_btn.setVisible(bool(last))
        if not last:
            self.last_line.setText(tr("no_sessions"))
            return
        c = last.get("counts") or {}
        self.last_line.setText(f"{_when(last.get('started_at'))} · "
                               f"{_dur(last.get('started_at'), last.get('stopped_at'))} · "
                               f"{tr('somebody') if used(c) else tr('nobody')}")
        pal = self.last_line.palette()
        pal.setColor(QPalette.WindowText, status_color("bad") if used(c)
                     else QApplication.palette().color(QPalette.WindowText))
        self.last_line.setPalette(pal)
        vals = {"keys": c.get("key", 0) // 2, "photos": c.get("webcam", 0),
                "screens": c.get("screen", 0), "programs": c.get("process", 0),
                "usb": c.get("device", 0), "auth": c.get("auth", 0)}
        for k, v in vals.items():
            self.stats[k].set(v)
        self.win.last_session = last.get("id")


class SessionsPage(Page):
    key, icon = "sessions", "view-history"

    def __init__(self, win):
        super().__init__(win)
        self.t = QTableWidget(0, 5)
        self.t.setHorizontalHeaderLabels([tr("col_session"), tr("col_start"), tr("col_dur"),
                                          tr("col_by"), tr("col_act")])
        self.t.verticalHeader().setVisible(False)
        self.t.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.t.setSelectionMode(QAbstractItemView.SingleSelection)
        self.t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.t.setShowGrid(False)
        self.t.setWordWrap(False)
        self.t.setFrameShape(QFrame.NoFrame)
        h = self.t.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        h.setSectionResizeMode(4, QHeaderView.Stretch)
        h.setHighlightSections(False)
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.t.verticalHeader().setDefaultSectionSize(self.t.fontMetrics().height() + 12)
        self.t.doubleClicked.connect(lambda *_: self.open())
        self.t.setContextMenuPolicy(Qt.CustomContextMenu)
        self.t.customContextMenuRequested.connect(self.menu)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.empty = muted(tr("no_sessions"))
        self.empty.setContentsMargins(20, 16, 20, 0)
        self.lay.addWidget(self.empty)
        self.lay.addWidget(self.t, 1)
        row = QHBoxLayout()
        row.setContentsMargins(12, 8, 12, 8)
        b1 = QPushButton(QIcon.fromTheme("document-preview"), tr("open_report"))
        b1.clicked.connect(self.open)
        b2 = QPushButton(QIcon.fromTheme("edit-delete"), tr("delete"))
        b2.clicked.connect(self.delete)
        row.addWidget(b1)
        row.addWidget(b2)
        row.addStretch()
        self.lay.addLayout(row)

    def selected(self):
        r = self.t.currentRow()
        if r < 0:
            return None
        it = self.t.item(r, 0)
        return it.text() if it else None

    def open(self):
        sid = self.selected()
        if sid:
            self.win.open_report(sid)

    def delete(self):
        sid = self.selected()
        if not sid:
            return
        if QMessageBox.question(self, tr("delete"), tr("delete_q", v=sid)) \
                == QMessageBox.Yes:
            self.win.run(["delete", sid], done=lambda ok, out: self.win.refresh())

    def menu(self, pos):
        if self.t.itemAt(pos) is None:
            return
        m = QMenu(self)
        m.addAction(QIcon.fromTheme("document-preview"), tr("open_report"), self.open)
        m.addAction(QIcon.fromTheme("edit-delete"), tr("delete"), self.delete)
        m.exec(self.t.viewport().mapToGlobal(pos))

    def refresh(self):
        rows = list(reversed(self.win.sessions))
        self.empty.setVisible(not rows)
        self.t.setVisible(bool(rows))
        sel = self.selected()
        self.t.setRowCount(len(rows))
        bad = status_color("bad")
        for i, r in enumerate(rows):
            c = r.get("counts") or {}
            vals = [r.get("id", ""), _when(r.get("started_at")),
                    _dur(r.get("started_at"), r.get("stopped_at")),
                    tr("r." + (r.get("reason") or "manual")), activity_text(c)]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 4 and used(c):
                    it.setForeground(bad)
                self.t.setItem(i, j, it)
            if r.get("id") == sel:
                self.t.selectRow(i)


class AutoPage(Page):
    key, icon = "auto", "chronometer"

    def __init__(self, win):
        super().__init__(win)
        f = form()
        self.idle = QCheckBox(tr("idle"))
        self.idle_min = QSpinBox()
        self.idle_min.setRange(1, 240)
        self.idle_min.setSuffix(tr("min"))
        self.inhibit = QCheckBox(tr("inhibit"))
        self.sleep = QCheckBox(tr("sleep"))
        self.bt = QCheckBox(tr("bt"))
        self.bt_mac = QComboBox()
        self.bt_mac.setEditable(True)
        self.bt_mac.setMinimumContentsLength(28)
        self.bt_mac.lineEdit().setPlaceholderText("AA:BB:CC:DD:EE:FF")
        self.bt_away = QSpinBox()
        self.bt_away.setRange(15, 600)
        self.bt_away.setSuffix(tr("sec"))
        self.bt_disarm = QCheckBox(tr("bt_disarm"))
        self.reboot = QCheckBox(tr("reboot"))

        self.lay.addWidget(heading(tr("auto")))
        self.lay.addWidget(self.idle)
        f.addRow(tr("idle_min"), self.idle_min)
        self.lay.addLayout(f)
        self.lay.addWidget(self.inhibit)
        self.lay.addSpacing(8)
        self.lay.addWidget(self.sleep)
        self.lay.addSpacing(8)
        self.lay.addWidget(self.bt)
        f2 = form()
        f2.addRow(tr("bt_mac"), self.bt_mac)
        f2.addRow(tr("bt_away"), self.bt_away)
        self.lay.addLayout(f2)
        self.lay.addWidget(self.bt_disarm)
        warn = muted(tr("bt_disarm_warn"))
        self.lay.addWidget(warn)
        if not sys.platform.startswith("linux"):
            for w in (self.bt, self.bt_mac, self.bt_away, self.bt_disarm):
                w.setEnabled(False)
            self.lay.addWidget(muted(tr("bt_linux")))
        self.lay.addSpacing(8)
        self.lay.addWidget(self.reboot)
        self.lay.addSpacing(16)
        f3 = form()
        self.svc = QLabel()
        self.svc_btn = QPushButton(QIcon.fromTheme("run-build-install"), tr("svc_install"))
        self.svc_btn.clicked.connect(lambda: win.run(["guard", "--install"],
                                                     done=lambda ok, o: self.refresh()))
        svc_row = QHBoxLayout()
        svc_row.addWidget(self.svc)
        svc_row.addWidget(self.svc_btn)
        svc_row.addStretch()
        f3.addRow(tr("service"), svc_row)
        self.lay.addLayout(f3)
        self.lay.addWidget(muted(tr("auto_note")))
        self.lay.addStretch()
        save = QPushButton(QIcon.fromTheme("document-save"), tr("save"))
        save.clicked.connect(self.save)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(save)
        self.lay.addLayout(row)
        for cb in (self.idle, self.bt):
            cb.toggled.connect(self._enable)
        self._loaded = False

    def _enable(self):
        self.idle_min.setEnabled(self.idle.isChecked())
        self.inhibit.setEnabled(self.idle.isChecked())
        on = self.bt.isChecked() and self.bt.isEnabled()
        for w in (self.bt_mac, self.bt_away, self.bt_disarm):
            w.setEnabled(on)

    def _paired(self) -> list[str]:
        if not shutil.which("bluetoothctl"):
            return []
        try:
            out = subprocess.run(["bluetoothctl", "devices", "Paired"], capture_output=True,
                                 text=True, timeout=5, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            return []
        items = []
        for line in out.splitlines():
            p = line.split(" ", 2)
            if len(p) >= 2 and p[0] == "Device":
                items.append(f"{p[1]}  {p[2] if len(p) > 2 else ''}".strip())
        return items

    def refresh(self):
        inst = service_installed()
        self.svc.setText(tr("svc_on") if inst else tr("svc_off"))
        pal = self.svc.palette()
        pal.setColor(QPalette.WindowText, status_color("ok" if inst else "warn"))
        self.svc.setPalette(pal)
        self.svc_btn.setVisible(not inst)
        if self._loaded:
            return
        self._loaded = True
        a = self.win.cfg.auto
        self.idle.setChecked(a.idle_enabled)
        self.idle_min.setValue(a.idle_minutes)
        self.inhibit.setChecked(a.respect_inhibit)
        self.sleep.setChecked(a.on_sleep)
        self.bt.setChecked(a.bluetooth_enabled)
        self.bt_mac.clear()
        self.bt_mac.addItems(self._paired())
        self.bt_mac.setEditText(a.bluetooth_mac)
        self.bt_away.setValue(a.bluetooth_away_s)
        self.bt_disarm.setChecked(a.bluetooth_disarm)
        self.reboot.setChecked(a.resume_after_reboot)
        self._enable()

    def values(self) -> dict:
        mac = self.bt_mac.currentText().split()[0].upper() if self.bt_mac.currentText() \
            .strip() else ""
        return {"auto": {"idle_enabled": self.idle.isChecked(),
                         "idle_minutes": self.idle_min.value(),
                         "respect_inhibit": self.inhibit.isChecked(),
                         "on_sleep": self.sleep.isChecked(),
                         "bluetooth_enabled": self.bt.isChecked() and bool(mac),
                         "bluetooth_mac": mac,
                         "bluetooth_away_s": self.bt_away.value(),
                         "bluetooth_disarm": self.bt_disarm.isChecked(),
                         "resume_after_reboot": self.reboot.isChecked()}}

    def save(self):
        self.win.save_settings(self.values())


class SettingsPage(Page):
    key, icon = "settings", "configure"

    def __init__(self, win):
        super().__init__(win)
        L = self.lay
        L.addWidget(heading(tr("sites")))
        L.addWidget(muted(tr("sites_hint")))
        self.sites = QPlainTextEdit()
        self.sites.setPlaceholderText("web.whatsapp.com\nmail.google.com")
        self.sites.setFixedHeight(self.sites.fontMetrics().lineSpacing() * 6 + 16)
        L.addWidget(self.sites)

        L.addSpacing(12)
        L.addWidget(heading(tr("record")))
        self.rec = {k: QCheckBox(tr(lbl)) for k, lbl in (
            ("keyboard", "rec_keys"), ("mouse", "rec_mouse"), ("processes", "rec_procs"),
            ("devices", "rec_dev"), ("windows", "rec_win"))}
        grid = QHBoxLayout()
        for cb in self.rec.values():
            grid.addWidget(cb)
        grid.addStretch()
        L.addLayout(grid)

        L.addSpacing(12)
        L.addWidget(heading(tr("cam")))
        self.cam_on = QCheckBox(tr("cam_on"))
        self.cam_act = QCheckBox(tr("cam_act"))
        self.cam_fail = QCheckBox(tr("cam_fail"))
        self.cam_every = QSpinBox()
        self.cam_every.setRange(0, 3600)
        self.cam_every.setSuffix(tr("sec"))
        self.cam_every.setSpecialValueText("–")
        L.addWidget(self.cam_on)
        r = QHBoxLayout()
        r.addSpacing(24)
        r.addWidget(self.cam_act)
        r.addWidget(self.cam_fail)
        r.addStretch()
        L.addLayout(r)
        f = form()
        f.addRow(tr("cam_every"), self.cam_every)
        L.addLayout(f)

        L.addSpacing(12)
        L.addWidget(heading(tr("scr")))
        self.scr_on = QCheckBox(tr("scr_on"))
        self.scr_every = QSpinBox()
        self.scr_every.setRange(0, 3600)
        self.scr_every.setSuffix(tr("sec"))
        self.scr_every.setSpecialValueText("–")
        L.addWidget(self.scr_on)
        f = form()
        f.addRow(tr("scr_every"), self.scr_every)
        L.addLayout(f)

        L.addSpacing(12)
        L.addWidget(heading(tr("hotkey")))
        self.hk_on = QCheckBox(tr("hk_on"))
        self.hk_combo = QLineEdit()
        self.hk_combo.setPlaceholderText("CTRL+ALT+SHIFT+K")
        self.hk_combo.setMinimumWidth(220)
        self.hk_mode = {}
        mode_row = QHBoxLayout()
        mode_row.setSpacing(4)
        for key, label, icon in (("direct", "hk_direct", "go-next"),
                                 ("password", "hk_pass", "dialog-password")):
            b = QToolButton()
            b.setText(tr(label))
            b.setIcon(QIcon.fromTheme(icon))
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setAutoRaise(True)
            mode_row.addWidget(b)
            self.hk_mode[key] = b
        mode_row.addStretch()
        L.addWidget(self.hk_on)
        f = form()
        f.addRow(tr("hk_combo"), self.hk_combo)
        mw = QWidget()
        mw.setLayout(mode_row)
        mode_row.setContentsMargins(0, 0, 0, 0)
        f.addRow("", mw)
        L.addLayout(f)

        L.addSpacing(12)
        L.addWidget(heading(tr("behaviour")))
        self.lock_screen = QCheckBox(tr("lock_screen"))
        self.lock_secrets = QCheckBox(tr("lock_secrets"))
        self.quit_browsers = QCheckBox(tr("quit_browsers"))
        self.cover = QCheckBox(tr("cover"))
        for w in (self.lock_screen, self.lock_secrets, self.quit_browsers, self.cover):
            L.addWidget(w)
        f = form()
        self.lang = QComboBox()
        self.lang.addItem("Türkçe", "tr")
        self.lang.addItem("English", "en")
        self.layout_cb = QComboBox()
        for k, v in (("auto", "Otomatik" if _lang == "tr" else "Automatic"),
                     ("tr", "Türkçe Q"), ("us", "US")):
            self.layout_cb.addItem(v, k)
        self.keep = QSpinBox()
        self.keep.setRange(0, 3650)
        self.keep.setSuffix(tr("days"))
        self.keep.setSpecialValueText(tr("keep_forever"))
        self.mode = QLabel()
        f.addRow(tr("lang"), self.lang)
        f.addRow(tr("layout"), self.layout_cb)
        f.addRow(tr("keep"), self.keep)
        f.addRow(tr("mode"), self.mode)
        L.addLayout(f)
        L.addWidget(muted(tr("mode_hint")))
        L.addStretch()
        save = QPushButton(QIcon.fromTheme("document-save"), tr("save"))
        save.clicked.connect(self.save)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(save)
        L.addLayout(row)
        self.cam_on.toggled.connect(self._enable)
        self.scr_on.toggled.connect(self._enable)
        self.hk_on.toggled.connect(self._enable)
        self._loaded = False

    def _enable(self):
        for w in (self.cam_act, self.cam_fail, self.cam_every):
            w.setEnabled(self.cam_on.isChecked())
        self.scr_every.setEnabled(self.scr_on.isChecked())
        for w in (self.hk_combo, *self.hk_mode.values()):
            w.setEnabled(self.hk_on.isChecked())

    def refresh(self):
        if self._loaded:
            return
        self._loaded = True
        c = self.win.cfg
        self.sites.setPlainText("\n".join(c.private_domains))
        for k, cb in self.rec.items():
            cb.setChecked(getattr(c.record, k))
        self.cam_on.setChecked(c.webcam.enabled)
        self.cam_act.setChecked(c.webcam.on_activity)
        self.cam_fail.setChecked(c.webcam.on_failed_unlock)
        self.cam_every.setValue(c.webcam.interval_s)
        self.scr_on.setChecked(c.screen.enabled)
        self.scr_every.setValue(c.screen.interval_s)
        self.hk_on.setChecked(c.hotkey.enabled)
        self.hk_combo.setText("+".join(c.hotkey.combo))
        self.hk_mode.get(c.hotkey.mode, self.hk_mode["direct"]).setChecked(True)
        self.lock_screen.setChecked(c.lock_screen)
        self.lock_secrets.setChecked(c.lock_secrets)
        self.quit_browsers.setChecked(c.quit_browsers)
        self.cover.setChecked(c.cover_tracks)
        self.lang.setCurrentIndex(max(0, self.lang.findData(c.language)))
        self.layout_cb.setCurrentIndex(max(0, self.layout_cb.findData(c.keyboard_layout)))
        self.keep.setValue(c.retention_days)
        self.mode.setText(tr("mode_auto") if c.auto_unlock else tr("mode_manual"))
        self._enable()

    def values(self) -> dict:
        domains = [d.strip() for d in self.sites.toPlainText().replace(",", "\n").splitlines()
                   if d.strip()]
        combo = [k.strip().upper() for k in self.hk_combo.text().split("+") if k.strip()]
        return {
            "private_domains": domains,
            "record": {k: cb.isChecked() for k, cb in self.rec.items()},
            "webcam": {"enabled": self.cam_on.isChecked(),
                       "on_activity": self.cam_act.isChecked(),
                       "on_failed_unlock": self.cam_fail.isChecked(),
                       "interval_s": self.cam_every.value()},
            "screen": {"enabled": self.scr_on.isChecked(),
                       "interval_s": self.scr_every.value()},
            "hotkey": {"enabled": self.hk_on.isChecked() and bool(combo),
                       "combo": combo or ["CTRL", "ALT", "SHIFT", "K"],
                       "mode": "password" if self.hk_mode["password"].isChecked()
                       else "direct"},
            "lock_screen": self.lock_screen.isChecked(),
            "lock_secrets": self.lock_secrets.isChecked(),
            "quit_browsers": self.quit_browsers.isChecked(),
            "cover_tracks": self.cover.isChecked(),
            "language": self.lang.currentData(),
            "keyboard_layout": self.layout_cb.currentData(),
            "retention_days": self.keep.value(),
        }

    def save(self):
        self.win.save_settings(self.values())


# ------------------------------------------------------------------ window

class LocationBar(QFrame):
    """Dolphin-like breadcrumb: page icon + muted `sentinel ›` + bold page name."""

    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.StyledPanel)
        self.setBackgroundRole(QPalette.Base)
        self.setAutoFillBackground(True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 3, 12, 3)
        lay.setSpacing(6)
        self.icon = QLabel()
        self.app = QLabel("sentinel ›")
        self.app.setForegroundRole(QPalette.PlaceholderText)
        self.page = set_font(QLabel(), weight=QFont.DemiBold)
        for w in (self.icon, self.app, self.page):
            lay.addWidget(w)
        lay.addStretch()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set(self, icon: str, text: str):
        self.icon.setPixmap(QIcon.fromTheme(icon).pixmap(16, 16))
        self.page.setText(text)


class Window(QMainWindow):
    changed = Signal()

    def __init__(self, backend: Backend):
        super().__init__()
        self.backend = backend
        self.st: dict = {}
        self.sessions: list[dict] = []
        self.cfg = backend.settings()
        self.last_session: str | None = None
        self.tray: QSystemTrayIcon | None = None
        self._procs: list[QProcess] = []
        self.setWindowIcon(app_icon(None))
        self.resize(900, 620)

        tb = QToolBar()
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setIconSize(QSize(22, 22))
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        self.loc = LocationBar()
        tb.addWidget(self.loc)
        self.act_arm = QAction(self)
        self.act_arm.triggered.connect(self.toggle_arm)
        tb.addAction(self.act_arm)
        self.act_report = QAction(QIcon.fromTheme("document-preview"), tr("open_report"), self)
        self.act_report.triggered.connect(lambda: self.open_report(None))
        tb.addAction(self.act_report)
        burger = QToolButton()
        burger.setIcon(QIcon.fromTheme("application-menu"))
        burger.setPopupMode(QToolButton.InstantPopup)
        burger.setAutoRaise(True)
        m = QMenu(burger)
        m.addAction(QIcon.fromTheme("help-about"), tr("about"), self.about)
        m.addSeparator()
        m.addAction(QIcon.fromTheme("application-exit"), tr("quit"),
                    QApplication.instance().quit)
        burger.setMenu(m)
        tb.addWidget(burger)

        self.side = QListWidget()
        self.side.setIconSize(QSize(22, 22))
        self.side.setFrameShape(QFrame.NoFrame)
        self.side.viewport().setAutoFillBackground(False)
        self.side.setBackgroundRole(QPalette.Window)
        self.stack = QStackedWidget()
        self.pages = [StatusPage(self), SessionsPage(self), AutoPage(self),
                      SettingsPage(self)]
        hdr = QListWidgetItem(tr("places"))
        hdr.setFlags(Qt.NoItemFlags)
        hdr.setForeground(QApplication.palette().color(QPalette.PlaceholderText))
        self.side.addItem(hdr)
        for p in self.pages:
            it = QListWidgetItem(QIcon.fromTheme(p.icon), tr(p.key))
            self.side.addItem(it)
            self.stack.addWidget(p)
        self.side.currentRowChanged.connect(self.go)
        split = QSplitter()
        split.addWidget(self.side)
        split.addWidget(self.stack)
        split.setStretchFactor(1, 1)
        split.setSizes([190, 710])
        split.setChildrenCollapsible(False)
        self.setCentralWidget(split)

        self.sb_left = QLabel()
        self.sb_right = set_font(QLabel(), tnum=True)
        self.statusBar().addWidget(self.sb_left, 1)
        self.statusBar().addPermanentWidget(self.sb_right)

        self.watch = QFileSystemWatcher(self)
        self._watch_paths()
        self.watch.fileChanged.connect(lambda *_: self._soon())
        self.watch.directoryChanged.connect(lambda *_: self._soon())
        self.timer = QTimer(self)
        self.timer.setInterval(5000)  # fallback; the watcher does the real work
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.side.setCurrentRow(1)
        self.refresh()

    # ---- plumbing ------------------------------------------------------
    def _watch_paths(self):
        d = paths.state_dir()
        files = [str(p) for p in (paths.public_status_file(), d / "sessions.json",
                                  paths.public_settings_file()) if p.exists()]
        if d.exists() and str(d) not in self.watch.directories():
            self.watch.addPath(str(d))
        for f in files:
            if f not in self.watch.files():
                self.watch.addPath(f)  # atomic renames drop watched files: re-add

    def _soon(self):
        QTimer.singleShot(150, self.refresh)

    def go(self, row: int):
        if row <= 0:
            self.side.setCurrentRow(1)
            return
        p = self.pages[row - 1]
        self.stack.setCurrentWidget(p)
        self.loc.set(p.icon, tr(p.key))
        self.setWindowTitle(f"{tr(p.key)} — sentinel")
        p.refresh()

    def refresh(self):
        self._watch_paths()
        self.st = self.backend.status()
        self.sessions = self.backend.sessions()
        armed = bool(self.st.get("armed"))
        self.act_arm.setText(tr("disarm") if armed else tr("arm"))
        self.act_arm.setIcon(QIcon.fromTheme("security-low" if armed else "security-high"))
        self.act_report.setEnabled(bool(self.sessions))
        cur = self.stack.currentWidget()
        if isinstance(cur, Page):
            cur.refresh()
        a = self.cfg.auto
        auto = []
        if a.idle_enabled:
            auto.append(f"{a.idle_minutes}{tr('min')}")
        if a.on_sleep:
            auto.append(tr("r.sleep"))
        if a.bluetooth_enabled:
            auto.append("Bluetooth")
        left = tr("sum_on") if armed else tr("sum_off")
        if auto:
            left += " · " + tr("sum_auto", v=", ".join(auto))
        self.sb_left.setText(left)
        self.sb_right.setText(tr("n_sessions", n=len(self.sessions)))
        if self.tray:
            self.tray.setIcon(app_icon(armed))
            self.tray.setToolTip(f"sentinel — {tr('armed') if armed else tr('not_armed')}")
            self.tray_arm.setText(tr("disarm") if armed else tr("arm"))
        self.changed.emit()

    def run(self, args: list[str], *, stdin: str | None = None, done=None):
        """Run an elevated `sentinel` command asynchronously."""
        if SAMPLE:
            if done:
                done(True, "")
            return
        prog, argv = self.backend.command(args)
        proc = QProcess(self)
        self._procs.append(proc)
        self.statusBar().showMessage(tr("working"))

        def finished(code, _status):
            out = bytes(proc.readAllStandardOutput()).decode(errors="replace")
            err = bytes(proc.readAllStandardError()).decode(errors="replace").strip()
            self._procs.remove(proc)
            ok = code == 0
            if code in (126, 127) and prog == "pkexec":
                self.statusBar().showMessage(tr("cancelled"), 4000)
            elif not ok:
                last = err.splitlines()[-1] if err else code
                self.statusBar().showMessage(f"{tr('failed')}: {last}", 8000)
            else:
                self.statusBar().clearMessage()
            self.refresh()
            if done:
                done(ok, out)

        proc.finished.connect(finished)
        proc.start(prog, argv)
        if stdin is not None:
            proc.write(stdin.encode())
            proc.closeWriteChannel()

    def _passphrase(self) -> str | None:
        if self.cfg.auto_unlock:
            return ""
        text, ok = QInputDialog.getText(self, "sentinel", tr("pass_q"), QLineEdit.Password)
        return text if ok and text else None

    def _with_pass(self, args: list[str]) -> tuple[list[str], str | None] | None:
        p = self._passphrase()
        if p is None:
            return None
        if not p:
            return args, None
        if sys.platform == "win32":  # UAC can't pipe stdin through
            return [*args, "--passphrase", p], None
        return [*args, "--passphrase-stdin"], p + "\n"

    # ---- actions -------------------------------------------------------
    def toggle_arm(self):
        if self.st.get("armed"):
            r = self._with_pass(["off", "--source", "gui", "--json"])
            if r is None:
                return
            args, stdin = r

            def done(ok, out):
                if ok and self.tray:
                    try:
                        counts = json.loads(out.strip().splitlines()[-1]).get("counts", {})
                    except (ValueError, IndexError):
                        counts = {}
                    self.tray.showMessage(tr("disarmed_msg"), activity_text(counts),
                                          app_icon(False), 6000)
            self.run(args, stdin=stdin, done=done)
        else:
            self.run(["on", "--reason", "gui", "-q"])

    def open_report(self, session_id: str | None):
        sid = session_id or self.last_session or (self.sessions[-1]["id"]
                                                  if self.sessions else None)
        if not sid:
            return
        r = self._with_pass(["report", "--session", sid, "--open", "--json"])
        if r is None:
            return
        args, stdin = r

        def done(ok, out):
            if not ok:
                return
            try:
                html = json.loads(out.strip().splitlines()[-1]).get("html")
            except (ValueError, IndexError):
                html = None
            if html and sys.platform == "win32":
                os.startfile(html)  # type: ignore[attr-defined]
        self.run(args, stdin=stdin, done=done)

    def save_settings(self, values: dict):
        data = json.dumps(values)
        if sys.platform == "win32":
            fd, tmp = tempfile.mkstemp(suffix=".json")
            os.write(fd, data.encode())
            os.close(fd)
            args, stdin = ["setup", "--json", tmp], None
        else:
            args, stdin = ["setup", "--json", "-"], data

        def done(ok, out):
            if sys.platform == "win32":
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            if ok:
                self.cfg = self.backend.settings()
                self.statusBar().showMessage(tr("saved"), 4000)
                for p in self.pages:
                    p._loaded = False  # type: ignore[attr-defined]
                if values.get("auto") and any(
                        values["auto"].get(k) for k in ("idle_enabled", "on_sleep",
                                                        "bluetooth_enabled")) \
                        and not service_installed():
                    self.run(["guard", "--install"])
                self.refresh()
        self.run(args, stdin=stdin, done=done)

    def about(self):
        QMessageBox.about(self, tr("about"), tr("about_text", v=__version__))

    # ---- tray ------------------------------------------------------------
    def attach_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(app_icon(False), self)
        m = QMenu()
        self.tray_arm = m.addAction(tr("arm"), self.toggle_arm)
        m.addAction(QIcon.fromTheme("document-preview"), tr("open_report"),
                    lambda: self.open_report(None))
        m.addSeparator()
        m.addAction(QIcon.fromTheme("window"), tr("show"), self.show_raise)
        m.addAction(QIcon.fromTheme("application-exit"), tr("quit"),
                    QApplication.instance().quit)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(
            lambda r: self.toggle_window() if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        self.refresh()

    def toggle_window(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.show_raise()

    def show_raise(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, ev):
        if self.tray and self.tray.isVisible():
            self.hide()  # keep running in the tray
            ev.ignore()
        else:
            ev.accept()

    def event(self, ev):
        if ev.type() == QEvent.PaletteChange:
            fit_palette()
        return super().event(ev)


def main(tray_only: bool | None = None) -> int:
    global _lang
    if tray_only is None:  # the `sentinel-gui` entry point passes no arguments
        tray_only = "--tray" in sys.argv[1:]
    try:
        _lang = i18n.normalize(config_mod.load().language) or i18n.resolve(None)
    except Exception:
        _lang = i18n.resolve(None)
    if os.environ.get("SENTINEL_LANG"):
        _lang = i18n.resolve(None)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("sentinel")
    app.setApplicationDisplayName("sentinel")
    app.setDesktopFileName("io.github.kaandgnsh.sentinel")
    app.setQuitOnLastWindowClosed(False)
    fit_palette()
    win = Window(Backend())
    win.attach_tray()
    if not tray_only or not win.tray:
        win.show()
    if not win.tray:
        app.setQuitOnLastWindowClosed(True)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
