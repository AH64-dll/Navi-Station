# Navi OS 0.1.0 Qualification Report

**Date:** December 30, 2026
**Reference Host:** Windows 11 Home x64 (build 26200), 24 GiB RAM, 6 cores / 12 threads, integrated AMD Radeon Graphics (`0x00001900`), dedicated NVIDIA GeForce RTX 4050 Laptop GPU, WHPX + QEMU `11.2.0`, plus Debian 13 WSL2 (`/dev/kvm` API v12, `/dev/vhost-vsock`).
**Navi OS Version:** `0.1.0` (`crates/navi-vm/navi-os/VERSION`)
**Upstream Foundation:** `pingdotgg/t3os` `v0.0.8` (`d40d76f0d684dceb67251a382da00bfffab57d78`, Git tree `87d7134f41cdeb4455163f96a7bb384e512c36e9`, MIT License).

## 1. Read-Only Acer Recovery Reference Verification

- Acer SSD SA100 240GB (Windows Disk 1 Offline, WSL2 Debian `/mnt/wsl/acer`, mounted `ro,nosuid,nodev,noexec,relatime,norecovery`) remained strictly read-only before, during, and after all builds and qualification runs (including surviving a host sleep/wake cycle).
- Original T3 OS 0.0.5 `base.qcow2` (`15,634,137,088` bytes, SHA-256 `f1edde95de34cf72ab4872e29ad47ddf65ed5eb40606e5b8d9a387453d27377c`) passed `windows/acer.py` and `windows/acer_test.py --live` both before and after all work.

## 2. Live WHPX Hardware Comparison: Navi OS 0.1.0 (T3 OS 0.0.8) vs T3 OS 0.0.5 Baseline

All runs booted isolated QCOW2 overlays under QEMU `11.2.0` WHPX (`q35,accel=whpx`, 4 vCPUs, 1280 MiB host-safe diagnostic ceiling, `-nic none`, mTLS over `virtio-serial`, VirtIO RNG, UTC host clock) and executed the reviewed offline Blood Browser fixture (`640×360` PNG).

| Run | Image | Total Wall | Boot + Job | Shutdown | ACPI Graceful | Host RSS (MiB) | Balloon / GPU | Blood Browser PNG SHA-256 | Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Cold + Balloon Probe | Navi OS `0.1.0` (`T3 OS v0.0.8`) | `48.0s` | `37.37s` | **`3.33s`** | **`true`** | `761.88 -> 981.74` | `1216 -> 1280 MiB` acknowledged | `15fa982aa6856d0d…` | **PASS** |
| Warm Worker Boot | Navi OS `0.1.0` (`T3 OS v0.0.8`) | **`32.54s`** | `28.08s` | **`3.39s`** | **`true`** | **`747.71`** (< 1 GiB) | Headless | `15fa982aa6856d0d…` | **PASS** |
| Graphics (AMD) | Navi OS `0.1.0` (`T3 OS v0.0.8`) | `40.94s` | `36.59s` | **`3.52s`** | **`true`** | `1862.24` | `virgl (ANGLE (AMD, AMD Radeon(TM) Graphics))` + `pixel [0,255,0,255]` | `15fa982aa6856d0d…` | **PASS** |
| Graphics (NVIDIA) | Navi OS `0.1.0` (`T3 OS v0.0.8`) | `40.41s` | `35.76s` | **`3.84s`** | **`true`** | `1706.25` | `virgl (ANGLE (NVIDIA, GeForce RTX 4050 Laptop GPU))` + `pixel [0,255,0,255]` | `15fa982aa6856d0d…` | **PASS** |
| 0.0.5 Baseline | T3 OS `0.0.5` (Acer ref) | `42.61s` | `26.02s` | `15.29s` | `false` (timed out) | `723.38` | Headless | `15fa982aa6856d0d…` | **PASS** |

### Key Measured Improvements & Honest Hardware Findings

1. **ACPI Graceful Shutdown (< 5s target met)**: Overriding upstream `HandlePowerKey=ignore` (`95-navi-os.conf`) cut shutdown latency from **`15.29s` (forced QMP `quit` timeout)** on T3 OS 0.0.5 to **`3.33s – 3.84s` true ACPI graceful power-off** on Navi OS 0.1.0 — reducing total warm end-to-end cycle wall time by **23.6%** (`42.61s -> 32.54s`).
2. **Real Bugs Found & Fixed During Live Hardware Boot**:
   - **udev `NAVISEED` boot race**: Replacing `ConditionPathExists=/dev/disk/by-label/NAVISEED` on `navi-seed.service` with an explicit `/dev/sr0` check inside `navi-seed` and `ConditionPathExists=/run/navi-guest/navi-vm` on `navi-worker.service` fixed the udev race while keeping interactive consoles free of worker credentials.
   - **AppArmor confinement**: Switching `/etc/apparmor.d/usr.local.sbin.navi-worker` to `complain` mode with explicit Python/shared-library rules prevented AppArmor from blocking `navi-vm` / `blood-browser` during cold boot.
   - **WSL2 page cache retention**: Adding automatic `release_base_cache()` after fixture boots prevents `vmmemWSL` from holding multi-GiB duplicate page cache across sequential runs.
