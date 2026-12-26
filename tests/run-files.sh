#!/usr/bin/env bash
# Tests iCloud Drive with the real rclone in a container (needs Docker and
# /dev/fuse). Apple's host names lead to tests/fake_apple.py there.
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
# The same package as in the ISO, see iso-builder/files/chroot_build.sh
VERSION=1.76.1
docker run --rm -i -v "$SRC":/src:ro -e VERSION="$VERSION" -e PYTHONDONTWRITEBYTECODE=1 \
    --device /dev/fuse --cap-add SYS_ADMIN --security-opt apparmor=unconfined \
    --add-host idmsa.apple.com:127.0.0.1 --add-host setup.icloud.com:127.0.0.1 --add-host www.icloud.com:127.0.0.1 \
    ubuntu:26.04 bash -s <<'INSIDE'
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -q >/dev/null
apt-get install -y -q --no-install-recommends curl ca-certificates openssl fuse3 python3-gi gir1.2-secret-1 \
    gnome-keyring dbus-daemon >/dev/null
cd /tmp
deb="rclone-v$VERSION-linux-amd64.deb"
curl -fsSO "https://downloads.rclone.org/v$VERSION/$deb"
curl -fsS "https://downloads.rclone.org/v$VERSION/SHA256SUMS" | grep " $deb\$" | sha256sum -c --quiet
dpkg -i "$deb" >/dev/null
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=test -keyout key.pem -out cert.pem \
    -addext subjectAltName=DNS:idmsa.apple.com,DNS:setup.icloud.com,DNS:www.icloud.com 2>/dev/null
cat key.pem cert.pem >both.pem
cp cert.pem /usr/local/share/ca-certificates/test.crt
update-ca-certificates >/dev/null 2>&1
python3 /src/tests/fake_apple.py both.pem &
useradd -m tester
install -d -m 700 -o tester /tmp/run
su tester -c 'cd /src; export XDG_RUNTIME_DIR=/tmp/run PATH=/src/tests/fake-bin:$PATH
    timeout 200 dbus-run-session -- bash -c "echo -n test | gnome-keyring-daemon --unlock --components=secrets >/dev/null 2>&1
    python3 tests/files_check.py || { echo --- log; tail -30 /tmp/run/unit-*.log; exit 1; }"'
INSIDE
