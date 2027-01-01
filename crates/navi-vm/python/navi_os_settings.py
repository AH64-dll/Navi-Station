"""Functional 6-area Navi OS Station Settings schema, validation, persistence & effective state (Phase 14)."""

import copy
import json
import os
import tempfile
from pathlib import Path

OS_PROFILES = ("worker", "browser", "development", "desktop", "sandbox", "maintenance", "recovery")
OS_GPU_MODES = ("auto", "integrated", "dedicated", "software", "headless")
OS_ACCELERATORS = ("auto", "whpx", "kvm", "tcg")
OS_STORAGE_BUSES = ("auto", "ide", "virtio-blk", "virtio-scsi")
OS_POWER_POLICIES = ("balanced", "performance", "efficiency")
OS_NETWORK_POLICIES = ("isolated", "restricted", "internet", "development", "maintenance")
OS_CHANNELS = ("stable", "beta", "nightly", "pinned")
OS_SCHEDULES = ("daily", "weekly", "manual")
OS_SANDBOX_POLICIES = ("strict", "standard")
OS_STARTUP_MODES = ("on_demand", "manual")

# What the running system uses. Everything else is stored for later versions and
# reported as not in effect, so the interface never offers a switch that does nothing.
OS_APPLIED = {
    "windows": {
        ("virtual_machine", "storage_bus"),
        ("virtual_machine", "power_policy"),
        ("virtual_machine", "host_reserve_mib"),
        ("security", "network_policy"),
    },
    "linux": {
        ("virtual_machine", "storage_bus"),
        ("virtual_machine", "power_policy"),
        ("virtual_machine", "host_reserve_mib"),
        ("security", "network_policy"),
    },
}
OS_APPLIED_NETWORKS = ("isolated", "internet")

OS_REBOOT_REQUIRED_FIELDS = {
    ("virtual_machine", "max_ram_gib"),
    ("virtual_machine", "max_cpus"),
    ("virtual_machine", "gpu_mode"),
    ("virtual_machine", "acceleration"),
    ("virtual_machine", "storage_bus"),
    ("navi_os", "profile"),
    ("navi_os", "desktop_on_demand"),
    ("security", "network_policy"),
    ("security", "host_folder_grants"),
}


def os_defaults():
    return {
        "schema_version": 1,
        "virtual_machine": {
            "dynamic_resources": True,
            "min_ram_gib": 2,
            "max_ram_gib": 0,
            "max_cpus": 0,
            "host_reserve_mib": 0,
            "gpu_mode": "auto",
            "acceleration": "auto",
            "storage_bus": "auto",
            "expanding_storage": True,
            "power_policy": "balanced",
        },
        "navi_os": {
            "profile": "worker",
            "startup_mode": "on_demand",
            "desktop_on_demand": False,
            "enabled_services": [
                "navi-guest.target",
                "navi-seed.service",
                "navi-worker.service",
                "navi-health.service",
                "navi-resources.service",
                "navi-recovery.service",
            ],
            "applications": ["blood-browser"],
        },
        "agents": {
            "enabled_agents": ["codex", "claude-code", "opencode", "t3-code"],
            "default_concurrency": 2,
            "daily_token_budget": 500000,
            "credential_mode": "ephemeral-per-session",
        },
        "security": {
            # Agents need the internet for ordinary work. Navi keeps it off the local network.
            "network_policy": "internet",
            "clipboard_enabled": False,
            "host_folder_grants": [],
            "sandbox_policy": "strict",
            "telemetry_enabled": False,
        },
        "updates": {
            "channel": "stable",
            "pinned_version": "",
            "auto_security_updates": True,
            "auto_stable_updates": True,
            "maintenance_schedule": "weekly",
        },
        "recovery": {
            "auto_recovery_snapshots": True,
            "auto_rollback": True,
            "snapshot_retention_count": 3,
        },
    }


