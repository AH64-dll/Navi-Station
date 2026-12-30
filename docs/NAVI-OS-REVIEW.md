# Navi OS review

December 30, 2026, on Windows 11 with 24 GiB RAM, 12 logical processors, Radeon graphics and an RTX 4050.

**Verdict:** the base is good. It boots quickly, shuts down cleanly, uses little memory and draws through both GPUs. It was not ready for daily use, because much of what its settings offered was not connected to anything and agents could not use it. The problems below marked fixed were fixed and rerun on this PC.

## How it works

1. Navi OS is one QCOW2 disk with Ubuntu 26.04, developer tools and T3. Navi VM starts it with QEMU and Windows Hypervisor Platform.
2. The disk is never written to. A temporary session writes to a layer that is deleted. A saved session writes to a copy that replaces the last save only after a clean shutdown and a disk check.
3. For a job, Navi builds a small ISO with one-time certificates and the guest program. The guest runs one job as an unprivileged account, returns the result over a private channel and shuts down.
4. A job has no network. The window can use the internet if the owner turns it on.

## Problems found

| Area | Problem | State |
|---|---|---|
| Agents | A job could only take a fixed browser screenshot or ask a model a question. No agent could run anything | Fixed. Agents can request Bash in Navi OS or Python in Navi Mini, and read the result |
| Agents | Node, npm and uv were installed for one account that jobs cannot read | Fixed |
| Memory | The full-size guest needed 8.7 GB free, although it works in 1.5 GB | Fixed. It needs 4.9 GB free here, which includes 3 GB kept for Windows |
| Memory | Starts were refused when the page file was small, although Windows grows it by itself | Fixed. Up to 4 GB of growth counts, only while the drive keeps 12 GB free |
| CPU | The guest took every logical processor | Fixed. It takes two thirds by default and background jobs run at lower priority |
| CPU | Each job also started the whole T3 desktop, which used a full core while booting | Fixed. Jobs skip it |
| Graphics | Only NVIDIA and AMD could be selected | Intel added. It could not be tested, because this PC has no Intel GPU |
| Disk | The slower IDE type was the default | Fixed. Navi OS uses VirtIO SCSI. The older T3 disk keeps IDE |
| Settings | Profile, update channel, maintenance, desktop, clipboard, telemetry, snapshots and rollback were saved and then ignored | Removed from the window. `vm os-settings` lists them under `not_applied` |
| Login | The window asked for a password that only the person who built the disk knew | Fixed. It signs in by itself |
| Privacy | The disk contained an SSH host key, an authorized key, a password hash, T3 signing keys, Codex state and install logs | Fixed in 0.1.1 with `navi-os/build/clean_image.sh` |
| Size | 15 GB | 4.7 GB |

## Not solved

- **Updates, A/B recovery, the security policy engine and the maintenance schedule** exist as code with tests, but nothing in the running system calls them. Rebuild the disk to update it.
- **The window is a text terminal.** The T3 desktop runs inside but is not shown there.
- **CUDA and direct GPU access** do not work. Programs get accelerated OpenGL.
- **Memory that the guest has used** returns to Windows only when it closes.
- **AppArmor** profiles only log. They do not block.
- **Redistribution is not cleared.** The disk includes Google Chrome and other programs with their own terms. Do not publish it before checking them.

## Sign-in and passwords

The Linux account has no password and can use `sudo` without one, as in WSL. The disk is protected by the Windows account that owns it. Anyone who can use that Windows account can open Navi OS and its saved changes.

## Measurements

| Check on Windows | Result |
|---|---|
| Bash job from start to finished shutdown, 0.1.1 | 14.9 s. The first run after building the disk took 36.8 s |
| Time until the job ran | 11.5 s, and 28.6 s the first time |
| Clean shutdown | 2.3 s, and 6.8 s the first time |
| QEMU memory in use | 0.97 GB with 4.8 GB assigned |
| OpenGL readback on Radeon and RTX 4050 | Passed on both, with 1.5 and 2 GB assigned |
| Two saved sessions in a row | Both shut down and saved |

The older T3 disk with 1280 MiB, measured before this work: idle at the login prompt it used 21% of one core and 1.4 GB. Ten browser jobs in a row passed, with a median of 37 s and a slowest run of 43 s.

## Build a clean disk

In WSL or Linux as root, from a flattened Navi OS disk. The source is only read.

    bash crates/navi-vm/navi-os/build/clean_image.sh navi-os-0.1.0-standalone.qcow2 navi-os-0.1.1.qcow2
