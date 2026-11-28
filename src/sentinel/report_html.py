"""Self-contained HTML report for one decrypted session.

One file plus the decrypted images next to it, opened in the owner's browser.
Most important first: did anyone use the machine, then photos of them, what
they typed, what they opened, then the full timeline. Colours follow the
desktop accent (KDE ``AccentColor``) when available; light/dark follows the
browser.
"""

from __future__ import annotations

import configparser
import html
import time
from pathlib import Path

from . import paths

T = {
    "en": {
        "title": "sentinel report", "session": "Session", "from": "Armed", "to": "Disarmed",
        "duration": "Duration", "reason": "Armed by", "platform": "System",
        "used": "Someone used this computer while it was armed.",
        "unused": "No activity was recorded while it was armed.",
        "keys": "keys", "clicks": "clicks", "photos": "webcam photos",
        "screens": "screenshots", "programs": "programs opened", "devices": "USB events",
        "auth": "wrong passwords", "first": "First activity",
        "integrity_ok": "Integrity verified: nothing was removed, reordered or replaced.",
        "integrity_bad": "Integrity problems — the evidence may have been tampered with:",
        "webcam": "Webcam", "screen": "Screen", "typed": "Typed text",
        "typed_none": "Nothing was typed.",
        "redacted": "Keys typed while you were disarming (your own password) are left out.",
        "opened": "Programs opened", "windows": "Windows used", "usb": "USB devices",
        "timeline": "Timeline", "time": "Time", "event": "Event", "detail": "Detail",
        "none": "none", "running": "still recording",
        "r.manual": "you", "r.gui": "you (tray)", "r.idle": "idle timer",
        "r.sleep": "sleep / lid", "r.bluetooth": "phone out of range",
        "r.reboot": "restart (resumed)",
        "e.recording_started": "Recording started", "e.recording_stopped": "Recording stopped",
        "e.activity_detected": "Someone started using the computer",
        "e.disarm_hotkey": "Secret hotkey pressed", "e.disarm_requested": "Disarm",
        "e.resumed_after_interruption": "Resumed after an interruption (crash or restart)",
        "e.failed_password": "Wrong password entered",
        "e.hotkey_wrong_passphrase": "Hotkey pressed, wrong passphrase",
        "e.source_failed": "A recording source could not start",
        "k.webcam": "Webcam photo", "k.screen": "Screenshot", "k.process": "Program started",
        "k.device": "Device", "k.window": "Window", "k.auth": "Authentication",
        "k.system": "System", "add": "plugged in", "remove": "removed",
        "generated": "Generated", "u.h": "h", "u.m": "min", "u.s": "s",
        "w.activity": "first activity", "w.interval": "interval",
        "w.failed_password": "wrong password", "w.device": "USB plugged in",
    },
    "tr": {
        "title": "sentinel raporu", "session": "Oturum", "from": "Devreye alındı",
        "to": "Kapatıldı", "duration": "Süre", "reason": "Devreye alan",
        "platform": "Sistem",
        "used": "Devredeyken biri bu bilgisayarı kullandı.",
        "unused": "Devredeyken hiçbir etkinlik kaydedilmedi.",
        "keys": "tuş", "clicks": "tıklama", "photos": "webcam fotoğrafı",
        "screens": "ekran görüntüsü", "programs": "açılan program", "devices": "USB olayı",
        "auth": "yanlış parola", "first": "İlk etkinlik",
        "integrity_ok": "Bütünlük doğrulandı: hiçbir kayıt silinmedi, yeri değişmedi, "
                        "değiştirilmedi.",
        "integrity_bad": "Bütünlük sorunları — kayıtlarla oynanmış olabilir:",
        "webcam": "Webcam", "screen": "Ekran", "typed": "Yazılanlar",
        "typed_none": "Hiçbir şey yazılmadı.",
        "redacted": "Kapatırken yazdığın tuşlar (kendi parolan) gösterilmiyor.",
        "opened": "Açılan programlar", "windows": "Kullanılan pencereler",
        "usb": "USB aygıtları", "timeline": "Zaman çizelgesi", "time": "Saat",
        "event": "Olay", "detail": "Ayrıntı", "none": "yok", "running": "kayıt sürüyor",
        "r.manual": "sen", "r.gui": "sen (tepsi)", "r.idle": "boşta kalma",
        "r.sleep": "uyku / kapak", "r.bluetooth": "telefon uzaklaştı",
        "r.reboot": "yeniden başlatma (sürdü)",
        "e.recording_started": "Kayıt başladı", "e.recording_stopped": "Kayıt durdu",
        "e.activity_detected": "Biri bilgisayarı kullanmaya başladı",
        "e.disarm_hotkey": "Gizli kısayola basıldı", "e.disarm_requested": "Kapatma",
        "e.resumed_after_interruption": "Kesintiden sonra sürdü (çökme ya da yeniden "
                                        "başlatma)",
        "e.failed_password": "Yanlış parola girildi",
        "e.hotkey_wrong_passphrase": "Kısayola basıldı, parola yanlış",
        "e.source_failed": "Bir kayıt kaynağı başlatılamadı",
        "k.webcam": "Webcam fotoğrafı", "k.screen": "Ekran görüntüsü",
        "k.process": "Program açıldı", "k.device": "Aygıt", "k.window": "Pencere",
        "k.auth": "Kimlik doğrulama", "k.system": "Sistem", "add": "takıldı",
        "remove": "çıkarıldı", "generated": "Oluşturuldu", "u.h": "sa", "u.m": "dk",
        "u.s": "sn", "w.activity": "ilk etkinlik", "w.interval": "aralıklı",
        "w.failed_password": "yanlış parola", "w.device": "USB takıldı",
    },
}


