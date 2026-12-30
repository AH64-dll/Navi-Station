#!/usr/bin/env python3
"""Reproducible Navi OS rootfs overlay, manifest, SBOM, and QCOW2 builder.

Layers in strict precedence order without ever mutating crates/navi-vm/t3os/ or
the read-only Acer recovery disk:
  1. Verified upstream T3 OS v0.0.8 rootfs (crates/navi-vm/t3os/stick/root)
  2. Navi OS VM overrides (crates/navi-vm/navi-os/overrides)
  3. Navi OS rootfs & profile configs (crates/navi-vm/navi-os/rootfs)
  4. Canonical Navi guest integration (crates/navi-vm/guest — single source of truth)
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
NAVI_OS_ROOT = HERE.parent
NAVI_VM_ROOT = NAVI_OS_ROOT.parent
REPO_ROOT = NAVI_VM_ROOT.parents[1]
GUEST_ROOT = NAVI_VM_ROOT / "guest"
T3OS_ROOT = NAVI_VM_ROOT / "t3os"

sys.path.insert(0, str(HERE))
import sanitize
import sbom

EXECUTABLE_SUFFIXES = (".sh",)
EXECUTABLE_DEST_PREFIXES = (
    "usr/local/bin/",
    "usr/local/sbin/",
    "etc/networkd-dispatcher/",
    "etc/update-motd.d/",
)
EXECUTABLE_BASENAMES = frozenset(
    {
        "navi-seed",
        "navi-health",
        "navi-resources",
        "navi-graphics",
        "navi-maintenance",
        "navi-update",
        "navi-recovery",
        "navi-firstboot",
        "navi-desktop-launch",
        "release",
        "console",
        "panel",
        "t3os",
        "t3os-space",
        "t3os-doctor",
        "t3os-update-agents",
        "google-chrome",
    }
)


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def verify_upstream_tree(repo_root: Path, upstream_lock: dict[str, Any]) -> dict[str, Any]:
    expected_tree = upstream_lock["upstream_t3os"]["git_tree"]
    expected_version = upstream_lock["upstream_t3os"]["tag"].lstrip("v")
    version_file = repo_root / "crates/navi-vm/t3os/VERSION"
    if not version_file.is_file():
        raise RuntimeError(f"Missing vendored T3 OS VERSION at {version_file}")
    version_text = version_file.read_text(encoding="utf-8")
    if f"version={expected_version}" not in version_text:
        raise RuntimeError(
            f"Vendored T3 OS version mismatch; expected version={expected_version}"
        )
    actual_tree = None
    if (repo_root / ".git").exists() and shutil.which("git"):
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD:crates/navi-vm/t3os"],
            cwd=repo_root,
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            actual_tree = proc.stdout.strip()
            if actual_tree != expected_tree:
                raise RuntimeError(
                    f"Vendored T3 OS tree {actual_tree} != pinned {expected_tree}"
                )
    return {
        "verified": True,
        "expected_tree": expected_tree,
        "actual_tree": actual_tree or "non-git-checkout",
        "upstream_tag": upstream_lock["upstream_t3os"]["tag"],
        "upstream_commit": upstream_lock["upstream_t3os"]["commit"],
    }


def _file_mode(rel_posix: str, src: Path) -> int:
    name = Path(rel_posix).name
    if (
        name in EXECUTABLE_BASENAMES
        or name.endswith(EXECUTABLE_SUFFIXES)
        or any(rel_posix.startswith(p) for p in EXECUTABLE_DEST_PREFIXES)
    ):
        return 0o755
    if os.name != "nt" and (src.stat().st_mode & 0o111):
        return 0o755
    return 0o644


def _copy_tree(src_root: Path, stage_root: Path, records: dict[str, dict[str, Any]], layer: str) -> None:
    if not src_root.is_dir():
        return
    for item in sorted(src_root.rglob("*")):
        if item.is_dir() or item.name in (".DS_Store", "README.md") and layer == "overrides":
            continue
        if item.is_dir():
            continue
        rel = item.relative_to(src_root).as_posix()
        dst = stage_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        raw = item.read_bytes()
        # Normalize text line endings for Linux guest files (keep binary assets untouched).
        if not rel.endswith((".png", ".ttf", ".woff2", ".gz", ".xz", ".qcow2", ".iso")):
            try:
                raw.decode("utf-8")
                raw = raw.replace(b"\r\n", b"\n")
            except UnicodeDecodeError:
                pass
        dst.write_bytes(raw)
        mode = _file_mode(rel, item)
        records[rel] = {
            "path": "/" + rel,
            "layer": layer,
            "mode": oct(mode),
            "size": len(raw),
            "sha256": sbom.sha256_file(dst),
        }


def _stage_canonical_guest(stage_root: Path, records: dict[str, dict[str, Any]]) -> None:
    """Install canonical guest files directly from crates/navi-vm/guest/ (no duplicates)."""
    services_manifest = load_json(NAVI_OS_ROOT / "services" / "manifest.json")
    for entry in services_manifest["guest_files"]:
        src = (NAVI_OS_ROOT / entry["source"]).resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Missing canonical guest source: {src}")
        rel = entry["destination"].lstrip("/")
        dst = stage_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        raw = src.read_bytes().replace(b"\r\n", b"\n")
        dst.write_bytes(raw)
        mode = int(entry["mode"], 8)
        records[rel] = {
            "path": "/" + rel,
            "layer": "canonical-guest",
            "mode": oct(mode),
            "size": len(raw),
            "sha256": sbom.sha256_file(dst),
        }


def _write_navi_identity(
    stage_root: Path,
    records: dict[str, dict[str, Any]],
    upstream_lock: dict[str, Any],
    profile: str,
    source_date_epoch: int,
) -> None:
    version = upstream_lock["navi_os_version"]
    release_lines = [
        'NAME="Navi OS"',
        f'VERSION="{version} (T3 OS {upstream_lock["upstream_t3os"]["tag"]} / Ubuntu {upstream_lock["base_os"]["release"]})"',
        "ID=navi-os",
        "ID_LIKE=ubuntu",
        f'VERSION_ID="{version}"',
        f'NAVI_OS_PROFILE="{profile}"',
        f'NAVI_UPSTREAM_T3OS="{upstream_lock["upstream_t3os"]["tag"]}"',
        f'NAVI_UPSTREAM_COMMIT="{upstream_lock["upstream_t3os"]["commit"]}"',
        'HOME_URL="https://github.com/AH64-dll/Navi-Station"',
    ]
    files = {
        "etc/navi-os/VERSION": f"{version}\n".encode("utf-8"),
        "etc/navi-os/os-release": ("\n".join(release_lines) + "\n").encode("utf-8"),
        "etc/navi-os/profile": f"{profile}\n".encode("utf-8"),
        "etc/navi-os/build-identity.json": sbom.canonical_json(
            {
                "navi_os_version": version,
                "profile": profile,
                "upstream_t3os_tag": upstream_lock["upstream_t3os"]["tag"],
                "upstream_t3os_commit": upstream_lock["upstream_t3os"]["commit"],
                "upstream_t3os_tree": upstream_lock["upstream_t3os"]["git_tree"],
                "source_date_epoch": source_date_epoch,
                "built_at": sbom.iso_timestamp(source_date_epoch),
            }
        ).encode("utf-8"),
    }
    for rel, content in files.items():
        dst = stage_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(content)
        records[rel] = {
            "path": "/" + rel,
            "layer": "navi-identity",
            "mode": oct(0o644),
            "size": len(content),
            "sha256": sbom.sha256_file(dst),
        }


def write_deterministic_tar_gz(
    stage_root: Path,
    records: dict[str, dict[str, Any]],
    out_path: Path,
    source_date_epoch: int,
) -> Path:
    """Create a byte-for-byte reproducible gzipped tar archive."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as tf:
        dirs: set[str] = set()
        for rel in sorted(records):
            parts = Path(rel).parts[:-1]
            for i in range(1, len(parts) + 1):
                dirs.add("/".join(parts[:i]))
        for d in sorted(dirs):
            info = tarfile.TarInfo(name=d)
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            info.uid = 0
            info.gid = 0
            info.uname = "root"
            info.gname = "root"
            info.mtime = source_date_epoch
            tf.addfile(info)
        for rel in sorted(records):
            full = stage_root / rel
            data = full.read_bytes()
            info = tarfile.TarInfo(name=rel)
            info.type = tarfile.REGTYPE
            info.size = len(data)
            info.mode = int(records[rel]["mode"], 8)
            info.uid = 0
            info.gid = 0
            info.uname = "root"
            info.gname = "root"
            info.mtime = source_date_epoch
            tf.addfile(info, io.BytesIO(data))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("wb") as raw_fh:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, mtime=source_date_epoch) as gz:
            gz.write(buf.getvalue())
    return out_path


