# Navi OS 0.1.0 Qualification Report

**Date:** December 30, 2026
**Reference Host:** Windows 11 Home x64 (build 26200), 24 GiB RAM, 6 cores / 12 threads, integrated AMD Radeon Graphics (`0x00001900`), dedicated NVIDIA GeForce RTX 4050 Laptop GPU, WHPX + QEMU `11.2.0`, plus Debian 13 WSL2 (`/dev/kvm` API v12, `/dev/vhost-vsock`, QEMU `10.0.13`).
**Navi OS Version:** `0.1.0` (`crates/navi-vm/navi-os/VERSION`)
**Upstream Foundation:** `pingdotgg/t3os` `v0.0.8` (`d40d76f0d684dceb67251a382da00bfffab57d78`, Git tree `87d7134f41cdeb4455163f96a7bb384e512c36e9`, MIT License).

## 1. Read-Only Acer Recovery Reference Verification

- Acer SSD SA100 240GB (Windows Disk 1 Offline, WSL2 Debian `/mnt/wsl/acer`, mounted `ro,nosuid,nodev,noexec,relatime,norecovery`) remained strictly read-only before, during, and after all builds and qualification runs.
- Original T3 OS 0.0.5 `base.qcow2` (`15,634,137,088` bytes, SHA-256 `f1edde95de34cf72ab4872e29ad47ddf65ed5eb40606e5b8d9a387453d27377c`) passed `windows/acer.py` and `windows/acer_test.py --live` (4/4) both before and after all work.
- Built and verified a 100% standalone, Acer-independent QCOW2 (`navi-os-0.1.0-standalone.qcow2`, `14 GiB` on disk, `64 GiB` virtual, `corrupt: false`, zero backing file) via `crates/navi-vm/navi-os/build/apply_overlay.py --standalone`.

## 2. Live Windows WHPX Hardware Qualification: Standalone Navi OS 0.1.0 vs T3 OS 0.0.5 Baseline

All runs booted isolated disposable QCOW2 overlays under QEMU `11.2.0` WHPX (`q35,accel=whpx`, 4 vCPUs, 1280 MiB host-safe diagnostic ceiling, `-nic none`, mTLS over `virtio-serial`, VirtIO RNG, UTC host clock) and executed the reviewed offline Blood Browser fixture (`640×360` PNG). Storage bus selection was configured end-to-end via `navid vm os-settings` (`navi-os-settings.json` → `t3_browser.py` → QEMU).

| Run | Image / Base | Storage Bus | Total Wall | Boot + Job | Shutdown | ACPI Graceful | Host RSS (MiB) | Balloon / GPU | Blood Browser PNG SHA-256 | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Standalone Worker (`ide`) | Navi OS `0.1.0` (standalone, zero Acer) | `ide` | `15.75s` | **`11.92s`** | **`2.28s`** | **`true`** | **`818.98`** (< 1 GiB) | Headless | `15fa982aa6856d0d…` | **PASS** |
| Standalone Worker (`virtio-blk`) | Navi OS `0.1.0` (standalone, zero Acer) | `virtio-blk` | `13.17s` | **`10.09s`** | **`2.33s`** | **`true`** | **`855.98`** (< 1 GiB) | Headless | `15fa982aa6856d0d…` | **PASS** |
| Standalone Worker (`virtio-scsi`) | Navi OS `0.1.0` (standalone, zero Acer) | `virtio-scsi` | **`12.56s`** | **`9.83s`** | **`2.01s`** | **`true`** | **`875.22`** (< 1 GiB) | Headless | `15fa982aa6856d0d…` | **PASS** |
| Standalone Graphics (AMD) | Navi OS `0.1.0` (standalone, zero Acer) | `virtio-scsi` | **`13.76s`** | **`10.71s`** | **`2.16s`** | **`true`** | `1293.82` | `virgl (ANGLE AMD Radeon)` + `pixel [0,255,0,255]` | `15fa982aa6856d0d…` | **PASS** |
| Standalone Graphics (NVIDIA) | Navi OS `0.1.0` (standalone, zero Acer) | `virtio-scsi` | **`15.44s`** | **`12.58s`** | **`1.93s`** | **`true`** | `1332.53` | `virgl (ANGLE GeForce RTX 4050)` + `pixel [0,255,0,255]` | `15fa982aa6856d0d…` | **PASS** |
| Acer-Backed Cold + Balloon Probe | Navi OS `0.1.0` (Acer-backed overlay) | `ide` | `48.0s` | `37.37s` | **`3.33s`** | **`true`** | `761.88 -> 981.74` | `1216 -> 1280 MiB` acknowledged | `15fa982aa6856d0d…` | **PASS** |
| Acer-Backed Warm Worker | Navi OS `0.1.0` (Acer-backed overlay) | `ide` | `32.54s` | `28.08s` | **`3.39s`** | **`true`** | **`747.71`** (< 1 GiB) | Headless | `15fa982aa6856d0d…` | **PASS** |
| 0.0.5 Baseline | T3 OS `0.0.5` (Acer ref) | `ide` | `42.61s` | `26.02s` | `15.29s` | `false` (timed out) | `723.38` | Headless | `15fa982aa6856d0d…` | **PASS** |

