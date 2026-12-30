"""Optional Navi-branded lightweight desktop session & sharing permission gate (Phase 9)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class DesktopPermissions:
    clipboard_enabled: bool = False
    file_transfer_enabled: bool = False
    shared_folders: tuple[str, ...] = ()
    audio_playback_enabled: bool = True
    microphone_enabled: bool = False
    multi_display_requested: bool = False

    def validate(self) -> None:
        for folder in self.shared_folders:
            p = Path(folder)
            if not p.is_absolute():
                raise ValueError(f"Shared folder must be an absolute path: {folder}")
            if ".." in p.parts:
                raise ValueError(f"Invalid shared folder traversal: {folder}")


def build_desktop_launch_config(
    *,
    profile: str,
    window_mode: str = "windowed",
    resolution: str = "1440x900",
    gl_enabled: bool = False,
    permissions: DesktopPermissions | None = None,
) -> dict[str, Any]:
    """Generate QEMU & guest desktop flags while enforcing headless zero-overhead and default-deny sharing."""
    if window_mode not in ("windowed", "fullscreen"):
        raise ValueError("window_mode must be 'windowed' or 'fullscreen'")
    perms = permissions or DesktopPermissions()
    perms.validate()

    # Headless profiles incur zero desktop startup overhead.
    if profile in ("worker", "browser", "sandbox", "maintenance", "recovery"):
        return {
            "desktop_active": False,
            "headless_zero_overhead": True,
            "qemu_args": ["-display", "none", "-audiodev", "none,id=silent"],
            "permissions": asdict(DesktopPermissions(audio_playback_enabled=False)),
        }

    w_str, _, h_str = resolution.lower().partition("x")
    width, height = int(w_str), int(h_str)
    if not (640 <= width <= 7680 and 480 <= height <= 4320):
        raise ValueError(f"Unsupported desktop resolution: {resolution}")

    display = f"sdl,gl={'on' if gl_enabled else 'off'}"
    if window_mode == "fullscreen":
        display += ",full-screen=on"

    qemu_args = [
        "-display",
        display,
        "-device",
        f"{'virtio-vga-gl' if gl_enabled else 'virtio-vga'},xres={width},yres={height}",
        "-device",
        "virtio-keyboard-pci",
        "-device",
        "virtio-mouse-pci",
    ]
    if perms.audio_playback_enabled:
        qemu_args += ["-audiodev", "sdl,id=audio0", "-device", "intel-hda", "-device", "hda-duplex,audiodev=audio0"]
    else:
        qemu_args += ["-audiodev", "none,id=silent"]

    # Explicit spice/clipboard/filetransfer gates remain OFF unless granted.
    sharing_gates = {
        "clipboard": perms.clipboard_enabled,
        "file_transfer": perms.file_transfer_enabled,
        "shared_folders": list(perms.shared_folders),
        "microphone": perms.microphone_enabled,
    }
    return {
        "desktop_active": True,
        "headless_zero_overhead": False,
        "brand": "Navi OS Desktop",
        "window_mode": window_mode,
        "resolution": f"{width}x{height}",
        "dynamic_resize_supported": True,
        "multi_display_status": "experimental-single-display-default",
        "qemu_args": qemu_args,
        "permissions": sharing_gates,
        "guest_target": "navi-desktop.target",
    }
