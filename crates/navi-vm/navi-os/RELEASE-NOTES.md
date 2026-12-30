# Navi OS 0.1.0 Release Notes

**Distribution:** Navi OS `0.1.0` (`x86_64`, QCOW2 primary format)
**Upstream foundation:** T3 OS `v0.0.8` (`d40d76f0d684dceb67251a382da00bfffab57d78`, tree `87d7134f41cdeb4455163f96a7bb384e512c36e9`, MIT) on Ubuntu 26.04 LTS

## Highlights

- **Upgraded foundation (`0.0.5` → `0.0.8`)**: Integrates all 82 cumulative upstream commits from `v0.0.6`, `v0.0.7`, and `v0.0.8`, including >50% faster screenshot encoding, ~1.4 MiB lower idle agent memory, optimized `/proc` screen cleanup, cgroup job-memory guidance, and non-clobbering desktop updates.
- **Independent reproducible distribution**: Separates unmodified upstream `crates/navi-vm/t3os/` from Navi-owned `crates/navi-vm/navi-os/` with deterministic overlay packaging, SPDX 2.3 SBOM, `SHA256SUMS`, signature verification, and clean-machine sanitization.
- **Native Navi guest integration**: Consolidates all guest units in `crates/navi-vm/guest/` (`navi-guest.target`, `navi-seed`, `navi-worker`, `navi-health`, `navi-resources`, `navi-graphics`, `navi-maintenance`, `navi-update`, `navi-recovery`), supports both KVM and WHPX, bakes virtio-serial udev rules and render-group permissions directly into the OS image, and keeps interactive consoles free of worker credentials.
- **VM-first boot & graceful ACPI shutdown**: Overrides upstream `HandlePowerKey=ignore` to `poweroff`, disables physical Wi-Fi/Tailscale/hardware-watchdog/telemetry defaults, and starts desktop sessions strictly on demand.
- **Dynamic hardware, graphics, profiles & isolation**: Supports dynamic CPU/RAM without an arbitrary 8 GiB ceiling, VirtIO ballooning/PSI/zram, VirtIO-blk/SCSI/IDE storage, 5 graphics modes (`auto`, `integrated`, `dedicated`, `software`, `headless`), 7 operating profiles, 5 network policies, AppArmor + cgroups v2 security controls, A/B verified updates, automatic maintenance, recovery, and functional 6-area Station settings.

## Compatibility Manifest

| Component | Minimum Version | Notes |
| --- | --- | --- |
| Navi Station | `0.2.0` | Windows 11 x64 (WebView2) & Linux x86-64 |
| Navi VM (`navi-vm`) | `0.2.0` | mTLS over `virtio-serial` (Windows) or `virtio-vsock` (Linux) |
| QEMU | `9.0+` (qualified on `11.2.0` WHPX & Linux KVM) | Q35 machine, VirtIO devices, ANGLE/VirGL optional |
| Host Storage | `64 GiB` virtual disk (sparse QCOW2) | Clean installation works without Acer SSD; Acer stays read-only |