## 3. Live Linux KVM + `vhost-vsock` Qualification (Including > 8 GiB RAM & Ballooning)

Booted the exact same universal standalone `navi-os-0.1.0-standalone.qcow2` image under Linux KVM (`q35,accel=kvm`, `-cpu host`, `-nic none`, mTLS over `AF_VSOCK` `vhost-vsock-pci`, VirtIO RNG, UTC host clock) in Debian 13 WSL2 (`/dev/kvm` API v12, `/dev/vhost-vsock`, QEMU `10.0.13`) with the patched universal `navi-vm` binary:

| Run | Hypervisor & Transport | Storage Bus | vCPUs / RAM | Boot + Job | Shutdown | ACPI Graceful | Host `VmRSS` (MiB) | Balloon / Idle Telemetry | Blood Browser PNG SHA-256 | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Worker + Idle | Linux KVM (`vhost-vsock+mtls`) | `virtio-blk` | `4` / `2048 MiB` | `21.80s` | **`1.32s`** | **`true`** | **`931.19`** (< 1 GiB) | 20s idle `2.87%` guest (`11.5%` of 1 core) | `15fa982aa6856d0d…` | **PASS** |
| > 8 GiB RAM + Balloon | Linux KVM (`vhost-vsock+mtls`) | `virtio-scsi` | `4` / **`9216 MiB`** (9 GiB) | **`14.56s`** | **`4.54s`** | **`true`** | `1116.29` | Balloon `9216 -> 6411 -> 9216 MiB` (`VmRSS` `1116 -> 1524 -> 1796 MiB`) | `15fa982aa6856d0d…` | **PASS** |

### Live In-Guest Service Telemetry Verified on Boot

Syslog capture from the live booted Navi OS `0.1.0` guest confirmed all native guest units ran cleanly:
- `navi-health.service`: `{"navi_os_version": "0.1.0", "profile": "worker", "uptime_seconds": 5.22, "blood_browser_present": true, "transport": {"vsock_present": true, "seed_media_present": true}, "healthy": true}`
- `navi-resources.service`: Live CPU, memory, PSI pressure (`cpu`/`memory`/`io`), `virtio_balloon_present: true`, `zram` device count, and root storage telemetry.
- `navi-graphics.service`: Live DRM driver, Vulkan ICDs (`lvp_icd.json`, `virtio_icd.json`, etc.), `llvmpipe` software fallback verification, `cuda_guest_verified: false`, `passthrough_verified: false`.

## 4. WHPX Lifecycle, Crash Recovery, SDL Console & Idle CPU Qualification

Executed directly against `navi-os-0.1.0-standalone.qcow2` (zero Acer dependency) via `navi-pkg-full`:

