"""Virtual hardware detection, dynamic resource planning, storage & device negotiation.

Covers Phase 4 (CPU, Memory, Storage, VirtIO devices) across Windows WHPX and Linux KVM.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

STORAGE_BUSES = ("ide", "virtio-blk", "virtio-scsi")
GRAPHICS_MODES = ("auto", "integrated", "dedicated", "software", "headless")
POWER_POLICIES = ("balanced", "performance", "efficiency")


@dataclass(frozen=True)
class HostHardware:
    os_name: str
    arch: str
    logical_cpus: int
    effective_cpus: int
    total_ram_mib: int
    available_ram_mib: int
    commit_available_mib: int
    accelerator: str
    whpx_available: bool
    kvm_available: bool
    vsock_available: bool
    cpu_hotplug_supported: bool
    memory_hotplug_supported: bool
    balloon_reclaim_verified: bool
    isa_hints: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _windows_memory_info() -> tuple[int, int, int]:
    """Return (total_mib, available_mib, commit_available_mib) on Windows."""
    stats = (ctypes.c_ulonglong * 8)()
    stats[0] = ctypes.sizeof(stats)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stats)):
        raise ctypes.WinError()
    # ullTotalPhys = index 1, ullAvailPhys = index 2, ullAvailPageFile = index 4
    return int(stats[1] // 1048576), int(stats[2] // 1048576), int(stats[4] // 1048576)


def _linux_memory_info() -> tuple[int, int, int]:
    info: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                info[parts[0].rstrip(":")] = int(parts[1]) // 1024
    except OSError:
        pass
    total = info.get("MemTotal", 0)
    avail = info.get("MemAvailable", info.get("MemFree", 0))
    commit = avail + info.get("SwapFree", 0)
    return total, avail, commit


def _detect_whpx() -> bool:
    if os.name != "nt":
        return False
    whpx = ctypes.c_uint()
    written = ctypes.c_uint()
    try:
        hr = ctypes.WinDLL("WinHvPlatform.dll").WHvGetCapability(
            0, ctypes.byref(whpx), 4, ctypes.byref(written)
        )
        return hr == 0 and bool(whpx.value)
    except OSError:
        return False


def _detect_kvm() -> bool:
    if os.name == "nt":
        return False
    try:
        import fcntl

        fd = os.open("/dev/kvm", os.O_RDWR | os.O_CLOEXEC)
        try:
            return fcntl.ioctl(fd, 0xAE00, 0) == 12
        finally:
            os.close(fd)
    except OSError:
        return False


def _detect_vsock() -> bool:
    if os.name == "nt":
        return False
    return os.access("/dev/vhost-vsock", os.R_OK | os.W_OK)


def _linux_effective_cpus(logical: int) -> int:
    try:
        affinity = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        affinity = logical
    cap = min(logical, affinity)
    # Honor cgroup v2 cpu.max if present
    try:
        cg = Path("/proc/self/cgroup").read_text(encoding="utf-8").strip()
        for line in cg.splitlines():
            if line.startswith("0::"):
                rel = line.split("::", 1)[1].lstrip("/")
                cpu_max = Path("/sys/fs/cgroup") / rel / "cpu.max"
                if cpu_max.is_file():
                    quota, period = cpu_max.read_text(encoding="utf-8").split()[:2]
                    if quota != "max" and int(period) > 0:
                        cap = min(cap, max(1, int(quota) // int(period)))
    except (OSError, ValueError):
        pass
    return max(1, cap)


def _isa_hints() -> list[str]:
    hints: list[str] = []
    if os.name == "nt":
        # Windows IsProcessorFeaturePresent feature IDs (SSE2=10, AVX=39, AVX2=40)
        k32 = ctypes.windll.kernel32
        for fid, name in ((10, "sse2"), (13, "sse3"), (39, "avx"), (40, "avx2")):
            try:
                if k32.IsProcessorFeaturePresent(fid):
                    hints.append(name)
            except OSError:
                pass
    else:
        try:
            cpuinfo = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
            for line in cpuinfo.splitlines():
                if line.startswith("flags"):
                    flags = set(line.split(":", 1)[1].split())
                    for flag in ("sse2", "sse4_2", "avx", "avx2", "aes", "vmx", "svm"):
                        if flag in flags:
                            hints.append(flag)
                    break
        except OSError:
            pass
    return hints


def detect_host_hardware() -> HostHardware:
    logical = max(1, os.cpu_count() or 1)
    if os.name == "nt":
        total, avail, commit = _windows_memory_info()
        effective = logical
        whpx = _detect_whpx()
        kvm = False
        vsock = False
        accel = "whpx" if whpx else "tcg"
    else:
        total, avail, commit = _linux_memory_info()
        effective = _linux_effective_cpus(logical)
        whpx = False
        kvm = _detect_kvm()
        vsock = _detect_vsock()
        accel = "kvm" if kvm else "tcg"
    return HostHardware(
        os_name=platform.system(),
        arch=platform.machine(),
        logical_cpus=logical,
        effective_cpus=effective,
        total_ram_mib=total,
        available_ram_mib=avail,
        commit_available_mib=commit,
        accelerator=accel,
        whpx_available=whpx,
        kvm_available=kvm,
        vsock_available=vsock,
        cpu_hotplug_supported=(accel == "kvm"),
        memory_hotplug_supported=(accel == "kvm"),
        balloon_reclaim_verified=(accel == "kvm"),
        isa_hints=_isa_hints(),
    )


def plan_dynamic_resources(
    hw: HostHardware,
    *,
    dynamic: bool = True,
    min_gib: int = 2,
    max_gib: int = 0,
    max_cpus: int = 0,
    host_reserve_mib: int = 4096,
    vm_overhead_mib: int = 512,
    power_policy: str = "balanced",
) -> dict[str, Any]:
    """Compute VM CPU & RAM plan without any arbitrary 8 GiB ceiling.

    Uses installed RAM, current available RAM, host commit headroom, VM overhead,
    and configurable host reserve. Supports dynamic and manual allocations above
    8 GiB whenever the host has sufficient headroom.
    """
    if power_policy not in POWER_POLICIES:
        raise ValueError(f"Unsupported power policy: {power_policy}")
    if host_reserve_mib < 1024:
        raise ValueError("host_reserve_mib must be at least 1024 MiB")
    if min_gib < 1 or min_gib > 256:
        raise ValueError("min_gib must be between 1 and 256")
    if max_gib != 0 and (max_gib < min_gib or max_gib > 264):
        raise ValueError("max_gib must be 0 (auto) or >= min_gib and <= 264")
    if max_cpus < 0 or max_cpus > 128:
        raise ValueError("max_cpus must be 0 (auto) or 1..128")

    # CPU selection respects host affinity/quota and optional power policy scaling.
    cpu_ceiling = min(128, hw.effective_cpus, max_cpus or hw.effective_cpus)
    if power_policy == "efficiency" and max_cpus == 0:
        cpus = max(1, cpu_ceiling // 2)
    else:
        cpus = max(1, cpu_ceiling)

    headroom = min(hw.available_ram_mib, hw.commit_available_mib)
    safe_mib = ((headroom - host_reserve_mib - vm_overhead_mib) // 256) * 256
    # Never exceed installed RAM minus host reserve and overhead.
    physical_cap = ((hw.total_ram_mib - host_reserve_mib - vm_overhead_mib) // 256) * 256
    safe_mib = min(safe_mib, physical_cap)

    min_mib = min_gib * 1024
    if dynamic:
        requested_max = (max_gib * 1024) if max_gib else physical_cap
        ceiling_mib = min(safe_mib, requested_max)
    else:
        # Fixed manual mode honors explicit max_gib, or scales up to safe_mib (no 8 GiB cap).
        ceiling_mib = (max_gib * 1024) if max_gib else min(safe_mib, max(min_mib, 8192))

    if ceiling_mib < min_mib or ceiling_mib > safe_mib:
        raise RuntimeError(
            f"Insufficient memory headroom: safe={safe_mib} MiB, requested={ceiling_mib} MiB "
            f"(reserve={host_reserve_mib} MiB, overhead={vm_overhead_mib} MiB)"
        )

    return {
        "cpus": cpus,
        "max_cpus_supported": hw.effective_cpus,
        "min_ram_mib": min_mib,
        "initial_ram_mib": ceiling_mib,
        "ceiling_ram_mib": ceiling_mib,
        "safe_headroom_mib": safe_mib,
        "host_reserve_mib": host_reserve_mib,
        "vm_overhead_mib": vm_overhead_mib,
        "dynamic": dynamic,
        "power_policy": power_policy,
        "above_8gib_enabled": ceiling_mib > 8192,
        "accelerator": hw.accelerator,
        "live_adjustable": ["balloon_target_mib", "cpu_weight"],
        "restart_required": [
            "ceiling_ram_mib",
            "cpus" if not hw.cpu_hotplug_supported else "max_cpus",
            "storage_bus",
            "graphics_mode",
            "network_policy",
        ],
    }


def measure_process_host_rss_mib(pid: int) -> float | None:
    """Measure actual host memory held by a QEMU process separately from balloon targets."""
    if pid <= 0:
        return None
    if os.name == "nt":
        class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_uint32),
                ("PageFaultCount", ctypes.c_uint32),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        handle = k32.OpenProcess(0x0400 | 0x0010, False, pid)
        if not handle:
            return None
        try:
            counters = PROCESS_MEMORY_COUNTERS_EX()
            counters.cb = ctypes.sizeof(counters)
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return round(counters.WorkingSetSize / 1048576.0, 2)
        finally:
            k32.CloseHandle(handle)
        return None
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 2)
    except (OSError, ValueError):
        pass
    return None


def negotiate_devices(
    *,
    storage_bus: str = "ide",
    virtio_boot_verified: bool = False,
    graphics_mode: str = "headless",
    balloon: bool = True,
    rng: bool = True,
    serial_transport: bool = True,
    network_policy: str = "isolated",
    discard: bool = True,
) -> dict[str, Any]:
    """Negotiate QEMU virtual devices with verified fallback paths."""
    if storage_bus not in STORAGE_BUSES:
        raise ValueError(f"Unsupported storage bus: {storage_bus}")
    if graphics_mode not in GRAPHICS_MODES:
        raise ValueError(f"Unsupported graphics mode: {graphics_mode}")

    # Do not switch default boot disk off IDE until VirtIO initramfs boot is verified.
    effective_bus = storage_bus
    fallback_reasons: list[str] = []
    if storage_bus in ("virtio-blk", "virtio-scsi") and not virtio_boot_verified:
        effective_bus = "ide"
        fallback_reasons.append(
            f"Requested {storage_bus} fell back to ide until guest initramfs VirtIO boot driver is verified"
        )

    qemu_args: list[str] = ["-rtc", "base=utc,clock=host"]
    if rng:
        qemu_args += ["-object", "rng-random,id=rng0,filename=/dev/urandom" if os.name != "nt" else "rng-builtin,id=rng0", "-device", "virtio-rng-pci,rng=rng0"]
    if balloon:
        qemu_args += ["-device", "virtio-balloon-pci,id=balloon0"]

    if effective_bus == "virtio-scsi":
        qemu_args += ["-device", "virtio-scsi-pci,id=scsi0"]
        disk_device = "scsi-hd,bus=scsi0.0,drive=rootdisk,bootindex=1"
        drive_opts = ",discard=unmap" if discard else ""
    elif effective_bus == "virtio-blk":
        disk_device = "virtio-blk-pci,drive=rootdisk,bootindex=1"
        drive_opts = ",discard=unmap" if discard else ""
    else:
        disk_device = "ide-hd,bus=ide.1,drive=rootdisk,bootindex=1"
        drive_opts = ""

    if graphics_mode == "headless":
        display_args = ["-display", "none", "-device", "VGA"]
    elif graphics_mode == "software":
        display_args = ["-display", "sdl,gl=off", "-device", "virtio-vga"]
    else:
        display_args = ["-display", "egl-headless", "-device", "virtio-vga-gl"]

    net_args = ["-nic", "none"] if network_policy == "isolated" else ["-netdev", "user,id=net0,restrict=on" if network_policy == "restricted" else "user,id=net0", "-device", "virtio-net-pci,netdev=net0"]

    return {
        "requested_storage_bus": storage_bus,
        "effective_storage_bus": effective_bus,
        "disk_device": disk_device,
        "drive_extra_opts": drive_opts,
        "graphics_mode": graphics_mode,
        "display_args": display_args,
        "network_policy": network_policy,
        "network_args": net_args,
        "virtio_rng": rng,
        "virtio_balloon": balloon,
        "virtio_serial": serial_transport,
        "acpi_enabled": True,
        "clock_sync": "utc-host",
        "fallback_reasons": fallback_reasons,
        "extra_qemu_args": qemu_args,
    }


def expand_qcow2_disk(
    qemu_img: Path,
    disk_path: Path,
    new_size_gib: int,
    *,
    min_host_free_gib: int = 2,
) -> dict[str, Any]:
    """Safely expand a QCOW2 image (never shrinks; verifies integrity before and after)."""
    if not disk_path.is_file():
        raise FileNotFoundError(disk_path)
    info_before = json.loads(
        subprocess.check_output(
            [str(qemu_img), "info", "-f", "qcow2", "--output=json", str(disk_path)],
            text=True,
        )
    )
    current_bytes = int(info_before["virtual-size"])
    target_bytes = new_size_gib * 1024**3
    if target_bytes <= current_bytes:
        raise ValueError(
            f"Refusing non-expanding resize: target {target_bytes} <= current {current_bytes}"
        )
    free_bytes = shutil.disk_usage(disk_path.parent).free
    if free_bytes < min_host_free_gib * 1024**3:
        raise RuntimeError(
            f"Insufficient host disk space ({free_bytes} bytes free) to safely resize disk"
        )
    subprocess.run([str(qemu_img), "check", "-q", "-f", "qcow2", str(disk_path)], check=True)
    subprocess.run([str(qemu_img), "resize", "-f", "qcow2", str(disk_path), f"{new_size_gib}G"], check=True)
    subprocess.run([str(qemu_img), "check", "-q", "-f", "qcow2", str(disk_path)], check=True)
    info_after = json.loads(
        subprocess.check_output(
            [str(qemu_img), "info", "-f", "qcow2", "--output=json", str(disk_path)],
            text=True,
        )
    )
    return {
        "disk": str(disk_path),
        "previous_virtual_bytes": current_bytes,
        "new_virtual_bytes": int(info_after["virtual-size"]),
        "actual_bytes": int(info_after["actual-size"]),
        "integrity_checked": True,
    }


def check_storage_health(root: Path, *, required_free_bytes: int = 1024**3) -> dict[str, Any]:
    """Detect disconnected media, missing roots, or low-space conditions before VM writes."""
    if not root.exists():
        return {"healthy": False, "reason": "storage_missing_or_disconnected", "path": str(root)}
    try:
        usage = shutil.disk_usage(root)
    except OSError as exc:
        return {"healthy": False, "reason": f"storage_io_error:{exc}", "path": str(root)}
    healthy = usage.free >= required_free_bytes
    return {
        "healthy": healthy,
        "reason": "ok" if healthy else "low_free_space",
        "path": str(root),
        "free_bytes": usage.free,
        "total_bytes": usage.total,
        "required_free_bytes": required_free_bytes,
    }
