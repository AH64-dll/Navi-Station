"""Clean-machine sanitization and release leak verification for Navi OS.

Guarantees that no staged rootfs tree or release directory contains personal
files, private keys, Tailscale/Wi-Fi secrets, populated machine-id values,
or host-local device identifiers (such as Acer SSD UUIDs).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

FORBIDDEN_FILENAMES = frozenset(
    {
        "authorized_keys",
        "tailscale-authkey",
        "wifi.yaml",
        "acer.json",
        "auth.json",
        ".env",
        ".bash_history",
        ".zsh_history",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "ssh_host_ed25519_key",
        "ssh_host_rsa_key",
        "ssh_host_ecdsa_key",
    }
)

FORBIDDEN_PATH_PREFIXES = (
    "home/",
    "root/.ssh/",
    "var/lib/tailscale/",
    "var/lib/navi-windows/",
)

FORBIDDEN_CONTENT_PATTERNS = (
    ("private_key", re.compile(rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("tailscale_key", re.compile(rb"tskey-(?:auth|client)-[A-Za-z0-9_-]{8,}")),
    ("acer_partuuid", re.compile(rb"d9d87b6a-cf56-4785-b8aa-5f20dc142642", re.I)),
    ("acer_fsuuid", re.compile(rb"75db7357-70c6-4ec6-808e-f36f4bb69f96", re.I)),
    ("host_user_path", re.compile(rb"(?:C:\\Users\\lain|/home/amrhares)", re.I)),
)

MACHINE_ID_PATHS = (
    "etc/machine-id",
    "var/lib/dbus/machine-id",
)


def prepare_clean_machine_identity(stage_root: Path) -> list[str]:
    """Ensure machine-id files are empty so first boot generates unique IDs."""
    actions: list[str] = []
    for rel in MACHINE_ID_PATHS:
        target = stage_root / rel
        if target.exists():
            target.write_bytes(b"")
            actions.append(f"cleared:{rel}")
    etc_machine_id = stage_root / "etc" / "machine-id"
    etc_machine_id.parent.mkdir(parents=True, exist_ok=True)
    if not etc_machine_id.exists():
        etc_machine_id.write_bytes(b"")
        actions.append("initialized-empty:etc/machine-id")
    return actions


def scan_stage(stage_root: Path, *, max_scan_bytes: int = 2 * 1024 * 1024) -> list[dict[str, str]]:
    """Return a list of sanitization violations found inside stage_root."""
    violations: list[dict[str, str]] = []
    root = stage_root.resolve()
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            target = path.readlink()
            if target.is_absolute() and str(target).startswith(("/home/", "/mnt/wsl/acer")):
                violations.append({"path": rel, "rule": "forbidden_symlink", "detail": str(target)})
            continue
        if not path.is_file():
            continue
        name = path.name
        if name in FORBIDDEN_FILENAMES or name.endswith((".pem", ".key", ".p12", ".pfx")):
            violations.append({"path": rel, "rule": "forbidden_filename", "detail": name})
            continue
        if any(rel.startswith(prefix) for prefix in FORBIDDEN_PATH_PREFIXES):
            violations.append({"path": rel, "rule": "forbidden_prefix", "detail": rel})
            continue
        if rel in MACHINE_ID_PATHS:
            if path.stat().st_size != 0:
                violations.append(
                    {"path": rel, "rule": "populated_machine_id", "detail": "must be empty"}
                )
            continue
        if path.stat().st_size > max_scan_bytes:
            continue
        data = path.read_bytes()
        for rule, pattern in FORBIDDEN_CONTENT_PATTERNS:
            if pattern.search(data):
                violations.append({"path": rel, "rule": rule, "detail": f"matched {rule}"})
    return violations


def assert_clean_stage(stage_root: Path) -> None:
    """Raise ValueError if any secret, personal file, or local ID exists."""
    violations = scan_stage(stage_root)
    if violations:
        summary = "; ".join(f"{v['rule']}@{v['path']}" for v in violations[:10])
        raise ValueError(f"Release sanitization failed ({len(violations)} issues): {summary}")


def strip_forbidden(stage_root: Path, extra_paths: Iterable[str] = ()) -> list[str]:
    """Remove known transient/secret files from a mutable staging directory."""
    removed: list[str] = []
    root = stage_root.resolve()
    candidates = set(extra_paths) | {
        "etc/ssh/ssh_host_ed25519_key",
        "etc/ssh/ssh_host_ed25519_key.pub",
        "etc/ssh/ssh_host_rsa_key",
        "etc/ssh/ssh_host_rsa_key.pub",
        "etc/t3os/tailscale-authkey",
        "etc/t3os/wifi.yaml",
    }
    for rel in sorted(candidates):
        p = root / rel
        if p.exists() or p.is_symlink():
            p.unlink()
            removed.append(rel)
    prepare_clean_machine_identity(root)
    return removed
