# Navi OS review

December 30, 2026, on Windows 11 with 24 GiB RAM, 12 logical processors, Radeon graphics and an RTX 4050.

**Verdict:** the base is good. It boots quickly, shuts down cleanly, uses little memory and draws through both GPUs. It was not ready for daily use, because much of what its settings offered was not connected to anything and agents could not work in it. The problems below marked fixed were fixed and rerun on this PC.

## How it works

1. Navi OS is one QCOW2 disk with Ubuntu 26.04, developer tools and T3. Navi VM starts it with QEMU and Windows Hypervisor Platform.
2. The disk is never written to. The saved machine writes to a copy that replaces the last save only after a clean shutdown and a disk check. A temporary session writes to a layer that is deleted.
3. The saved machine stays on for agents. Navi passes a small command service to it at startup through systemd credentials, so the disk does not change with Navi. Commands run as the desktop user, over a virtual serial port that only the program running the machine can open. That program keeps each project to its own commands and records what ran.
4. Its internet traffic passes a filter on the Windows side. The filter allows public addresses and name lookups, and drops everything for this PC and local networks. If the filter stops, nothing gets out.
5. An agent can also run a one-off job. It runs offline in a temporary session that is deleted.

## Problems found

| Area | Problem | State |
|---|---|---|
| Agents | A job could only take a fixed browser screenshot or ask a model a question. No agent could run anything | Fixed. Agents started from a project work freely in a machine that stays on |
| Agents | The first fix asked for approval of every script and deleted the machine afterwards. T3 OS exists to avoid exactly that | Fixed. Nothing asks for approval anymore, by the owner's decision. Pausing agents and the command history remain |
| Network | With internet on, the machine could also reach programs on this PC and the home network | Fixed with the filter on the Windows side |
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

- **Remote access from other computers.** SSH and Tailscale, which T3 OS uses for this, are turned off in the cleaned disk.
- **Sharing a folder with Windows** is not available. Agents clone or write files instead.
- **Updates, A/B recovery, the security policy engine and the maintenance schedule** exist as code with tests, but nothing in the running system calls them. Rebuild the disk to update it.
- **The window is a text terminal.** The T3 desktop runs inside but is not shown there.
- **CUDA and direct GPU access** do not work. Programs get accelerated OpenGL.
- **Memory that the guest has used** returns to Windows only when it closes.
- **AppArmor** profiles only log. They do not block.
- **Redistribution is not cleared.** The disk includes Google Chrome and other programs with their own terms. Do not publish it before checking them.

## Sign-in and passwords

The Linux account has no password and can use `sudo` without one, as in WSL. The disk is protected by the Windows account that owns it. Anyone who can use that Windows account can open Navi OS and its saved changes. So can agents you start from any project, without asking.

## Measurements

| Check on Windows | Result |
|---|---|
| Bash job from start to finished shutdown, 0.1.1 | 14.9 s. The first run after building the disk took 36.8 s |
| Time until the job ran | 11.5 s, and 28.6 s the first time |
| Clean shutdown | 2.3 s, and 6.8 s the first time |
| QEMU memory in use | 0.97 GB with 4.8 GB assigned |
| OpenGL readback on Radeon and RTX 4050 | Passed on both, with 1.5 and 2 GB assigned |
| Two saved sessions in a row | Both shut down and saved |
| First command from an agent while Navi OS is off | 11 to 15 s, including startup |
| Each command after that | 0.6 to 0.8 s |
| Six 2 s commands from two projects at once | 3 s |
| Restart from inside | Usable again after 11 to 14 s |
| Low memory | Saved and shut down by itself |
| Machine killed while running | Recovered with its written files |
| Network filter | 84 MB/s down, 11 MB/s up. PC, router and local addresses unreachable, also with the guest firewall removed |

The older T3 disk with 1280 MiB, measured before this work: idle at the login prompt it used 21% of one core and 1.4 GB. Ten browser jobs in a row passed, with a median of 37 s and a slowest run of 43 s.

## Build a clean disk

In WSL or Linux as root, from a flattened Navi OS disk. The source is only read.

    bash crates/navi-vm/navi-os/build/clean_image.sh navi-os-0.1.0-standalone.qcow2 navi-os-0.1.1.qcow2
