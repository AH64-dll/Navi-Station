#!/bin/bash
# Make a personal-data-free Navi OS disk from a flattened one.
# Usage (root, Linux or WSL): clean_image.sh SOURCE.qcow2 OUTPUT.qcow2
# SOURCE is only ever opened as a read-only backing file.
set -euo pipefail
export PATH="$PATH:/usr/sbin:/sbin"
src=$(realpath "$1"); out=$(realpath -m "$2")
[ ! -e "$out" ] || { echo "Output already exists" >&2; exit 1; }
before=$(stat -c '%s %Y' "$src")
work=$(mktemp -d /root/navi-clean.XXXXXX); root=$work/root; home=$work/home; boot=$work/boot
mkdir "$root" "$home" "$boot"
nbd=/dev/nbd0; attached=; loops=()
unmount() {
    cd /
    for m in "$boot" "$home" "$root"; do if mountpoint -q "$m"; then umount "$m"; fi; done
    for l in "${loops[@]}"; do losetup -d "$l"; done
    loops=()
    if [ -n "$attached" ]; then qemu-nbd -d $nbd >/dev/null; attached=; fi
}
finish() {
    unmount
    # Never delete recursively: a mount left behind must stop the cleanup.
    rm -f "$work/overlay.qcow2"
    rmdir "$root" "$home" "$boot" "$work"
}
trap finish EXIT
modprobe nbd
[ "$(cat /sys/block/nbd0/size)" = 0 ] || { echo "$nbd is in use" >&2; exit 1; }
qemu-img create -q -f qcow2 -F qcow2 -b "$src" "$work/overlay.qcow2"
qemu-nbd -c $nbd --discard=unmap --detect-zeroes=unmap "$work/overlay.qcow2"; attached=1
for _ in $(seq 50); do [ "$(cat /sys/block/nbd0/size)" != 0 ] && break; sleep .1; done
# Fixed LVM layout of the image: 4 MiB extents from this offset.
base=2150629376; extent=4194304
part() { losetup -f --show -o "$1" --sizelimit "$2" $nbd; }
rl=$(part $base $((7935 * extent))); loops+=("$rl")
sl=$(part $((base + 7935 * extent)) $((1792 * extent))); loops+=("$sl")
hl=$(part $((base + 9727 * extent)) $((6144 * extent))); loops+=("$hl")
bl=$(part $((4096 * 512)) $((4194304 * 512))); loops+=("$bl")
[ "$(blkid -o value -s TYPE "$rl")" = ext4 ] && [ "$(blkid -o value -s TYPE "$hl")" = xfs ]
mount -t ext4 "$rl" "$root"; mount -t xfs -o nouuid "$hl" "$home"; mount -t ext4 "$bl" "$boot"
P=$home/pilot
test -x "$root/usr/local/sbin/navi-seed" && test -d "$P/.t3"

