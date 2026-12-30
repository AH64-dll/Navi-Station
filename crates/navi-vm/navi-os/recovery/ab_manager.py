"""A/B system image manager separating active/candidate system images from persistent data (Phase 12)."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "updates"))
sys.path.insert(0, str(HERE.parent / "migrations"))
import migrator
import updater


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


class ABSystemManager:
    """Implements the 6-step A/B update and automatic rollback procedure."""

    def __init__(self, root: Path, *, initial_version: str = "0.1.0") -> None:
        self.root = root
        self.slots_dir = root / "slots"
        self.data_dir = root / "persistent-data"
        self.disposable_dir = root / "disposable"
        self.backups_dir = root / "backups"
        self.state_file = root / "ab-state.json"
        for d in (self.slots_dir / "a", self.slots_dir / "b", self.data_dir, self.disposable_dir, self.backups_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.updates = updater.UpdateManager(root / "updates", current_version=initial_version)
        if not self.state_file.is_file():
            self._save_state(
                {
                    "active_slot": "a",
                    "previous_good_slot": None,
                    "slots": {
                        "a": {"version": initial_version, "sha256": None, "healthy": True},
                        "b": {"version": None, "sha256": None, "healthy": False},
                    },
                    "pending_activation": None,
                }
            )

    def load_state(self) -> dict[str, Any]:
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def _save_state(self, state: dict[str, Any]) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.state_file)

    def inactive_slot(self) -> str:
        return "b" if self.load_state()["active_slot"] == "a" else "a"

    def apply_ab_update(
        self,
        bundle_dir: Path,
        *,
        health_check: Callable[[Path, Path], bool],
        public_key: Path | None = None,
        active_assignments: int = 0,
        migration_runner: migrator.MigrationRunner | None = None,
        target_schema_version: int | None = None,
        now: int | None = None,
    ) -> dict[str, Any]:
        """Execute steps 1-6 of the Phase 12 A/B update procedure."""
        # Step 1: Verify release metadata, signature, checksum, downgrade & capacity
        verified = self.updates.verify_release_bundle(
            bundle_dir,
            public_key=public_key,
            active_assignments=active_assignments,
            now=now,
        )
        if verified["deferred"]:
            return {"activated": False, "deferred": True, "reason": verified["defer_reason"]}

        state = self.load_state()
        active = state["active_slot"]
        candidate = self.inactive_slot()
        ts = int(time.time()) if now is None else now

        # Step 2: Back up persistent data before any candidate activation
        backup_path = self.backups_dir / f"pre-update-{verified['version']}-{ts}"
        shutil.copytree(self.data_dir, backup_path)

        # Step 3: Populate inactive slot without touching active slot or persistent data
        cand_slot_dir = self.slots_dir / candidate
        for child in list(cand_slot_dir.iterdir()):
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
        payload_src = Path(verified["payload_path"])
        cand_image = cand_slot_dir / "system.qcow2"
        shutil.copy2(payload_src, cand_image)
        if _sha256(cand_image) != verified["sha256"]:
            raise RuntimeError("Candidate slot image copy integrity check failed")

        state["pending_activation"] = {
            "slot": candidate,
            "version": verified["version"],
            "sha256": verified["sha256"],
            "backup": str(backup_path),
            "started_at": ts,
        }
        self._save_state(state)

        # Step 4: Validate candidate with isolated data copy first, then apply approved migrations
        isolated_data = self.disposable_dir / f"validate-{candidate}-{ts}"
        shutil.copytree(self.data_dir, isolated_data)
        try:
            ok = bool(health_check(cand_image, isolated_data))
            if not ok:
                raise RuntimeError("Candidate guest health check failed")
            if migration_runner is not None and target_schema_version is not None:
                migration_runner.apply(target_schema_version, backup_path / "migration-rollback")
        except Exception as exc:
            # Step 6: Roll back to trusted slot, quarantine failed candidate, retain persistent data
            self.updates.quarantine_candidate(verified["version"], verified["sha256"], str(exc))
            state["pending_activation"] = None
            state["slots"][candidate] = {
                "version": verified["version"],
                "sha256": verified["sha256"],
                "healthy": False,
                "error": str(exc),
            }
            self._save_state(state)
            return {
                "activated": False,
                "rolled_back": True,
                "active_slot": active,
                "failed_slot": candidate,
                "quarantined_version": verified["version"],
                "reason": str(exc),
                "data_backup": str(backup_path),
            }
        finally:
            shutil.rmtree(isolated_data, ignore_errors=True)

        # Step 5: Activate candidate and retain previous known-good slot
        state["previous_good_slot"] = active
        state["active_slot"] = candidate
        state["pending_activation"] = None
        state["slots"][candidate] = {
            "version": verified["version"],
            "sha256": verified["sha256"],
            "healthy": True,
            "activated_at": ts,
        }
        self._save_state(state)
        u_state = self.updates.load_state()
        u_state["current_version"] = verified["version"]
        u_state["in_progress"] = None
        self.updates._save_state(u_state)
        self.updates._log_history("ab_activated", slot=candidate, version=verified["version"])
        return {
            "activated": True,
            "active_slot": candidate,
            "previous_good_slot": active,
            "version": verified["version"],
            "data_backup": str(backup_path),
        }

    def rollback_to_previous(self) -> dict[str, Any]:
        state = self.load_state()
        prev = state.get("previous_good_slot")
        if not prev or not state["slots"][prev].get("healthy"):
            raise RuntimeError("No verified previous known-good slot available for rollback")
        cur = state["active_slot"]
        state["active_slot"] = prev
        state["previous_good_slot"] = cur
        state["pending_activation"] = None
        self._save_state(state)
        u_state = self.updates.load_state()
        u_state["current_version"] = state["slots"][prev]["version"]
        self.updates._save_state(u_state)
        self.updates._log_history("ab_rolled_back", slot=prev, version=state["slots"][prev]["version"])
        return {"active_slot": prev, "version": state["slots"][prev]["version"]}
