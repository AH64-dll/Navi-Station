# T3 OS 0.0.5 to 0.0.8 Foundation Upgrade & Baseline Inventory

## 1. Preserved 0.0.5 Baseline Inventory (Read-Only)

All inventory checks were performed read-only without modifying, initializing, or remounting the Acer SSD SA100 240GB recovery disk.

| Artifact | Location | Size (bytes) | Verified Identity / SHA-256 | Notes |
| --- | --- | --- | --- | --- |
| Acer SSD SA100 240GB | Windows Disk 1 (Offline), WSL2 Debian `/mnt/wsl/acer` (`ro,nosuid,nodev,noexec,relatime,norecovery`) | 240,057,401,344 | PARTUUID `d9d87b6a-cf56-4785-b8aa-5f20dc142642`, ext4 UUID `75db7357-70c6-4ec6-808e-f36f4bb69f96` | Verified read-only via `windows/acer.py`; journal replay disabled |
| Original T3 OS 0.0.5 base disk | `/mnt/wsl/acer/navi-pilot-4ML0RHHV/base.qcow2` | 15,634,137,088 (64 GiB virtual, QCOW2 v1.1, clean) | `f1edde95de34cf72ab4872e29ad47ddf65ed5eb40606e5b8d9a387453d27377c` | Unmodified recovery reference |
| Original T3 OS 0.0.5 installer ISO | `/mnt/wsl/acer/navi-pilot-4ML0RHHV/installer.iso` | 3,112,435,712 | Read-only reference | Preserved untouched |
| Local serial bridge layer | `%LOCALAPPDATA%\...\Navi\t3\acer-bridge-v1.qcow2` | 3,538,944 | `ee98cf5e23eb2eb9ff8b170171fed4caf52ec50ff60540f0aaffddad2a943f65` | Adds `91-navi-worker.rules` over Acer base |
| Local render graphics layer | `%LOCALAPPDATA%\...\Navi\t3\acer-render-v2.qcow2` | 3,735,552 | `4d92420e704b423cb42acb016e6eca8038bb1c7575925766364cbb8a6599931a` | Adds `91-navi-worker.rules` + `virtual-render.conf` (`SupplementaryGroups=render`) |
| Previous vendored source | Git history `crates/navi-vm/t3os` (prior to upgrade) | — | Commit `64f8339fbc3339f6f07db2ece8818860bf2983a2`, Git tree `bd8fbb27e2c6b30fe23cd22bffb0b739b2fcfe58` | Preserved in Git history |

## 2. Verified Upstream Release (`pingdotgg/t3os` v0.0.8)

| Field | Value |
| --- | --- |
| Upstream repository | `https://github.com/pingdotgg/t3os` |
| Release tag | `v0.0.8` (published `2026-12-27T01:32:20Z`) |
| Commit SHA | `d40d76f0d684dceb67251a382da00bfffab57d78` |
| Git tree SHA (`HEAD:crates/navi-vm/t3os`) | `87d7134f41cdeb4455163f96a7bb384e512c36e9` |
| License | MIT License (`Copyright (c) 2026 T3 Tools Inc.`) — permits modification, redistribution, and independent packaging with copyright and permission notice preserved |
| Delta from `64f8339` (post-0.0.5) | 82 commits across 45 files (spanning `v0.0.6`, `v0.0.7`, and `v0.0.8`) |

## 3. Cumulative Upstream Changes (`0.0.6`, `0.0.7`, `0.0.8`) Evaluated for Navi

