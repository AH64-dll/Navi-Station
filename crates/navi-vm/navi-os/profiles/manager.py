"""Operating profile loader, validator, and service/budget resolver (Phase 7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SPEC_PATH = HERE / "profiles.json"

REQUIRED_PROFILES = (
    "worker",
    "browser",
    "development",
    "desktop",
    "sandbox",
    "maintenance",
    "recovery",
)


def load_profiles(spec_path: Path = SPEC_PATH) -> dict[str, Any]:
    data = json.loads(spec_path.read_text(encoding="utf-8"))
    profiles = data.get("profiles", {})
    missing = [p for p in REQUIRED_PROFILES if p not in profiles]
    if missing:
        raise ValueError(f"Missing required Navi OS profiles: {missing}")
    return data


def get_profile(name: str, *, spec_path: Path = SPEC_PATH) -> dict[str, Any]:
    data = load_profiles(spec_path)
    if name not in data["profiles"]:
        raise ValueError(f"Unknown Navi OS profile: {name}")
    prof = dict(data["profiles"][name])
    prof["name"] = name
    return prof


def resolve_launch_plan(
    profile_name: str,
    *,
    requested_network: str | None = None,
    requested_desktop: bool | None = None,
    requested_persistence: str | None = None,
    explicit_worker_in_desktop: bool = False,
) -> dict[str, Any]:
    """Resolve effective services, persistence, desktop, and network for a launch."""
    prof = get_profile(profile_name)
    network = requested_network or prof["network_policy"]
    if network not in prof["allowed_network_policies"]:
        raise PermissionError(
            f"Network policy '{network}' is not permitted for profile '{profile_name}'"
        )

    persistence = prof["persistence"]
    if persistence == "optional":
        ephemeral = True if requested_persistence is None else (requested_persistence == "disposable")
    elif persistence == "disposable":
        if requested_persistence == "persistent":
            raise PermissionError("Sandbox profile enforces disposable storage")
        ephemeral = True
    elif persistence == "protected":
        ephemeral = True
    else:
        ephemeral = False

    desktop = prof["desktop_enabled"]
    if requested_desktop is not None:
        if requested_desktop and not (prof["desktop_enabled"] or prof["desktop_on_demand"]):
            raise PermissionError(f"Profile '{profile_name}' does not allow desktop startup")
        desktop = requested_desktop

    services = list(prof["services"])
    if desktop and "navi-desktop.target" not in services:
        services.append("navi-desktop.target")
    if not desktop:
        services = [s for s in services if s != "navi-desktop.target"]

    # Keep interactive consoles/desktops free of worker credentials unless explicitly enabled.
    worker_credentials = prof["worker_channel_enabled"]
    if profile_name == "desktop" and explicit_worker_in_desktop:
        worker_credentials = True
        for unit in ("navi-seed.service", "navi-worker.service"):
            if unit not in services:
                services.append(unit)

    return {
        "profile": profile_name,
        "workload": prof["workload"],
        "ephemeral": ephemeral,
        "persistence": persistence,
        "network_policy": network,
        "desktop_active": desktop,
        "headless_zero_desktop_overhead": not desktop,
        "worker_credentials_enabled": worker_credentials,
        "graphics_mode": prof["graphics_mode"],
        "services": services,
        "budgets": prof["budgets"],
    }
