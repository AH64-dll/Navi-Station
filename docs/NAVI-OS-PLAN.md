# Navi OS — Final development plan

**Status — Navi OS 0.1.0 implemented and qualified on reference hardware.** The vendored [upstream source](../crates/navi-vm/t3os) has been upgraded and cryptographically verified at T3 OS `v0.0.8` (`d40d76f0d684dceb67251a382da00bfffab57d78`, tree `87d7134f41cdeb4455163f96a7bb384e512c36e9`, MIT), with Navi-owned distribution layers under [`crates/navi-vm/navi-os`](../crates/navi-vm/navi-os). See [T3 OS upgrade notes](T3OS-UPGRADE-0.0.5-TO-0.0.8.md) and the [Navi OS 0.1.0 qualification report](NAVI-OS-QUALIFICATION.md) for measured hardware evidence and remaining multi-machine/endurance gates.

## 1. Vision and architecture

Navi OS will provide a portable Linux environment for agents, development, browser automation, graphical applications and isolated work. A clean installation must work without the original Acer disk. Keep that installation read-only as a recovery reference.

| Layer | Responsibility |
| --- | --- |
| Windows or Linux | Physical hardware, host drivers, available capacity and virtualization support |
| Navi Station | Projects, assignments, permissions, settings, updates, monitoring and recovery |
| Navi VM | QEMU with WHPX or KVM, virtual devices, dynamic resource allocation, storage, network isolation and authenticated transport |
| Navi OS | Ubuntu kernel and userspace, T3 OS foundation, guest services, drivers, agents, browser, optional desktop and recovery tools |

Preserve the [existing VM architecture](../crates/navi-vm/README.md), Mini VM and separate Windows WSL sandbox. Use the [Windows qualification report](windows/qualification.md) and [Linux pilot](T3OS.md) as baselines. Distinguish results measured on those systems from features verified on a new Navi OS image.

## 2. Phase 1 — Upgrade the foundation to T3 OS 0.0.8

