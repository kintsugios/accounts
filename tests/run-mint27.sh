#!/usr/bin/env bash
# Runs the tests in an ubuntu:26.04 container with the Clockenstein and the
# Thunderbird of Linux Mint 27 and the newest MailCraft (needs Docker).
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
docker run --rm -i -v "$SRC":/src:ro ubuntu:26.04 bash -s <<'INSIDE'
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
mint=http://packages.linuxmint.com
apt-get update -q >/dev/null
apt-get install -y -q --no-install-recommends curl ca-certificates >/dev/null
# The packages are only used in this container. Their checksums come from Mint's index.
cd /tmp
index="$(for part in main upstream; do curl -fsS $mint/dists/adrien/$part/binary-amd64/Packages.gz | gunzip; echo; done)"
for package in python3-xapp clockenstein-daemon clockenstein-calendar xapp-symbolic-icons thunderbird; do
    read -r file sum < <(awk -v RS= -v p="$package" '$0 ~ "^Package: " p "\n" {
        for (i = 1; i < NF; i++) { if ($i == "Filename:") f = $(i+1); if ($i == "SHA256:") s = $(i+1) } print f, s; exit }' <<<"$index")
    curl -fsS -o "$package.deb" "$mint/$file"
    echo "$sum $package.deb" | sha256sum -c --quiet
done
# The same file as the installer takes, see iso-builder/files/software/catalog.json
release="$(curl -fsS -o /dev/null -w '%{redirect_url}' https://github.com/UCSLabs/mailcraft/releases/latest)"
version="${release##*/v}"
curl -fsSL --remote-name-all "${release/tag/download}/"{SHA256SUMS.txt,"mailcraft-$version-linux-x86_64.deb"}
sha256sum -c --quiet --ignore-missing SHA256SUMS.txt
echo "MailCraft $version"
apt-get install -y -q --no-install-recommends ./*.deb xvfb xauth libegl1 libegl-mesa0 libgl1-mesa-dri \
    evolution-data-server gir1.2-edataserver-1.2 \
    gir1.2-gtk-3.0 gir1.2-secret-1 gir1.2-ebook-1.2 python3-gi gnome-keyring dbus-daemon >/dev/null
useradd -m tester
su tester -c /src/tests/run.sh
INSIDE
