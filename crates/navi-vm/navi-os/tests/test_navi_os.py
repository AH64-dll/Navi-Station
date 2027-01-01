"""Comprehensive test suite for Navi OS 0.1.0 covering Phases 1 through 14."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

NAVI_OS = Path(__file__).resolve().parent.parent
NAVI_VM = NAVI_OS.parent
REPO_ROOT = NAVI_VM.parents[1]

for p in (
    NAVI_OS / "build",
    NAVI_OS / "drivers",
    NAVI_OS / "profiles",
    NAVI_OS / "agents",
    NAVI_OS / "desktop",
    NAVI_OS / "security",
    NAVI_OS / "networking",
    NAVI_OS / "updates",
    NAVI_OS / "migrations",
    NAVI_OS / "recovery",
    NAVI_OS / "maintenance",
    NAVI_VM / "python",
):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import ab_manager
import build_image
import config as desktop_config
import gpu_service
import hardware
import migrator
import navi_os_settings
import policy as net_policy
import recovery
import sanitize
import sbom
import scheduler as maint_scheduler
import upstream_sync
import updater

# Import same-named modules cleanly without sys.path collisions
import importlib.util


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


drv_graphics = _load("navi_os_drivers_graphics", NAVI_OS / "drivers" / "graphics.py")
profiles_mod = _load("navi_os_profiles_manager", NAVI_OS / "profiles" / "manager.py")
security_mod = _load("navi_os_security_policy", NAVI_OS / "security" / "policy.py")
agents_mod = _load("navi_os_agents_manager", NAVI_OS / "agents" / "manager.py")


class Phase1And2Tests(unittest.TestCase):
    def test_upstream_t3os_v008_pinned_and_verified(self):
        lock = json.loads((NAVI_OS / "upstream.lock").read_text(encoding="utf-8"))
        self.assertEqual(lock["navi_os_version"], "0.1.0")
        self.assertEqual(lock["upstream_t3os"]["tag"], "v0.0.8")
        self.assertEqual(lock["upstream_t3os"]["commit"], "d40d76f0d684dceb67251a382da00bfffab57d78")
        self.assertEqual(lock["upstream_t3os"]["git_tree"], "87d7134f41cdeb4455163f96a7bb384e512c36e9")
        res = build_image.verify_upstream_tree(REPO_ROOT, lock)
        self.assertTrue(res["verified"])

    def test_reproducible_build_sbom_checksums_and_signing(self):
        rep = build_image.verify_reproducibility("worker")
        self.assertTrue(rep["reproducible"])
        self.assertGreater(rep["staged_file_count"], 100)

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "dist"
            keys = Path(td) / "keys"
            priv, pub = keys / "release.key", keys / "release.pub"
            sbom.generate_signing_keypair(priv, pub)
            res = build_image.build(out, profile="browser", sign_key=priv)
            self.assertEqual(set(sbom.verify_sha256sums(out)), {
                "navi-os-0.1.0-browser.tar.gz",
                "package-manifest.json",
                "sbom.spdx.json",
                "build-metadata.json",
            })
            self.assertTrue(sbom.verify_signature(Path(res["checksums"]), pub, Path(res["signature"])))
            # Tampering must break signature verification
            sums = Path(res["checksums"])
            sums.write_text(sums.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
            self.assertFalse(sbom.verify_signature(sums, pub, Path(res["signature"])))

    def test_sanitizer_blocks_secrets_machine_id_and_acer_ids(self):
        with tempfile.TemporaryDirectory() as td:
            stage = Path(td)
            (stage / "etc").mkdir()
            (stage / "etc" / "machine-id").write_text("0123456789abcdef0123456789abcdef", encoding="utf-8")
            (stage / "etc" / "leak.txt").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n", encoding="utf-8")
            (stage / "etc" / "acer-ref.txt").write_text("75db7357-70c6-4ec6-808e-f36f4bb69f96", encoding="utf-8")
            violations = sanitize.scan_stage(stage)
            rules = {v["rule"] for v in violations}
            self.assertIn("populated_machine_id", rules)
            self.assertIn("private_key", rules)
            self.assertIn("acer_fsuuid", rules)
            with self.assertRaises(ValueError):
                sanitize.assert_clean_stage(stage)


class Phase3And6Tests(unittest.TestCase):
    def test_canonical_guest_single_source_of_truth_and_vm_overrides(self):
        manifest = json.loads((NAVI_OS / "services" / "manifest.json").read_text(encoding="utf-8"))
        for entry in manifest["guest_files"]:
            src = (NAVI_OS / entry["source"]).resolve()
            self.assertTrue(src.is_file(), f"Missing canonical guest file: {src}")
        # Verify ACPI power-key override replaces upstream HandlePowerKey=ignore
        logind = (NAVI_OS / "overrides/etc/systemd/logind.conf.d/95-navi-os.conf").read_text(encoding="utf-8")
        self.assertIn("HandlePowerKey=poweroff", logind)
        # Verify watchdog override disables hardware watchdog loop
        sysconf = (NAVI_OS / "overrides/etc/systemd/system.conf.d/95-navi-os.conf").read_text(encoding="utf-8")
        self.assertIn("RuntimeWatchdogSec=0", sysconf)
        # Verify interactive console worker guard exists
        worker_unit = (NAVI_VM / "guest/navi-worker.service").read_text(encoding="utf-8")
        self.assertIn("ConditionPathExists=/run/navi-guest/navi-vm", worker_unit)


class Phase4And5Tests(unittest.TestCase):
    def test_dynamic_resources_above_8gib_and_device_negotiation(self):
        hw = hardware.HostHardware(
            os_name="Windows",
            arch="AMD64",
            logical_cpus=12,
            effective_cpus=12,
            total_ram_mib=24576,
            available_ram_mib=18432,
            commit_available_mib=20480,
            accelerator="whpx",
            whpx_available=True,
            kvm_available=False,
            vsock_available=False,
            cpu_hotplug_supported=False,
            memory_hotplug_supported=False,
            balloon_reclaim_verified=False,
            isa_hints=["sse2", "avx2"],
        )
        plan = hardware.plan_dynamic_resources(hw, dynamic=True, max_gib=0)
        self.assertEqual(plan["cpus"], 12)
        self.assertTrue(plan["above_8gib_enabled"])
        self.assertGreater(plan["ceiling_ram_mib"], 8192)
        self.assertEqual(plan["ceiling_ram_mib"], 13824)

        manual_12g = hardware.plan_dynamic_resources(hw, dynamic=False, max_gib=12, max_cpus=6)
        self.assertEqual(manual_12g["cpus"], 6)
        self.assertEqual(manual_12g["ceiling_ram_mib"], 12288)
        self.assertTrue(manual_12g["above_8gib_enabled"])

        # Storage bus safely falls back to IDE unless VirtIO initramfs boot is verified
        unverified = hardware.negotiate_devices(storage_bus="virtio-scsi", virtio_boot_verified=False)
        self.assertEqual(unverified["effective_storage_bus"], "ide")
        verified = hardware.negotiate_devices(storage_bus="virtio-scsi", virtio_boot_verified=True)
        self.assertEqual(verified["effective_storage_bus"], "virtio-scsi")
        self.assertIn("discard=unmap", verified["drive_extra_opts"])

    def test_graphics_modes_and_host_gpu_compute_authorization(self):
        for mode in ("auto", "integrated", "dedicated", "software", "headless"):
            resolved = drv_graphics.resolve_mode(mode)
            self.assertEqual(resolved["mode"], mode)
        amd_report = "DRM ['virtio-pci'] ['renderD128']\nrenderer b'virgl (ANGLE (AMD, AMD Radeon(TM) Graphics Direct3D11))'\npixel [0, 255, 0, 255]"
        parsed = drv_graphics.parse_renderer_report(amd_report, requested_mode="integrated")
        self.assertTrue(parsed["offscreen_gles_verified"])
        self.assertEqual(parsed["detected_vendor"], "AMD")
        self.assertFalse(parsed["guest_cuda_verified"])
        self.assertFalse(parsed["pci_passthrough_verified"])

        sw_report = "renderer b'llvmpipe (LLVM 19.1.0, 256 bits)'\npixel [0, 255, 0, 255]"
        sw_parsed = drv_graphics.parse_renderer_report(sw_report, requested_mode="software")
        self.assertTrue(sw_parsed["offscreen_gles_verified"])
        self.assertTrue(sw_parsed["software_active"])

        with tempfile.TemporaryDirectory() as td:
            svc = gpu_service.HostGpuComputeService(Path(td))
            gen = "a" * 32
            gid, tok = svc.issue_grant(generation=gen, allowed_models=["qwen.gguf"], max_vram_mib=4096, gpu_preference="NVIDIA")
            ok = svc.authorize_request(grant_id=gid, token=tok, generation=gen, model_name="qwen.gguf", estimated_vram_mib=2048, prompt_bytes=120)
            self.assertTrue(ok["authorized"])
            with self.assertRaises(PermissionError):
                svc.authorize_request(grant_id=gid, token="wrong", generation=gen, model_name="qwen.gguf", estimated_vram_mib=2048, prompt_bytes=120)
            svc.revoke_grant(gid)
            with self.assertRaises(PermissionError):
                svc.authorize_request(grant_id=gid, token=tok, generation=gen, model_name="qwen.gguf", estimated_vram_mib=2048, prompt_bytes=120)


class Phase7To10Tests(unittest.TestCase):
    def test_all_7_operating_profiles_and_isolation_guards(self):
        data = profiles_mod.load_profiles()
        self.assertEqual(len(data["profiles"]), 7)
        worker = profiles_mod.resolve_launch_plan("worker")
        self.assertTrue(worker["headless_zero_desktop_overhead"])
        self.assertEqual(worker["network_policy"], "isolated")
        self.assertTrue(worker["worker_credentials_enabled"])

        desktop = profiles_mod.resolve_launch_plan("desktop")
        self.assertTrue(desktop["desktop_active"])
        self.assertFalse(desktop["worker_credentials_enabled"])

        with self.assertRaises(PermissionError):
            profiles_mod.resolve_launch_plan("sandbox", requested_network="internet")
        with self.assertRaises(PermissionError):
            profiles_mod.resolve_launch_plan("sandbox", requested_persistence="persistent")

    def test_agent_lifecycle_concurrency_and_recovery(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "proj-a"
            proj.mkdir()
            store = agents_mod.AgentExecutionStore(root / "state")
            store.configure_agent("codex", max_concurrency=1, allowed_projects=["proj-a"], daily_token_budget=1000)
            e1 = store.start_execution(agent_id="codex", project_id="proj-a", workspace_path=proj, profile="worker")
            with self.assertRaises(RuntimeError):
                store.start_execution(agent_id="codex", project_id="proj-a", workspace_path=proj, profile="worker")
            with self.assertRaises(PermissionError):
                store.start_execution(agent_id="codex", project_id="proj-b", workspace_path=proj, profile="worker")
            recovered = store.recover_interrupted()
            self.assertEqual(recovered, [e1["id"]])
            self.assertEqual(store.get_execution(e1["id"])["state"], "interrupted")

    def test_desktop_permissions_and_headless_zero_overhead(self):
        headless = desktop_config.build_desktop_launch_config(profile="worker")
        self.assertTrue(headless["headless_zero_overhead"])
        self.assertFalse(headless["desktop_active"])
        desk = desktop_config.build_desktop_launch_config(profile="desktop", window_mode="fullscreen", resolution="1920x1080")
        self.assertTrue(desk["desktop_active"])
        self.assertFalse(desk["permissions"]["clipboard"])
        self.assertFalse(desk["permissions"]["file_transfer"])
        self.assertFalse(desk["permissions"]["microphone"])
        self.assertEqual(desk["permissions"]["shared_folders"], [])

    def test_security_redaction_scope_and_network_policies(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            allowed = root / "project"
            outside = root / "secret"
            allowed.mkdir()
            outside.mkdir()
            self.assertEqual(security_mod.check_project_scope(allowed / "a.txt", [allowed]), (allowed / "a.txt").resolve())
            with self.assertRaises(PermissionError):
                security_mod.check_project_scope(outside / "key.txt", [allowed])

            audit = security_mod.SecurityAuditLog(root / "audit.jsonl")
            entry = audit.record("exec", token="gho_1234567890abcdef1234", message="auth Bearer mysecretkey123 and sk-abcdefghijklmno")
            self.assertEqual(entry["token"], "[REDACTED]")
            self.assertNotIn("mysecretkey123", entry["message"])
            self.assertNotIn("sk-abcdefghijklmno", entry["message"])

            # Compromised overlay removal leaves read-only base untouched
            base = root / "base.qcow2"
            base.write_bytes(b"immutable-base-data")
            overlay = root / "tainted.qcow2"
            overlay.write_bytes(b"compromised-write")
            base_sha = sbom.sha256_file(base)
            rec = security_mod.verify_read_only_base_and_recovery(base, base_sha, overlay)
            self.assertTrue(rec["tainted_overlay_removed"])
            self.assertTrue(rec["base_sha256_verified"])

        # All 5 network policies
        self.assertEqual(net_policy.qemu_network_args(net_policy.NetworkGrant("isolated", "env")), ["-nic", "none"])
        self.assertEqual(
            net_policy.qemu_network_args(net_policy.NetworkGrant("maintenance", "env", offline_update_only=True)),
            ["-nic", "none"],
        )
        nft_iso = net_policy.render_nftables("isolated")
        self.assertIn("policy drop", nft_iso)
        with self.assertRaises(ValueError):
            net_policy.render_nftables("restricted", allowed_ips=["192.168.1.1"])


class Phase11To14Tests(unittest.TestCase):
    def _make_bundle(self, bundle_dir: Path, version: str, payload_bytes: bytes, *, expires_at: int, priv_key: Path):
        bundle_dir.mkdir(parents=True, exist_ok=True)
        payload = bundle_dir / f"navi-os-{version}.qcow2"
        payload.write_bytes(payload_bytes)
        manifest = {
            "version": version,
            "channel": "stable",
            "arch": "x86_64",
            "payload": payload.name,
            "sha256": sbom.sha256_file(payload),
            "expires_at": expires_at,
            "release_notes": f"Navi OS {version}",
        }
        mpath = bundle_dir / "release-manifest.json"
        mpath.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        sbom.sign_file(mpath, priv_key, bundle_dir / "release-manifest.json.sig")
        return bundle_dir

    def test_upstream_sync_ab_updates_quarantine_migrations_and_recovery(self):
        sync = upstream_sync.evaluate_candidate_release(
            "v0.0.9", "1" * 40, release_notes="Security fix for CVE-2026-9999"
        )
        self.assertEqual(sync["status"], "update_available")
        self.assertTrue(sync["security_relevant"])
        self.assertTrue(sync["eligible_for_candidate_build"])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            priv, pub = root / "k.key", root / "k.pub"
            sbom.generate_signing_keypair(priv, pub)
            ab = ab_manager.ABSystemManager(root / "sys", initial_version="0.1.0")
            # Seed persistent user project data
            proj_file = ab.data_dir / "projects" / "alpha" / "main.py"
            proj_file.parent.mkdir(parents=True)
            proj_file.write_text("print('keep me')\n", encoding="utf-8")
            now = int(time.time())

            # 1. Expired metadata rejected
            b_exp = self._make_bundle(root / "b_exp", "0.2.0", b"v020", expires_at=now - 10, priv_key=priv)
            with self.assertRaises(ValueError):
                ab.updates.verify_release_bundle(b_exp, public_key=pub, now=now)

            # 2. Corrupt payload rejected
            b_corrupt = self._make_bundle(root / "b_corrupt", "0.2.0", b"v020", expires_at=now + 3600, priv_key=priv)
            (b_corrupt / "navi-os-0.2.0.qcow2").write_bytes(b"corrupted!")
            with self.assertRaises(ValueError):
                ab.updates.verify_release_bundle(b_corrupt, public_key=pub, now=now)

            # 3. Failed health check rolls back & quarantines failed candidate
            b_bad_hc = self._make_bundle(root / "b_bad", "0.2.0", b"v020-bad", expires_at=now + 3600, priv_key=priv)
            res_bad = ab.apply_ab_update(b_bad_hc, health_check=lambda img, data: False, public_key=pub, now=now)
            self.assertTrue(res_bad["rolled_back"])
            self.assertEqual(res_bad["active_slot"], "a")
            with self.assertRaises(RuntimeError):
                ab.updates.verify_release_bundle(b_bad_hc, public_key=pub, now=now)

            # 4. Failed migration rolls back data atomically
            def _bad_up(d: Path):
                (d / "projects/alpha/main.py").write_text("corrupted", encoding="utf-8")
                raise OSError("simulated migration crash")

            bad_mig = migrator.MigrationRunner(
                ab.data_dir,
                [migrator.MigrationStep(1, 2, "fail-step", _bad_up, lambda d: None)],
            )
            b_mig = self._make_bundle(root / "b_mig", "0.2.1", b"v021", expires_at=now + 3600, priv_key=priv)
            res_mig = ab.apply_ab_update(
                b_mig,
                health_check=lambda img, data: True,
                public_key=pub,
                migration_runner=bad_mig,
                target_schema_version=2,
                now=now,
            )
            self.assertTrue(res_mig["rolled_back"])
            self.assertEqual(proj_file.read_text(encoding="utf-8"), "print('keep me')\n")

            # 5. Good A/B update activates slot B, retains slot A, preserves data, and supports rollback
            b_good = self._make_bundle(root / "b_good", "0.3.0", b"v030-good", expires_at=now + 3600, priv_key=priv)
            res_ok = ab.apply_ab_update(b_good, health_check=lambda img, data: True, public_key=pub, now=now)
            self.assertTrue(res_ok["activated"])
            self.assertEqual(res_ok["active_slot"], "b")
            self.assertEqual(proj_file.read_text(encoding="utf-8"), "print('keep me')\n")

            rb = ab.rollback_to_previous()
            self.assertEqual(rb["active_slot"], "a")

            # 6. Destructive recovery requires explicit authorization token
            with self.assertRaises(PermissionError):
                recovery.reinstall_preserving_data(ab, b_good / "navi-os-0.3.0.qcow2", version="0.3.0")
            reinst = recovery.reinstall_preserving_data(
                ab,
                b_good / "navi-os-0.3.0.qcow2",
                version="0.3.0",
                confirm_token="CONFIRM-DESTRUCTIVE:reinstall_preserving_data",
            )
            self.assertTrue(reinst["reinstalled"])
            self.assertEqual(proj_file.read_text(encoding="utf-8"), "print('keep me')\n")

            # 7. Export and import preserve persistent data cleanly
            exp = recovery.export_environment(ab.root, root / "export.tar.gz")
            self.assertTrue(exp["exported"])
            imp = recovery.import_environment(root / "export.tar.gz", root / "restored")
            self.assertTrue(imp["imported"])
            self.assertTrue((root / "restored/persistent-data/projects/alpha/main.py").is_file())

    def test_maintenance_scheduler_and_station_settings_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sched = maint_scheduler.MaintenanceScheduler(root / "maint")
            # Active assignment + battery + offline must defer disruptive and online tasks
            plan = sched.evaluate(
                maint_scheduler.HostConditions(active_assignments=1, on_battery=True, online=False),
                trigger="startup",
                now=1_000_000,
            )
            self.assertIn("guest_health", plan["run"])
            self.assertEqual(plan["skipped"]["release_checks"], "offline")
            self.assertEqual(plan["skipped"]["cache_snapshot_trim"], "active_assignments")

            pruned = sched.prune_snapshots_safely(
                [
                    {"id": "p1", "kind": "project", "created_at": 1},
                    {"id": "kg1", "kind": "known_good_recovery", "created_at": 2},
                    {"id": "s1", "kind": "auto", "created_at": 3},
                    {"id": "s2", "kind": "auto", "created_at": 4},
                    {"id": "s3", "kind": "auto", "created_at": 5},
                ],
                keep_count=1,
            )
            retained_ids = {s["id"] for s in pruned["retained"]}
            self.assertIn("p1", retained_ids)
            self.assertIn("kg1", retained_ids)
            self.assertEqual(len(pruned["deleted"]), 2)

            # Station settings persist across restart, validate bad input, and flag reboot-required fields
            cfg_root = root / "cfg"
            initial = navi_os_settings.load_os_settings(cfg_root)
            self.assertEqual(initial["security"]["network_policy"], "internet")
            self.assertFalse(initial["security"]["clipboard_enabled"])
            self.assertFalse(initial["security"]["telemetry_enabled"])
            self.assertEqual(initial["updates"]["channel"], "stable")

            updated = json.loads(json.dumps(initial))
            updated["navi_os"]["profile"] = "development"
            updated["virtual_machine"]["max_ram_gib"] = 12
            saved = navi_os_settings.save_os_settings(cfg_root, updated)
            self.assertTrue(saved["restart_required"])
            self.assertIn("navi_os.profile", saved["restart_required_fields"])
            self.assertIn("virtual_machine.max_ram_gib", saved["restart_required_fields"])
            # Reload from disk simulating Station restart
            reloaded = navi_os_settings.load_os_settings(cfg_root)
            self.assertEqual(reloaded["navi_os"]["profile"], "development")
            self.assertEqual(reloaded["virtual_machine"]["max_ram_gib"], 12)
            # Invalid input must be rejected without clobbering saved config
            bad = json.loads(json.dumps(reloaded))
            bad["security"]["network_policy"] = "invalid-net"
            with self.assertRaises(ValueError):
                navi_os_settings.save_os_settings(cfg_root, bad)
            self.assertEqual(navi_os_settings.load_os_settings(cfg_root)["security"]["network_policy"], "internet")


if __name__ == "__main__":
    unittest.main()
