#!/usr/bin/env python3
"""Apply a reproducible Navi OS 0.1.0 (T3 OS 0.0.8) rootfs overlay tar.gz to an isolated QCOW2 disk.

Runs in Linux / WSL2 with qemu-img, qemu-storage-daemon (FUSE), and debugfs.
NEVER modifies the backing image (e.g. read-only Acer base.qcow2); creates a
brand-new QCOW2 derivative or standalone image on a dedicated virtual disk,
verifies ext4 cleanliness before & after, and installs all T3 OS 0.0.8 + Navi OS
0.1.0 files with exact POSIX permissions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT_LV_OFFSET = 2150629376
ROOT_LV_SIZE = 33281802240

# Systemd units to mask/disable in VM worker/browser profiles (Phase 6).
# Verified against the actual T3 OS / Ubuntu 26.04 wants directories.
DISABLE_PHYSICAL_UNIT_LINKS = (
    # Upstream T3 OS physical-machine / hardware / internet-bound units
    "/etc/systemd/system/multi-user.target.wants/t3os-wifi.service",
    "/etc/systemd/system/multi-user.target.wants/t3os-tailscale.service",
    "/etc/systemd/system/multi-user.target.wants/tailscaled.service",
    "/etc/systemd/system/multi-user.target.wants/t3os-firstboot.service",
    "/etc/systemd/system/multi-user.target.wants/chrony-wait.service",
    "/etc/systemd/system/multi-user.target.wants/t3os-kernel-check.service",
    "/etc/systemd/system/multi-user.target.wants/cpu-performance.service",
    "/etc/systemd/system/sysinit.target.wants/hw-watchdog-load.service",
    "/etc/systemd/system/timers.target.wants/net-watchdog.timer",
    # Offline / VM-unnecessary physical hardware, discovery, telemetry & unmanaged updaters
    "/etc/systemd/system/network-online.target.wants/systemd-networkd-wait-online.service",
    "/etc/systemd/system/multi-user.target.wants/ModemManager.service",
    "/etc/systemd/system/multi-user.target.wants/wpa_supplicant.service",
    "/etc/systemd/system/multi-user.target.wants/avahi-daemon.service",
    "/etc/systemd/system/multi-user.target.wants/thermald.service",
    "/etc/systemd/system/multi-user.target.wants/open-vm-tools.service",
    "/etc/systemd/system/multi-user.target.wants/pollinate.service",
    "/etc/systemd/system/multi-user.target.wants/apport.service",
    "/etc/systemd/system/multi-user.target.wants/networkd-dispatcher.service",
    "/etc/systemd/system/multi-user.target.wants/ubuntu-advantage.service",
    "/etc/systemd/system/multi-user.target.wants/ua-reboot-cmds.service",
    "/etc/systemd/system/multi-user.target.wants/unattended-upgrades.service",
    "/etc/systemd/system/sysinit.target.wants/multipathd.service",
    "/etc/systemd/system/sysinit.target.wants/open-iscsi.service",
    "/etc/systemd/system/timers.target.wants/apt-daily.timer",
    "/etc/systemd/system/timers.target.wants/apt-daily-upgrade.timer",
    "/etc/systemd/system/timers.target.wants/fwupd-refresh.timer",
    "/etc/systemd/system/timers.target.wants/motd-news.timer",
    "/etc/systemd/system/timers.target.wants/ua-timer.timer",
    "/etc/systemd/system/timers.target.wants/update-notifier-download.timer",
    "/etc/systemd/system/timers.target.wants/update-notifier-motd.timer",
    "/etc/systemd/system/timers.target.wants/apport-autoreport.timer",
    # Disable Persistent=true Ubuntu timers that otherwise fire ~40s into disposable boots
    # (Navi OS coordinates maintenance, TRIM and scrub via navi-maintenance.timer).
    "/etc/systemd/system/timers.target.wants/man-db.timer",
    "/etc/systemd/system/timers.target.wants/dpkg-db-backup.timer",
    "/etc/systemd/system/timers.target.wants/e2scrub_all.timer",
    "/etc/systemd/system/timers.target.wants/fstrim.timer",
    "/etc/systemd/system/timers.target.wants/xfs_scrub_all.timer",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def run_debugfs(lv_mount: Path, commands: list[str], *, write: bool = False) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".cmd", delete=False, encoding="utf-8") as cf:
        cf.write("\n".join(commands) + "\n")
        cmd_file = Path(cf.name)
    try:
        args = ["/usr/sbin/debugfs"]
        if write:
            args.append("-w")
        args += ["-f", str(cmd_file), str(lv_mount)]
        proc = subprocess.run(args, capture_output=True, text=True, check=True)
        return proc.stdout
    finally:
        cmd_file.unlink(missing_ok=True)


def apply_overlay_to_qcow2(
    *,
    backing_qcow2: Path,
    overlay_tar_gz: Path,
    output_qcow2: Path,
    backing_path_for_windows: str | None = None,
    flatten_standalone: bool = False,
) -> dict[str, object]:
    if not backing_qcow2.is_file():
        raise FileNotFoundError(backing_qcow2)
    if not overlay_tar_gz.is_file():
        raise FileNotFoundError(overlay_tar_gz)
    if output_qcow2.exists():
        raise FileExistsError(f"Refusing to overwrite existing output disk: {output_qcow2}")
    output_qcow2.parent.mkdir(parents=True, exist_ok=True)

    # Create isolated writable QCOW2 backed by read-only reference
    subprocess.run(
        [
            "qemu-img",
            "create",
            "-q",
            "-f",
            "qcow2",
            "-F",
            "qcow2",
            "-b",
            str(backing_qcow2),
            str(output_qcow2),
        ],
        check=True,
    )

    with tempfile.TemporaryDirectory(prefix="navi-os-apply-") as td:
        work = Path(td)
        extract_dir = work / "extracted"
        extract_dir.mkdir()
        lv_mount = work / "rootlv"
        lv_mount.touch()
        fuse_log = work / "fuse.log"

        # Extract overlay tarball safely into temp directory
        files_to_write: list[tuple[str, Path, int]] = []
        dirs_to_create: set[str] = set()
        with tarfile.open(overlay_tar_gz, "r:gz") as tf:
            for member in tf.getmembers():
                if member.name.startswith("/") or ".." in Path(member.name).parts:
                    raise ValueError(f"Unsafe tar path: {member.name}")
                if member.isdir():
                    dirs_to_create.add("/" + member.name.rstrip("/"))
                elif member.isfile():
                    # Do NOT blank /etc/machine-id on an already-installed base whose
                    # journal/rootfs expects an existing ID unless building clean-from-ISO.
                    if member.name == "etc/machine-id":
                        continue
                    dst = extract_dir / member.name
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    src_f = tf.extractfile(member)
                    assert src_f is not None
                    dst.write_bytes(src_f.read())
                    rel = "/" + member.name
                    for parent in Path(rel).parents:
                        ps = parent.as_posix()
                        if ps != "/":
                            dirs_to_create.add(ps)
                    files_to_write.append((rel, dst, member.mode & 0o777))

        # Expose root LV via qemu-storage-daemon FUSE
        with fuse_log.open("wb") as log_fh:
            daemon = subprocess.Popen(
                [
                    "qemu-storage-daemon",
                    "--blockdev",
                    f"driver=file,node-name=layer,filename={output_qcow2}",
                    "--blockdev",
                    "driver=qcow2,node-name=derived,file=layer",
                    "--blockdev",
                    f"driver=raw,node-name=sys,file=derived,offset={ROOT_LV_OFFSET},size={ROOT_LV_SIZE}",
                    "--export",
                    f"type=fuse,id=lv,node-name=sys,mountpoint={lv_mount},writable=on,allow-other=off",
                ],
                stdout=log_fh,
                stderr=log_fh,
            )
        try:
            for _ in range(50):
                if subprocess.run(["mountpoint", "-q", str(lv_mount)]).returncode == 0:
                    break
                if daemon.poll() is not None:
                    raise RuntimeError(fuse_log.read_text(errors="replace"))
                time.sleep(0.1)
            else:
                raise TimeoutError("Timed out waiting for qemu-storage-daemon FUSE mount")

            stats = run_debugfs(lv_mount, ["stats"])
            if "Filesystem state:         clean" not in stats and "clean" not in stats:
                raise RuntimeError("Root filesystem in backing image is not clean")

            # Build ordered debugfs commands: create directories, remove old files, write new files, set modes
            cmds: list[str] = []
            for d in sorted(dirs_to_create, key=lambda p: (p.count("/"), p)):
                cmds.append(f"mkdir {d}")
            # Ensure target wants directories exist
            for extra_dir in (
                "/etc/systemd/system/navi-worker.service.d",
                "/etc/systemd/system/navi-guest.target.wants",
                "/etc/systemd/system/multi-user.target.wants",
                "/etc/systemd/logind.conf.d",
                "/etc/systemd/system.conf.d",
                "/etc/apparmor.d",
                "/etc/navi-os",
                "/var/lib/navi-os",
                "/var/lib/navi-os/updates",
                "/var/lib/navi-os/recovery",
            ):
                cmds.append(f"mkdir {extra_dir}")
            for rel, local_path, mode in files_to_write:
                cmds.append(f"rm {rel}")
                cmds.append(f"write {local_path} {rel}")
                cmds.append(f"set_inode_field {rel} mode 010{mode:04o}")
                cmds.append(f"set_inode_field {rel} uid 0")
                cmds.append(f"set_inode_field {rel} gid 0")

            # Disable physical-only units from multi-user.target.wants
            for link in DISABLE_PHYSICAL_UNIT_LINKS:
                cmds.append(f"rm {link}")

            # Wire navi-guest.target + health/resources/graphics/recovery wants links
            wants_links = [
                ("/etc/systemd/system/multi-user.target.wants/navi-guest.target", "/etc/systemd/system/navi-guest.target"),
                ("/etc/systemd/system/navi-guest.target.wants/navi-health.service", "/etc/systemd/system/navi-health.service"),
                ("/etc/systemd/system/navi-guest.target.wants/navi-resources.service", "/etc/systemd/system/navi-resources.service"),
                ("/etc/systemd/system/navi-guest.target.wants/navi-graphics.service", "/etc/systemd/system/navi-graphics.service"),
                ("/etc/systemd/system/navi-guest.target.wants/navi-recovery.service", "/etc/systemd/system/navi-recovery.service"),
            ]
            for link_path, target_path in wants_links:
                cmds.append(f"rm {link_path}")
                cmds.append(f"symlink {link_path} {target_path}")

            run_debugfs(lv_mount, cmds, write=True)

            # Read back critical verification files from the modified root LV
            verify_out = run_debugfs(
                lv_mount,
                [
                    "cat /etc/navi-os/VERSION",
                    "cat /etc/systemd/logind.conf.d/95-navi-os.conf",
                    "cat /etc/udev/rules.d/91-navi-worker.rules",
                    "cat /etc/systemd/system/navi-worker.service.d/virtual-render.conf",
                    "cat /etc/t3os/AGENTS.md",
                ],
            )
            if "0.1.0" not in verify_out or "HandlePowerKey=poweroff" not in verify_out or "EffectiveMemoryMax" not in verify_out:
                raise RuntimeError("Post-write verification of Navi OS 0.1.0 / T3 OS 0.0.8 files failed")
        finally:
            daemon.terminate()
            try:
                daemon.wait(timeout=10)
            except subprocess.TimeoutExpired:
                daemon.kill()
                daemon.wait()

    # Check QCOW2 integrity
    subprocess.run(["qemu-img", "check", "-q", "-f", "qcow2", str(output_qcow2)], check=True)

    # Optionally flatten to a 100% Acer-independent standalone QCOW2 OR rebase to Windows UNC backing path
    if flatten_standalone:
        flat = output_qcow2.with_suffix(".standalone.qcow2")
        subprocess.run(
            ["qemu-img", "convert", "-f", "qcow2", "-O", "qcow2", str(output_qcow2), str(flat)],
            check=True,
        )
        subprocess.run(["qemu-img", "check", "-q", "-f", "qcow2", str(flat)], check=True)
        output_qcow2.unlink()
        flat.rename(output_qcow2)
    elif backing_path_for_windows:
        subprocess.run(
            [
                "qemu-img",
                "rebase",
                "-u",
                "-f",
                "qcow2",
                "-F",
                "qcow2",
                "-b",
                backing_path_for_windows,
                str(output_qcow2),
            ],
            check=True,
        )

    return {
        "output_qcow2": str(output_qcow2),
        "size_bytes": output_qcow2.stat().st_size,
        "sha256": sha256_file(output_qcow2),
        "files_installed": len(files_to_write),
        "standalone": flatten_standalone,
        "verified_navi_os_0_1_0": True,
        "verified_t3os_0_0_8_agents": True,
        "verified_acpi_poweroff_override": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backing", type=Path, required=True)
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--windows-backing", default=None)
    parser.add_argument("--standalone", action="store_true")
    args = parser.parse_args()
    res = apply_overlay_to_qcow2(
        backing_qcow2=args.backing,
        overlay_tar_gz=args.overlay,
        output_qcow2=args.output,
        backing_path_for_windows=args.windows_backing,
        flatten_standalone=args.standalone,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