# Identities, access and history.
rm -f "$root"/etc/ssh/ssh_host_* "$root/root/.ssh/authorized_keys" "$P/.ssh/authorized_keys"
rm -rf "$root"/var/lib/tailscale/* "$root"/var/lib/cloud/* "$root"/var/lib/landscape/* "$root"/var/log/installer
find "$root/var/log" -type f -delete
: > "$root/etc/machine-id"
rm -f "$root/var/lib/systemd/random-seed" "$root/var/lib/systemd/credential.secret" "$root"/root/.*_history "$P"/.*_history "$P/.viminfo"
rm -rf "$P/.t3/userdata/secrets" "$P/.t3/userdata/server-owner-machines" "$P/.t3/userdata/logs" "$P/.t3/userdata/attachments"
rm -f "$P"/.t3/userdata/{anonymous-id,environment-id,telemetry-health.json} "$P"/.t3/userdata/*.sqlite* "$P/.t3/usage-host-id"
rm -f "$P"/.codex/*.sqlite* "$P/.codex/installation_id" "$P/.claude.json" "$P/.config/t3os/vncpasswd"
rm -rf "$P"/.codex/{.tmp,tmp} "$P"/.claude/{backups,debug,projects,sessions,session-env} "$P/.config/google-chrome" "$P/.cache/t3os" "$P/.cache/claude"
rm -rf "$root"/var/cache/apt/archives/*.deb "$root"/var/lib/apt/lists/* "$root"/var/lib/swcatalog/* "$root"/tmp/* "$root"/var/tmp/*

# The window logs in by itself, so nobody needs a password and none is stored.
sed -i 's|^pilot:[^:]*:|pilot:!*:|' "$root/etc/shadow"
[ ! -e "$root/etc/shadow-" ] || cp --preserve=mode,ownership "$root/etc/shadow" "$root/etc/shadow-"
mkdir -p "$root/etc/systemd/system/getty@tty1.service.d" "$root/etc/systemd/system/user@1000.service.d"
cat > "$root/etc/systemd/system/getty@tty1.service.d/navi.conf" <<'U'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin pilot --noclear %I $TERM
U
# Agent jobs do not need the T3 desktop. Navi VM passes this credential for them.
cat > "$root/etc/systemd/system/user@1000.service.d/navi.conf" <<'U'
[Unit]
ConditionCredential=!navi.job
U
echo navi-os > "$root/etc/hostname"
sed -i 's/navi-pilot/navi-os/g' "$root/etc/hosts"
touch "$P/.hushlogin"
cat > "$root/etc/profile.d/navi-os.sh" <<'U'
# Greeting for the Navi OS window. Other shells stay quiet.
if [ "$(tty)" = /dev/tty1 ] && [ -z "$NAVI_GREETED" ]; then
    export NAVI_GREETED=1
    printf '\033[2J\033[H\033[1;36m  Navi OS %s\033[0m\n\n' "$(cat /etc/navi-os/image-version)"
    if ip route 2>/dev/null | grep -q ^default; then
        printf '  Internet is on. You can use codex, claude and other tools here.\n'
    else
        printf '  Offline. To use the internet, turn it on in Navi: Settings, Virtual machine, Navi OS.\n'
    fi
    printf '  To shut down, type: \033[1msudo poweroff\033[0m\n\n'
fi
U
for unit in ssh.service ssh.socket net-watchdog.timer t3os-tailscale.service; do
    ln -sfn /dev/null "$root/etc/systemd/system/$unit"
done

# Agent jobs run as another account that cannot read pilot's home.
node=$(ls -d "$P"/.local/share/vite-plus/js_runtime/node/*/ | sort -V | tail -1)
mkdir -p "$root/opt/navi-node"
cp -a --no-preserve=ownership "$node"/. "$root/opt/navi-node/"
for tool in node npm npx; do ln -sfn "/opt/navi-node/bin/$tool" "$root/usr/local/bin/$tool"; done
for tool in uv uvx just; do [ ! -f "$P/.local/bin/$tool" ] || install -m 755 "$P/.local/bin/$tool" "$root/usr/local/bin/$tool"; done
chroot "$root" /opt/navi-node/bin/node --version

mkdir -p "$root/etc/navi-os"
echo "0.1.1" > "$root/etc/navi-os/image-version"
# Give unused blocks back so deleted data is not carried along.
fstrim "$root"; fstrim "$home"; fstrim "$boot"
sync
# The old swap contents can hold anything the machine had in memory.
blkdiscard -z "$sl"; mkswap -q "$sl"
unmount
qemu-img check -q "$work/overlay.qcow2"
qemu-img convert -p -W -m 6 -O qcow2 -c -o compression_type=zstd,cluster_size=65536 "$work/overlay.qcow2" "$out.partial"
qemu-img check -q "$out.partial"
mv "$out.partial" "$out"
[ "$before" = "$(stat -c '%s %Y' "$src")" ] || { echo "The source image changed" >&2; exit 1; }
sha256sum "$out"; ls -l "$out"
