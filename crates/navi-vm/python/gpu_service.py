"""Authenticated, permission-controlled host GPU compute & local inference service.

Implements the Phase 5 host GPU compute contract so isolated Navi OS guests can
request reviewed host inference/compute without direct PCI passthrough or
unauthenticated host access.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class GpuGrant:
    grant_id: str
    generation: str
    token_hash: str
    allowed_models: list[str]
    max_vram_mib: int
    gpu_preference: str
    expires_at: int
    revoked: bool = False


class HostGpuComputeService:
    """Host-side authorization, quota, and audit controller for guest GPU requests."""

    def __init__(self, state_dir: Path, *, max_prompt_bytes: int = 1536) -> None:
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.grants_file = self.state_dir / "gpu-grants.json"
        self.audit_file = self.state_dir / "gpu-audit.jsonl"
        self.max_prompt_bytes = max_prompt_bytes
        self._grants: dict[str, GpuGrant] = {}
        self._load()

    def _load(self) -> None:
        if not self.grants_file.is_file():
            return
        data = json.loads(self.grants_file.read_text(encoding="utf-8"))
        for row in data.get("grants", []):
            g = GpuGrant(**row)
            self._grants[g.grant_id] = g

    def _save(self) -> None:
        payload = {"grants": [g.__dict__ for g in self._grants.values()]}
        tmp = self.grants_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.grants_file)

    def _audit(self, event: str, **fields: Any) -> None:
        # Never log raw prompts, tokens, or sensitive content.
        safe = {
            "ts": int(time.time()),
            "event": event,
            **{k: v for k, v in fields.items() if k not in ("token", "prompt", "secret")},
        }
        with self.audit_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(safe, sort_keys=True) + "\n")

    def issue_grant(
        self,
        *,
        generation: str,
        allowed_models: list[str],
        max_vram_mib: int = 4096,
        gpu_preference: str = "Auto",
        ttl_seconds: int = 1800,
    ) -> tuple[str, str]:
        if gpu_preference not in ("Auto", "AMD", "NVIDIA"):
            raise ValueError("Invalid GPU preference")
        if not allowed_models:
            raise ValueError("At least one explicit model name must be allowed")
        grant_id = secrets.token_hex(12)
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
        grant = GpuGrant(
            grant_id=grant_id,
            generation=generation,
            token_hash=token_hash,
            allowed_models=list(allowed_models),
            max_vram_mib=max_vram_mib,
            gpu_preference=gpu_preference,
            expires_at=int(time.time()) + ttl_seconds,
        )
        self._grants[grant_id] = grant
        self._save()
        self._audit(
            "grant_issued",
            grant_id=grant_id,
            generation=generation,
            gpu_preference=gpu_preference,
            model_count=len(allowed_models),
        )
        return grant_id, token

    def revoke_grant(self, grant_id: str) -> None:
        if grant_id in self._grants:
            self._grants[grant_id].revoked = True
            self._save()
            self._audit("grant_revoked", grant_id=grant_id)

    def authorize_request(
        self,
        *,
        grant_id: str,
        token: str,
        generation: str,
        model_name: str,
        estimated_vram_mib: int,
        prompt_bytes: int,
        now: int | None = None,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else now
        grant = self._grants.get(grant_id)
        if not grant:
            self._audit("denied", grant_id=grant_id, reason="unknown_grant")
            raise PermissionError("Unknown GPU compute grant")
        if grant.revoked:
            self._audit("denied", grant_id=grant_id, reason="revoked")
            raise PermissionError("GPU compute grant revoked")
        if ts >= grant.expires_at:
            self._audit("denied", grant_id=grant_id, reason="expired")
            raise PermissionError("GPU compute grant expired")
        if grant.generation != generation:
            self._audit("denied", grant_id=grant_id, reason="generation_mismatch")
            raise PermissionError("GPU grant does not match active VM generation")
        presented_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
        if not hmac.compare_digest(presented_hash, grant.token_hash):
            self._audit("denied", grant_id=grant_id, reason="invalid_token")
            raise PermissionError("Invalid GPU compute token")
        if model_name not in grant.allowed_models:
            self._audit("denied", grant_id=grant_id, reason="model_not_allowed")
            raise PermissionError("Model not authorized by this GPU grant")
        if estimated_vram_mib > grant.max_vram_mib:
            self._audit("denied", grant_id=grant_id, reason="vram_budget_exceeded")
            raise PermissionError("Requested VRAM exceeds grant limit")
        if prompt_bytes <= 0 or prompt_bytes > self.max_prompt_bytes:
            self._audit("denied", grant_id=grant_id, reason="prompt_size_invalid")
            raise ValueError("Prompt size outside allowed bounds")
        self._audit(
            "authorized",
            grant_id=grant_id,
            generation=generation,
            model_name=model_name,
            estimated_vram_mib=estimated_vram_mib,
        )
        return {
            "authorized": True,
            "grant_id": grant_id,
            "gpu_preference": grant.gpu_preference,
            "model_name": model_name,
        }
