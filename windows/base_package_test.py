"""Check a fresh Windows package built without optional guest media."""
import json
import os
from pathlib import Path
import subprocess
import tempfile


package = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
assert not (package / "t3/navi-vm-linux").exists()
with tempfile.TemporaryDirectory(prefix="Navi base ") as tmp:
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_WINDOWS_HOME=tmp, NAVI_VM_ROOT=tmp, USERPROFILE=tmp, LOCALAPPDATA=tmp)

    def vm(*args, data=b"", fail=False):
        proc = subprocess.run(
            [package / "navid.exe", "vm", *args], input=data, capture_output=True,
            cwd=package, env=env, timeout=20,
        )
        if fail:
            assert proc.returncode and b"Missing optional T3 guest worker" in proc.stderr
            return
        assert proc.returncode == 0, proc.stderr[:400]
        return json.loads(proc.stdout)

    assert not vm("doctor")["t3"]["fixture"]
    for kind, prompt in (("text", b"Hello"), ("python", b"print(42)"), ("fixture", b"")):
        task = vm("enqueue", "--kind", kind, data=prompt)["id"]
        assert vm("dashboard")["queue"][0]["id"] == task
        if kind == "fixture":
            vm("dispatch", "--task", task, "--confirm", fail=True)
            assert vm("queue", "--task", task)["state"] == "queued"
        assert vm("cancel", "--task", task, "--confirm")["state"] == "cancelled"
    print("Media-free queue, dashboard, cancellation and T3 admission passed")
