"""Verified update channel, signature/checksum validation, offline delivery, and quarantine engine (Phase 11)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
BUILD_DIR = HERE.parent / "build"
if str(BUILD_DIR) not in sys.path:
    sys.path.insert(0, str(BUILD_DIR))
import sbom

CHANNELS = ("stable", "beta", "nightly", "pinned")

SOURCE_POLICIES = {
    "t3os": "Monitor upstream releases and integrate reviewed changes",
    "ubuntu_security": "Prioritize security fixes independently of T3 OS releases",
    "kernel_mesa": "Test boot, graphics, and device compatibility before rollout",
    "qemu": "Coordinate with Navi VM releases",
    "agents_browsers": "Verify packages and coordinate built-in updaters to avoid conflicts",
    "navi_suite": "Separate signed releases with explicit compatibility requirements",
}


def parse_version(version: str) -> tuple[int, int, int]:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", version.strip())
    if not m:
        raise ValueError(f"Invalid version: {version!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


class UpdateManager:
    """Manages channels, signature/hash verification, deferral, offline staging, and quarantine."""

    def __init__(self, state_dir: Path, *, current_version: str = "0.1.0") -> None:
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.state_dir / "update-state.json"
        self.history_file = self.state_dir / "update-history.jsonl"
        self.staged_dir = self.state_dir / "staged"
        if not self.state_file.is_file():
            self._save_state(
                {
                    "channel": "stable",
                    "pinned_version": None,
                    "auto_security_updates": True,
                    "auto_stable_updates": True,
                    "current_version": current_version,
                    "quarantined_candidates": [],
                    "in_progress": None,
                    "outstanding_security_fixes": [],
                    "source_policies": SOURCE_POLICIES,
                }
            )

    def load_state(self) -> dict[str, Any]:
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def _save_state(self, state: dict[str, Any]) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.state_file)

    def _log_history(self, event: str, **fields: Any) -> None:
        row = {"ts": int(time.time()), "event": event, **fields}
        with self.history_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.history_file.is_file():
            return []
        lines = self.history_file.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines[-limit:]]

    def set_channel(
        self,
        channel: str,
        *,
        pinned_version: str | None = None,
        auto_security: bool | None = None,
        auto_stable: bool | None = None,
    ) -> dict[str, Any]:
        if channel not in CHANNELS:
            raise ValueError(f"Unsupported update channel: {channel}")
        if channel == "pinned" and not pinned_version:
            raise ValueError("Pinned channel requires pinned_version")
        state = self.load_state()
        state["channel"] = channel
        state["pinned_version"] = pinned_version if channel == "pinned" else None
        if auto_security is not None:
            state["auto_security_updates"] = bool(auto_security)
        if auto_stable is not None:
            state["auto_stable_updates"] = bool(auto_stable)
        self._save_state(state)
        self._log_history("channel_changed", channel=channel, pinned_version=state["pinned_version"])
        return state

    def record_security_advisories(self, advisories: list[dict[str, Any]]) -> dict[str, Any]:
        """Surface outstanding security fixes, especially on pinned installations."""
        state = self.load_state()
        cur = parse_version(state["current_version"])
        outstanding = [
            adv for adv in advisories if parse_version(adv["fixed_in"]) > cur
        ]
        state["outstanding_security_fixes"] = outstanding
        self._save_state(state)
        return {
            "channel": state["channel"],
            "current_version": state["current_version"],
            "outstanding_security_count": len(outstanding),
            "outstanding_security_fixes": outstanding,
        }

    def quarantine_candidate(self, version: str, sha256: str, reason: str) -> None:
        state = self.load_state()
        key = f"{version}:{sha256}"
        if key not in state["quarantined_candidates"]:
            state["quarantined_candidates"].append(key)
        state["in_progress"] = None
        self._save_state(state)
        self._log_history("candidate_quarantined", version=version, sha256=sha256, reason=reason)

    def verify_release_bundle(
        self,
        bundle_dir: Path,
        *,
        public_key: Path | None = None,
        min_free_bytes: int = 512 * 1024 * 1024,
        active_assignments: int = 0,
        controlled_recovery: bool = False,
        now: int | None = None,
    ) -> dict[str, Any]:
        """Verify metadata freshness, signature, SHA-256, compatibility, downgrade rules, quarantine, and free space."""
        ts = int(time.time()) if now is None else now
        state = self.load_state()
        manifest_path = bundle_dir / "release-manifest.json"
        if not manifest_path.is_file():
            raise FileNotFoundError("Missing release-manifest.json in update bundle")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        # 1. Expiration check
        expires_at = manifest.get("expires_at")
        if not isinstance(expires_at, int) or ts >= expires_at:
            raise ValueError("Update metadata is expired or missing expires_at")

        # 2. Signature verification when public key provided or signature required
        if public_key is not None:
            sig_path = bundle_dir / "release-manifest.json.sig"
            if not sig_path.is_file():
                raise ValueError("Missing release signature")
            if not sbom.verify_signature(manifest_path, public_key, sig_path):
                raise ValueError("Invalid release signature")

        # 3. Payload existence and SHA-256 checksum
        payload_name = manifest["payload"]
        expected_sha = manifest["sha256"]
        payload_path = bundle_dir / payload_name
        if not payload_path.is_file():
            raise FileNotFoundError(f"Missing update payload: {payload_name}")
        actual_sha = sha256_file(payload_path)
        if actual_sha != expected_sha:
            raise ValueError(f"Corrupt download/payload checksum mismatch: {actual_sha} != {expected_sha}")

        # 4. Quarantine check (never retry-loop a known-failed candidate)
        version = manifest["version"]
        q_key = f"{version}:{actual_sha}"
        if q_key in state.get("quarantined_candidates", []) and not controlled_recovery:
            raise RuntimeError(f"Candidate {version} is quarantined after prior failure")

        # 5. Compatibility & downgrade protection
        if manifest.get("arch", "x86_64") != "x86_64":
            raise ValueError("Incompatible release architecture")
        cur_ver = parse_version(state["current_version"])
        cand_ver = parse_version(version)
        if cand_ver < cur_ver and not controlled_recovery:
            raise ValueError(
                f"Incompatible downgrade blocked ({state['current_version']} -> {version}); use controlled recovery"
            )

        # 6. Free space check
        free = shutil.disk_usage(self.state_dir).free
        needed = max(min_free_bytes, payload_path.stat().st_size * 2)
        if free < needed:
            raise RuntimeError(f"Insufficient free space ({free} < {needed}) for update staging")

        # 7. Deferral during active assignments
        deferred = active_assignments > 0
        return {
            "verified": True,
            "deferred": deferred,
            "defer_reason": "active_assignments" if deferred else None,
            "version": version,
            "channel": manifest.get("channel", "stable"),
            "sha256": actual_sha,
            "payload_path": str(payload_path),
            "release_notes": manifest.get("release_notes", ""),
            "offline_deliverable": True,
        }

    def stage_offline_bundle(self, bundle_dir: Path, **verify_kwargs: Any) -> dict[str, Any]:
        """Verify and copy a bundle into the isolated guest staging area without internet."""
        check = self.verify_release_bundle(bundle_dir, **verify_kwargs)
        if check["deferred"]:
            self._log_history("update_deferred", version=check["version"], reason=check["defer_reason"])
            return check
        if self.staged_dir.exists():
            shutil.rmtree(self.staged_dir)
        self.staged_dir.mkdir(parents=True)
        payload = Path(check["payload_path"])
        shutil.copy2(payload, self.staged_dir / payload.name)
        staged_manifest = {
            "version": check["version"],
            "payload": payload.name,
            "sha256": check["sha256"],
            "staged_at": int(time.time()),
            "offline_delivery": True,
        }
        (self.staged_dir / "manifest.json").write_text(
            json.dumps(staged_manifest, indent=2) + "\n", encoding="utf-8"
        )
        state = self.load_state()
        state["in_progress"] = staged_manifest
        self._save_state(state)
        self._log_history("update_staged_offline", version=check["version"], sha256=check["sha256"])
        return {**check, "staged_dir": str(self.staged_dir)}
