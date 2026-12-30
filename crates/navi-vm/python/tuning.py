"""Persistent VM resource limits and local inference device selection."""
import json
import os
import re
import tempfile
from pathlib import Path

DEFAULTS = dict(dynamic=True, max_gib=0, max_cpus=0, gpu="Auto")
GPUS = ("Auto", "NVIDIA", "AMD", "Intel")


def validate(values):
    if not isinstance(values, dict) or set(values) != set(DEFAULTS):
        raise ValueError("Invalid VM settings fields")
    if type(values["dynamic"]) is not bool or values["gpu"] not in GPUS:
        raise ValueError("Invalid resource mode or graphics preference")
    for key, low, high in (("max_gib", 4 if os.name == "nt" else 8, 264), ("max_cpus", 1, 128)):
        value = values[key]
        if type(value) is not int or (value and not low <= value <= high):
            raise ValueError(f"{key} must be 0 (automatic) or {low} to {high}")
    return values


def load(root):
    try:
        return validate(json.loads((root / "resources.json").read_text("utf-8")))
    except FileNotFoundError:
        return DEFAULTS.copy()


def save(root, values):
    validate(values)
    with tempfile.NamedTemporaryFile("w", dir=root, delete=False) as out:
        path = Path(out.name)
        try:
            json.dump(values, out)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            path.unlink(missing_ok=True)
            raise
    try:
        os.replace(path, root / "resources.json")
    finally:
        path.unlink(missing_ok=True)


def plan(settings, available_mib, capacity, cpus=None, extra=None):
    validate(settings)
    if available_mib < 12288 or capacity < 1:
        raise RuntimeError("T3 needs 8 GiB plus 4 GiB of host headroom and a CPU")
    capacity = min(128, capacity, settings["max_cpus"] or 128)
    if cpus is None:
        cpus = capacity
    if not 1 <= cpus <= capacity:
        raise ValueError("Requested CPUs exceed settings or host capacity")
    safe = min(256, available_mib // 1024 - 12)
    if settings["max_gib"]:
        safe = min(safe, settings["max_gib"] - 8)
    if extra is None:
        extra = safe if settings["dynamic"] else 0
    if not 0 <= extra <= safe:
        raise ValueError("Requested memory exceeds settings or available headroom")
    return cpus, extra * 1024


def windows_total():
    import ctypes
    data = (ctypes.c_ulonglong * 8)()
    data[0] = ctypes.sizeof(data)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(data)):
        raise ctypes.WinError()
    return data[1] // 1048576


def growth(managed, drive_free_mib):
    """Page file growth to rely on. Windows adds it by itself, but never fill the drive."""
    return min(4096, max(0, drive_free_mib - 12288)) if managed else 0


def self_sized(files):
    """Windows records a page file that it sizes itself as "?:" or with sizes of 0 0."""
    lines = [files] if isinstance(files, str) else files
    return any(line.startswith("?:") or line.endswith(" 0 0") for line in lines)


def page_file_growth():
    import shutil
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management") as key:
            files = winreg.QueryValueEx(key, "PagingFiles")[0]
        return growth(self_sized(files), shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\").free // 1048576)
    except OSError:
        return 0


def windows_memory():
    import ctypes
    data = (ctypes.c_ulonglong * 8)()
    data[0] = ctypes.sizeof(data)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(data)):
        raise ctypes.WinError()
    return data[2] // 1048576, data[4] // 1048576 + page_file_growth()


def browser_plan(settings, free, commit, capacity):
    """Size the Windows offline browser only. Reserve host RAM and QEMU overhead."""
    validate(settings)
    cpus = min(capacity, settings["max_cpus"] or 128, 128)
    if cpus < 1:
        raise RuntimeError("No logical processors available")
    safe = (min(free, commit) - 4096 - 512) // 256 * 256
    if settings["dynamic"]:
        ram = min(safe, (settings["max_gib"] or 264) * 1024)
    else:
        ram = (settings["max_gib"] or 8) * 1024
    if ram < 4096 or ram > safe:
        raise RuntimeError(f"Need {max(4096, ram) + 4608} MiB available RAM and commit for T3 browser")
    return cpus, ram


def browser_target(actual, ceiling, free):
    return balance(actual, ceiling, free, 4096, 4096)


def balance(actual, ceiling, free, floor, reserve):
    """Next guest memory target. The gap between the limits prevents flapping."""
    if free < reserve:
        return max(floor, actual - 512)
    if free > reserve + 1024:
        return min(ceiling, actual + 256)
    return actual


OS_FLOOR = 1536  # Navi OS boots and runs browser jobs in 1280 MiB.
OS_FIXED = 4096
OVERHEAD = 512


def host_reserve(total_mib):
    """Memory always left to Windows: an eighth of the PC, from 2 to 4 GiB."""
    return min(4096, max(2048, total_mib // 8))


def os_plan(settings, free, commit, total, capacity, reserve=0, policy="balanced"):
    """Size a Navi OS guest from what this PC has free now.

    Returns vCPUs, guest MiB and the host reserve. A dynamic guest may use at most
    half of the PC's memory, because Windows cannot take back pages the guest used.
    """
    validate(settings)
    if policy not in ("balanced", "performance", "efficiency"):
        raise ValueError("Unknown power policy")
    if capacity < 1:
        raise RuntimeError("No logical processors available")
    # Leave processors for Windows unless the owner chose performance or a number.
    share = {"performance": capacity, "balanced": max(2, capacity * 2 // 3),
             "efficiency": max(1, capacity // 3)}[policy]
    cpus = min(capacity, settings["max_cpus"] or share, 128)
    reserve = reserve or host_reserve(total)
    safe = (min(free, commit) - reserve - OVERHEAD) // 256 * 256
    if settings["dynamic"]:
        ram = min(safe, settings["max_gib"] * 1024 or max(OS_FIXED, total // 512 * 256))
    else:
        ram = (settings["max_gib"] * 1024) or OS_FIXED
    if ram < OS_FLOOR or ram > safe:
        need = max(OS_FLOOR, ram) + reserve + OVERHEAD
        # Windows can run out of memory to promise while some of it still looks free.
        left = (f"{max(0, free) / 1024:.1f} GB is free" if free <= commit
                else f"Windows can only give out {max(0, commit) / 1024:.1f} GB more")
        raise RuntimeError(f"Navi OS needs {need / 1024:.1f} GB of free memory and {left}. Close some apps and try again.")
    return cpus, ram, reserve


def choose_gpu(output, size_mib, preference):
    devices = re.findall(
        r"^\s*(Vulkan\d+):\s*(NVIDIA|AMD|Radeon|Intel)\b.*?\(\d+ MiB, (\d+) MiB free\)",
        output, re.M | re.I,
    )
    choices = []
    for name, label, free in devices:
        vendor = {"NVIDIA": "NVIDIA", "INTEL": "Intel"}.get(label.upper(), "AMD")
        if preference in ("Auto", vendor) and int(free) >= size_mib + 1024:
            choices.append((vendor == "NVIDIA", int(free), name))
    return max(choices)[2] if choices else None
