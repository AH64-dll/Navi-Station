# Navi OS on Linux

Agents started from a project in Navi Station can use Navi OS, a full Linux machine, without touching your files. It works as on Windows and uses the same disk image.

## Set up

You need x86-64 with KVM, QEMU with user networking, `qemu-img`, OpenSSL 3, Python 3.11 or newer, an ISO builder (`genisoimage` or `xorriso`) and read and write access to `/dev/kvm` and `/dev/vhost-vsock`. libvirt is only needed for the older [manual pilot](T3OS.md).

Link the disk once. It is only read and can stay on another drive.

~~~sh
navid vm os link --image /path/to/navi-os-0.1.1.qcow2
~~~

Changes are saved under `~/.local/share/navi/t3`. To keep them elsewhere, set `NAVI_VM_ROOT` to an empty folder with mode 0700 for both Station and `navid vm`. For Station, put it in `~/.config/navi/runtime.env`.

## What agents get

| Tool | Use |
|---|---|
| `navi_os_run`, `navi_os_output` | Commands in the machine that stays on. It starts with the first command, keeps files and programs, and has internet |
| `navi_os_computer` | A private screen to see and use web pages and programs with windows. See [Screens for agents](NAVI-OS-SCREENS.md) |
| `navi_run_in_vm`, `navi_vm_result` | One Bash or Python script in an offline machine that is deleted afterwards |

Sandbox workspaces never get these tools.

## Commands

| Command | Does |
|---|---|
| `navid vm os state` | Shows whether it runs, its memory and the linked disk |
| `navid vm os start`, `shutdown` | Turns it on, or shuts it down and saves |
| `navid vm os start --recover` or `--rollback` | After a crash: keeps the interrupted session, or returns to the last save |
| `navid vm os history` | Lists what agents ran |
| `navid vm os watch` | Shows the desktop and every agent's screen in your browser. The same as the **Navi OS** button |
| `navid vm os show` | Opens its screen. Needs `virt-viewer` or `tigervnc` |
| `navid vm pause`, `resume` | Stops or allows new work |
| `navid vm os-settings` | Shows settings. `--config` changes them. `not_applied` lists those without an effect |

Settings for the machine are only in the commands above.

## How it works

- QEMU runs directly under KVM with its seccomp sandbox on. The control channels are inherited socket pairs, so no other program can open them. QEMU ends if its controller ends.
- The machine runs as its own systemd user service. It survives a Station restart, and saves its disk when you log out. Without systemd it runs as a background process.
- Internet traffic passes [the filter used on Windows](../crates/navi-vm/python/net_guard.py). It drops traffic to this PC, all its addresses and local networks.
- Memory is sized from what is free at the start, up to half of the PC. Pages the guest frees return to Linux. Under 1.5 GB free, it saves and shuts down.

## Test

~~~sh
for part in agents screens pages jobs recovery; do
  python3 -B crates/navi-vm/tests/linux_machine_live.py $part --navid target/dist/navid --image navi-os-0.1.1.qcow2 --work /folder/with/space
done
~~~

Each part uses a private Station and VM folder and takes under a minute. The Python job is skipped unless Navi Mini is prepared.
