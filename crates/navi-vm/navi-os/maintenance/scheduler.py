"""Automatic maintenance scheduler covering all 11 Phase 13 operations with strict safety guards."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

OPERATIONS = {
    "guest_health": {"schedule": "every_startup", "interval_seconds": 0, "requires_network": False, "disruptive": False},
    "resource_monitoring": {"schedule": "during_operation", "interval_seconds": 30, "requires_network": False, "disruptive": False},
    "release_checks": {"schedule": "daily", "interval_seconds": 86400, "requires_network": True, "disruptive": False},
    "disposable_cleanup": {"schedule": "after_execution", "interval_seconds": 0, "requires_network": False, "disruptive": False},
    "cache_snapshot_trim": {"schedule": "weekly", "interval_seconds": 604800, "requires_network": False, "disruptive": True},
    "log_rotation": {"schedule": "automatic", "interval_seconds": 3600, "requires_network": False, "disruptive": False},
    "disk_integrity": {"schedule": "scheduled_and_abnormal_shutdown", "interval_seconds": 604800, "requires_network": False, "disruptive": True},
    "storage_capacity": {"schedule": "periodic_and_pre_op", "interval_seconds": 3600, "requires_network": False, "disruptive": False},
    "graphics_compatibility": {"schedule": "after_driver_change", "interval_seconds": 0, "requires_network": False, "disruptive": False},
    "config_validation": {"schedule": "after_settings_change", "interval_seconds": 0, "requires_network": False, "disruptive": False},
    "release_recovery_compat": {"schedule": "every_release", "interval_seconds": 0, "requires_network": False, "disruptive": True},
}


@dataclass(frozen=True)
class HostConditions:
    active_assignments: int = 0
    on_battery: bool = False
    memory_pressure: bool = False
    low_storage: bool = False
    online: bool = False
    in_maintenance_window: bool = True
    maintenance_enabled: bool = True
    abnormal_shutdown_detected: bool = False
    driver_changed: bool = False
    settings_changed: bool = False
    release_changed: bool = False


class MaintenanceScheduler:
    """Plans and runs maintenance while protecting user projects and last known-good recovery state."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.state_dir / "maintenance-state.json"

    def load_state(self) -> dict[str, Any]:
        if not self.state_file.is_file():
            return {"last_run": {}, "retention": {"min_known_good_snapshots": 1, "max_log_bytes": 64 * 1024 * 1024}}
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def _save_state(self, state: dict[str, Any]) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.state_file)

    def evaluate(self, cond: HostConditions, *, trigger: str = "periodic", now: int | None = None) -> dict[str, Any]:
        ts = int(time.time()) if now is None else now
        state = self.load_state()
        last_run = state.get("last_run", {})
        run_now: list[str] = []
        skipped: dict[str, str] = {}

        if not cond.maintenance_enabled:
            return {"run": [], "skipped": {op: "disabled_by_user" for op in OPERATIONS}}

        for op, meta in OPERATIONS.items():
            # Trigger matching
            due = False
            if op == "guest_health" and trigger == "startup":
                due = True
            elif op == "disposable_cleanup" and trigger == "post_execution":
                due = True
            elif op == "disk_integrity" and cond.abnormal_shutdown_detected:
                due = True
            elif op == "graphics_compatibility" and cond.driver_changed:
                due = True
            elif op == "config_validation" and cond.settings_changed:
                due = True
            elif op == "release_recovery_compat" and cond.release_changed:
                due = True
            elif meta["interval_seconds"] > 0:
                due = (ts - int(last_run.get(op, 0))) >= meta["interval_seconds"]

            if not due:
                continue

            # Guard checks
            if meta["requires_network"] and not cond.online:
                skipped[op] = "offline"
                continue
            if meta["disruptive"]:
                if cond.active_assignments > 0:
                    skipped[op] = "active_assignments"
                    continue
                if cond.on_battery:
                    skipped[op] = "on_battery"
                    continue
                if cond.memory_pressure:
                    skipped[op] = "memory_pressure"
                    continue
                if not cond.in_maintenance_window and not (op == "disk_integrity" and cond.abnormal_shutdown_detected):
                    skipped[op] = "outside_maintenance_window"
                    continue
            if cond.low_storage and op == "release_checks":
                skipped[op] = "low_storage"
                continue
            run_now.append(op)

        return {"run": run_now, "skipped": skipped, "timestamp": ts}

    def prune_snapshots_safely(
        self,
        snapshots: list[dict[str, Any]],
        *,
        keep_count: int = 2,
    ) -> dict[str, Any]:
        """Never delete user projects or the last known-good recovery state."""
        keep = max(1, keep_count)
        protected = [s for s in snapshots if s.get("kind") in ("project", "known_good_recovery")]
        prunable = sorted(
            [s for s in snapshots if s.get("kind") not in ("project", "known_good_recovery")],
            key=lambda x: x.get("created_at", 0),
            reverse=True,
        )
        # Always guarantee at least one known-good recovery snapshot stays protected
        retained = protected + prunable[:keep]
        to_delete = prunable[keep:]
        return {
            "retained": retained,
            "deleted": to_delete,
            "projects_untouched": True,
            "last_known_good_protected": True,
        }

    def mark_completed(self, operations: list[str], *, now: int | None = None) -> None:
        ts = int(time.time()) if now is None else now
        state = self.load_state()
        for op in operations:
            if op in OPERATIONS:
                state["last_run"][op] = ts
        self._save_state(state)
