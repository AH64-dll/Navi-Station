"""A Navi OS job that cannot start stays queued, and a claimed one keeps its reason."""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(os.environ["NAVI_TEST_PACKAGE"]).resolve() / "t3"))
with tempfile.TemporaryDirectory(prefix="Navi job ") as tmp:
    root = Path(tmp).resolve()
    os.environ["NAVI_VM_ROOT"] = str(root)
    import windows_queue as jobs
    t3 = jobs.t3
    disk = root / "navi-os-base.qcow2"
    disk.write_bytes(b"QFI\xfb" + (3).to_bytes(4, "big") + bytes(12) + (16).to_bytes(4, "big")
                     + (64 * 1024**3).to_bytes(8, "big") + bytes(64))
    options = SimpleNamespace(accel="whpx", diagnostic=False, probe_balloon=False, graphics=False)
    task = jobs.assignments.enqueue(root, "shell", "echo hi")["id"]
    # Packages built without the guest worker have no disk to check, so supply one.
    base = patch.object(t3, "check_base", return_value=disk)
    with base, patch.object(t3.tuning, "windows_memory", return_value=(1000, 1000)):
        try:
            t3.run_fixture(options, task)
            raise AssertionError("Started without memory")
        except RuntimeError as exc:
            assert "Close some apps" in str(exc)
    assert jobs.outcome(task)["state"] == "queued"
    # Memory that dips after the claim must not change the size that was admitted.
    seen = {}

    def boot(*args, **options):
        seen.update(options)
        raise RuntimeError("The guest did not answer")

    with base, patch.object(t3.tuning, "windows_memory", return_value=(12000, 12000)), patch.object(t3, "boot", boot):
        try:
            t3.run_fixture(options, task)
            raise AssertionError("Failure was hidden")
        except RuntimeError:
            pass
    assert seen["admitted"] and seen["kind"] == "shell" and seen["goal"] == "echo hi"
    result = jobs.outcome(task)
    assert result["state"] == "review" and result["error"] == "The guest did not answer", result
print("Jobs wait for memory, keep their admitted size and report why they failed")