def create_qcow2_disk(
    qemu_img: Path,
    out_qcow2: Path,
    *,
    size_gib: int = 64,
    backing_file: Path | None = None,
) -> dict[str, Any]:
    """Create an isolated QCOW2 image (standalone sparse or backing-referenced, never mutating backing)."""
    if out_qcow2.exists():
        raise FileExistsError(f"Refusing to overwrite existing disk: {out_qcow2}")
    if backing_file is not None:
        cmd = [
            str(qemu_img),
            "create",
            "-q",
            "-f",
            "qcow2",
            "-F",
            "qcow2",
            "-b",
            str(backing_file),
            str(out_qcow2),
        ]
    else:
        cmd = [str(qemu_img), "create", "-q", "-f", "qcow2", str(out_qcow2), f"{size_gib}G"]
    subprocess.run(cmd, check=True, capture_output=True)
    subprocess.run([str(qemu_img), "check", "-q", "-f", "qcow2", str(out_qcow2)], check=True)
    info = json.loads(
        subprocess.check_output(
            [str(qemu_img), "info", "-f", "qcow2", "--output=json", str(out_qcow2)],
            text=True,
        )
    )
    return {
        "path": str(out_qcow2),
        "format": info["format"],
        "virtual_size_bytes": info["virtual-size"],
        "actual_size_bytes": info["actual-size"],
        "sha256": sbom.sha256_file(out_qcow2),
    }