def _merge_os_defaults(raw):
    base = os_defaults()
    if not isinstance(raw, dict):
        raise ValueError("Settings payload must be a JSON object")
    for section, s_defaults in base.items():
        if section == "schema_version":
            continue
        incoming = raw.get(section)
        if incoming is None:
            continue
        if not isinstance(incoming, dict):
            raise ValueError(f"Settings section '{section}' must be an object")
        unknown = set(incoming) - set(s_defaults)
        if unknown:
            raise ValueError(f"Unknown settings keys in '{section}': {sorted(unknown)}")
        merged = dict(s_defaults)
        merged.update(incoming)
        base[section] = merged
    return base


def validate_os_settings(raw):
    s = _merge_os_defaults(raw)
    vm = s["virtual_machine"]
    if type(vm["dynamic_resources"]) is not bool or type(vm["expanding_storage"]) is not bool:
        raise ValueError("VM boolean settings must be true/false")
    if type(vm["min_ram_gib"]) is not int or not 1 <= vm["min_ram_gib"] <= 256:
        raise ValueError("min_ram_gib must be 1..256")
    if type(vm["max_ram_gib"]) is not int or (vm["max_ram_gib"] != 0 and not max(4, vm["min_ram_gib"]) <= vm["max_ram_gib"] <= 264):
        raise ValueError("max_ram_gib must be 0 (auto) or 4..264 (>= min_ram_gib)")
    if type(vm["max_cpus"]) is not int or not 0 <= vm["max_cpus"] <= 128:
        raise ValueError("max_cpus must be 0 (auto) or 1..128")
    if type(vm["host_reserve_mib"]) is not int or (vm["host_reserve_mib"] != 0 and not 2048 <= vm["host_reserve_mib"] <= 65536):
        raise ValueError("host_reserve_mib must be 0 (auto) or 2048..65536")
    if vm["gpu_mode"] not in OS_GPU_MODES:
        raise ValueError(f"gpu_mode must be one of {OS_GPU_MODES}")
    if vm["acceleration"] not in OS_ACCELERATORS:
        raise ValueError(f"acceleration must be one of {OS_ACCELERATORS}")
    if vm["storage_bus"] not in OS_STORAGE_BUSES:
        raise ValueError(f"storage_bus must be one of {OS_STORAGE_BUSES}")
    if vm["power_policy"] not in OS_POWER_POLICIES:
        raise ValueError(f"power_policy must be one of {OS_POWER_POLICIES}")

    os_cfg = s["navi_os"]
    if os_cfg["profile"] not in OS_PROFILES:
        raise ValueError(f"profile must be one of {OS_PROFILES}")
    if os_cfg["startup_mode"] not in OS_STARTUP_MODES:
        raise ValueError(f"startup_mode must be one of {OS_STARTUP_MODES}")
    if type(os_cfg["desktop_on_demand"]) is not bool:
        raise ValueError("desktop_on_demand must be boolean")
    if not isinstance(os_cfg["enabled_services"], list) or not all(isinstance(x, str) for x in os_cfg["enabled_services"]):
        raise ValueError("enabled_services must be a string list")
    if not isinstance(os_cfg["applications"], list) or not all(isinstance(x, str) for x in os_cfg["applications"]):
        raise ValueError("applications must be a string list")

    ag = s["agents"]
    if not isinstance(ag["enabled_agents"], list) or not all(isinstance(x, str) for x in ag["enabled_agents"]):
        raise ValueError("enabled_agents must be a string list")
    if type(ag["default_concurrency"]) is not int or not 1 <= ag["default_concurrency"] <= 16:
        raise ValueError("default_concurrency must be 1..16")
    if type(ag["daily_token_budget"]) is not int or not 0 <= ag["daily_token_budget"] <= 100_000_000:
        raise ValueError("daily_token_budget must be 0..100000000")

    sec = s["security"]
    if sec["network_policy"] not in OS_NETWORK_POLICIES:
        raise ValueError(f"network_policy must be one of {OS_NETWORK_POLICIES}")
    if type(sec["clipboard_enabled"]) is not bool or type(sec["telemetry_enabled"]) is not bool:
        raise ValueError("security toggles must be boolean")
    if sec["sandbox_policy"] not in OS_SANDBOX_POLICIES:
        raise ValueError(f"sandbox_policy must be one of {OS_SANDBOX_POLICIES}")
    if not isinstance(sec["host_folder_grants"], list):
        raise ValueError("host_folder_grants must be a list of absolute paths")
    for folder in sec["host_folder_grants"]:
        if not isinstance(folder, str) or not Path(folder).is_absolute() or ".." in Path(folder).parts:
            raise ValueError(f"Invalid host folder grant: {folder!r}")

    upd = s["updates"]
    if upd["channel"] not in OS_CHANNELS:
        raise ValueError(f"channel must be one of {OS_CHANNELS}")
    if upd["channel"] == "pinned" and not str(upd["pinned_version"]).strip():
        raise ValueError("pinned channel requires pinned_version")
    if type(upd["auto_security_updates"]) is not bool or type(upd["auto_stable_updates"]) is not bool:
        raise ValueError("update toggles must be boolean")
    if upd["maintenance_schedule"] not in OS_SCHEDULES:
        raise ValueError(f"maintenance_schedule must be one of {OS_SCHEDULES}")

    rec = s["recovery"]
    if type(rec["auto_recovery_snapshots"]) is not bool or type(rec["auto_rollback"]) is not bool:
        raise ValueError("recovery toggles must be boolean")
    if type(rec["snapshot_retention_count"]) is not int or not 1 <= rec["snapshot_retention_count"] <= 20:
        raise ValueError("snapshot_retention_count must be 1..20")
    return s


