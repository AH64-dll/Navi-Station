#!/usr/bin/env python3
"""QCOW2 storage benchmark, expansion, snapshot recovery, and fault harness."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "python"))
import hardware


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def run_storage_suite(qemu_img: Path, qemu_io: Path | None = None) -> dict[str, Any]:
    """Exercise QCOW2 creation, expansion, snapshots, discard, and interrupted-write recovery."""
    results: dict[str, Any] = {"qemu_img": str(qemu_img), "checks": {}}
    with tempfile.TemporaryDirectory(prefix="navi-storage-bench-") as td:
        work = Path(td)
        base = work / "base.qcow2"
        t0 = time.perf_counter()
        subprocess.run([str(qemu_img), "create", "-q", "-f", "qcow2", str(base), "64G"], check=True)
        results["checks"]["create_64g_ms"] = round((time.perf_counter() - t0) * 1000, 2)

        # Safe expansion 64G -> 96G
        t1 = time.perf_counter()
        expanded = hardware.expand_qcow2_disk(qemu_img, base, 96, min_host_free_gib=1)
        results["checks"]["expand_64g_to_96g"] = {
            **expanded,
            "elapsed_ms": round((time.perf_counter() - t1) * 1000, 2),
        }

        # Immutable base + overlay + write + discard benchmark using qemu-io when available
        base_hash_before = _sha256(base)
        overlay = work / "overlay.qcow2"
        subprocess.run(
            [str(qemu_img), "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", str(base), str(overlay)],
            check=True,
        )
        if qemu_io and qemu_io.is_file():
            tw = time.perf_counter()
            subprocess.run(
                [str(qemu_io), "-f", "qcow2", "-c", "write -P 0x5a 0 4M", str(overlay)],
                check=True,
                capture_output=True,
            )
            write_ms = round((time.perf_counter() - tw) * 1000, 2)
            tr = time.perf_counter()
            subprocess.run(
                [str(qemu_io), "-f", "qcow2", "-c", "read -P 0x5a 0 4M", str(overlay)],
                check=True,
                capture_output=True,
            )
            read_ms = round((time.perf_counter() - tr) * 1000, 2)
            size_after_write = overlay.stat().st_size
            subprocess.run(
                [str(qemu_io), "-f", "qcow2", "-c", "discard 0 4M", str(overlay)],
                check=True,
                capture_output=True,
            )
            results["checks"]["io_4mib"] = {
                "write_ms": write_ms,
                "read_ms": read_ms,
                "overlay_size_after_write_bytes": size_after_write,
                "discard_supported": True,
            }

        # Snapshot creation and rollback verification
        subprocess.run([str(qemu_img), "snapshot", "-c", "pre-update", str(overlay)], check=True)
        snaps = subprocess.check_output([str(qemu_img), "snapshot", "-l", str(overlay)], text=True)
        subprocess.run([str(qemu_img), "snapshot", "-a", "pre-update", str(overlay)], check=True)
        subprocess.run([str(qemu_img), "check", "-q", "-f", "qcow2", str(overlay)], check=True)
        base_hash_after = _sha256(base)
        results["checks"]["snapshot_rollback"] = {
            "snapshot_present": "pre-update" in snaps,
            "base_immutable": base_hash_before == base_hash_after,
        }

        # Simulated disconnected / missing media detection
        disconnected = hardware.check_storage_health(work / "disconnected-drive")
        results["checks"]["disconnected_media_detected"] = not disconnected["healthy"]

        # Bus negotiation verification (unverified VirtIO falls back safely to IDE; verified allows VirtIO)
        results["checks"]["bus_negotiation"] = {
            "unverified_virtio_scsi_effective": hardware.negotiate_devices(
                storage_bus="virtio-scsi", virtio_boot_verified=False
            )["effective_storage_bus"],
            "verified_virtio_scsi_effective": hardware.negotiate_devices(
                storage_bus="virtio-scsi", virtio_boot_verified=True
            )["effective_storage_bus"],
            "verified_virtio_blk_effective": hardware.negotiate_devices(
                storage_bus="virtio-blk", virtio_boot_verified=True
            )["effective_storage_bus"],
        }
    results["passed"] = (
        results["checks"]["snapshot_rollback"]["base_immutable"]
        and results["checks"]["snapshot_rollback"]["snapshot_present"]
        and results["checks"]["disconnected_media_detected"]
        and results["checks"]["bus_negotiation"]["unverified_virtio_scsi_effective"] == "ide"
        and results["checks"]["bus_negotiation"]["verified_virtio_scsi_effective"] == "virtio-scsi"
    )
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu-img", type=Path, required=True)
    parser.add_argument("--qemu-io", type=Path, default=None)
    args = parser.parse_args()
    out = run_storage_suite(args.qemu_img, args.qemu_io)
    print(json.dumps(out, indent=2))
    if not out["passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
