"""Navi OS graphics modes, renderer diagnostics, and capability gating (Phase 5)."""

from __future__ import annotations

import re
from typing import Any

MODES = {
    "auto": {
        "qemu_display": "egl-headless",
        "qemu_device": "virtio-vga-gl",
        "host_vendor": "Auto",
        "gl_enabled": True,
        "description": "Automatic host GPU selection via VirtIO GPU + VirGL + ANGLE/EGL",
    },
    "integrated": {
        "qemu_display": "egl-headless",
        "qemu_device": "virtio-vga-gl",
        "host_vendor": "AMD",
        "gl_enabled": True,
        "description": "Host integrated GPU (AMD Radeon) via VirGL + ANGLE",
    },
    "dedicated": {
        "qemu_display": "egl-headless",
        "qemu_device": "virtio-vga-gl",
        "host_vendor": "NVIDIA",
        "gl_enabled": True,
        "description": "Host dedicated GPU (NVIDIA RTX) via VirGL + ANGLE",
    },
    "software": {
        "qemu_display": "sdl,gl=off",
        "qemu_device": "virtio-vga",
        "host_vendor": "Auto",
        "gl_enabled": False,
        "guest_env": {"LIBGL_ALWAYS_SOFTWARE": "1", "MESA_LOADER_DRIVER_OVERRIDE": "swrast"},
        "description": "Mesa software rendering fallback (llvmpipe/lavapipe)",
    },
    "headless": {
        "qemu_display": "none",
        "qemu_device": "VGA",
        "host_vendor": "Auto",
        "gl_enabled": False,
        "description": "Headless compute/worker mode with zero GPU startup overhead",
    },
}

LEGACY_VENDOR_TO_MODE = {
    "Auto": "auto",
    "AMD": "integrated",
    "NVIDIA": "dedicated",
    "Software": "software",
    "Headless": "headless",
}


def resolve_mode(mode_or_vendor: str) -> dict[str, Any]:
    key = LEGACY_VENDOR_TO_MODE.get(mode_or_vendor, mode_or_vendor.lower())
    if key not in MODES:
        raise ValueError(f"Unsupported graphics mode: {mode_or_vendor}")
    return {"mode": key, **MODES[key]}


def parse_renderer_report(report: str, *, requested_mode: str = "auto") -> dict[str, Any]:
    """Parse guest graphics probe output and report verified capabilities honestly."""
    lines = report.splitlines()
    renderer_line = next((l for l in lines if l.startswith("renderer ")), "")
    pixel_ok = "pixel [0, 255, 0, 255]" in lines
    virgl = "virgl" in renderer_line.lower()
    llvmpipe = "llvmpipe" in renderer_line.lower() or "softpipe" in renderer_line.lower()
    vendor = None
    if re.search(r"nvidia", renderer_line, re.I):
        vendor = "NVIDIA"
    elif re.search(r"amd|radeon", renderer_line, re.I):
        vendor = "AMD"
    elif llvmpipe:
        vendor = "Software"

    resolved = resolve_mode(requested_mode)
    if resolved["mode"] == "software":
        verified = pixel_ok and llvmpipe
    elif resolved["mode"] == "headless":
        verified = True
    else:
        expected_vendor = resolved["host_vendor"]
        verified = bool(
            pixel_ok
            and virgl
            and vendor in ("AMD", "NVIDIA")
            and expected_vendor in ("Auto", vendor)
        )

    return {
        "requested_mode": resolved["mode"],
        "renderer": renderer_line,
        "detected_vendor": vendor,
        "virgl_active": virgl,
        "software_active": llvmpipe,
        "pixel_readback_ok": pixel_ok,
        "offscreen_gles_verified": verified,
        # Never advertise unverified capabilities.
        "browser_hw_accel_verified": False,
        "vulkan_guest_verified": False,
        "guest_cuda_verified": False,
        "pci_passthrough_verified": False,
    }