| Area | Upstream Change | Evaluation & Navi OS Action |
| --- | --- | --- |
| Idle CPU & memory (`desktop_mcp.py`, `v0.0.8`) | Switches screenshot PNG compression to `png:compression-level=1` (>50% CPU reduction) and replaces unused heavyweight RNG import with `os.urandom(4)` (~1.4 MiB saved per idle agent). | **Adopt directly.** Reduces headless & interactive browser/agent overhead inside Navi VM. |
| Agent screen cleanup (`t3os-space`, `v0.0.7` & `v0.0.8`) | Avoids splitting every `/proc/*/environ` repeatedly (`envs: dict[int, bytes]`), keeps screens alive 30 min across T3 Code restarts (up to 3 waiting), skips Xvfb displays in use, prevents viewers resizing screens, and isolates stale folders. | **Adopt directly.** Lower idle/cleanup CPU and safer multi-agent isolation inside Desktop/Agent profiles. |
| Job resource awareness (`etc/t3os/AGENTS.md`, `v0.0.8`) | Instructs agents to check `nproc`, `free -h`, `/proc/pressure/{cpu,memory}`, and systemd cgroup `MemoryCurrent`/`EffectiveMemoryHigh`/`EffectiveMemoryMax`, and passes `--expand-environment=no` to `systemd-run`. | **Adopt and extend.** Complements Navi OS cgroup v2 resource slices and PSI telemetry. |
| Service preservation (`t3os-desktop-setup`, `v0.0.7`) | Only enables `t3os-display`/`t3os-wm`/`t3os-panel`/`t3os-spaced` when invoked with `--enable-services`; updates preserve disabled services. | **Directly supports Navi OS profiles.** Headless `worker`/`browser`/`sandbox` profiles keep desktop services disabled across upgrades. |
| Hardware watchdog (`hw-watchdog-load.service`, `v0.0.7`) | Prevents a broken hardware watchdog from looping physical PC reboots. | **Override in Navi OS.** Navi OS disables physical watchdog units and replaces `RuntimeWatchdogSec` with host/guest `navi-health` monitoring. |
| Networking & Hyper-V (`late.sh`, `t3os-wifi`, `v0.0.6`–`v0.0.7`) | Adds `eth*` matching alongside `en*`, unblocks soft-blocked Wi-Fi, updates `chrony-wait`. | **Override in Navi OS.** VM guests default to isolated networking (no NIC), disable `t3os-wifi`/`t3os-tailscale`/`net-watchdog`, and use profile-controlled nftables policies when networking is explicitly granted. |
| Diagnostics (`t3os`, `t3os-doctor`, `v0.0.6`–`v0.0.8`) | Prunes withdrawn update guides, fixes UTF-8 truncation in logs, stops false positives on tmux/screen dev servers and hyphenated lid settings, masks SSH host aliases, enforces MCP allowlists. | **Adopt directly.** Wrapped by `navi-health` and `navi-update` diagnostics. |
| Boot & power key (`90-t3os.conf`, `t3os-firstboot`) | Upstream still sets `HandlePowerKey=ignore`, waits for internet during firstboot, sends install ping unless `T3OS_INSTALL_PING=0`, and triggers an unconditional reboot. | **Override in Navi OS.** `crates/navi-vm/navi-os/overrides/` restores `HandlePowerKey=poweroff` for ACPI shutdown, forces `T3OS_INSTALL_PING=0`, and replaces internet-bound firstboot with offline-ready `navi-firstboot`. |
| Graphics & NVIDIA (`docs`, `v0.0.8`) | Notes Linux 7.3 compatibility for NVIDIA cards; guest GPU rendering still requires VirtIO GPU / VirGL / ANGLE on Windows WHPX and `render` group access. | **Handled by Navi OS drivers layer.** `virtual-render.conf` and `navi-graphics` are baked natively into Navi OS rather than requiring Acer-specific sidecar layers. |

## 4. Compatibility with Navi Components

- **Worker & transport (`crates/navi-vm/guest`, `crates/navi-vm/src`)**: Zero conflicting paths with upstream `v0.0.8`. `navi-seed`, `navi-worker`, `91-navi-worker.rules`, and `virtual-render.conf` remain isolated under `/usr/local/sbin/navi-*`, `/etc/systemd/system/navi-*`, `/etc/udev/rules.d/91-navi-worker.rules`, and `/run/navi-guest`.
- **Exporter (`scripts/export-t3os.py`)**: Updated atomically alongside the vendored tree (`d40d76f0d684dceb67251a382da00bfffab57d78` / `87d7134f41cdeb4455163f96a7bb384e512c36e9`).
- **Isolated guest validation**: Performed on dedicated QCOW2 virtual disks outside the Acer volume; see `docs/NAVI-OS-QUALIFICATION.md` for measured boot, memory, CPU, ACPI shutdown, and Blood Browser comparisons against the 0.0.5 baseline.
