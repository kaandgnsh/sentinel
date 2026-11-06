# sentinel

**Guard mode for your own computer.** Arm it when you step away from your
machine. By default it's a **decoy**: your session stays **open and usable** —
the screen is *not* locked — but your private sites (bank, WhatsApp Web, email…)
are made to look **logged out**, so a snoop can poke around while sentinel
quietly records what they do (keyboard, mouse, and webcam snapshots) into an
**encrypted evidence store only you can open**. Disarm and your private
sessions come **right back** — nothing was deleted, only hidden.

Disarm with a **secret hotkey** or `sentinel --off`; it needs
**administrator/root rights** (and, in manual mode, your passphrase). Works on
**Linux, macOS, and Windows** behind one interface.

```
sentinel              # arm — on first run it configures itself and elevates
sentinel --off        # disarm
sudo sentinel report  # decrypt and review what happened
```

**Hands-free by default.** The first time you run `sentinel` it auto-generates a
passphrase, stores it in an admin-only file, and (if you didn't use `sudo`)
re-launches itself elevated — so there's nothing to type. In this mode disarming
needs **admin rights** (`sudo` / Administrator). Prefer a typed passphrase gate
instead? Run `sentinel setup --manual`.

Runs in **English or Turkish** (`sentinel setup --lang tr`, or `SENTINEL_LANG=tr`).

---

## Scope & ethics (read this)

sentinel is an **owner-operated, non-covert** tool for a machine **you own and
control**. It is deliberately armed by the operator; it does **not** hide that
it is running, hide its process, or exfiltrate anything over the network.

**Do not** use it to monitor other people, or install it on a device without the
explicit knowledge and consent of the person who uses that device. Recording
someone else's activity without consent is illegal in many places. That use is
not supported and is out of scope for this project.

---

## How it works

When you run `sentinel on` (elevated):

1. **Derives a 256-bit evidence key** (scrypt) from the passphrase (auto-
   generated in hands-free mode). The key lives only in the daemon's memory.
2. **Hides your private sessions reversibly** — quits browsers and moves the
   cookies **and** IndexedDB (WhatsApp Web's login lives there) for your
   configured domains into an admin-only vault. Those sites now look logged
   out; everything else is untouched. On disarm it's all moved back.
3. **Locks the OS secret store** (keychain / keyring / KWallet).
4. **Starts the recording daemon** as an admin/root-owned process, so an
   ordinary user cannot kill it.
5. **Leaves your screen unlocked** (decoy). Turn locking on in `setup` if you'd
   rather it lock.

While armed, it records keystrokes, mouse clicks/wheel, aggregated mouse
movement, and webcam snapshots (on first activity and/or on an interval — the
webcam is optional). Every sensitive record is sealed with AES-256-GCM; the
on-disk evidence is unreadable without your passphrase, even to root.

**Disarming** restores your private sessions and stops the daemon. Two ways:
a **secret hotkey** you set (optional — direct, or prompting for a passphrase),
or `sentinel --off` in a terminal. After a terminal disarm, sentinel clears the
screen and runs `fastfetch` so the terminal looks freshly opened. `sentinel
report` (elevated) decrypts the latest session and writes snapshots out as JPEGs.

### Per-platform specifics

| Capability        | Linux                                   | macOS                            | Windows                         |
|-------------------|-----------------------------------------|----------------------------------|---------------------------------|
| Input capture     | raw `/dev/input` (root, no extra deps)  | `pynput` (Input Monitoring perm) | `pynput`                        |
| Screen lock (opt) | `loginctl lock-sessions` / DBus         | CGSession suspend + display sleep| `LockWorkStation`               |
| Secret store lock | KWallet close / Secret Service lock     | `security lock-keychain`         | n/a (vault covers it)           |
| Webcam            | OpenCV                                   | OpenCV (Camera perm)             | OpenCV                          |

Secret-store locking is best-effort and depends on your desktop environment;
failures are logged, never fatal. On macOS grant the
terminal **Input Monitoring** and **Camera** permission in System Settings →
Privacy & Security.

## Install

**From a clone (recommended):** the install scripts create an isolated
virtualenv and a launcher at `/usr/local/bin/sentinel` so that both `sentinel`
and `sudo sentinel` resolve it.

```bash
# Linux / macOS
git clone https://github.com/kaandgnsh/sentinel && cd sentinel
./install.sh                 # core
./install.sh --with-capture  # + webcam (opencv) and off-Linux input (pynput)

# Windows (PowerShell, elevated for a system-wide command)
powershell -ExecutionPolicy Bypass -File .\install.ps1 [-WithCapture]
```

Uninstall with `./uninstall.sh` (leaves your config and evidence in place).

**Via pip/pipx** (once published): `pipx install "sentinel-guard[capture]"`.

Linux needs no `pynput`; it reads evdev directly. Reading `/dev/input` and the
admin-only evidence store is why arming/disarming run elevated — which the bare
`sentinel` command does for you (sudo/pkexec on Linux/macOS, a UAC prompt on
Windows). Hotkey combos are written in side-agnostic names (`CTRL`, `ALT`,
`SHIFT`, `META`, letters, `F1`…) so they work the same on every OS.

## Usage

```bash
# Arm before stepping away. First run self-configures and elevates:
sentinel
# equivalently: sudo sentinel on

# Disarm:
sentinel --off        # == sudo sentinel off

# Check state (no elevation needed):
sentinel status

# Review the last session (decrypts evidence):
sudo sentinel report
sudo sentinel report --session 20260106-193000 --out ~/sentinel-evidence

# Optional: customize once (domains to log out, language, manual passphrase):
sentinel setup --domains bank.example mail.example --lang tr
sentinel setup --manual          # require a typed passphrase to disarm
```

`sentinel setup` is optional in hands-free mode — the bare command provisions
itself. Use it to set private domains, language, or switch to a manual
passphrase.

Evidence lives in an admin-only directory: `/var/lib/sentinel` (Linux),
`/Library/Application Support/sentinel` (macOS), `C:\ProgramData\sentinel`
(Windows).

## Security model

- **Disarm needs admin.** The daemon is admin/root-owned (a normal user can't
  kill it) and the state file that stops it is admin-writable only.
- **Two unlock modes.** Hands-free (default): the passphrase is auto-generated
  and kept in an admin-only file, so the disarm gate is effectively admin
  rights. Manual (`setup --manual`): you type the passphrase, which is never
  stored (only a verifier is), giving an admin **and** passphrase gate.
- **Evidence is encrypted at rest** with AES-256-GCM under a scrypt-derived key.
- **Reversible, non-destructive.** Private-site sessions are moved to an
  admin-only vault, not deleted, and restored on disarm. The secret disarm
  hotkey is off by default; enable and configure it in `setup`.
- **Private-site caveat.** Logout covers cookies and IndexedDB (which covers
  WhatsApp Web). A site keeping its login purely in LocalStorage may need its
  domain plus a browser restart; file an issue if you hit one.
- **No network.** v1 never sends evidence anywhere; it stays on the machine.
- **Not a rootkit.** It does not hide itself. If you forget the passphrase, the
  evidence is unrecoverable by design.

## Development

```bash
git clone https://github.com/kaandgnsh/sentinel
cd sentinel
pip install -e ".[dev]"
pytest          # OS-agnostic unit + integration tests
ruff check .
```

Live capture/lock paths sit behind the `platforms/` interface and are
smoke-tested manually; the CI matrix (Ubuntu/macOS/Windows × Python 3.11–3.13)
runs the OS-agnostic suite. See `docs/superpowers/specs/` for the design spec.

## License

MIT — see [LICENSE](LICENSE).
