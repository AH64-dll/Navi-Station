"""Deterministic manifests, SPDX 2.3 SBOM, SHA256SUMS, and signature tooling."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_SOURCE_DATE_EPOCH = 1767052800  # 2025-12-30T00:00:00Z deterministic default


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def canonical_json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def iso_timestamp(epoch: int | None = None) -> str:
    ts = DEFAULT_SOURCE_DATE_EPOCH if epoch is None else epoch
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def generate_package_manifest(
    packages_spec: dict[str, Any],
    upstream_lock: dict[str, Any],
    profile: str,
    staged_files: list[dict[str, Any]],
) -> dict[str, Any]:
    groups = packages_spec["profile_package_groups"].get(profile)
    if groups is None:
        raise ValueError(f"Unknown Navi OS profile: {profile}")
    selected_packages: list[str] = []
    for group in groups:
        selected_packages.extend(packages_spec.get(group, []))
    selected_packages = sorted(set(selected_packages))
    pinned_bins = [
        b for b in packages_spec.get("pinned_binaries", []) if profile in b.get("profiles", [])
    ]
    return {
        "schema_version": 1,
        "navi_os_version": upstream_lock["navi_os_version"],
        "profile": profile,
        "base_distribution": packages_spec["base_distribution"],
        "upstream_t3os": {
            "tag": upstream_lock["upstream_t3os"]["tag"],
            "commit": upstream_lock["upstream_t3os"]["commit"],
            "git_tree": upstream_lock["upstream_t3os"]["git_tree"],
            "license": upstream_lock["upstream_t3os"]["license"],
        },
        "excluded_packages": sorted(packages_spec.get("unwanted_packages", [])),
        "packages": selected_packages,
        "pinned_binaries": pinned_bins,
        "staged_file_count": len(staged_files),
        "staged_files": staged_files,
    }


def generate_spdx_sbom(
    upstream_lock: dict[str, Any],
    package_manifest: dict[str, Any],
    artifact_name: str,
    artifact_sha256: str,
    source_date_epoch: int = DEFAULT_SOURCE_DATE_EPOCH,
) -> dict[str, Any]:
    version = upstream_lock["navi_os_version"]
    profile = package_manifest["profile"]
    created = iso_timestamp(source_date_epoch)
    packages: list[dict[str, Any]] = [
        {
            "SPDXID": "SPDXRef-Package-NaviOS",
            "name": f"navi-os-{profile}",
            "versionInfo": version,
            "downloadLocation": "NOASSERTION",
            "filesAnalyzed": False,
            "licenseConcluded": "MIT",
            "licenseDeclared": "MIT",
            "checksums": [{"algorithm": "SHA256", "checksumValue": artifact_sha256}],
            "externalRefs": [],
        },
        {
            "SPDXID": "SPDXRef-Package-T3OS",
            "name": "pingdotgg-t3os",
            "versionInfo": upstream_lock["upstream_t3os"]["tag"],
            "downloadLocation": upstream_lock["upstream_t3os"]["repository"],
            "filesAnalyzed": False,
            "licenseConcluded": upstream_lock["upstream_t3os"]["license"],
            "licenseDeclared": upstream_lock["upstream_t3os"]["license"],
            "comment": f"commit={upstream_lock['upstream_t3os']['commit']} tree={upstream_lock['upstream_t3os']['git_tree']}",
        },
        {
            "SPDXID": "SPDXRef-Package-UbuntuBase",
            "name": upstream_lock["base_os"]["iso_name"],
            "versionInfo": upstream_lock["base_os"]["release"],
            "downloadLocation": f"https://releases.ubuntu.com/{upstream_lock['base_os']['release']}/{upstream_lock['base_os']['iso_name']}",
            "filesAnalyzed": False,
            "licenseConcluded": "NOASSERTION",
            "licenseDeclared": "NOASSERTION",
            "checksums": [
                {"algorithm": "SHA256", "checksumValue": upstream_lock["base_os"]["iso_sha256"]}
            ],
        },
    ]
    relationships: list[dict[str, str]] = [
        {
            "spdxElementId": "SPDXRef-DOCUMENT",
            "relationshipType": "DESCRIBES",
            "relatedSpdxElement": "SPDXRef-Package-NaviOS",
        },
        {
            "spdxElementId": "SPDXRef-Package-NaviOS",
            "relationshipType": "DEPENDS_ON",
            "relatedSpdxElement": "SPDXRef-Package-T3OS",
        },
        {
            "spdxElementId": "SPDXRef-Package-NaviOS",
            "relationshipType": "DEPENDS_ON",
            "relatedSpdxElement": "SPDXRef-Package-UbuntuBase",
        },
    ]
    for idx, pkg in enumerate(package_manifest["packages"], start=1):
        spdx_id = f"SPDXRef-UbuntuPkg-{idx}"
        packages.append(
            {
                "SPDXID": spdx_id,
                "name": pkg,
                "versionInfo": "ubuntu-26.04-pinned",
                "downloadLocation": "https://archive.ubuntu.com/ubuntu",
                "filesAnalyzed": False,
                "licenseConcluded": "NOASSERTION",
                "licenseDeclared": "NOASSERTION",
            }
        )
        relationships.append(
            {
                "spdxElementId": "SPDXRef-Package-NaviOS",
                "relationshipType": "CONTAINS",
                "relatedSpdxElement": spdx_id,
            }
        )
    for idx, binary in enumerate(package_manifest.get("pinned_binaries", []), start=1):
        spdx_id = f"SPDXRef-PinnedBin-{idx}"
        packages.append(
            {
                "SPDXID": spdx_id,
                "name": binary["name"],
                "versionInfo": binary["version"],
                "downloadLocation": binary["url"],
                "filesAnalyzed": False,
                "licenseConcluded": "NOASSERTION",
                "licenseDeclared": "NOASSERTION",
                "checksums": [{"algorithm": "SHA256", "checksumValue": binary["sha256"]}],
            }
        )
        relationships.append(
            {
                "spdxElementId": "SPDXRef-Package-NaviOS",
                "relationshipType": "CONTAINS",
                "relatedSpdxElement": spdx_id,
            }
        )
    return {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"navi-os-{version}-{profile}",
        "documentNamespace": f"https://navi-station.invalid/spdx/navi-os/{version}/{profile}/{artifact_sha256[:16]}",
        "creationInfo": {
            "created": created,
            "creators": ["Tool: navi-os-build-0.1.0"],
            "licenseListVersion": "3.25",
        },
        "packages": packages,
        "relationships": relationships,
        "comment": f"Primary artifact: {artifact_name}",
    }


def write_sha256sums(output_dir: Path, filenames: list[str]) -> Path:
    lines = []
    for name in sorted(filenames):
        digest = sha256_file(output_dir / name)
        lines.append(f"{digest}  {name}")
    sums_path = output_dir / "SHA256SUMS"
    sums_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return sums_path


def verify_sha256sums(output_dir: Path) -> list[str]:
    sums_path = output_dir / "SHA256SUMS"
    if not sums_path.is_file():
        raise FileNotFoundError(sums_path)
    verified: list[str] = []
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        expected, name = line.split("  ", 1)
        target = output_dir / name
        if not target.is_file():
            raise FileNotFoundError(f"Missing checksummed artifact: {name}")
        actual = sha256_file(target)
        if actual != expected:
            raise ValueError(f"Checksum mismatch for {name}: expected {expected}, got {actual}")
        verified.append(name)
    return verified


def _find_openssl() -> str | None:
    for candidate in (
        shutil.which("openssl"),
        r"C:\Program Files\Git\usr\bin\openssl.exe",
        "/usr/bin/openssl",
    ):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def generate_signing_keypair(private_key: Path, public_key: Path) -> None:
    openssl = _find_openssl()
    if not openssl:
        raise RuntimeError("OpenSSL is required to generate signing keys")
    private_key.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [openssl, "genpkey", "-algorithm", "ED25519", "-out", str(private_key)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        [openssl, "pkey", "-in", str(private_key), "-pubout", "-out", str(public_key)],
        check=True,
        capture_output=True,
    )
    if os.name != "nt":
        private_key.chmod(0o600)


def sign_file(target: Path, private_key: Path, signature_out: Path) -> Path:
    openssl = _find_openssl()
    if not openssl:
        raise RuntimeError("OpenSSL is required to sign release artifacts")
    subprocess.run(
        [
            openssl,
            "pkeyutl",
            "-sign",
            "-inkey",
            str(private_key),
            "-rawin",
            "-in",
            str(target),
            "-out",
            str(signature_out),
        ],
        check=True,
        capture_output=True,
    )
    return signature_out


def verify_signature(target: Path, public_key: Path, signature: Path) -> bool:
    openssl = _find_openssl()
    if not openssl:
        raise RuntimeError("OpenSSL is required to verify release signatures")
    proc = subprocess.run(
        [
            openssl,
            "pkeyutl",
            "-verify",
            "-pubin",
            "-inkey",
            str(public_key),
            "-rawin",
            "-in",
            str(target),
            "-sigfile",
            str(signature),
        ],
        capture_output=True,
    )
    return proc.returncode == 0
