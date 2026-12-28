"""Race two Mini slots for one task and deliver its receipt after Station restarts."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager


pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
exe = pkg / "navid.exe"


def call(*args, data=""):
    return json.loads(subprocess.check_output(
        [exe, *args], env=env, input=data.encode(), timeout=30
    ))


def rpc(op, **params):
    reply = call("rpc", json.dumps(dict(op=op, params=params)))
    assert reply["ok"], reply.get("error")
    return reply["result"]


def rejected(*args):
    result = subprocess.run([exe, "vm", *args], env=env, capture_output=True, timeout=15)
    assert result.returncode != 0, args
    return result.stderr


@contextmanager
def station():
    proc = subprocess.Popen([exe, "serve"], env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(100):
            assert proc.poll() is None
            if (home / "runtime/station.sock").exists():
                break
            time.sleep(.1)
        else:
            raise TimeoutError("No Station endpoint")
        yield
        rpc("station_exit", confirm=True)
        proc.wait(10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp).resolve()
    root = home / "vm"
    root.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_VM_ROOT=str(root), NAVI_WINDOWS_HOME=str(home), NAVI_APP_DIR=str(pkg / "app"))
    project = home / "sample"
    project.mkdir()
    with station():
        pid = rpc("project_add", name="Sample", path=str(project))["project"]["id"]
        tid = call("vm", "enqueue", "--kind", "python", "--project-id", pid,
                   data="print(7*6)")["id"]

    attempts = []
    try:
        for slot in ("1", "2"):
            attempts.append(subprocess.Popen(
                [exe, "vm", "batch", "--confirm", "--slot", slot, "--task", tid],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            ))
        outputs = [p.communicate(timeout=180) for p in attempts]
    finally:
        for p in attempts:
            if p.poll() is None:
                p.kill()
                p.wait()
    winners = [json.loads(out) for proc, (out, _) in zip(attempts, outputs) if proc.returncode == 0]
    assert len(winners) == 1, [err[-300:] for _, err in outputs]
    receipt = winners[0]["receipts"][0]
    assert receipt["id"] == tid and receipt["state"] == "completed"
    assert receipt["station"]["pending"]
    assert json.loads(Path(receipt["artifact"]).read_bytes())["output"].strip() == "42"
    assert call("vm", "sync-pending")["pending_in_batch"] == [tid]
    with station():
        delivered = call("vm", "sync-pending")["delivered"]
        assert [r["task_id"] for r in delivered] == ["tsk-vm-" + tid]
        assert not call("vm", "sync-pending")["delivered"]
        assert call("vm", "sync", "--task", tid)["task_id"] == "tsk-vm-" + tid
    with station():
        assert call("vm", "sync-pending") == {"delivered": [], "pending_in_batch": []}
        assert call("vm", "queue", "--task", tid)["state"] == "completed"
    print("Single claim, offline completion, restart delivery and durable acknowledgement passed")

    with station():
        tid = call("vm", "enqueue", "--kind", "python", "--project-id", pid,
                   data="import time; time.sleep(30)")["id"]
        command = ["dispatch", "--slot", "1", "--confirm", "--task", tid]
        marker = root / "mini-1.active"
        controller = subprocess.Popen(
            [sys.executable, "-I", "-B", pkg / "t3/windows_queue.py", *command],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE
        )
        try:
            for _ in range(150):
                assert controller.poll() is None
                if marker.is_file() and marker.stat().st_size == 32:
                    break
                time.sleep(.1)
            generation = marker.read_text()
            recovery = ["queue", "--task", tid, "--recover-generation", generation]
            assert b"Controller busy" in rejected(*recovery, "--confirm")
            assert call("vm", "queue", "--task", tid)["state"] == "claimed"
            assert controller.poll() is None
        finally:
            controller.kill()
            controller.communicate(timeout=15)
        rejected(*recovery)
        rejected(*recovery[:-1], "0" * 32, "--confirm")
        assert call("vm", "queue", "--task", tid)["state"] == "claimed"
        receipt = call("vm", *recovery, "--confirm")
        assert receipt["state"] == "review" and receipt["generation"] == generation
        assert receipt["station"]["task_id"] == "tsk-vm-" + tid
        assert not marker.exists()
        assert call("vm", "queue", "--task", tid)["goal"] is None
        rejected(*recovery, "--confirm")
        rejected(*command)
        print("Live recovery refusal, controller interruption, generation check and no replay passed")
