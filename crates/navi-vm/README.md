# Navi VM

Station sends reviewed jobs through the Navi VM controller. The full VM boots T3 OS. Mini runs small Python jobs with a separate Linux kernel and initramfs. Local inference uses the host GPU. The Windows Sandbox launcher uses a separate Debian WSL workspace.

| Layer | Implementation |
| --- | --- |
| Guest OS | [t3os](t3os) contains the complete upstream source snapshot including [setup](t3os/setup), [installer](t3os/stick), [guest filesystem](t3os/stick/root) and [tests](t3os/tests). |
| Navi guest integration | [guest](guest) contains the seed and worker services, device access rule, browser setup and optional render group configuration. |
| Shared runtime | [src](src) contains the Rust worker, transport, ledger, resource checks and job protocol. |
| Orchestration | [python](python) provides assignment state, boot control, resource policy, balancing and Mini management. |
| Windows | [Windows host](../../windows) provides WHPX startup, read-only media verification, QCOW2 overlays, authenticated virtio-serial and GPU checks. |
| Validation | [Controller tests](tests), [Windows tests](../../windows/BUILD.md) and [qualification](../../docs/windows/qualification.md). |

## Guest provenance

The complete [pingdotgg/t3os source](https://github.com/pingdotgg/t3os/tree/64f8339fbc3339f6f07db2ece8818860bf2983a2) is vendored at revision 64f8339fbc3339f6f07db2ece8818860bf2983a2. Its upstream Git tree is bd8fbb27e2c6b30fe23cd22bffb0b739b2fcfe58. Verify it with the following command from a Git checkout.

    git rev-parse HEAD:crates/navi-vm/t3os

The upstream installer expects release metadata or its own Git root. For an isolated build, export the pinned tree with the provided script from a clean Git checkout. The script only prepares a source folder. It does not run an installer.

    python scripts/export-t3os.py /path/to/new/source-directory

Follow the [Navi guest pilot](../../docs/T3OS.md) with dedicated virtual disks. The installer can erase physical disks. Never run its provisioning or flashing scripts on the Windows host. Installer images may contain private credentials. The user's installed T3 disk, ISO files, runtime overlays and keys remain local.

## Windows storage

A saved console uses a working copy of the last validated overlay. Only a confirmed guest shutdown followed by a disk check promotes that copy. The temporary console and automated jobs use disposable overlays. See [connection, recovery and resource settings](../../windows/README.md).
