# Navi OS (`0.1.0`)

Navi OS is the Navi-owned, reproducible Linux guest distribution layered cleanly on top of the verified upstream [T3 OS v0.0.8](../t3os) snapshot (`d40d76f0d684dceb67251a382da00bfffab57d78`, MIT) and Ubuntu 26.04 x86-64.

## Design Separation

- **`../t3os/`** holds the unmodified upstream T3 OS snapshot verified against `upstream.lock` (`git rev-parse HEAD:crates/navi-vm/t3os`). Never edit files inside `../t3os/` directly.
- **`../guest/`** is the single source of truth for canonical Navi guest components (`navi-seed`, `navi-worker.service`, `setup.sh`, `91-navi-worker.rules`, `virtual-render.conf`, `install-blood.sh`, plus health/resource/graphics/maintenance/update/recovery units).
- **`./`** (`navi-os/`) owns Navi OS versioning (`VERSION`), upstream lock metadata (`upstream.lock`), overrides, profiles, security/network policies, desktop config, agent/tool catalogs, update/recovery/maintenance engines, migrations, and reproducible build tooling.

## Directory Layout

| Directory | Responsibility |
| --- | --- |
| `build/` | Reproducible QCOW2/overlay/ISO assembly, SPDX SBOM, SHA256SUMS, Ed25519/OpenSSL signing, image sanitization, storage benchmarks |
| `patches/` | Ordered upstream patch series (empty when pure overrides suffice) and conflict checking |
| `overrides/` | VM-specific overrides over upstream physical-box defaults (ACPI power-key, watchdog removal, offline firstboot, telemetry off) |
| `packages/` | Pinned package sets per profile and offline dependency bundle metadata |
| `rootfs/` | Complete Navi OS overlay root filesystem staged onto guest images |
| `kernel/` | VirtIO initramfs/module guarantees, zram swap config, VM sysctl tuning |
| `drivers/` | VirtIO GPU / Mesa / EGL / VirGL / ANGLE config, software fallback, Vulkan diagnostics, host GPU compute service & CUDA research |
| `services/` | Manifest mapping canonical `../guest/` units to operating profiles (no duplicate implementations) |
| `profiles/` | Declarative operating profiles: `worker`, `browser`, `development`, `desktop`, `sandbox`, `maintenance`, `recovery` |
| `desktop/` | Lightweight Navi-branded on-demand desktop, display/audio/input config, clipboard/shared-folder permission gates |
| `agents/` | Agent, browser, and dev-tool catalog, discovery, budgets, isolation, and credential scoping |
| `networking/` | Five network policies (`isolated`, `restricted`, `internet`, `development`, `maintenance`), nftables generator, offline host-delivered updates |
| `security/` | AppArmor profiles, cgroup v2 resource slices, unprivileged namespaces, secret isolation, redacted audit log |
| `updates/` | Upstream T3 OS release sync, patch-reapply checker, 4 channels (`stable`, `beta`, `nightly`, `pinned`), verified delivery & quarantine |
| `maintenance/` | 11-operation resource-aware maintenance scheduler honoring active assignments, battery, pressure, storage, and recovery retention |
| `migrations/` | Versioned data/settings migrations with dry-run, compatibility matrix, and rollback |
| `recovery/` | A/B system image manager, snapshot/rollback, service repair, interrupted-update recovery, import/export |
| `tests/` | Automated test suite validating every Navi OS module, policy, build artifact, and clean-checkout reproducibility |

## Reproducible Builds & Clean-Machine Guarantees

Run the build and verification pipeline from the repository root:

```sh
python crates/navi-vm/navi-os/build/build_image.py --output /path/to/out --profile worker --verify-clean-checkout
```

Every build produces:
- `navi-os-<version>-<profile>.tar.gz` (deterministic rootfs overlay bundle with `SOURCE_DATE_EPOCH`, sorted entries, normalized uid/gid `0:0`, and preserved POSIX permissions)
- Optional QCOW2 virtual disk (`navi-os-<version>-<profile>.qcow2`) when `qemu-img` and a base image or ISO are supplied — **never** touching the read-only Acer disk
- `build-metadata.json` (version, commit, tree hash, upstream lock, profile, build timestamp/epoch, variation disclosures)
- `package-manifest.json` (pinned OS, runtime, browser, and guest unit inventory)
- `sbom.spdx.json` (SPDX 2.3 Software Bill of Materials)
- `SHA256SUMS` and optional detached signature (`SHA256SUMS.sig` + public key verification)

### Clean-Machine & Sanitization Invariants

`build/sanitize.py` enforces that no release tree or virtual disk image ever ships:
- Personal user files, home history, or browser cookies/tokens
- Private keys (`-----BEGIN ... PRIVATE KEY-----`), `.env`, `auth.json`, Tailscale auth keys, or Wi-Fi credentials
- Populated `/etc/machine-id` or `/var/lib/dbus/machine-id` (left uninitialized so every clean installation generates a unique machine identity and SSH/TLS credentials at provisioning)
- Host-local device identifiers (Acer PARTUUID/UUID, MAC addresses, hostnames)

### Documented Sources of Build Variation

1. **Host-compiled native binaries (`navi-vm`)**: Compiler path remapping (`--remap-path-prefix`) and locked `Cargo.lock` minimize variance, though differing Linux/MSVC compiler versions across hosts change binary digests.
2. **Ubuntu apt/live-server package mirror updates**: Full ISO-from-scratch installs pull security updates when online; offline builds pinned to `ubuntu-26.04-live-server-amd64.iso` (`dec49008...ca5d9`) plus a versioned offline package layer are deterministic at the package-manifest level.
3. **QCOW2 cluster allocation order**: When created via live guest installation, filesystem write ordering introduces block-level variance even when rootfs file contents match; deterministic tar/squashfs overlay bundles use `SOURCE_DATE_EPOCH=1767052800` and fixed sort order to achieve byte-identical digests across fresh checkouts.