def _accent() -> str:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read(paths.real_user_home() / ".config" / "kdeglobals")
        v = cp["General"]["AccentColor"].strip()
        if v.startswith("#") and len(v) == 7:
            return v
        r, g, b = (int(x) for x in v.split(",")[:3])
        return f"#{r:02x}{g:02x}{b:02x}"
    except (KeyError, ValueError, OSError, configparser.Error):
        return "#3b82c4"


def _clock(ts: float | None) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts)) if ts else "–"


def _when(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "–"


def _dur(a: float | None, b: float | None, tr: dict) -> str:
    if not a or not b:
        return "–"
    s = int(b - a)
    h, m = divmod(s // 60, 60)
    return f"{h} {tr['u.h']} {m} {tr['u.m']}" if h else f"{m} {tr['u.m']} {s % 60} {tr['u.s']}"


def _e(v) -> str:
    return html.escape(str(v), quote=True)


def write(path: Path, *, session_id: str, manifest: dict, events: list[dict], lines: list,
          integrity, blobs: dict[str, Path], redacted: list, language: str = "en") -> None:
    tr = T.get(language, T["en"])
    c = {}
    for ev in events:
        c[ev["kind"]] = c.get(ev["kind"], 0) + 1
    clicks = sum(1 for e in events if e["kind"] == "button"
                 and (e.get("data") or {}).get("action") == "down")
    keys = sum(1 for e in events if e["kind"] == "key"
               and (e.get("data") or {}).get("action") == "down")
    auth = sum(1 for e in events if e["kind"] == "auth")
    first = next((e["ts"] for e in events if e["kind"] == "system"
                  and e["data"].get("event") == "activity_detected"), None)
    used = first is not None
    started, stopped = manifest.get("started_at"), manifest.get("stopped_at")
    reason = manifest.get("reason") or "manual"

    stats = [(keys, tr["keys"]), (clicks, tr["clicks"]), (c.get("webcam", 0), tr["photos"]),
             (c.get("screen", 0), tr["screens"]), (c.get("process", 0), tr["programs"]),
             (c.get("device", 0), tr["devices"]), (auth, tr["auth"])]

    def why(reason: str) -> str:
        return tr.get(f"w.{reason}", reason)

    def gallery(kind: str, label: str) -> str:
        items = [e for e in events if e["kind"] == kind]
        if not items:
            return ""
        out = [f"<h2>{_e(label)} <span class=n>{len(items)}</span></h2><div class=gal>"]
        for e in items:
            f = Path(e["data"].get("file", "")).stem
            p = blobs.get(f)
            if not p:
                continue
            out.append(f'<figure><a href="{_e(p.name)}"><img loading=lazy src="{_e(p.name)}" '
                       f'alt="{_e(label)} {_clock(e["ts"])}"></a><figcaption>'
                       f'{_clock(e["ts"])}<span>{_e(why(e["data"].get("reason", "")))}</span>'
                       '</figcaption></figure>')
        out.append("</div>")
        return "".join(out)

    typed = []
    for ln in lines:
        typed.append(f"<tr><td class=t>{_clock(ln.start)}</td><td class=mono>"
                     f"{_e(ln.text)}</td></tr>")

    def listing(kind: str, label: str, fmt) -> str:
        items = [e for e in events if e["kind"] == kind]
        if not items:
            return ""
        rows = "".join(f"<tr><td class=t>{_clock(e['ts'])}</td><td>{fmt(e['data'])}</td></tr>"
                       for e in items)
        return f"<h2>{_e(label)} <span class=n>{len(items)}</span></h2><table>{rows}</table>"

    def fmt_proc(d):
        return (f"<b>{_e(d.get('name', '?'))}</b> "
                f"<span class='mono dim'>{_e(d.get('cmd', ''))}</span>")

    def fmt_dev(d):
        extra = " · ".join(_e(d[k]) for k in ("label", "fs", "serial", "dev") if d.get(k))
        return (f"<b>{_e(tr.get(d.get('action', ''), d.get('action', '')))}</b> "
                f"{_e(d.get('name', '?'))} <span class=dim>{extra}</span>")

    timeline = []
    for e in events:
        k, d = e["kind"], e.get("data") or {}
        if k in ("key", "move", "wheel", "button"):
            continue
        if k == "system":
            what = tr.get(f"e.{d.get('event')}", d.get("event", ""))
            det = d.get("source", "") or d.get("error", "")
        elif k == "auth":
            what = tr.get(f"e.{d.get('event')}", tr["k.auth"])
            det = ""
        elif k == "process":
            what, det = tr["k.process"], d.get("name", "")
        elif k == "device":
            what = tr["k.device"]
            det = f"{tr.get(d.get('action', ''), '')} {d.get('name', '')}"
        elif k == "window":
            what, det = tr["k.window"], d.get("title", "")
        elif k in ("webcam", "screen"):
            what, det = tr[f"k.{k}"], why(d.get("reason", ""))
        else:
            what, det = k, ""
        timeline.append(f"<tr><td class=t>{_clock(e['ts'])}</td><td>{_e(what)}</td>"
                        f"<td class=dim>{_e(det)}</td></tr>")

    if integrity is None:
        integ = ""
    elif integrity.ok:
        integ = f"<p class=ok>✓ {_e(tr['integrity_ok'])}</p>"
    else:
        items = "".join(f"<li>{_e(p)}</li>" for p in integrity.problems)
        integ = f"<div class=bad><p>⚠ {_e(tr['integrity_bad'])}</p><ul>{items}</ul></div>"

    accent = _accent()
    doc = f"""<!doctype html>
<html lang="{_e(language)}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(tr['title'])} — {_e(session_id)}</title>
<style>
:root {{ --accent:{accent}; --bg:#fafafa; --surface:#fff; --border:#d8d8dc; --text:#1b1b1f;
  --muted:#5c5c66; --ok:#1e7a3c; --bad:#b3261e; --badbg:#fdecea; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#1d1d20; --surface:#26262a;
  --border:#3a3a40; --text:#ececf0; --muted:#a4a4ae; --ok:#6fd38f; --bad:#ff8a80;
  --badbg:#3a2321; }} }}
* {{ box-sizing:border-box }}
body {{ margin:0; background:var(--bg); color:var(--text);
  font:15px/1.5 Inter, "Noto Sans", system-ui, sans-serif; }}
main {{ max-width:1100px; margin:0 auto; padding:32px 24px 64px }}
h1 {{ font-size:22px; font-weight:600; margin:0 0 4px }}
h2 {{ font-size:16px; font-weight:600; margin:32px 0 12px }}
.n {{ color:var(--muted); font-weight:400; font-variant-numeric:tabular-nums }}
.meta {{ color:var(--muted); display:flex; flex-wrap:wrap; gap:4px 24px; margin-bottom:20px }}
.meta b {{ color:var(--text); font-weight:500 }}
.verdict {{ font-size:18px; font-weight:600; padding:16px 0 8px;
  border-top:1px solid var(--border) }}
.verdict.used::before {{ content:""; display:inline-block; width:10px; height:10px;
  border-radius:50%; background:var(--bad); margin-right:10px }}
.stats {{ display:flex; flex-wrap:wrap; gap:8px 32px; margin:8px 0 4px }}
.stat b {{ display:block; font-size:24px; font-weight:600; font-variant-numeric:tabular-nums }}
.stat span {{ color:var(--muted); font-size:13px }}
.ok {{ color:var(--ok) }} .bad {{ color:var(--bad); background:var(--badbg);
  padding:8px 16px; border-radius:8px }} .bad ul {{ margin:4px 0 }}
.gal {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(220px,1fr)); gap:12px }}
figure {{ margin:0; background:var(--surface); border:1px solid var(--border);
  border-radius:12px; overflow:hidden }}
figure img {{ width:100%; display:block; aspect-ratio:16/10; object-fit:cover }}
figcaption {{ padding:6px 10px; font-size:13px; font-variant-numeric:tabular-nums;
  display:flex; justify-content:space-between; color:var(--muted) }}
a:focus-visible {{ outline:2px solid var(--accent); outline-offset:2px }}
table {{ width:100%; border-collapse:collapse }}
td {{ padding:5px 12px 5px 0; vertical-align:top; border-bottom:1px solid var(--border) }}
td.t {{ width:80px; color:var(--muted); font-variant-numeric:tabular-nums; white-space:nowrap }}
.mono {{ font-family:"JetBrains Mono", ui-monospace, monospace; font-size:13px;
  white-space:pre-wrap; word-break:break-word }}
.dim {{ color:var(--muted) }}
.note {{ color:var(--muted); font-size:13px }}
footer {{ margin-top:40px; color:var(--muted); font-size:12px }}
.accent {{ color:var(--accent) }}
</style></head><body><main>
<h1>{_e(tr['title'])} <span class=accent>·</span> {_e(session_id)}</h1>
<div class=meta>
<span>{_e(tr['from'])}: <b>{_when(started)}</b></span>
<span>{_e(tr['to'])}: <b>{_when(stopped) if stopped else _e(tr['running'])}</b></span>
<span>{_e(tr['duration'])}: <b>{_dur(started, stopped or time.time(), tr)}</b></span>
<span>{_e(tr['reason'])}: <b>{_e(tr.get('r.' + reason, reason))}</b></span>
<span>{_e(tr['platform'])}: <b>{_e(manifest.get('platform', ''))}</b></span>
</div>
<div class="verdict{' used' if used else ''}">{_e(tr['used'] if used else tr['unused'])}</div>
{f"<p class=dim>{_e(tr['first'])}: {_when(first)}</p>" if used else ""}
<div class=stats>{"".join(f"<div class=stat><b>{n}</b><span>{_e(lbl)}</span></div>"
                          for n, lbl in stats)}</div>
{integ}
{gallery("webcam", tr["webcam"])}
{gallery("screen", tr["screen"])}
<h2>{_e(tr['typed'])} <span class=n>{len(lines)}</span></h2>
{("<table>" + "".join(typed) + "</table>") if typed else f"<p class=dim>{_e(tr['typed_none'])}</p>"}
{f"<p class=note>{_e(tr['redacted'])}</p>" if redacted else ""}
{listing("process", tr["opened"], fmt_proc)}
{listing("window", tr["windows"], lambda d: _e(d.get("title", "")))}
{listing("device", tr["usb"], fmt_dev)}
<h2>{_e(tr['timeline'])} <span class=n>{len(timeline)}</span></h2>
<table><tr><td class=t><b>{_e(tr['time'])}</b></td><td><b>{_e(tr['event'])}</b></td>
<td><b>{_e(tr['detail'])}</b></td></tr>{"".join(timeline)}</table>
<footer>{_e(tr['generated'])}: {_when(time.time())} · sentinel</footer>
</main></body></html>
"""
    path.write_text(doc, encoding="utf-8")