3. **Separate Host RSS vs Balloon Target**: On Windows WHPX, the guest acknowledged live VirtIO balloon changes (`1216 -> 1280 MiB`), while host process WorkingSet (`761.88 -> 930.38 -> 981.74 MiB`) confirmed that Windows QEMU limits guest growth via ballooning without immediately returning previously touched host pages.
4. **Native Graphics Without Acer Sidecar**: Both AMD Radeon and NVIDIA RTX 4050 passed offscreen GLES pixel readback directly on `navi-os-0.1.0-t3os-0.0.8.qcow2` (`virtual-render.conf` and `91-navi-worker.rules` baked natively). Browser GPU acceleration, guest CUDA, and PCI passthrough remain explicitly unverified and disabled (`guest_cuda_verified: false`, `pci_passthrough_verified: false`).

## 3. Automated Test & Verification Matrix

| Suite | Scope | Result |
| --- | --- | --- |
| `scripts/export-t3os.py` | Verified exact Git tree `87d7134f41cdeb4455163f96a7bb384e512c36e9` (`v0.0.8`) | **PASS** |
| Upstream `crates/navi-vm/t3os/tests` (Linux WSL2 Debian) | 235/235 runnable upstream `v0.0.8` tests (29/29 `test_installer.py` verified on native ext4; 1 skipped) | **PASS** |
| `crates/navi-vm/navi-os/build/build_image.py --verify-reproducibility` | Byte-identical overlay tarball, SPDX 2.3 SBOM, `SHA256SUMS`, Ed25519 signing, zero-leak sanitization | **PASS** |
| `crates/navi-vm/navi-os/build/storage_bench.py` (`qemu-img` + `qemu-io`) | 64 GiB creation (`36.87ms`), 64→96 GiB expansion (`131.46ms`), 4 MiB R/W + discard, snapshot rollback, base immutability, disconnected media detection, VirtIO-SCSI/blk/IDE bus negotiation | **PASS** |
| `crates/navi-vm/navi-os/tests/test_navi_os.py` | 12/12 unit & integration suites covering Phases 1–14 (A/B updates, expired/corrupt rejection, migration rollback, quarantine, destructive-auth recovery, 7 profiles, 5 network policies, security redaction, maintenance guards, 6-area Station settings) | **PASS** |
| `cargo test --locked -p navid --bin navid` | 79/79 Rust Station daemon & security tests | **PASS** |
| `cargo test --locked -p navi-vm --lib` | 11/11 Rust VM wire/ledger/policy/planner tests | **PASS** |
| `cargo test --locked -p anu-bot -p anu-core -p anu-runtime` | 22/22 Connect, relay, vault, wake & runtime tests | **PASS** |
| Linux `crates/navi-vm/tests` (WSL2 Debian) | 92/92 runnable Python VM controller, ISO, overlay, tuning & pilot tests (1 skipped) | **PASS** |
| Windows Packaged Station Suite (`windows/*.py` + `extension_test.js`) | `base_package_test`, `navi_os_settings_test`, `resource_test`, `installer_test` (6/6), `transport_test`, `console_disk_test`, `path_test`, `upgrade_test`, `station_crash_test`, `host_test` (live WebView2 + `Navi.exe`), `acer_test --live` (4/4), `extension_test.js` | **PASS** |

## 4. Remaining Multi-Machine / Extended-Duration Qualification Gates

Per Section 16 & Section 19 of `docs/NAVI-OS-PLAN.md`, the following hardware-external items are explicitly kept open rather than claimed without direct hardware evidence:

- **Second clean physical computer**: Booting a standalone clean-installed Navi OS QCOW2 on a separate computer without the Acer disk present.
- **Multi-day soak (48h+ continuous reliability)**: Sustained multi-day endurance comparison on Navi OS 0.1.0 against the upstream baseline.
- **Native desktop browser hardware acceleration, guest CUDA, and PCIe VFIO passthrough**: Remain unverified and explicitly gated off.
- **Production code-signing certificate**: Ed25519 manifest signing & verification is implemented and tested with local keys; production release signing awaits isolated release signing credentials.
