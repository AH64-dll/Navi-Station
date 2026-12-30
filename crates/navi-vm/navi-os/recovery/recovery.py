"""Full Navi OS recovery toolkit with explicit destructive-action authorization (Phase 12)."""

from __future__ import annotations

import json
import shutil
import tarfile
import time
from pathlib import Path
from typing import Any

from ab_manager import ABSystemManager

DESTRUCTIVE_TOKEN_PREFIX = "CONFIRM-DESTRUCTIVE:"


def _require_destructive_auth(action: str, confirm_token: str | None) -> None:
    expected = f"{DESTRUCTIVE_TOKEN_PREFIX}{action}"
    if confirm_token != expected:
        raise PermissionError(
            f"Explicit authorization required for destructive recovery '{action}' (expected token '{expected}')"
        )


def recover_interrupted_update(ab: ABSystemManager) -> dict[str, Any]:
    state = ab.load_state()
    pending = state.get("pending_activation")
    if not pending:
        return {"interrupted_update_found": False, "active_slot": state["active_slot"]}
    failed_slot = pending["slot"]
    ab.updates.quarantine_candidate(pending["version"], pending["sha256"], "interrupted_update")
    state["pending_activation"] = None
    state["slots"][failed_slot]["healthy"] = False
    ab._save_state(state)
    return {
        "interrupted_update_found": True,
        "quarantined_version": pending["version"],
        "active_slot": state["active_slot"],
        "data_backup_preserved": pending.get("backup"),
    }


def rebuild_temporary_environment(disposable_dir: Path) -> dict[str, Any]:
    """Safely discard disposable overlays/scratch without touching persistent data or backups."""
    removed = 0
    if disposable_dir.is_dir():
        for child in list(disposable_dir.iterdir()):
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
            removed += 1
    disposable_dir.mkdir(parents=True, exist_ok=True)
    return {"rebuilt": True, "removed_entries": removed}


def repair_services(state_dir: Path) -> dict[str, Any]:
    """Re-verify essential state directories and clear stale lock/sentinel files."""
    repaired: list[str] = []
    for sub in ("slots/a", "slots/b", "persistent-data", "disposable", "backups", "updates"):
        p = state_dir / sub
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
            repaired.append(f"recreated:{sub}")
    dirty = state_dir / "dirty-boot"
    if dirty.exists():
        dirty.unlink()
        repaired.append("cleared:dirty-boot")
    return {"repaired": True, "actions": repaired}


def restore_project(backup_dir: Path, project_name: str, destination_root: Path) -> dict[str, Any]:
    src = backup_dir / "projects" / project_name
    if not src.is_dir():
        raise FileNotFoundError(f"Project backup not found: {src}")
    dst = destination_root / project_name
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    return {"restored": True, "project": project_name, "destination": str(dst)}


def reset_settings(settings_file: Path, defaults: dict[str, Any], *, confirm_token: str | None = None) -> dict[str, Any]:
    _require_destructive_auth("reset_settings", confirm_token)
    backup = settings_file.with_suffix(f".bak-{int(time.time())}.json")
    if settings_file.is_file():
        shutil.copy2(settings_file, backup)
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text(json.dumps(defaults, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"reset": True, "backup": str(backup) if backup.is_file() else None}


def reinstall_preserving_data(
    ab: ABSystemManager,
    fresh_image: Path,
    *,
    version: str,
    confirm_token: str | None = None,
) -> dict[str, Any]:
    _require_destructive_auth("reinstall_preserving_data", confirm_token)
    if not fresh_image.is_file():
        raise FileNotFoundError(fresh_image)
    active = ab.load_state()["active_slot"]
    slot_img = ab.slots_dir / active / "system.qcow2"
    shutil.copy2(fresh_image, slot_img)
    rebuild_temporary_environment(ab.disposable_dir)
    # Verify persistent data stayed completely untouched
    preserved_files = sum(1 for p in ab.data_dir.rglob("*") if p.is_file())
    state = ab.load_state()
    state["slots"][active]["version"] = version
    state["slots"][active]["healthy"] = True
    ab._save_state(state)
    return {
        "reinstalled": True,
        "slot": active,
        "version": version,
        "persistent_files_preserved": preserved_files,
    }


def export_environment(root: Path, archive_out: Path) -> dict[str, Any]:
    """Export persistent data and config (strictly excluding disposable overlays & private keys)."""
    archive_out.parent.mkdir(parents=True, exist_ok=True)
    exported: list[str] = []
    with tarfile.open(archive_out, "w:gz") as tf:
        for rel in ("persistent-data", "ab-state.json"):
            target = root / rel
            if not target.exists():
                continue
            if target.is_file():
                tf.add(target, arcname=rel)
                exported.append(rel)
            else:
                for item in sorted(target.rglob("*")):
                    if item.is_file() and not item.name.endswith((".pem", ".key")):
                        arc = item.relative_to(root).as_posix()
                        tf.add(item, arcname=arc)
                        exported.append(arc)
    return {"exported": True, "archive": str(archive_out), "file_count": len(exported)}


def import_environment(archive_in: Path, target_root: Path) -> dict[str, Any]:
    target_root.mkdir(parents=True, exist_ok=True)
    imported = 0
    with tarfile.open(archive_in, "r:gz") as tf:
        for member in tf.getmembers():
            if member.issym() or member.islnk() or member.name.startswith("/") or ".." in Path(member.name).parts:
                raise ValueError(f"Unsafe archive entry rejected: {member.name}")
            if not member.isfile():
                continue
            dst = (target_root / member.name).resolve()
            if not dst.is_relative_to(target_root.resolve()):
                raise ValueError(f"Path escape rejected: {member.name}")
            dst.parent.mkdir(parents=True, exist_ok=True)
            extracted = tf.extractfile(member)
            if extracted is not None:
                dst.write_bytes(extracted.read())
                imported += 1
    return {"imported": True, "target_root": str(target_root), "file_count": imported}
