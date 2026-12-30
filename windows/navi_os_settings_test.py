"""Verify Navi OS 6-area Station settings CLI persistence, validation, effective state & restart detection."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

package = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
with tempfile.TemporaryDirectory(prefix="Navi os-settings ") as tmp:
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_WINDOWS_HOME=tmp, NAVI_VM_ROOT=tmp, USERPROFILE=tmp, LOCALAPPDATA=tmp)

    def vm(*args, data=b"", fail=False):
        proc = subprocess.run(
            [package / "navid.exe", "vm", *args],
            input=data,
            capture_output=True,
            cwd=package,
            env=env,
            timeout=20,
        )
        if fail:
            assert proc.returncode != 0, f"Expected failure for {args}"
            return proc.stderr.decode(errors="replace")
        assert proc.returncode == 0, proc.stderr.decode(errors="replace")[:500]
        return json.loads(proc.stdout)

    initial = vm("os-settings")
    assert initial["navi_os_version"] == "0.1.0"
    assert initial["upstream_t3os_version"] == "0.0.8"
    assert initial["platform"] == "windows"
    cfg = initial["settings"]
    assert cfg["navi_os"]["profile"] == "worker"
    assert cfg["security"]["network_policy"] == "isolated"
    assert cfg["security"]["clipboard_enabled"] is False
    assert cfg["security"]["telemetry_enabled"] is False
    assert cfg["updates"]["channel"] == "stable"
    assert cfg["recovery"]["auto_rollback"] is True

    # Modify settings across multiple areas and persist via stdin
    cfg["navi_os"]["profile"] = "development"
    cfg["virtual_machine"]["max_ram_gib"] = 12
    cfg["virtual_machine"]["power_policy"] = "performance"
    assert cfg["virtual_machine"]["storage_bus"] == "auto"
    # Options without an effect are reported, so the interface can leave them out.
    assert "updates.channel" in initial["not_applied"]
    assert not {"virtual_machine.storage_bus", "virtual_machine.power_policy", "virtual_machine.host_reserve_mib",
                "security.network_policy"} & set(initial["not_applied"])
    cfg["virtual_machine"]["storage_bus"] = "virtio-scsi"
    cfg["updates"]["channel"] = "beta"
    saved = vm("os-settings", "--config", "-", data=json.dumps(cfg).encode())
    assert saved["restart_required"] is True
    assert "navi_os.profile" in saved["restart_required_fields"]
    assert "virtual_machine.max_ram_gib" in saved["restart_required_fields"]
    assert "virtual_machine.storage_bus" in saved["restart_required_fields"]

    # Fresh invocation simulates Station restart and verifies persistence
    reloaded = vm("os-settings")
    assert reloaded["settings"]["navi_os"]["profile"] == "development"
    assert reloaded["settings"]["virtual_machine"]["max_ram_gib"] == 12
    assert reloaded["settings"]["virtual_machine"]["storage_bus"] == "virtio-scsi"
    assert reloaded["settings"]["updates"]["channel"] == "beta"

    # Verify t3_browser picks up persisted storage_bus and standalone navi-os-base.qcow2
    import sys
    sys.path.insert(0, str(package / "t3"))
    os.environ["NAVI_VM_ROOT"] = tmp
    import importlib
    import t3_browser
    importlib.reload(t3_browser)
    assert t3_browser.resolve_storage_bus() == "virtio-scsi"
    assert t3_browser.resolve_storage_bus("virtio-blk") == "virtio-blk"
    assert any("virtio-scsi-pci" in a for a in t3_browser.storage_device_args("virtio-scsi"))
    assert any("virtio-blk-pci" in a for a in t3_browser.storage_device_args("virtio-blk"))
    fake_base = Path(tmp) / "navi-os-base.qcow2"
    def disk(path, backing=0):
        path.write_bytes(b"QFI\xfb" + (3).to_bytes(4, "big") + backing.to_bytes(8, "big") + bytes(4)
                         + (16).to_bytes(4, "big") + (64 * 1024**3).to_bytes(8, "big") + bytes(64))
    disk(fake_base)
    assert t3_browser.check_base(False, console=True) == fake_base.resolve()
    assert t3_browser.is_acer_backed(fake_base) is False
    # Navi OS gets the faster disk by itself. The Acer system keeps the bus it booted with.
    choice = t3_browser.load_os_config
    t3_browser.load_os_config = lambda: {"virtual_machine": {"storage_bus": "auto"}}
    assert t3_browser.resolve_storage_bus(acer=False) == "virtio-scsi"
    assert t3_browser.resolve_storage_bus() == "ide"
    t3_browser.load_os_config = choice
    # A linked image can live anywhere, and any later change to it is refused.
    elsewhere = Path(tmp) / "Other café" / "navi-os.qcow2"
    elsewhere.parent.mkdir()
    disk(elsewhere)
    links = t3_browser.os_image
    links.link(Path(tmp), elsewhere)
    assert t3_browser.check_base(False, console=True) == elsewhere.resolve()
    elsewhere.write_bytes(elsewhere.read_bytes() + b"changed")
    assert "changed" in links.status(Path(tmp))["error"]
    disk(elsewhere, backing=512)
    try:
        links.link(Path(tmp), elsewhere)
        raise AssertionError("Linked a disk that depends on another one")
    except ValueError:
        pass
    links.unlink(Path(tmp))
    fake_base.unlink()

    # Invalid update must be rejected without modifying persisted state
    bad = json.loads(json.dumps(reloaded["settings"]))
    bad["security"]["network_policy"] = "not-a-policy"
    vm("os-settings", "--config", "-", data=json.dumps(bad).encode(), fail=True)
    after_bad = vm("os-settings")
    assert after_bad["settings"]["security"]["network_policy"] == "isolated"
    assert after_bad["settings"]["navi_os"]["profile"] == "development"

print("Navi OS 6-area Station settings CLI persistence, validation, and restart detection passed")