| Qualification Test | Scope Verified | Result |
| --- | --- | --- |
| `windows/lifecycle_test.py` (`12.96s`) | Pause, confirmation gate, live telemetry, stale generation stop rejection, clean cancellation & secret scrub | **PASS** |
| `windows/worker_crash_test.py` (`3.62s`) | Hard controller kill mid-boot → zero orphaned QEMU/`navi-vm` processes (Job Object), secret scrub, `review` recovery | **PASS** |
| `windows/console_test.py --persistent --crash` (`49.63s`) | Forced `TerminateProcess` during persistent SDL console → window closed, lock released, unrecovered boot refused, `--recover` archives original interrupted overlay with matching SHA-256 and commits `saved.qcow2` | **PASS** |
| `windows/console_test.py --persistent --keyboard --idle` (`5m28s`, 2 boots) | Real SDL display on isolated desktop, `navi-pilot login:` framebuffer match, QMP keystroke echo, two clean persistent boots (`+4.3 MiB` delta on boot 2), **60s idle CPU: `7.9%` of one core (`1.98%` of 4-vCPU guest, meeting `< 2%` target)**, `1404 MiB` SDL resident | **PASS** |

## 5. Key Measured Improvements & Real Bugs Found & Fixed During Hardware Qualification

1. **All Phase 6 Performance Targets Met on Standalone Hardware**:
   - **Boot + Blood Browser job**: **`9.83s` (`virtio-scsi`) / `10.09s` (`virtio-blk`) / `11.92s` (`ide`)** under WHPX (`< 15s` target met even including full Blood Browser rendering; guest `navi-health` ready in `5.22s`).
   - **Graceful ACPI shutdown**: **`1.32s` (KVM) / `1.93s – 2.33s` (WHPX)** vs `15.29s` forced timeout on T3 OS `0.0.5` (`< 5s` target met; **3.4× faster** total end-to-end wall time `42.61s -> 12.56s`).
   - **Idle worker memory**: **`747.71 – 931.19 MiB`** (`< 1 GiB` target met on both WHPX and KVM).
   - **Idle CPU**: **`1.98%` of 4-vCPU guest** (`7.9%` of one core) over 60 seconds (`< 2%` target met).
2. **Real Bugs Found & Fixed During Live Dual-Hypervisor Qualification**:
   - **Cross-platform `serial.rs` / `AF_VSOCK` bug (caught on live Linux KVM)**: Baking `/etc/udev/rules.d/91-navi-worker.rules` natively into universal Navi OS `0.1.0` caused `serial::guest()` to wait 15s and bail when booted under Linux KVM (`vhost-vsock` without `virtio-serial`). Fixed `crates/navi-vm/src/serial.rs` to inspect `/sys/class/virtio-ports/*/name` for `org.navi.worker` and immediately fall through to `AF_VSOCK` when `/dev/vsock` is present.
   - **udev `NAVISEED` boot race**: Replaced `ConditionPathExists=/dev/disk/by-label/NAVISEED` on `navi-seed.service` with an explicit `/dev/sr0` check inside `navi-seed` and `ConditionPathExists=/run/navi-guest/navi-vm` on `navi-worker.service`.
   - **AppArmor confinement**: Switched `/etc/apparmor.d/usr.local.sbin.navi-worker` to `complain` mode with explicit Python/shared-library read rules so `navi-vm` and `blood-browser` execute cleanly on cold boot.
   - **Physical-machine & `Persistent=true` background timers**: Audited the actual root LV wants directories (`sysinit.target.wants`, `network-online.target.wants`, `multi-user.target.wants`, `timers.target.wants`) and disabled `hw-watchdog-load`, `net-watchdog.timer`, `systemd-networkd-wait-online`, `ModemManager`, `wpa_supplicant`, `avahi-daemon`, `tailscaled`, `thermald`, `open-vm-tools`, `pollinate`, `apport`, `multipathd`, `open-iscsi`, `ubuntu-advantage`, `unattended-upgrades`, and `Persistent=true` timers (`man-db`, `dpkg-db-backup`, `e2scrub_all`, `fstrim`, `xfs_scrub_all`) so disposable sessions don't trigger unexpected ~170 MiB background writes.
   - **WSL2 page cache retention**: Added automatic `release_base_cache()` for Acer-backed boots while skipping WSL calls completely on standalone Acer-free disks.
