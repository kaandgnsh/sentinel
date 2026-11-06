# sentinel

**Guard mode for your own computer.** Arm it when you step away from your
machine. It locks the screen, logs you out of the sites you care about, and — if
someone touches the machine while you're gone — records what they do (keyboard,
mouse, and a webcam snapshot on a failed unlock) into an **encrypted evidence
store that only your passphrase can open**.

It can only be disarmed by someone who has **administrator/root rights _and_ the
passphrase you set**. Works on **Linux, macOS, and Windows** behind one
interface.

```
sentinel setup        # once: set your disarm passphrase + options
sudo sentinel on      # arming: lock + log out + start recording
sudo sentinel off     # disarming: passphrase required
sudo sentinel report  # decrypt and review what happened
```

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

1. **Verifies the passphrase** and derives a 256-bit evidence key (scrypt). The
   key lives only in the running daemon's memory and is never written to disk.
2. **Logs out of private sites** — quits browsers and deletes cookies for the
   domains you configured (and only those), so your bank/email appear logged
   out while other sites look normal.
3. **Locks the OS secret store** (keychain / keyring / KWallet).
4. **Starts the recording daemon** as an admin/root-owned process, so an
   ordinary user cannot kill it.
5. **Locks the screen** using the native lock.

While armed, it records keystrokes, mouse clicks/wheel, aggregated mouse
movement, and — on a detected failed unlock attempt — a webcam snapshot. Every
sensitive record is sealed with AES-256-GCM; the on-disk evidence is unreadable
without your passphrase, even to root.

`sentinel off` (elevated) requires the passphrase, then flips the admin-only
state file; the daemon notices and stops. `sentinel report` (elevated +
passphrase) decrypts the latest session, summarizes the events, and writes the
webcam snapshots out as JPEGs.

### Per-platform specifics

| Capability        | Linux                                   | macOS                            | Windows                         |
|-------------------|-----------------------------------------|----------------------------------|---------------------------------|
| Input capture     | raw `/dev/input` (root, no extra deps)  | `pynput` (Input Monitoring perm) | `pynput`                        |
| Screen lock       | `loginctl lock-sessions` / DBus         | CGSession suspend + display sleep| `LockWorkStation`               |
| Secret store lock | KWallet close / Secret Service lock     | `security lock-keychain`         | n/a (cookie clearing covers it) |
| Failed-unlock → cam | journald (PAM / locker)              | unified `log stream`             | Security event 4625 poll        |
| Webcam            | OpenCV                                   | OpenCV (Camera perm)             | OpenCV                          |

Unlock-failure detection and secret-store locking are best-effort and depend on
your desktop environment; failures are logged, never fatal. On macOS grant the
terminal **Input Monitoring** and **Camera** permission in System Settings →
Privacy & Security.

## Install

```bash
pipx install sentinel-guard          # recommended
# or
pip install sentinel-guard
```

To actually capture on a live machine, install the capture backends too:

```bash
pipx install "sentinel-guard[capture]"   # pulls opencv (+ pynput off-Linux)
```

(Linux needs no `pynput`; it reads evdev directly. Reading `/dev/input` and the
admin-only evidence store is why `on`/`off`/`report` run under `sudo`.)

## Usage

```bash
# One-time configuration (run as your normal user):
sentinel setup
#   prompts for a disarm passphrase and the private domains to log out of.
# Non-interactive:
sentinel setup --domains bank.example mail.example --no-webcam

# Arm before stepping away (elevated):
sudo sentinel on

# Check state (no elevation needed):
sentinel status

# Disarm — passphrase required:
sudo sentinel off

# Review the last session (decrypts evidence):
sudo sentinel report
sudo sentinel report --session 20260106-193000 --out ~/sentinel-evidence
```

Evidence lives in an admin-only directory: `/var/lib/sentinel` (Linux),
`/Library/Application Support/sentinel` (macOS), `C:\ProgramData\sentinel`
(Windows).

## Security model

- **Disarm needs admin + passphrase.** The daemon is admin/root-owned (a normal
  user can't kill it) and the state file that stops it is admin-writable only.
- **Evidence is encrypted at rest** with AES-256-GCM under a scrypt-derived key;
  the passphrase is never stored, only a verifier (salt + tag).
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
