#!/usr/bin/env sh
# sentinel installer for Linux and macOS.
#
# Installs a root-owned copy of sentinel under /opt/sentinel and a launcher at
# /usr/local/bin/sentinel. sentinel runs as root, so its code must not be
# writable by your user account: anyone sitting at your unlocked session could
# otherwise edit it and get root. The launcher also starts Python with -E -s
# (ignores PYTHON* variables and per-user site-packages) for the same reason.
#
# Also installs (each can be skipped):
#   * the guard service (automatic arming)             --no-guard
#   * a polkit rule so arming from the tray needs no password (Linux)
#   * an app-menu entry and a tray icon at login        --no-tray
#
# Usage:
#   ./install.sh                 # install / upgrade
#   ./install.sh --with-capture  # also pip-install opencv + Pillow (webcam)
#   ./install.sh --no-guard --no-tray
#
# If the system Python already has `cryptography` (and `psutil`), nothing is
# downloaded: the package is copied as-is. Otherwise a root-owned virtualenv is
# created in /opt/sentinel/venv and dependencies come from PyPI.
set -eu

REPO_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PREFIX=/opt/sentinel
SHIM=/usr/local/bin/sentinel
WITH_CAPTURE=0
GUARD=1
TRAY=1

for arg in "$@"; do
    case "$arg" in
        --with-capture) WITH_CAPTURE=1 ;;
        --no-guard) GUARD=0 ;;
        --no-tray) TRAY=0 ;;
        -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

if [ "$(id -u)" -ne 0 ]; then
    echo ">> Root rights are needed; asking for them."
    if command -v sudo >/dev/null 2>&1; then exec sudo "$0" "$@"; fi
    if command -v pkexec >/dev/null 2>&1; then exec pkexec "$REPO_DIR/install.sh" "$@"; fi
    echo "Run this as root." >&2; exit 1
fi

OS=$(uname -s)
# A root-owned interpreter. Homebrew's python lives in a user-writable prefix,
# so on macOS prefer the system one.
PY=""
for c in /usr/bin/python3 /usr/local/bin/python3; do
    if [ -x "$c" ] && [ "$(stat -c %u "$c" 2>/dev/null || stat -f %u "$c")" = "0" ]; then
        PY=$c; break
    fi
done
[ -n "$PY" ] || { echo "Error: no root-owned python3 found (need 3.11+)." >&2; exit 1; }
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
    || { echo "Error: $PY is older than 3.11." >&2; exit 1; }

echo ">> Installing to $PREFIX"
rm -rf "$PREFIX/lib.new"
mkdir -p "$PREFIX/lib.new"
cp -R "$REPO_DIR/src/sentinel" "$PREFIX/lib.new/"
find "$PREFIX/lib.new" -name '__pycache__' -prune -exec rm -rf {} +
rm -rf "$PREFIX/lib"
mv "$PREFIX/lib.new" "$PREFIX/lib"

RUNPY="$PY"
if "$PY" -c 'import cryptography, psutil' 2>/dev/null && [ "$WITH_CAPTURE" -eq 0 ]; then
    echo ">> Using the system Python's packages (nothing downloaded)"
    rm -rf "$PREFIX/venv"
else
    echo ">> Creating a root-owned virtualenv (downloads dependencies)"
    "$PY" -m venv --system-site-packages "$PREFIX/venv"
    "$PREFIX/venv/bin/pip" install --quiet --upgrade pip
    "$PREFIX/venv/bin/pip" install --quiet "cryptography>=42" "psutil>=5.9"
    [ "$OS" = "Darwin" ] && "$PREFIX/venv/bin/pip" install --quiet "pynput>=1.7"
    [ "$WITH_CAPTURE" -eq 1 ] && "$PREFIX/venv/bin/pip" install --quiet \
        "opencv-python>=4.8" "Pillow>=10"
    RUNPY="$PREFIX/venv/bin/python"
fi

cat > "$PREFIX/run.py" <<EOF
import sys
sys.path.insert(0, "$PREFIX/lib")
from sentinel.cli import main
sys.argv[0] = "sentinel"
raise SystemExit(main())
EOF
chown -R 0:0 "$PREFIX"
chmod -R go-w "$PREFIX"

mkdir -p "$(dirname "$SHIM")"
cat > "$SHIM.tmp" <<EOF
#!/bin/sh
# sentinel launcher — root-owned code in $PREFIX, isolated interpreter.
exec $RUNPY -E -s $PREFIX/run.py "\$@"
EOF
chmod 0755 "$SHIM.tmp"
mv "$SHIM.tmp" "$SHIM"
echo ">> Launcher: $SHIM"

if [ "$OS" = "Linux" ]; then
    if [ -d /etc/polkit-1/rules.d ] || [ -d /usr/share/polkit-1 ]; then
        mkdir -p /etc/polkit-1/rules.d
        cat > /etc/polkit-1/rules.d/49-sentinel.rules <<'EOF'
// sentinel: arming from the tray is protective, so a local, active user may do
// it without a password. Disarming, reading evidence and settings still ask.
polkit.addRule(function (action, subject) {
    if (action.id == "org.freedesktop.policykit.exec" &&
        action.lookup("program") == "/usr/local/bin/sentinel" &&
        action.lookup("command_line") == "/usr/local/bin/sentinel on --reason gui -q" &&
        subject.local && subject.active) {
        return polkit.Result.YES;
    }
});
EOF
        echo ">> polkit rule: arming from the tray needs no password"
    fi
    APPS=/usr/share/applications
    mkdir -p "$APPS"
    cat > "$APPS/io.github.kaandgnsh.sentinel.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=sentinel
GenericName=Guard mode
GenericName[tr]=Nöbet modu
Comment=Guard your computer while you are away
Comment[tr]=Sen yokken bilgisayarını koru
Exec=sentinel gui
Icon=security-high
Categories=System;Security;Qt;
Keywords=guard;intruder;webcam;security;nöbet;güvenlik;
StartupNotify=false
EOF
    if [ "$TRAY" -eq 1 ]; then
        mkdir -p /etc/xdg/autostart
        cat > /etc/xdg/autostart/io.github.kaandgnsh.sentinel-tray.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=sentinel (tray)
Name[tr]=sentinel (tepsi)
Exec=sentinel gui --tray
Icon=security-high
NoDisplay=true
X-KDE-autostart-phase=2
X-GNOME-Autostart-enabled=true
EOF
        echo ">> Tray icon will start at login"
    else
        rm -f /etc/xdg/autostart/io.github.kaandgnsh.sentinel-tray.desktop
    fi
fi

if [ "$GUARD" -eq 1 ]; then
    echo ">> Guard service (automatic arming; idle until you enable an auto option)"
    "$SHIM" guard --install || echo "   could not install the guard service" >&2
fi

if [ -n "${SUDO_USER:-}${PKEXEC_UID:-}" ]; then
    # first elevated run: migrate an older per-user config, provision keys
    "$SHIM" status >/dev/null 2>&1 || true
fi

cat <<EOF

Installed sentinel $("$SHIM" --version 2>/dev/null | cut -d' ' -f2).
  sentinel            arm (first run sets itself up)
  sentinel --off      disarm
  sentinel gui        window + tray icon
  sentinel setup      change settings (or use the window)
EOF
