"""Versioned persistent-data schema migrations with dry-run and automatic rollback (Phase 12)."""

from __future__ import annotations

import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass
class MigrationStep:
    version_from: int
    version_to: int
    name: str
    upgrade: Callable[[Path], None]
    rollback: Callable[[Path], None]


class MigrationRunner:
    """Applies ordered persistent-data migrations with snapshot backup and rollback on failure."""

    def __init__(self, data_dir: Path, steps: list[MigrationStep]) -> None:
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.meta_file = self.data_dir / ".schema-version.json"
        self.steps = sorted(steps, key=lambda s: s.version_from)

    def current_schema_version(self) -> int:
        if not self.meta_file.is_file():
            return 1
        return int(json.loads(self.meta_file.read_text(encoding="utf-8")).get("schema_version", 1))

    def _set_schema_version(self, version: int, note: str = "") -> None:
        payload = {"schema_version": version, "updated_at": int(time.time()), "note": note}
        tmp = self.meta_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.meta_file)

    def plan(self, target_version: int) -> list[MigrationStep]:
        cur = self.current_schema_version()
        if target_version < cur:
            raise ValueError(f"Unsupported schema downgrade {cur} -> {target_version}")
        planned: list[MigrationStep] = []
        cursor = cur
        while cursor < target_version:
            matches = [s for s in self.steps if s.version_from == cursor]
            if not matches:
                raise ValueError(f"No migration path from schema {cursor} to {target_version}")
            step = matches[0]
            planned.append(step)
            cursor = step.version_to
        return planned

    def apply(self, target_version: int, backup_dir: Path) -> dict[str, Any]:
        start_ver = self.current_schema_version()
        planned = self.plan(target_version)
        if not planned:
            return {"migrated": False, "schema_version": start_ver, "applied": []}

        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        shutil.copytree(self.data_dir, backup_dir)

        applied: list[MigrationStep] = []
        try:
            for step in planned:
                step.upgrade(self.data_dir)
                applied.append(step)
                self._set_schema_version(step.version_to, f"applied {step.name}")
        except Exception as exc:
            # Roll back in reverse order and restore exact pre-migration files
            for step in reversed(applied):
                try:
                    step.rollback(self.data_dir)
                except Exception:
                    pass
            for child in list(self.data_dir.iterdir()):
                if child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
            for child in backup_dir.iterdir():
                dst = self.data_dir / child.name
                if child.is_dir():
                    shutil.copytree(child, dst)
                else:
                    shutil.copy2(child, dst)
            self._set_schema_version(start_ver, f"rolled back after failure: {exc}")
            raise RuntimeError(f"Migration failed and rolled back to schema {start_ver}: {exc}") from exc

        return {
            "migrated": True,
            "previous_schema_version": start_ver,
            "schema_version": target_version,
            "applied": [s.name for s in applied],
            "backup_dir": str(backup_dir),
        }
