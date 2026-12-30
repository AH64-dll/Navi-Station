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
    cfg["updates"]["channel"] = "beta"
    saved = vm("os-settings", "--config", "-", data=json.dumps(cfg).encode())
    assert saved["restart_required"] is True
    assert "navi_os.profile" in saved["restart_required_fields"]
    assert "virtual_machine.max_ram_gib" in saved["restart_required_fields"]

    # Fresh invocation simulates Station restart and verifies persistence
    reloaded = vm("os-settings")
    assert reloaded["settings"]["navi_os"]["profile"] == "development"
    assert reloaded["settings"]["virtual_machine"]["max_ram_gib"] == 12
    assert reloaded["settings"]["updates"]["channel"] == "beta"

    # Invalid update must be rejected without modifying persisted state
    bad = json.loads(json.dumps(reloaded["settings"]))
    bad["security"]["network_policy"] = "not-a-policy"
    vm("os-settings", "--config", "-", data=json.dumps(bad).encode(), fail=True)
    after_bad = vm("os-settings")
    assert after_bad["settings"]["security"]["network_policy"] == "isolated"
    assert after_bad["settings"]["navi_os"]["profile"] == "development"

print("Navi OS 6-area Station settings CLI persistence, validation, and restart detection passed")
