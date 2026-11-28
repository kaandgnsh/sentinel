#!/usr/bin/env sh
# Remove sentinel installed by install.sh: code, launcher, guard service,
# polkit rule, menu/tray entries.
#
# Your settings and recorded evidence are KEPT (state dir below) unless you pass
# --purge, which deletes them too — that cannot be undone.
set -eu

PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1

if [ "$(id -u)" -ne 0 ]; then
    if command -v sudo >/dev/null 2>&1; then exec sudo "$0" "$@"; fi
    echo "Run this as root." >&2; exit 1
fi

if [ -x /usr/local/bin/sentinel ]; then
    /usr/local/bin/sentinel status 2>/dev/null | grep -qiE 'ARMED|DEVREDE' && {
        echo "sentinel is armed — disarm first (sentinel --off)." >&2; exit 1; }
    /usr/local/bin/sentinel guard --uninstall >/dev/null 2>&1 || true
fi

rm -f /usr/local/bin/sentinel
rm -rf /opt/sentinel
rm -f /etc/polkit-1/rules.d/49-sentinel.rules
rm -f /usr/share/applications/io.github.kaandgnsh.sentinel.desktop
rm -f /etc/xdg/autostart/io.github.kaandgnsh.sentinel-tray.desktop

case "$(uname -s)" in
    Darwin) STATE="/Library/Application Support/sentinel" ;;
    *) STATE=/var/lib/sentinel ;;
esac
if [ "$PURGE" -eq 1 ]; then
    rm -rf "$STATE"
    echo "Removed sentinel, its settings and all evidence."
else
    echo "Removed sentinel. Settings and evidence are still in $STATE"
    echo "(run ./uninstall.sh --purge to delete them too)."
fi
