#!/usr/bin/env sh
# sentinel installer for Linux and macOS.
#
# Creates an isolated virtualenv, installs sentinel into it, and drops a small
# launcher at /usr/local/bin/sentinel so that BOTH `sentinel` and
# `sudo sentinel` resolve it (/usr/local/bin is on sudo's secure_path).
#
# Usage:
#   ./install.sh                 # core install
#   ./install.sh --with-capture  # also install webcam support (opencv)
#
# Env overrides:
#   SENTINEL_VENV   venv location (default: ~/.local/share/sentinel/venv)
set -eu

REPO_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
VENV="${SENTINEL_VENV:-$HOME/.local/share/sentinel/venv}"
SHIM="/usr/local/bin/sentinel"
WITH_CAPTURE=0

for arg in "$@"; do
    case "$arg" in
        --with-capture) WITH_CAPTURE=1 ;;
        -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

PY=$(command -v python3 || command -v python || true)
[ -n "$PY" ] || { echo "Error: python3 not found." >&2; exit 1; }

echo ">> Creating virtualenv at $VENV"
"$PY" -m venv "$VENV"
"$VENV/bin/pip" install --quiet --upgrade pip

if [ "$WITH_CAPTURE" -eq 1 ]; then
    echo ">> Installing sentinel + capture backends (this downloads opencv)"
    "$VENV/bin/pip" install "${REPO_DIR}[capture]"
else
    echo ">> Installing sentinel"
    "$VENV/bin/pip" install "$REPO_DIR"
fi

echo ">> Installing launcher to $SHIM (may ask for your password)"
TMP=$(mktemp)
cat > "$TMP" <<EOF
#!/usr/bin/env sh
exec "$VENV/bin/sentinel" "\$@"
EOF
chmod 0755 "$TMP"
if [ "$(id -u)" -eq 0 ]; then
    install -m 0755 "$TMP" "$SHIM"
elif command -v sudo >/dev/null 2>&1; then
    sudo install -m 0755 "$TMP" "$SHIM"
else
    echo "No root method found; copy it yourself:" >&2
    echo "  install -m0755 $TMP $SHIM   (as root)" >&2
    exit 1
fi
rm -f "$TMP"

cat <<EOF

Installed. Next steps:
  1) sentinel setup        # set your disarm passphrase + private domains
  2) sudo sentinel         # arm (lock + log out + record)
     sudo sentinel --off   # disarm (passphrase required)
EOF
