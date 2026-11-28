# sentinel

**Guard mode for your own computer.** Step away from your desk and arm it —
or let it arm itself when you go idle, close the lid, or walk off with your
phone. Your session stays **open** (it's a decoy), but your private sites
(WhatsApp Web, mail, bank…) look **logged out**, and whoever sits down is
quietly recorded — keystrokes, webcam photos, screenshots, programs they open,
USB sticks they plug in, wrong passwords they try — into an **encrypted,
tamper-evident** evidence store only you can open. Disarm and your sessions
come straight back.

Linux · Windows · macOS — one tool, a CLI and a tray app.

![Status page](docs/screenshots/status.png)

```
sentinel              # arm (first run sets itself up, asks for admin)
sentinel --off        # disarm
sentinel gui          # window + tray icon
sentinel report --open   # decrypt the last session and open the report
```

---

## Scope & ethics (read this)

sentinel is an **owner-operated, non-covert** tool for a machine **you own and
use**. It does not hide its process, its files or its tray icon, and it never
sends anything over the network.

**Do not** use it to monitor other people or install it on a device without the
explicit knowledge and consent of whoever uses it. Recording someone else's
activity without consent is illegal in many places. That use is not supported
and is out of scope for this project.

---

## What it does

**When armed** (by you, the tray, or automatically):

1. **Hides your private sessions, reversibly.** Browsers are asked to quit, then
   the cookies *and* per-site storage (IndexedDB — where WhatsApp Web keeps its
   login) of the domains you list are moved into an admin-only vault. Those
   sites now look logged out; every other site keeps working. Chrome, Chromium,
   Brave, Edge, Vivaldi, Opera, Firefox, LibreWolf, Floorp and Zen (native,
   Flatpak and Snap) are supported.
2. **Locks the password store** (KWallet / GNOME Keyring / macOS keychain).
3. **Starts the recorder** as an admin-owned process an ordinary user can't
   kill. It records:
   - keyboard and mouse (movement aggregated) — the report turns key presses
     back into **typed text** (US and Turkish Q layouts on Linux);
   - **webcam photos** on first activity, on every wrong password, and
     optionally on an interval;
   - **screenshots** on first activity, then every N seconds *while the machine
     is being used* (not over and over of an idle screen);
   - **programs started**, **active window titles**, **USB devices** plugged
     in or removed, **failed authentication** (sudo, lock screen, Windows
     logon).
4. Leaves your screen **unlocked** (decoy). Locking is a setting.

**When disarmed**, the recorder stops, browsers the intruder opened are closed,
and your sessions are put back exactly as they were. Disarm from the tray, with
`sentinel --off`, or with a **secret hotkey** (optionally followed by a
passphrase prompt). A terminal disarm clears the screen afterwards and shows
the activity summary as a notification instead.

### The report

`sentinel report --open` (or **Open report** in the window) decrypts a session
into a single HTML page: verdict first, then webcam photos, screenshots, typed
text, programs, windows, USB devices and the full timeline — plus an
**integrity check**. Keys you typed while disarming (your own sudo/polkit
password) are left out of the transcript.

![Report](docs/screenshots/report.png)

### Automatic arming

`sentinel guard` is a small background service (systemd / Task Scheduler /
launchd) that arms for you:

| Trigger | How | Platforms |
|---|---|---|
| **Idle** for N minutes | last-input time (a playing video that inhibits idle blocks it) | Linux, Windows, macOS |
| **Lid close / sleep** | systemd sleep hook; plus "just woke up" detection everywhere | all (hook: Linux) |
| **Phone out of range** | Bluetooth `l2ping` / connection state of your paired phone | Linux |
| **Restart while armed** | recording resumes after boot | all |

Optionally, the phone coming back disarms (off by default: Bluetooth addresses
can be spoofed). After any disarm a full idle period must pass before
idle-arming again, so it never re-arms the moment you're back. While not armed
the guard only tracks *when* the last input happened — never what was typed.

![Automatic page](docs/screenshots/automatic.png)

---

## Security model

- **Arming needs no passphrase; reading needs it.** Setup creates an X25519 key
  pair. Each session gets a random AES-256 key that is wrapped to the public
  key, so the recorder (and the guard service) can record without knowing your
  passphrase, while only the passphrase holder can unwrap the private key and
  read a session. Changing the passphrase re-seals the same key pair, so older
  sessions stay readable.
- **Evidence is encrypted at rest** (AES-256-GCM per record) and
  **tamper-evident**: every record is chained to the previous one, every photo
  is hash-bound to its log entry, and the closing record is sealed. A removed,
  reordered, truncated or swapped record shows up in the report. (Root can
  still delete a whole session — local storage can't prevent that.)
- **Everything security-relevant is admin-only**: settings, the passphrase
  verifier, the armed flag, the vault and the evidence live in
  `/var/lib/sentinel` (Linux), `/Library/Application Support/sentinel` (macOS)
  or `C:\ProgramData\sentinel` (Windows, ACL-restricted to Administrators and
  SYSTEM). Someone using your unlocked session can't switch recording off,
  change settings, or stop the recorder. Status and settings are mirrored
  world-readable *without* secrets so the tray app works unprivileged.
- **The code that runs as root is root-owned.** The installer copies sentinel
  to `/opt/sentinel` (or `%ProgramFiles%\sentinel`) and starts Python with
  `-E -s`, so nothing in your home directory or environment can inject code.
- **Two unlock modes.** *Hands-free* (default): a random passphrase is kept in
  an admin-only file; disarming and reading need admin rights.
  *Manual* (`sentinel setup --manual`): you type the passphrase, which is never
  stored — disarming needs admin rights **and** the passphrase.
- **Reversible and crash-safe.** The vault records each step before it
  happens; a crash, reboot or double-arm never loses a hidden session, and a
  failed restore is kept for retry.

---

## Install

**Linux / macOS** (needs Python ≥ 3.11 and `cryptography`; `PySide6` for the
window, OpenCV for the webcam, Pillow to compress screenshots):

```bash
git clone https://github.com/kaandgnsh/sentinel && cd sentinel
./install.sh                  # asks for root; uses system packages if present
./install.sh --with-capture   # + pip-install opencv & Pillow into a private venv
./install.sh --no-guard --no-tray
```

It installs the launcher `/usr/local/bin/sentinel`, the guard service, an app
menu entry, a tray icon at login, and a polkit rule that lets the active local
user **arm** from the tray without a password (disarming, reports and settings
still ask). On Arch/CachyOS: `pacman -S python-cryptography python-psutil
pyside6 python-opencv python-pillow` first and nothing is downloaded.

**Windows** (PowerShell; asks for Administrator):

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -WithCapture
```

Uninstall with `./uninstall.sh` / `uninstall.ps1` — settings and evidence are
kept unless you add `--purge` / `-Purge`.

On **macOS** grant your terminal (and Python) *Input Monitoring*, *Camera*,
*Screen Recording* and *Automation* in System Settings → Privacy & Security.

## Usage

```bash
sentinel                       # arm (== sentinel on)
sentinel --off                 # disarm
sentinel status                # state (no admin needed)
sentinel sessions              # recorded sessions with an activity summary
sentinel report [--session ID] [--open | --html] [--out DIR]
sentinel purge --days 30       # delete old sessions;  sentinel delete ID
sentinel gui [--tray]          # window / tray icon

sentinel setup                 # interactive wizard
sentinel setup --domains web.whatsapp.com mail.google.com --lang tr
sentinel setup --idle 10 --on-sleep --bluetooth AA:BB:CC:DD:EE:FF
sentinel setup --hotkey CTRL+ALT+SHIFT+K --retention 30 -y
sentinel setup --manual        # require a typed passphrase
sentinel guard --install | --uninstall | --status
```

Runs in **English or Turkish** (`--lang tr`, or `SENTINEL_LANG=tr`). Hotkeys use
side-agnostic names (`CTRL`, `ALT`, `SHIFT`, `META`, letters, `F1`…) and work the
same on every OS.

![Settings page](docs/screenshots/settings.png)

### Per-platform details

| | Linux | Windows | macOS |
|---|---|---|---|
| Keyboard / mouse | raw evdev (root, no extra deps) | pynput | pynput |
| Screenshots | spectacle, grim, gnome-screenshot, scrot | Pillow / GDI | `screencapture` |
| Active window | kdotool (KDE Wayland), xdotool (X11) | Win32 | System Events |
| USB | udev | removable drives | `/Volumes` |
| Failed passwords | journal (PAM, sudo, lock screen) | Security log 4625 | unified log |
| Password store lock | KWallet / Secret Service | — | keychain |
| Idle / inhibit | evdev + logind / KDE PowerManagement | GetLastInputInfo, `powercfg` | HIDIdleTime, `pmset` |
| Service | systemd (+ sleep hook) | Task Scheduler | launchd |

Linux is developed and tested on KDE Plasma 6 (Wayland). Windows and macOS
backends are written against the documented APIs and covered by CI unit tests,
but have had less real-world use — reports welcome.

## Development

```bash
pip install -e ".[dev,gui]"
pytest          # the suite never touches the real desktop or state dir
ruff check .
SENTINEL_GUI_SAMPLE=1 sentinel gui   # window with sample data
```

`SENTINEL_STATE_DIR=/tmp/x` relocates all state (handy for experiments).

## License

MIT — see [LICENSE](LICENSE).
