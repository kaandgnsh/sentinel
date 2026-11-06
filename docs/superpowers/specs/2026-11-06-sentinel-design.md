# sentinel — Design Spec

Date: 2026-11-06
Status: Approved (initial build)

## Purpose

`sentinel` is a **guard mode for your own computer**. You run `sentinel on`
before stepping away. It locks the screen, logs you out of sensitive sites,
and — if someone touches the machine — records their activity (keystrokes,
mouse, and a webcam photo on a failed unlock) into an **encrypted evidence
store only you can open**. It can only be disarmed by someone with
administrator/root rights **and** the disarm passphrase you set at setup.

This is an *owner-operated, non-covert* tool. The operator of the machine
arms it deliberately; it does not hide that it is running, and it is not for
monitoring other people. See `README.md` "Scope & ethics".

## Non-goals

- Not stalkerware: never for installing on someone else's device covertly.
- Not a rootkit: it does not hide its process, files, or that it is armed.
- Not remote surveillance: v1 stores evidence locally; no network exfiltration.

## Success criteria

1. `sentinel setup` establishes a disarm passphrase and config.
2. `sentinel on` (elevated) arms: lock screen, lock secret store, log out of
   configured private domains, start recording. A non-admin user cannot stop
   recording.
3. On a failed unlock attempt, a webcam photo is captured (where supported).
4. `sentinel off` (elevated) requires the passphrase, stops recording.
5. `sentinel report` (elevated + passphrase) decrypts and summarizes the last
   session; evidence at rest is unreadable without the passphrase.
6. Works on Linux, macOS, Windows behind one platform interface.

## Architecture

```
cli.py            argparse front-end: setup / on / off / status / report
engine.py         arm & disarm orchestration; writes state file
recorder.py       runs in the armed daemon: input + webcam -> evidence
evidence.py       append-only encrypted session store (AES-GCM per record)
crypto.py         scrypt KDF; passphrase verifier; AES-GCM helpers
config.py         JSON config load/save (user config dir)
paths.py          per-OS config dir + admin-only state/evidence dir
privilege.py      is_elevated() / require_elevated()
keymap.py         Linux evdev keycode -> readable name
platforms/
  base.py         Platform interface (abstract)
  linux.py        evdev input, loginctl/qdbus lock, journald fail-watch, kwallet
  macos.py        pynput input, CGSession lock, log-stream fail-watch, keychain
  windows.py      pynput input, LockWorkStation, Event 4625 fail-watch
browsers/
  chromium.py     clear cookies for domains from Chromium "Cookies" sqlite
  firefox.py      clear cookies for domains from Firefox "cookies.sqlite"
```

### Platform interface (`platforms/base.py`)

```
class Platform:
    name: str
    def is_elevated() -> bool
    def state_dir() -> Path                      # admin-only
    def lock_screen() -> bool
    def lock_secrets() -> bool
    def start_input_capture(sink) -> CaptureHandle
    def start_unlock_watch(on_failed_unlock) -> WatchHandle
    def capture_webcam(dest: Path) -> bool        # shared opencv helper by default
    def browser_profiles() -> list[BrowserProfile]
```

`get_platform()` returns the concrete implementation for the running OS.

### Input capture per OS

- **Linux (Wayland/X11):** global capture needs root, so read `/dev/input/event*`
  directly (24-byte `input_event` struct, stdlib only) and name keys via
  `keymap.py`. No third-party dependency.
- **macOS / Windows:** `pynput` global listeners (need Input Monitoring on mac).

Mouse movement is aggregated (default 100 ms) so logs stay small; clicks and
keys are recorded individually.

### Unlock-failure detection (webcam trigger)

Real security barrier = the native OS screen lock. Detecting a *failed* unlock:
- Linux: follow `journalctl -f`, match PAM / kscreenlocker auth-failure lines.
- Windows: poll Security log for event 4625 (failed logon).
- macOS: `log stream` for authentication-failure messages.

All best-effort; failures are logged, not fatal. On a match → `capture_webcam`.

### Evidence & crypto

- State/evidence dir is admin-only: `/var/lib/sentinel` (Linux),
  `/Library/Application Support/sentinel` (macOS), `C:\ProgramData\sentinel`
  (Windows).
- At `on`, the passphrase is verified and an AES-256 key is derived via scrypt;
  the daemon keeps it in memory only. Each evidence record is a line of
  base64(`nonce` + AES-GCM ciphertext). The key is never written to disk.
- `report` re-derives the key from the passphrase to decrypt.

### Disarm = admin + passphrase

`on` spawns the recorder as a detached child of the elevated CLI, so the daemon
is admin/root-owned and a normal user cannot kill it. `off` must also run
elevated and must supply the passphrase (verified against the scrypt verifier)
before it signals the daemon to stop. State file records session id + daemon pid.

### Browser logout

On arm: quit target browsers, then delete cookie rows whose host matches any
configured `private_domains` from each discovered profile's cookie DB
(Chromium `cookies.host_key`, Firefox `moz_cookies.host`). Other sites are left
untouched, so the browser still looks normal. Operates only while the browser
is closed.

## Testing

OS-agnostic units are covered by pytest and run in CI on ubuntu/macos/windows:
- `crypto`: KDF determinism, verify pass/fail, encrypt→decrypt round-trip, tamper
  detection.
- `config`: defaults, round-trip, passphrase set/verify.
- `evidence`: write→read round-trip, wrong key fails.
- `browsers`: cookie clearing against a temp sqlite (both schemas), domain match
  boundaries (subdomain yes, unrelated no).
- `keymap`: known codes map, unknown codes degrade to `KEY_<n>`.
- `platform selection`: `get_platform()` returns the right class per `sys.platform`.

Live capture/lock paths are behind the platform interface and are smoke-tested
manually (documented in README); they are not asserted in CI.

## Future (out of scope for v1)

Service/launchd/systemd install helpers; optional encrypted remote backup of
evidence; configurable overlay lock; per-key layout decoding on Linux.
