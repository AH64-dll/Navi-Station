"""Persistent VM resource limits and local inference device selection."""
import json
import os
import re
import tempfile
from pathlib import Path

DEFAULTS = dict(dynamic=True, max_gib=0, max_cpus=0, gpu="Auto")
GPUS = ("Auto", "NVIDIA", "AMD")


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


def windows_memory():
    import ctypes
    data = (ctypes.c_ulonglong * 8)()
    data[0] = ctypes.sizeof(data)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(data)):
        raise ctypes.WinError()
    return data[2] // 1048576, data[4] // 1048576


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
    if free < 4096:
        return max(4096, actual - 512)
    if free > 5120:
        return min(ceiling, actual + 256)
    return actual


def choose_gpu(output, size_mib, preference):
    devices = re.findall(
        r"^\s*(Vulkan\d+):\s*(NVIDIA|AMD|Radeon)\b.*?\(\d+ MiB, (\d+) MiB free\)",
        output, re.M | re.I,
    )
    choices = []
    for name, label, free in devices:
        vendor = "NVIDIA" if label.upper() == "NVIDIA" else "AMD"
        if preference in ("Auto", vendor) and int(free) >= size_mib + 1024:
            choices.append((vendor == "NVIDIA", int(free), name))
    return max(choices)[2] if choices else None
