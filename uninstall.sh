#!/usr/bin/env sh
# Remove sentinel installed by install.sh (launcher + virtualenv).
# Your config and recorded evidence are left untouched.
set -eu

VENV="${SENTINEL_VENV:-$HOME/.local/share/sentinel/venv}"
SHIM="/usr/local/bin/sentinel"

echo ">> Removing launcher $SHIM"
if [ -e "$SHIM" ]; then
    if [ "$(id -u)" -eq 0 ]; then rm -f "$SHIM"
    elif command -v sudo >/dev/null 2>&1; then sudo rm -f "$SHIM"
    else echo "Remove $SHIM yourself (as root)." >&2; fi
fi

echo ">> Removing virtualenv $VENV"
rm -rf "$VENV"

cat <<EOF
Uninstalled. Config and evidence were NOT removed:
  config   : run 'sentinel' no longer works, but ~/.config/sentinel remains
  evidence : /var/lib/sentinel (Linux) / Library / ProgramData still holds sessions
Delete those manually if you want them gone.
EOF
