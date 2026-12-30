#!/usr/bin/env bash
set -euo pipefail
umask 022

die() { echo "setup: $*" >&2; exit 1; }
(( EUID == 0 )) || die "run as root"

# Allow isolated image chroot builds only when explicitly flagged alongside an
# unmounted rootfs target; on live machines require a verified VM hypervisor
# and explicit setup media.
if [[ "${NAVI_OS_IMAGE_BUILD:-0}" != "1" ]]; then
  virt=$(systemd-detect-virt --vm 2>/dev/null || true)
  case "$virt" in
    kvm|qemu|microsoft|hyperv|bochs) ;;
    *) die "refusing host or unapproved environment (${virt:-bare-metal})" ;;
  esac
  [[ -b /dev/disk/by-label/NAVISETUP ]] || die "NAVISETUP disk not found"
fi

src=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
required_files=(
  navi-seed
  navi-seed.service
  navi-worker.service
  navi-guest.target
  navi-health
  navi-health.service
  navi-resources
  navi-resources.service
  navi-graphics
  navi-graphics.service
  navi-maintenance
  navi-maintenance.service
  navi-maintenance.timer
  navi-update
  navi-update.service
  navi-recovery
  navi-recovery.service
  91-navi-worker.rules
  virtual-render.conf
)
for f in "${required_files[@]}"; do
  [[ -f "$src/$f" && ! -L "$src/$f" ]] || die "missing regular file: $src/$f"
done

if ! id -u naviworker >/dev/null 2>&1; then
  useradd --system --no-create-home --home-dir /home/naviworker \
    --shell /usr/sbin/nologin --user-group naviworker
fi
[[ "$(id -u naviworker)" != 0 && "$(id -Gn naviworker)" == naviworker ]] || \
  die "naviworker must have a private, unprivileged group"

install -d -o naviworker -g naviworker -m 0700 /home/naviworker
install -d -o root -g root -m 0755 /etc/navi-os /var/lib/navi-os/updates /var/lib/navi-os/recovery /etc/systemd/system/navi-worker.service.d

for bin in navi-seed navi-health navi-resources navi-graphics navi-maintenance navi-update navi-recovery; do
  install -o root -g root -m 0755 "$src/$bin" "/usr/local/sbin/$bin"
done

for unit in \
  navi-guest.target \
  navi-seed.service \
  navi-worker.service \
  navi-health.service \
  navi-resources.service \
  navi-graphics.service \
  navi-maintenance.service \
  navi-maintenance.timer \
  navi-update.service \
  navi-recovery.service; do
  install -o root -g root -m 0644 "$src/$unit" "/etc/systemd/system/$unit"
done

install -o root -g root -m 0644 "$src/91-navi-worker.rules" /etc/udev/rules.d/91-navi-worker.rules
install -o root -g root -m 0644 "$src/virtual-render.conf" /etc/systemd/system/navi-worker.service.d/virtual-render.conf

if [[ "${NAVI_SKIP_BLOOD_DOWNLOAD:-0}" != "1" ]]; then
  if [[ ! -x /usr/local/bin/blood-browser ]]; then
    bash "$src/install-blood.sh" /usr/local/bin/blood-browser
  fi
  runuser -u naviworker -- /usr/local/bin/blood-browser version
fi

profile="worker"
if [[ -f /etc/navi-os/profile ]]; then
  profile=$(tr -d '[:space:]' </etc/navi-os/profile)
fi

if [[ "${NAVI_OS_IMAGE_BUILD:-0}" != "1" ]]; then
  udevadm control --reload-rules || true
  systemctl daemon-reload
  systemctl enable navi-guest.target navi-worker.service navi-health.service navi-resources.service navi-recovery.service
  case "$profile" in
    worker|browser|desktop|development|sandbox)
      systemctl enable navi-graphics.service
      ;;
  esac
  if [[ "$profile" == "maintenance" || "$profile" == "development" || "$profile" == "desktop" ]]; then
    systemctl enable navi-maintenance.timer
  fi
fi
