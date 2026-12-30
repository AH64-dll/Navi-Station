"""Upstream T3 OS release tracker, verifier, and patch conflict checker (Phase 11)."""

from __future__ import annotations

import json
import re
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
NAVI_OS_ROOT = HERE.parent
UPSTREAM_LOCK = NAVI_OS_ROOT / "upstream.lock"
PATCH_SERIES = NAVI_OS_ROOT / "patches" / "series.json"


def parse_semver(tag: str) -> tuple[int, int, int]:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", tag.strip())
    if not m:
        raise ValueError(f"Unrecognized version tag: {tag!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def load_lock(lock_path: Path = UPSTREAM_LOCK) -> dict[str, Any]:
    return json.loads(lock_path.read_text(encoding="utf-8"))


def evaluate_candidate_release(
    candidate_tag: str,
    candidate_commit: str,
    *,
    lock_path: Path = UPSTREAM_LOCK,
    release_notes: str = "",
    patches_path: Path = PATCH_SERIES,
    repo_dir: Path | None = None,
) -> dict[str, Any]:
    """Compare an upstream T3 OS release against upstream.lock and dry-run Navi patches."""
    lock = load_lock(lock_path)
    pinned_tag = lock["upstream_t3os"]["tag"]
    pinned_commit = lock["upstream_t3os"]["commit"]
    pinned_ver = parse_semver(pinned_tag)
    cand_ver = parse_semver(candidate_tag)
    if not re.fullmatch(r"[0-9a-f]{40}", candidate_commit):
        raise ValueError(f"Invalid upstream commit SHA: {candidate_commit!r}")

    series = json.loads(patches_path.read_text(encoding="utf-8"))
    conflicts: list[dict[str, str]] = []
    for entry in series.get("patches", []):
        patch_file = patches_path.parent / entry["file"]
        if not patch_file.is_file():
            conflicts.append({"patch": entry["file"], "error": "missing_patch_file"})
            continue
        if repo_dir is not None:
            proc = subprocess.run(
                ["git", "apply", "--check", str(patch_file)],
                cwd=repo_dir,
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                conflicts.append({"patch": entry["file"], "error": proc.stderr.strip()})

    security_mentioned = bool(
        re.search(r"\b(security|cve|vulnerability|auth|password|privilege)\b", release_notes, re.I)
    )
    status = "up_to_date"
    if cand_ver > pinned_ver:
        status = "update_available"
    elif cand_ver < pinned_ver:
        status = "older_than_pinned"
    elif candidate_commit != pinned_commit:
        status = "commit_mismatch_warning"

    requires_human_review = bool(conflicts or status == "commit_mismatch_warning" or security_mentioned)
    return {
        "status": status,
        "pinned_tag": pinned_tag,
        "pinned_commit": pinned_commit,
        "candidate_tag": candidate_tag,
        "candidate_commit": candidate_commit,
        "patch_count": len(series.get("patches", [])),
        "patch_conflicts": conflicts,
        "security_relevant": security_mentioned,
        "requires_review": requires_human_review,
        "eligible_for_candidate_build": status == "update_available" and not conflicts,
    }


def fetch_latest_upstream_release(repo: str = "pingdotgg/t3os", timeout: int = 15) -> dict[str, Any]:
    """Query GitHub API for the latest official upstream T3 OS release (online only)."""
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/releases/latest",
        headers={"User-Agent": "Navi-OS-Upstream-Sync/0.1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    tag = data["tag_name"]
    tag_req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/commits/{tag}",
        headers={"User-Agent": "Navi-OS-Upstream-Sync/0.1.0"},
    )
    with urllib.request.urlopen(tag_req, timeout=timeout) as resp:
        commit_sha = json.loads(resp.read().decode("utf-8"))["sha"]
    return {
        "tag": tag,
        "commit": commit_sha,
        "published_at": data.get("published_at"),
        "body": data.get("body", ""),
    }
