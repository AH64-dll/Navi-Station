"""Security controls, secret-redacted auditing, filesystem scoping, and compromised-session recovery (Phase 10)."""

from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

REDACTION_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:gho|ghp|ghu|ghs|github_pat)_[A-Za-z0-9_]{12,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\btskey-(?:auth|client)-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)(?:bearer\s+|password\s*[=:]\s*|api[_-]?key\s*[=:]\s*|token\s*[=:]\s*)[^\s\"',;}{]+"),
)


def redact_sensitive(text: str) -> str:
    redacted = text
    for pattern in REDACTION_PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


def sanitize_audit_record(record: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, value in record.items():
        lk = key.lower()
        if any(s in lk for s in ("secret", "token", "password", "private_key", "credential")):
            clean[key] = "[REDACTED]"
        elif isinstance(value, str):
            clean[key] = redact_sensitive(value)
        elif isinstance(value, dict):
            clean[key] = sanitize_audit_record(value)
        elif isinstance(value, list):
            clean[key] = [
                redact_sensitive(v) if isinstance(v, str) else v for v in value
            ]
        else:
            clean[key] = value
    return clean


class SecurityAuditLog:
    """Append-only redacted security audit log (never persists sensitive material)."""

    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: str, **details: Any) -> dict[str, Any]:
        entry = sanitize_audit_record({"ts": int(time.time()), "event": event, **details})
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
        return entry


def check_project_scope(target: Path, authorized_roots: list[Path]) -> Path:
    """Verify target resolves inside an explicitly authorized project root (blocks traversal/symlinks)."""
    resolved = target.resolve()
    for root in authorized_roots:
        r_root = root.resolve()
        if resolved == r_root or resolved.is_relative_to(r_root):
            return resolved
    raise PermissionError(f"Filesystem access denied outside authorized projects: {target}")


def verify_read_only_base_and_recovery(
    base_image: Path,
    expected_base_sha256: str,
    tainted_overlay: Path,
) -> dict[str, Any]:
    """Verify compromised disposable overlay removal preserves read-only base integrity."""
    def _hash(p: Path) -> str:
        h = hashlib.sha256()
        with p.open("rb") as fh:
            while chunk := fh.read(1024 * 1024):
                h.update(chunk)
        return h.hexdigest()

    tainted_existed = tainted_overlay.exists()
    if tainted_existed:
        tainted_overlay.unlink()
    actual_sha = _hash(base_image)
    if actual_sha != expected_base_sha256:
        raise RuntimeError("Read-only base image hash changed after compromised session!")
    return {
        "tainted_overlay_removed": tainted_existed and not tainted_overlay.exists(),
        "base_sha256_verified": True,
        "base_sha256": actual_sha,
        "recovery_clean": True,
    }


def security_posture_summary(
    *,
    network_policy: str = "isolated",
    clipboard_enabled: bool = False,
    shared_folders: list[str] | None = None,
    telemetry_enabled: bool = False,
) -> dict[str, Any]:
    return {
        "unprivileged_worker_account": "naviworker",
        "namespaces_enabled": True,
        "apparmor_profile": "/etc/apparmor.d/usr.local.sbin.navi-worker",
        "cgroup_slice": "navi-workload.slice",
        "mtls_transport": True,
        "ephemeral_seed_credentials": True,
        "read_only_base_image": True,
        "network_policy": network_policy,
        "clipboard_enabled": clipboard_enabled,
        "explicit_host_folder_grants": list(shared_folders or []),
        "telemetry_enabled": telemetry_enabled,
    }
