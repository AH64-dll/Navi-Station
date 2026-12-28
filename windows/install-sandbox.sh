#!/bin/bash
# Optional initial provisioning for Debian 13 on WSL2. Refuse any existing profile.
set -euo pipefail
umask 077
test "$(id -u)" = 0
test "$#" = 1 && test -f "$1" && test ! -L "$1" || { echo "Expected a trusted Linux navid build" >&2; exit 2; }
binary=$(realpath "$1")
root=/var/lib/navi-windows
if test -e "$root" || test -L "$root" || getent passwd 61041 || getent group 61041; then
    echo "Existing private workspace or UID/GID collision. No changes made." >&2
    exit 1
fi
test "$(dpkg --print-architecture)" = amd64
grep -q '^VERSION_ID="13"' /etc/os-release
build=$(mktemp -d /var/tmp/navi-private.XXXXXXXX)
cd "$build"
trap 'cd /; if [[ $build =~ ^/var/tmp/navi-private\.[A-Za-z0-9]{8}$ && ! -L $build ]]; then rm -rf -- "$build"; fi' EXIT
apt-get download bubblewrap firefox-esr libevent-2.1-7t64 xserver-xephyr libxcb-xv0
for pkg in ./*.deb; do dpkg-deb -x "$pkg" extracted; done
mkdir -m 700 private
install -d -m 755 private/runtime
install -m 755 "$binary" private/runtime/navid
install -m 755 extracted/usr/bin/bwrap private/runtime/bwrap
install -m 755 extracted/usr/bin/Xephyr private/runtime/Xephyr
install -m 644 extracted/usr/lib/x86_64-linux-gnu/libxcb-xv.so.0 private/runtime/libxcb-xv.so.0
cp -a extracted/usr/lib/firefox-esr private/runtime/
cp -L extracted/usr/lib/x86_64-linux-gnu/libevent-2.1.so.7 private/runtime/firefox-esr/
chown 61041:61041 private
mv -T --no-clobber private "$root"
test ! -e private
echo "Private runtime installed. Start Sandbox in Navi to verify it."