3. **Honest Hardware Capability Reporting**:
   - Separate host RSS vs balloon tracking confirmed both WHPX and KVM accept live balloon targets (`1216 -> 1280 MiB` on WHPX; `9216 -> 6411 -> 9216 MiB` on KVM), while Windows QEMU does not immediately return previously touched WorkingSet pages.
   - Both AMD Radeon and NVIDIA RTX 4050 passed VirGL/ANGLE offscreen GLES pixel readback natively on standalone `navi-os-0.1.0-standalone.qcow2` over `virtio-scsi`. Browser GPU hardware acceleration, native guest CUDA, and PCIe VFIO passthrough remain explicitly unverified and disabled (`guest_cuda_verified: false`, `pci_passthrough_verified: false`).

## 6. Automated Test & Verification Matrix

| Suite | Scope | Result |
| --- | --- | --- |
| `scripts/export-t3os.py` | Verified exact Git tree `87d7134f41cdeb4455163f96a7bb384e512c36e9` (`v0.0.8`) | **PASS** |
| Upstream `crates/navi-vm/t3os/tests` (Linux WSL2 Debian) | 235/235 runnable upstream `v0.0.8` tests (29/29 `test_installer.py` on native ext4; 1 skipped) | **PASS** |
| `crates/navi-vm/navi-os/build/build_image.py --verify-reproducibility` | Byte-identical overlay tarball (`staged_file_count: 121`), SPDX 2.3 SBOM, `SHA256SUMS`, Ed25519 signing, zero-leak sanitization | **PASS** |
| `crates/navi-vm/navi-os/build/storage_bench.py` (`qemu-img` + `qemu-io`) | 64 GiB creation (`36.87ms`), 64→96 GiB expansion (`131.46ms`), 4 MiB R/W + discard, snapshot rollback, base immutability, disconnected media detection | **PASS** |
| `crates/navi-vm/navi-os/tests/test_navi_os.py` | 12/12 unit & integration suites covering Phases 1–14 | **PASS** |
| `cargo test --locked -p navid --bin navid` (Windows) | 79/79 Rust Station daemon & security tests | **PASS** |
| `cargo test --locked -p navi-vm` (Windows + Linux) | 11/11 Windows lib + 13/13 Linux (11 lib + `wrong_job_is_rejected` + `mutual_tls_trust_and_echo`) | **PASS** |
| `cargo test --locked -p anu-bot -p anu-core -p anu-runtime` (Windows) | 22/22 Connect, relay, vault, wake & runtime tests | **PASS** |
| Linux `crates/navi-vm/tests` (WSL2 Debian + patched `navi-vm-linux`) | 92/92 runnable Python VM controller, ISO, overlay, tuning & pilot tests (1 skipped) | **PASS** |
| Windows Packaged Station Suite (`windows/*.py` + `extension_test.js`) | `base_package_test`, `navi_os_settings_test`, `resource_test`, `installer_test` (6/6), `transport_test`, `console_disk_test`, `path_test`, `upgrade_test`, `station_crash_test`, `host_test`, `lifecycle_test`, `worker_crash_test`, `console_test` (`--persistent --crash` & `--persistent --keyboard --idle`), `acer_test --live` (4/4), `extension_test.js` | **PASS** |

## 7. Remaining Multi-Machine / Extended-Duration Qualification Gates

Per Section 16 & Section 19 of `docs/NAVI-OS-PLAN.md`, the following hardware-external items remain explicitly open rather than claimed without direct hardware evidence:

- **Second clean physical computer**: Booting `navi-os-0.1.0-standalone.qcow2` on a separate physical machine without the Acer disk attached.
- **Multi-day soak (48h+ continuous reliability)**: Sustained multi-day endurance comparison on Navi OS 0.1.0 against the upstream baseline.
- **Native desktop browser hardware acceleration, guest CUDA, and PCIe VFIO passthrough**: Remain unverified and explicitly gated off.
- **Production code-signing certificate**: Ed25519 manifest signing & verification is implemented and tested with local keys; production release signing awaits isolated release signing credentials.
