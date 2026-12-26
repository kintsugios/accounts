#!/usr/bin/env bash
# Runs the tests on a session bus, keyring and home directory of their own.
# Neither your accounts nor iCloud are touched.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "${1:-}" != --inside ]]; then
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT
    mkdir -m 700 "$tmp/run"
    env -u DISPLAY -u WAYLAND_DISPLAY -u GNOME_KEYRING_CONTROL -u DBUS_SESSION_BUS_ADDRESS \
        HOME="$tmp" XDG_RUNTIME_DIR="$tmp/run" XDG_CONFIG_HOME="$tmp/config" XDG_DATA_HOME="$tmp/data" \
        XDG_CACHE_HOME="$tmp/cache" GSETTINGS_BACKEND=memory PYTHONDONTWRITEBYTECODE=1 \
        timeout 200 dbus-run-session -- "$0" --inside
    exit
fi
echo -n test | gnome-keyring-daemon --unlock --components=secrets >/dev/null 2>&1
exec python3 -m unittest discover -s tests -v
