# Navi VM

Station sends reviewed jobs through the Navi VM controller. The full VM boots T3 OS. Mini runs small Python jobs with a separate Linux kernel and initramfs. Local inference uses the host GPU. The Windows Sandbox launcher uses a separate Debian WSL workspace.

| Layer | Implementation |
| --- | --- |
| Guest OS (upstream) | [t3os](t3os) contains the complete upstream T3 OS v0.0.8 source snapshot including [setup](t3os/setup), [installer](t3os/stick), [guest filesystem](t3os/stick/root) and [tests](t3os/tests). |
| Navi OS distribution | [navi-os](navi-os) contains Navi-owned distribution layers, profiles, overrides, security policies, update/recovery/maintenance engines and reproducible build tooling. |
| Navi guest integration | [guest](guest) contains the canonical seed and worker services, device access rules, browser setup, health/resource/graphics units and render group configuration. |
| Shared runtime | [src](src) contains the Rust worker, transport, ledger, resource checks and job protocol. |
| Orchestration | [python](python) provides assignment state, boot control, resource policy, balancing and Mini management. |
| Windows | [Windows host](../../windows) provides WHPX startup, read-only media verification, QCOW2 overlays, authenticated virtio-serial and GPU checks. |
| Validation | [Controller tests](tests), [Navi OS tests](navi-os/tests), [Windows tests](../../windows/BUILD.md) and [qualification](../../docs/windows/qualification.md). |

## Guest provenance

The complete [pingdotgg/t3os v0.0.8 source](https://github.com/pingdotgg/t3os/tree/d40d76f0d684dceb67251a382da00bfffab57d78) (MIT License) is vendored at revision `d40d76f0d684dceb67251a382da00bfffab57d78`. Its upstream Git tree is `87d7134f41cdeb4455163f96a7bb384e512c36e9`. The prior Alpha 0.0.5 baseline (`64f8339fbc3339f6f07db2ece8818860bf2983a2`, tree `bd8fbb27e2c6b30fe23cd22bffb0b739b2fcfe58`) remains preserved in Git history and on the read-only Acer recovery reference; see [T3 OS 0.0.5 to 0.0.8 upgrade notes](../../docs/T3OS-UPGRADE-0.0.5-TO-0.0.8.md). Verify the pinned tree from a Git checkout:

    git rev-parse HEAD:crates/navi-vm/t3os

The upstream installer expects release metadata or its own Git root. For an isolated build, export the pinned tree with the provided script from a clean Git checkout. The script only prepares a source folder. It does not run an installer.

    python scripts/export-t3os.py /path/to/new/source-directory

Follow the [Navi guest pilot](../../docs/T3OS.md) with dedicated virtual disks. The installer can erase physical disks. Never run its provisioning or flashing scripts on the Windows host. Installer images may contain private credentials. The user's installed T3 disk, ISO files, runtime overlays and keys remain local.

## Windows storage

A saved console uses a working copy of the last validated overlay. Only a confirmed guest shutdown followed by a disk check promotes that copy. The temporary console and automated jobs use disposable overlays. See [connection, recovery and resource settings](../../windows/README.md).