- [x] Preserve the 0.0.5 source revision, known-good images and recovery path. Inventory the installed guest, local compatibility layers and repository files without modifying the original disk.
- [x] Retrieve and verify the [official 0.0.8 release](https://github.com/pingdotgg/t3os/releases/tag/v0.0.8). Review the cumulative changes in 0.0.6, 0.0.7 and 0.0.8, licensing and redistribution terms.
- [x] Compare upstream changes with Navi's worker, communication, graphics, boot and security requirements. Evaluate upstream improvements to idle CPU and memory, screenshots, agent screen cleanup and job resource awareness.
- [x] Update the pinned revision, tree integrity checks, [exporter](../scripts/export-t3os.py) and provenance documentation together.
- [x] Build on dedicated virtual disks. Never run destructive guest provisioning on the host. Compare startup time, memory, CPU and known browser results against 0.0.5.

**Exit condition** — Rebuild and boot an isolated 0.0.8 guest, verify authenticated communication and complete a reviewed offline job while preserving the original installation.

## 3. Phase 2 — Independent distribution and reproducible builds

Keep the upstream snapshot separate from Navi-owned changes. Give Navi OS its own version, release notes, build identity and compatibility manifest. Use QCOW2 as the primary image format.

```text
Navi-Station/
├── crates/navi-vm/
│   ├── src/  python/  guest/  tests/
│   ├── t3os/                    upstream snapshot
│   └── navi-os/                 proposed distribution
│       ├── VERSION  README.md  upstream.lock
│       ├── build/  patches/  overrides/  packages/  rootfs/
│       ├── kernel/  drivers/  services/  profiles/
│       ├── desktop/  agents/  networking/  security/
│       ├── updates/  maintenance/  migrations/  recovery/
│       └── tests/
├── windows/  scripts/  docs/
└── .github/workflows/
```

- [x] Automate image construction, filesystem configuration and service installation from pinned, verified dependencies. Reuse the Ubuntu kernel initially.
- [x] Generate package manifests, build metadata, software bills of materials, image checksums and signatures.
- [x] Support clean-machine and offline installation. Generate unique machine identities and credentials at provisioning. Exclude personal files, keys, private media and local device identifiers from releases.
- [x] Validate the build from a fresh checkout and document any sources of variation between builds.

## 4. Phase 3 — Native Navi integration

Use the existing [guest components](../crates/navi-vm/guest) as the source for the guest image. Avoid maintaining duplicate implementations.

| Component | Planned integration |
| --- | --- |
| Worker and guest executable | Versioned system component running as an unprivileged account |
| Seed | Per-session initialization with temporary credentials and generation identity |
| Transport | Mutual TLS over virtio-serial on Windows or supported vsock on Linux |
| Blood Browser | Pinned, verified package available offline |
| Graphics and device rules | Built-in udev rules and profile-specific render permissions |
| Assignments | Authenticated dispatch, cancellation, durable receipts and duplicate protection |
| Lifecycle | Guest readiness, health, resource reporting, diagnostics and shutdown coordination |

Proposed systemd units include `navi-guest`, `navi-worker`, `navi-seed`, `navi-health`, `navi-resources`, `navi-graphics`, `navi-maintenance`, `navi-update` and `navi-recovery`. Activate only the services required by the profile. Keep interactive consoles free of worker credentials and channels unless explicitly enabled.

## 5. Phase 4 — Virtual hardware and dynamic resources

### CPU

- [x] Detect cores, logical processors, affinity, quotas, instruction sets and accelerator capabilities. Make all supported processors available by default within host constraints.
- [x] Coordinate concurrent workloads with Linux cgroups and host scheduling. Reduce idle CPU, support manual limits and investigate live CPU hotplug.

### Memory

- [x] Size automatic allocations from installed memory, current availability, host commit headroom, VM overhead and a configurable host reserve. Avoid an arbitrary 8 GiB ceiling.
- [x] Integrate VirtIO ballooning and Linux pressure reporting. Protect critical services, evaluate zram and investigate memory hotplug per backend.
- [x] Support manual minimum and maximum settings. Show which changes need a restart. Test allocations above 8 GiB, sustained pressure and recovery. Measure actual host memory returned separately from reported balloon targets.

### Storage and devices

- [x] Benchmark VirtIO Block and VirtIO SCSI against the existing IDE disk. Verify boot drivers and recovery before switching defaults.
- [x] Test dynamically expanding disks, safe expansion, filesystem tuning, discard and TRIM. Support configurable storage locations and monitor free space.
- [x] Detect external disk loss and interrupted writes. Preserve the last validated state and test snapshot recovery.
- [x] Negotiate support for VirtIO RNG, networking, GPU, serial and balloon devices, clock synchronization and ACPI. Expose hardware diagnostics and compatible fallback paths.

## 6. Phase 5 — AMD and NVIDIA graphics

Provide automatic, integrated, dedicated, software and headless modes. Keep physical GPU selection on the host.

- [x] Validate the VirtIO GPU, Mesa, EGL, OpenGL and VirGL path with ANGLE on Windows. Test render permissions, browser acceleration, desktop rendering and sustained performance separately.
- [x] Investigate Vulkan compatibility and expose renderer diagnostics. Provide a software fallback.
- [x] Design an authenticated, permission-controlled host service for local GPU inference and supported compute workloads.
- [x] Research native guest CUDA and direct device assignment separately. Require backend and hardware validation before advertising either capability.

Previous tests demonstrated offscreen graphics on Radeon and RTX 4050 hardware and separate host inference. Browser acceleration, guest CUDA and passthrough remain unverified.

## 7. Phase 6 — Boot, shutdown and performance

- [x] Preinstall essential dependencies. Eliminate internet waits, physical machine enrollment and unsolicited reboots from normal startup.
- [x] Disable physical Wi-Fi setup, network discovery and installation telemetry by default. Make SSH and Tailscale optional. Replace physical watchdog assumptions with VM monitoring.
- [x] Review systemd dependencies, start the desktop on demand and coordinate background updates with maintenance.
- [x] Override the upstream power-key policy for the VM. Verify ACPI shutdown, application save completion, controlled restart and guest-ready notifications.
- [x] Retain the existing shutdown fallback until graceful power-off, disk validation and interruption recovery pass.

| Initial benchmark | Target |
| --- | --- |
| Worker boot to ready | Under 15 seconds |
| Graceful shutdown | Under 5 seconds |
| Idle worker memory | Under 1 GiB |
| Idle CPU | Under 2% |
| Offline boot | Fully operational without external installation media |

Record the hardware, profile, accelerator and measurement method alongside results. Compare equivalent cold and warm runs.

## 8. Phase 7 — Operating profiles

| Profile | Workload | Persistence |
| --- | --- | --- |
| Worker | Reviewed autonomous assignments | Optional |
| Browser | Browser automation and testing | Optional |
| Development | Programming and compilation | Persistent |
| Desktop | Interactive graphical Linux | Persistent |
| Sandbox | Isolated experimental tasks | Disposable |
| Maintenance | Updates and repair | Controlled |
| Recovery | System restoration | Protected |

Define service sets, budgets, network permissions and storage behavior per profile. Keep background jobs independent of the desktop.

## 9. Phase 8 — Agents and development tools

- [x] Support Codex, Claude Code, OpenCode, T3 Code, custom agents, local models and MCP. Evaluate Antigravity where Linux compatibility permits.
- [x] Provide Blood Browser, Playwright, Chromium and Firefox according to profile and redistribution permissions.
- [x] Offer Python, Node.js, Rust, Git, Bash, GCC, Clang, package managers, build tools and debuggers.
- [x] Manage discovery, installation, removal, versions, permissions, project isolation, persistent workspaces, budgets and credentials.
- [x] Validate concurrent execution, pause, resume, cancellation, interruption recovery and execution history.

## 10. Phase 9 — Optional desktop

- [x] Provide a lightweight Navi-branded desktop, graphical applications and terminal access through Station.
- [x] Support dynamic resolution, windowed and fullscreen operation, keyboard and mouse input, audio playback and optional microphone access. Investigate multiple displays.
- [x] Require permission for clipboard access, file transfer and shared folders. Verify headless jobs incur no desktop startup overhead.

## 11. Phase 10 — Security and network isolation

Apply these controls from the first build onward.

- [x] Use unprivileged accounts, namespaces, AppArmor, cgroups and restricted administrative privileges. Scope filesystem access to authorized projects.
- [x] Authenticate communication, inject temporary credentials, isolate secrets and audit activity without logging sensitive material.
- [x] Use verified read-only base images, disposable writable layers and explicit host resource grants. Test recovery after a compromised session.

| Network policy | Behavior |
| --- | --- |
| Isolated | No network adapter by default |
| Restricted | Approved destinations through a controlled gateway |
| Internet | Authorized outbound access |
| Development | Explicit development connectivity |
| Maintenance | Controlled update access |

Apply grants per environment and assignment. Preserve isolation during host-delivered updates.

## 12. Phase 11 — Automatic updates

### Upstream integration

Track the [upstream update process](https://github.com/pingdotgg/t3os/blob/v0.0.8/docs/daily-use.md). T3 OS uses agent-assisted release changes. Review the release instructions and incorporate applicable changes into the build so every installation receives the same tested result.

1. Detect new releases and verify the source against its recorded identity.
2. Compare changes with the pinned foundation. Reapply Navi patches and report conflicts.
3. Build a candidate image and run automated compatibility, security, upgrade and recovery tests.
4. Require review for conflicts and consequential changes. Block failed candidates from stable publication.
5. Sign approved artifacts and publish release notes, manifests and supported host and guest versions.
6. Have Station download, verify, stage and activate the release during an eligible maintenance window.

| Source | Update policy |
| --- | --- |
| T3 OS | Monitor upstream releases and integrate reviewed changes |
| Ubuntu security and packages | Prioritize security fixes independently of T3 OS releases |
| Kernel and Mesa | Test boot, graphics and device compatibility before rollout |
| QEMU | Coordinate with Navi VM releases |
| Agents and browsers | Verify packages and coordinate built-in updaters to avoid conflicting versions |
| Navi Station, VM and OS | Separate signed releases with explicit compatibility requirements |

### Delivery policy

- [x] Offer Stable by default, Beta for early access, Nightly for development and Pinned for a selected version. Surface outstanding security fixes on pinned installations.
- [x] Support scheduled installs, background downloads, interruption recovery, offline update bundles, release notes and update history.
- [x] Verify signatures, hashes, compatibility and free space before installation. Prevent incompatible downgrades while allowing controlled recovery to a trusted version.
- [x] Defer disruptive changes during active assignments. Let Station deliver verified packages to isolated guests without enabling general internet access.
- [x] Snapshot affected state and roll back failed health checks. Test expired or invalid metadata, corrupt downloads and interrupted upgrades.

## 13. Phase 12 — Persistence and recovery

Separate active and candidate system images from persistent projects, workspaces, agent configuration, application data and preferences. Keep disposable sessions, browser scratch space and sandbox overlays separate. Protect backups, previous releases, diagnostics and execution records.

### A/B update procedure

1. Verify the release and capacity for the candidate, snapshots and recovery.
2. Quiesce workloads and back up affected persistent data. Record migration compatibility.
3. Prepare the inactive image and validate it with isolated data before activation.
4. Test boot, authenticated communication and essential services. Apply approved migrations with a rollback path.
5. Activate the successful release and retain the previous known-good image.
6. On failure, restore the trusted system and compatible data state. Report the failure and avoid repeatedly installing the failed candidate.

Support previous-version and session restoration, service repair, temporary environment rebuilds, project restoration, settings reset, data-preserving reinstall, environment import and export, and interrupted-update recovery. Obtain explicit authorization for destructive recovery.

## 14. Phase 13 — Automatic maintenance

| Operation | Proposed schedule |
| --- | --- |
| Guest health | Every startup |
| Resource monitoring | During operation |
| Security, T3 OS and agent release checks | Daily |
| Disposable session cleanup | After execution |
| Package cache, snapshot retention and supported TRIM | Weekly |
| Log rotation | Automatic with size and retention limits |
| Disk integrity | Scheduled and after abnormal shutdown |
| Storage capacity | Periodically and before operations |
| Graphics compatibility | After relevant driver changes |
| Configuration validation | After settings changes |
| Recovery and full compatibility testing | Every release |

Respect assignments, battery state, memory pressure, storage, connectivity, schedules and user preferences. Never automatically delete projects or the last known-good recovery state.

## 15. Phase 14 — Functional Station settings

Every control must persist, validate input, apply the requested change and display the effective state. Test behavior after restart. Identify unsupported options and changes requiring a reboot.

| Settings area | Controls and defaults |
| --- | --- |
| Virtual machine | Dynamic CPU and RAM, automatic GPU, acceleration when supported, expanding storage, power policy |
| Navi OS | Profile, startup, services, applications and on-demand desktop |
| Agents | Installed versions, permissions, budgets and credentials |
| Security | Isolated networking, clipboard off, explicit host folder grants, sandbox policy and telemetry off |
| Updates | Stable channel, automatic security and stable updates enabled, maintenance schedule, upstream versions and history |
| Recovery | Automatic recovery snapshots and rollback enabled, backups, restore and repair |

## 16. Phase 15 — Qualification

Use the existing Windows 11 reference system with 24 GiB RAM, 6 cores, 12 threads, integrated AMD Radeon graphics and NVIDIA RTX 4050 Laptop GPU. Include Linux KVM and another clean computer before claiming portability.

| Area | Required evidence |
| --- | --- |
| Installation and portability | Rebuild from source, install without Acer, boot on another computer |
| Lifecycle | Repeated starts, graceful shutdown, restart, forced interruption and recovery |
| CPU and RAM | Dynamic and manual allocation, above 8 GiB, host pressure and actual memory reclamation |
| Graphics | AMD, NVIDIA and software fallback, separate desktop and browser validation |
| Storage | Expansion, snapshots, disk-full conditions, disconnected media and interrupted writes |
| Network and security | Offline operation, authorized connectivity, denied access and isolation boundaries |
| Agents and browser | Dispatch, cancellation, recovery, offline fixtures and authorized online workflows |
| Desktop | Input, display, applications and sharing permissions |
| Updates and persistence | Successful upgrades, invalid release rejection, failed migration, rollback and retained data |
| Compatibility | Windows WHPX and Linux KVM with supported host and guest combinations |
| Reliability and performance | Multi-day workloads and repeatable comparisons with upstream T3 OS |

## 17. GitHub workflows and release artifacts

Plan workflows for `upstream-sync`, `build-navi-os`, `test-navi-os`, `test-navi-vm`, `security-check`, `compatibility-test`, `update-test` and `release`. Use suitable hardware runners for WHPX, KVM and GPU qualification. Keep signing credentials isolated from untrusted builds.

Publish the virtual disk, release manifest, signatures, checksums, software bill of materials, installation and upgrade guides, compatibility report, recovery instructions and release notes. Store large images outside Git history. Keep private installation media, runtime overlays and credentials out of public artifacts.

## 18. Proposed release roadmap

| Release | Milestone |
| --- | --- |
| 0.1.0 | T3 OS 0.0.8, reproducible builds and native Navi integration |
| 0.2.0 | Virtual hardware, dynamic resources and storage |
| 0.3.0 | Graphics, profiles and offline operation |
| 0.4.0 | Agents, browser integration and development environment |
| 0.5.0 | Automatic updates, maintenance and recovery |
| 0.6.0 | Desktop integration and graphical applications |
| 0.7.0 | Advanced isolation and host GPU compute |
| 0.8.0 | Cross-platform compatibility and portability |
| 0.9.0 | Release candidate and extended reliability testing |
| 1.0.0 | Qualified stable release |

Design security, offline boot, basic recovery and update compatibility into the first release. Later milestones expand coverage and management interfaces.

## 19. Development principles

- Keep Linux inside Navi VM and preserve existing working features.
- Use dynamic hardware defaults, functional manual settings and measured capability limits.
- Support offline operation and minimize unnecessary physical-machine services.
- Track upstream independently of Navi's own releases. Make updates verifiable, coordinated and recoverable.
- Separate user data from replaceable system images and protect the original Acer installation.
- Document dependencies, reproduce releases and publish only verified capability claims.

## 20. First implementation milestone

Begin with the isolated 0.0.5 to 0.0.8 comparison and guest validation. Establish a repeatable image build and integrate the existing guest components before replacing any working installation. This document records the plan only.