def build(
    output_dir: Path,
    *,
    profile: str = "worker",
    source_date_epoch: int | None = None,
    sign_key: Path | None = None,
    qemu_img: Path | None = None,
    create_standalone_qcow2: bool = False,
    disk_size_gib: int = 64,
) -> dict[str, Any]:
    epoch = (
        int(os.environ.get("SOURCE_DATE_EPOCH", sbom.DEFAULT_SOURCE_DATE_EPOCH))
        if source_date_epoch is None
        else source_date_epoch
    )
    upstream_lock = load_json(NAVI_OS_ROOT / "upstream.lock")
    packages_spec = load_json(NAVI_OS_ROOT / "packages" / "manifest.json")
    upstream_check = verify_upstream_tree(REPO_ROOT, upstream_lock)
    version = (NAVI_OS_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    if version != upstream_lock["navi_os_version"]:
        raise RuntimeError(f"VERSION ({version}) != upstream.lock ({upstream_lock['navi_os_version']})")

    output_dir.mkdir(parents=True, exist_ok=True)
    records: dict[str, dict[str, Any]] = {}
    with tempfile.TemporaryDirectory(prefix="navi-os-stage-") as td:
        stage_root = Path(td) / "rootfs"
        stage_root.mkdir()
        # 1. Upstream T3 OS 0.0.8 rootfs
        _copy_tree(T3OS_ROOT / "stick" / "root", stage_root, records, "upstream-t3os-0.0.8")
        # Include t3os-doctor from upstream bin/ just as build.sh does
        doctor_src = T3OS_ROOT / "bin" / "t3os-doctor"
        if doctor_src.is_file():
            dst = stage_root / "usr/local/bin/t3os-doctor"
            dst.parent.mkdir(parents=True, exist_ok=True)
            raw = doctor_src.read_bytes().replace(b"\r\n", b"\n")
            dst.write_bytes(raw)
            records["usr/local/bin/t3os-doctor"] = {
                "path": "/usr/local/bin/t3os-doctor",
                "layer": "upstream-t3os-0.0.8",
                "mode": oct(0o755),
                "size": len(raw),
                "sha256": sbom.sha256_file(dst),
            }
        # 2. Navi OS VM overrides
        _copy_tree(NAVI_OS_ROOT / "overrides", stage_root, records, "navi-os-overrides")
        # 3. Navi OS rootfs
        _copy_tree(NAVI_OS_ROOT / "rootfs", stage_root, records, "navi-os-rootfs")
        # 4. Canonical guest components (crates/navi-vm/guest — no duplicate copies)
        _stage_canonical_guest(stage_root, records)
        # 5. Navi OS release identity
        _write_navi_identity(stage_root, records, upstream_lock, profile, epoch)
        # 6. Sanitize clean-machine identity and enforce zero secret/local leaks
        sanitize.strip_forbidden(stage_root)
        # Track empty machine-id explicitly in manifest
        mid = stage_root / "etc/machine-id"
        records["etc/machine-id"] = {
            "path": "/etc/machine-id",
            "layer": "navi-clean-machine",
            "mode": oct(0o444),
            "size": 0,
            "sha256": sbom.sha256_file(mid),
        }
        sanitize.assert_clean_stage(stage_root)

        archive_name = f"navi-os-{version}-{profile}.tar.gz"
        archive_path = output_dir / archive_name
        write_deterministic_tar_gz(stage_root, records, archive_path, epoch)

    archive_sha = sbom.sha256_file(archive_path)
    staged_list = [records[k] for k in sorted(records)]
    pkg_manifest = sbom.generate_package_manifest(packages_spec, upstream_lock, profile, staged_list)
    pkg_manifest_path = output_dir / "package-manifest.json"
    pkg_manifest_path.write_text(sbom.canonical_json(pkg_manifest), encoding="utf-8", newline="\n")

    spdx = sbom.generate_spdx_sbom(upstream_lock, pkg_manifest, archive_name, archive_sha, epoch)
    sbom_path = output_dir / "sbom.spdx.json"
    sbom_path.write_text(sbom.canonical_json(spdx), encoding="utf-8", newline="\n")

    qcow2_info = None
    checksum_files = [archive_name, "package-manifest.json", "sbom.spdx.json", "build-metadata.json"]
    if create_standalone_qcow2:
        if qemu_img is None or not qemu_img.is_file():
            raise RuntimeError("qemu-img is required when --create-qcow2 is enabled")
        qcow2_name = f"navi-os-{version}-{profile}.qcow2"
        qcow2_info = create_qcow2_disk(qemu_img, output_dir / qcow2_name, size_gib=disk_size_gib)
        checksum_files.append(qcow2_name)

    metadata = {
        "schema_version": 1,
        "navi_os_version": version,
        "profile": profile,
        "source_date_epoch": epoch,
        "built_at": sbom.iso_timestamp(epoch),
        "primary_artifact": {
            "filename": archive_name,
            "sha256": archive_sha,
            "size_bytes": archive_path.stat().st_size,
        },
        "qcow2_disk": qcow2_info,
        "upstream": upstream_check,
        "compatibility": upstream_lock["compatibility"],
        "sanitization": {
            "clean_machine_ready": True,
            "machine_id_uninitialized": True,
            "personal_files_excluded": True,
            "private_keys_excluded": True,
            "local_device_ids_excluded": True,
        },
        "variation_disclosures": [
            "Overlay tarball is byte-deterministic under identical SOURCE_DATE_EPOCH and Git tree.",
            "Host-compiled native binaries (navi-vm) can vary across compiler toolchains.",
            "Live apt mirror installs vary unless pinned to an offline package layer.",
            "QCOW2 cluster layout varies when populated via live guest boot.",
        ],
    }
    metadata_path = output_dir / "build-metadata.json"
    metadata_path.write_text(sbom.canonical_json(metadata), encoding="utf-8", newline="\n")

    sums_path = sbom.write_sha256sums(output_dir, checksum_files)
    sbom.verify_sha256sums(output_dir)

    signature_path = None
    if sign_key is not None:
        signature_path = sbom.sign_file(sums_path, sign_key, output_dir / "SHA256SUMS.sig")

    return {
        "output_dir": str(output_dir),
        "archive": str(archive_path),
        "archive_sha256": archive_sha,
        "metadata": str(metadata_path),
        "package_manifest": str(pkg_manifest_path),
        "sbom": str(sbom_path),
        "checksums": str(sums_path),
        "signature": str(signature_path) if signature_path else None,
        "qcow2": qcow2_info,
        "staged_file_count": len(staged_list),
    }


def verify_reproducibility(profile: str = "worker") -> dict[str, Any]:
    """Build twice into separate clean directories and assert byte-identical output."""
    with tempfile.TemporaryDirectory(prefix="navi-os-repro-a-") as a, tempfile.TemporaryDirectory(
        prefix="navi-os-repro-b-"
    ) as b:
        res_a = build(Path(a), profile=profile, source_date_epoch=sbom.DEFAULT_SOURCE_DATE_EPOCH)
        res_b = build(Path(b), profile=profile, source_date_epoch=sbom.DEFAULT_SOURCE_DATE_EPOCH)
        same_archive = res_a["archive_sha256"] == res_b["archive_sha256"]
        same_sums = Path(res_a["checksums"]).read_bytes() == Path(res_b["checksums"]).read_bytes()
        if not (same_archive and same_sums):
            raise RuntimeError("Reproducibility check failed: builds differed!")
        return {
            "reproducible": True,
            "profile": profile,
            "archive_sha256": res_a["archive_sha256"],
            "staged_file_count": res_a["staged_file_count"],
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Output directory for build artifacts")
    parser.add_argument("--profile", default="worker")
    parser.add_argument("--epoch", type=int, default=None)
    parser.add_argument("--sign-key", type=Path, default=None)
    parser.add_argument("--qemu-img", type=Path, default=None)
    parser.add_argument("--create-qcow2", action="store_true")
    parser.add_argument("--disk-size-gib", type=int, default=64)
    parser.add_argument("--verify-reproducibility", action="store_true")
    args = parser.parse_args()
    if args.verify_reproducibility:
        print(json.dumps(verify_reproducibility(args.profile), indent=2))
        return
    if not args.output:
        parser.error("--output is required unless --verify-reproducibility is set")
    res = build(
        args.output,
        profile=args.profile,
        source_date_epoch=args.epoch,
        sign_key=args.sign_key,
        qemu_img=args.qemu_img,
        create_standalone_qcow2=args.create_qcow2,
        disk_size_gib=args.disk_size_gib,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
