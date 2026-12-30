"""Agent, browser, and development toolchain lifecycle manager (Phase 8).

Manages discovery, install/removal metadata, versions, per-project permissions,
workspace isolation, budgets, ephemeral credential scoping, concurrency,
pause/resume/cancel, interruption recovery, and persistent execution history.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
import shutil
import sqlite3
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CATALOG_PATH = HERE / "catalog.json"


def load_catalog(path: Path = CATALOG_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def discover_local_tools(catalog_path: Path = CATALOG_PATH) -> dict[str, Any]:
    cat = load_catalog(catalog_path)
    agents: dict[str, Any] = {}
    for aid, meta in cat["agents"].items():
        binary = meta.get("binary", "")
        found = shutil.which(binary) if binary else None
        version = None
        if found and meta.get("version_arg"):
            try:
                proc = subprocess.run(
                    [found, meta["version_arg"]],
                    capture_output=True,
                    text=True,
                    timeout=4,
                )
                if proc.returncode == 0:
                    version = (proc.stdout or proc.stderr).strip().splitlines()[0][:120]
            except (OSError, subprocess.SubprocessError):
                pass
        agents[aid] = {
            "display_name": meta["display_name"],
            "installed": bool(found),
            "path": found,
            "version": version,
            "linux_supported": meta["linux_supported"],
            "compatibility_status": meta.get("compatibility_status", "supported"),
            "profiles": meta["profiles"],
        }

    browsers = {
        bid: {
            "display_name": meta["display_name"],
            "installed": bool(shutil.which(meta["binary"])),
            "offline_capable": meta["offline_capable"],
            "profiles": meta["profiles"],
        }
        for bid, meta in cat["browsers"].items()
    }
    toolchains = {
        tc["id"]: {
            "category": tc["category"],
            "available": [b for b in tc["binaries"] if shutil.which(b)],
            "missing": [b for b in tc["binaries"] if not shutil.which(b)],
        }
        for tc in cat["toolchains"]
    }
    return {"agents": agents, "browsers": browsers, "toolchains": toolchains}


class AgentExecutionStore:
    """SQLite-backed concurrent execution, budget, project isolation, and history manager."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.state_dir / "agent-executions.sqlite3"
        self.policy_path = self.state_dir / "agent-policies.json"
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS executions (
                    id TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    workspace_path TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    state TEXT NOT NULL,
                    max_concurrency INTEGER NOT NULL,
                    budget_tokens INTEGER NOT NULL,
                    used_tokens INTEGER NOT NULL DEFAULT 0,
                    credential_scope TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    note TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS state_flags (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )

    def set_paused(self, paused: bool) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO state_flags(key, value) VALUES ('paused', ?)",
                ("1" if paused else "0",),
            )

    def is_paused(self) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM state_flags WHERE key='paused'").fetchone()
            return bool(row and row["value"] == "1")

    def configure_agent(
        self,
        agent_id: str,
        *,
        enabled: bool = True,
        allowed_projects: list[str] | None = None,
        max_concurrency: int = 2,
        daily_token_budget: int = 500_000,
        credential_mode: str = "ephemeral-per-session",
    ) -> dict[str, Any]:
        cat = load_catalog()
        if agent_id not in cat["agents"]:
            raise ValueError(f"Unknown agent: {agent_id}")
        if max_concurrency < 1 or max_concurrency > 16:
            raise ValueError("max_concurrency must be 1..16")
        policies = self.load_policies()
        policies[agent_id] = {
            "enabled": enabled,
            "allowed_projects": list(allowed_projects or []),
            "max_concurrency": max_concurrency,
            "daily_token_budget": daily_token_budget,
            "credential_mode": credential_mode,
        }
        tmp = self.policy_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(policies, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.policy_path)
        return policies[agent_id]

    def load_policies(self) -> dict[str, Any]:
        if not self.policy_path.is_file():
            return {}
        return json.loads(self.policy_path.read_text(encoding="utf-8"))

    def start_execution(
        self,
        *,
        agent_id: str,
        project_id: str,
        workspace_path: Path,
        profile: str = "worker",
        credential_scope: str = "ephemeral",
    ) -> dict[str, Any]:
        if self.is_paused():
            raise RuntimeError("Agent execution paused")
        cat = load_catalog()
        if agent_id not in cat["agents"]:
            raise ValueError(f"Unknown agent: {agent_id}")
        if profile not in cat["agents"][agent_id]["profiles"]:
            raise PermissionError(f"Agent '{agent_id}' is not allowed in profile '{profile}'")
        policy = self.load_policies().get(
            agent_id,
            {
                "enabled": True,
                "allowed_projects": [],
                "max_concurrency": 2,
                "daily_token_budget": 500_000,
            },
        )
        if not policy.get("enabled", True):
            raise PermissionError(f"Agent '{agent_id}' is disabled by policy")
        allowed = policy.get("allowed_projects") or []
        if allowed and project_id not in allowed:
            raise PermissionError(f"Agent '{agent_id}' is not authorized for project '{project_id}'")

        resolved_ws = workspace_path.resolve()
        now = int(time.time())
        exec_id = uuid.uuid4().hex
        with self._connect() as conn:
            running = conn.execute(
                "SELECT COUNT(*) FROM executions WHERE agent_id=? AND state IN ('running','paused')",
                (agent_id,),
            ).fetchone()[0]
            if running >= policy["max_concurrency"]:
                raise RuntimeError(
                    f"Concurrency limit reached for {agent_id} ({running}/{policy['max_concurrency']})"
                )
            conn.execute(
                """
                INSERT INTO executions
                  (id, agent_id, project_id, workspace_path, profile, state,
                   max_concurrency, budget_tokens, credential_scope, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?)
                """,
                (
                    exec_id,
                    agent_id,
                    project_id,
                    str(resolved_ws),
                    profile,
                    policy["max_concurrency"],
                    policy["daily_token_budget"],
                    credential_scope,
                    now,
                    now,
                ),
            )
        return self.get_execution(exec_id)

    def transition(self, exec_id: str, new_state: str, *, used_tokens: int = 0, note: str = "") -> dict[str, Any]:
        valid = {"running", "paused", "completed", "cancelled", "interrupted", "failed"}
        if new_state not in valid:
            raise ValueError(f"Invalid execution state: {new_state}")
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM executions WHERE id=?", (exec_id,)).fetchone()
            if not row:
                raise KeyError(exec_id)
            total_tokens = int(row["used_tokens"]) + max(0, used_tokens)
            if total_tokens > int(row["budget_tokens"]) and new_state == "running":
                raise RuntimeError("Agent token budget exceeded")
            conn.execute(
                "UPDATE executions SET state=?, used_tokens=?, updated_at=?, note=? WHERE id=?",
                (new_state, total_tokens, int(time.time()), note, exec_id),
            )
        return self.get_execution(exec_id)

    def recover_interrupted(self) -> list[str]:
        """Mark all stale running executions as interrupted after a crash/power loss."""
        now = int(time.time())
        with self._connect() as conn:
            rows = conn.execute("SELECT id FROM executions WHERE state='running'").fetchall()
            ids = [r["id"] for r in rows]
            if ids:
                conn.execute(
                    "UPDATE executions SET state='interrupted', updated_at=?, note='recovered after interruption' WHERE state='running'",
                    (now,),
                )
            return ids

    def get_execution(self, exec_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM executions WHERE id=?", (exec_id,)).fetchone()
            if not row:
                raise KeyError(exec_id)
            return dict(row)

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM executions ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