def load_os_settings(root):
    path = Path(root) / "navi-os-settings.json"
    if not path.is_file():
        return os_defaults()
    return validate_os_settings(json.loads(path.read_text(encoding="utf-8")))


def diff_os_restart_required(before, after):
    needs_reboot = []
    for section, key in sorted(OS_REBOOT_REQUIRED_FIELDS):
        if before.get(section, {}).get(key) != after.get(section, {}).get(key):
            needs_reboot.append(f"{section}.{key}")
    return needs_reboot


def save_os_settings(root, raw):
    root = Path(root)
    before = load_os_settings(root)
    validated = validate_os_settings(raw)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=root, delete=False, encoding="utf-8") as fh:
        tmp = Path(fh.name)
        try:
            json.dump(validated, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        except BaseException:
            fh.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, root / "navi-os-settings.json")
    finally:
        tmp.unlink(missing_ok=True)
    reboot_fields = diff_os_restart_required(before, validated)
    return {
        "settings": validated,
        "restart_required_fields": reboot_fields,
        "restart_required": bool(reboot_fields),
    }


def os_not_applied(plat):
    applied = OS_APPLIED.get(plat, set())
    return sorted(f"{section}.{key}" for section, values in os_defaults().items() if section != "schema_version"
                  for key in values if (section, key) not in applied)


def os_effective_state(root, *, platform_name=None):
    plat = platform_name or ("windows" if os.name == "nt" else "linux")
    cfg = load_os_settings(root)
    unsupported = [
        {"option": "graphics.guest_cuda", "reason": "Native guest CUDA is unverified and disabled"},
        {"option": "graphics.pci_passthrough", "reason": "Direct PCI GPU assignment is unverified and disabled"},
    ]
    if plat == "windows":
        unsupported.append(
            {"option": "virtual_machine.live_cpu_hotplug", "reason": "WHPX requires VM restart for vCPU count changes"}
        )
        unsupported.append(
            {"option": "virtual_machine.host_memory_reclaim", "reason": "QEMU WHPX limits guest growth via ballooning; host page return is backend-limited"}
        )
    return {
        "navi_os_version": "0.1.0",
        "upstream_t3os_version": "0.0.8",
        "platform": plat,
        "settings": copy.deepcopy(cfg),
        "unsupported_options": unsupported,
        "not_applied": os_not_applied(plat),
        "network_choices": list(OS_APPLIED_NETWORKS),
        "reboot_required_keys": [f"{s}.{k}" for s, k in sorted(OS_REBOOT_REQUIRED_FIELDS)],
    }
