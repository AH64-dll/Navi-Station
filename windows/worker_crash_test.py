"""Stop a private queue process only after its actual runtime is live."""
import argparse
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
sys.path.insert(0, str(pkg / "t3"))
import t3_browser

kernel = ct.WinDLL("kernel32", use_last_error=True)
kernel.OpenProcess.restype = wt.HANDLE


def workers(parent, gpu):
    # Restrict observation to descendants of the disposable controller.
    script = """
    $all = Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId,Name,CommandLine
    $ids = @(%d)
    foreach ($i in 1..4) {
        $ids += @($all | Where-Object { $_.ParentProcessId -in $ids } |
                  Select-Object -ExpandProperty ProcessId)
    }
    $all | Where-Object { $_.ProcessId -in $ids -and (%s) } |
        Select-Object -ExpandProperty ProcessId
    """ % (parent, "$_.Name -eq 'llama-completion.exe' -and $_.CommandLine -match '--offline'"
           if gpu else "$_.Name -eq 'qemu-system-x86_64.exe' -or $_.Name -eq 'navi-vm.exe'")
    return subprocess.check_output(["powershell.exe", "-NoProfile", "-Command", script],
                                   timeout=10).split()


def vm(*args, data=b""):
    return json.loads(subprocess.check_output([pkg / "navid.exe", "vm", *args],
                                              env=env, input=data, timeout=20))


parser = argparse.ArgumentParser()
parser.add_argument("--model", type=Path, help="Use a trusted GPU model instead of T3")
model = parser.parse_args().model
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp).resolve()
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_VM_ROOT=str(root), NAVI_WINDOWS_HOME=str(root))
    if os.environ.get("NAVI_OS_BASE"):
        env["NAVI_OS_BASE"] = os.environ["NAVI_OS_BASE"]
    if model:
        task = vm("enqueue", "--kind", "text", data=b"List the integers from 1 through 200")["id"]
        options = ["--model", model]
    else:
        if not env.get("NAVI_OS_BASE") and t3_browser.layer.is_file():
            shutil.copyfile(t3_browser.layer, root / t3_browser.layer.name)
        task = vm("enqueue", "--kind", "fixture")["id"]
        options = ["--diagnostic"]
    controller = subprocess.Popen(
        [sys.executable, "-I", "-B", pkg / "t3/windows_queue.py",
         "dispatch", "--confirm", "--task", task, *options], env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    handles = []
    try:
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                assert controller.poll() is None, "Controller exited before observation"
                if not model:
                    active = root / "active.json"
                    if not active.exists() or json.loads(active.read_bytes())["state"] != "running":
                        time.sleep(.1)
                        continue
                ids = workers(controller.pid, model)
                if len(ids) == (1 if model else 2):
                    break
            else:
                raise TimeoutError("No live runtime")
            for pid in ids:
                handle = wt.HANDLE(kernel.OpenProcess(0x100000, False, int(pid)))
                assert handle and kernel.WaitForSingleObject(handle, 0) == 258
                handles.append(handle)
            assert controller.poll() is None
        finally:
            controller.kill()
            controller.wait(10)
        for handle in handles:
            assert kernel.WaitForSingleObject(handle, 10000) == 0, "Orphaned worker"
    finally:
        for handle in handles:
            kernel.CloseHandle(handle)
    row = vm("queue", "--task", task)
    assert row["state"] == "claimed"
    gen = row["generation"]
    if not model:
        session = next(root.glob(f"boot-{gen}-*/session"))
        secrets = [session / f for f in ("guest.iso", "host/key.pem", "guest/key.pem")]
        assert all(p.is_file() for p in secrets)
    assert vm("queue", "--task", task, "--recover-generation", gen, "--confirm")["state"] == "review"
    if not model:
        assert not any(p.exists() for p in secrets)
        assert (session.parent / "run.qcow2").is_file()
    print(row["kind"], "worker termination and review recovery passed")
