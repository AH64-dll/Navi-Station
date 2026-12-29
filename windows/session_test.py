"""Exercise the Windows terminal through independent disposable RPC clients."""
import base64
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

repo = Path(__file__).resolve().parents[1]
package = os.environ.get("NAVI_TEST_PACKAGE")
target = Path(os.environ.get("CARGO_TARGET_DIR", repo / "target"))
exe = (Path(package) if package else target / "debug") / "navid.exe"
app = Path(package) / "app" if package else repo / "apps/navi"


def rpc(op, **params):
    request = json.dumps(dict(op=op, params=params))
    out = subprocess.run([exe, "rpc", request], env=env, capture_output=True, timeout=10)
    if out.returncode:
        raise RuntimeError(out.stderr.decode(errors="replace")[:250])
    reply = json.loads(out.stdout)
    if not reply.get("ok"):
        raise ValueError(str(reply)[:300])
    return reply.get("result", reply.get("data", reply))


def send(line):
    payload = base64.b64encode((line + "\r").encode()).decode()
    rpc("session_raw_input", id=sid, b64=payload)


def wait_output(offset, marker, timeout=12):
    output = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        update = rpc("session_poll_output", id=sid, since=offset)
        assert update["alive"]
        chunk = base64.b64decode(update["data"])
        assert len(chunk) <= 512 * 1024
        assert update["offset"] >= offset + len(chunk)
        offset = update["offset"]
        output.extend(chunk)
        if marker.encode() in output:
            return offset
        time.sleep(.12)
    raise TimeoutError((marker, bytes(output[-240:])))


with tempfile.TemporaryDirectory() as td:
    home = Path(td).resolve()
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_WINDOWS_HOME=str(home), NAVI_APP_DIR=str(app))
    # Some launchers start programs with Ctrl+C disabled. Terminals must still accept it.
    assert ct.windll.kernel32.SetConsoleCtrlHandler(None, 1)
    proc = subprocess.Popen([exe, "serve"], env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    sid = None
    try:
        for _ in range(80):
            if proc.poll() is not None:
                raise RuntimeError("daemon exited")
            if (home / "runtime/station.sock").exists():
                break
            time.sleep(.1)
        assert rpc("ping")["pid"] == proc.pid
        project = home / "Navi café 東京"
        project.mkdir()
        sid = rpc("create", profile="terminal", cwd=str(project), allow_unregistered=True)["id"]
        rpc("session_resize", id=sid, cols=96, rows=26)
        send("Write-Output (617*11)")
        cursor = wait_output(0, "6787")
        send("$answer = Read-Host ('Enter-' + (31*17))")
        cursor = wait_output(cursor, "Enter-527")
        send("café-東京")
        send("Write-Output ('reply-' + $answer)")
        cursor = wait_output(cursor, "reply-café-東京")
        send("Write-Output (709*17); Start-Sleep -Seconds 45")
        cursor = wait_output(cursor, "12053")
        rpc("session_interrupt", id=sid)
        time.sleep(.4)
        send("Write-Output (377*73)")
        cursor = wait_output(cursor, "27521")
        print("Resize, interactive UTF-8 input, output offsets and interrupt passed", flush=True)
        rpc("session_resize", id=sid, cols=120, rows=30)
        send("1..7000 | ForEach-Object { 'x' * 84 }; Write-Output (551*53)")
        end = wait_output(cursor, "29203", 60)
        assert end - cursor > 512 * 1024
        replay = rpc("session_poll_output", id=sid, since=0)
        tail = base64.b64decode(replay["data"])
        assert len(tail) == 512 * 1024 and b"29203" in tail
        assert rpc("ping")["pid"] == proc.pid
        print("Bounded 512 KiB output replay and RPC client reconnect passed")
        send("powershell.exe -NoProfile -Command "
             "'Set-Content -Encoding ascii -Path child.pid -Value $PID; Start-Sleep -Seconds 30'")
        marker = project / "child.pid"
        for _ in range(100):
            if marker.exists() and marker.stat().st_size:
                break
            time.sleep(.1)
        else:
            raise TimeoutError("Child did not write to the selected project")
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wt.HANDLE
        child = wt.HANDLE(kernel.OpenProcess(0x100000, False, int(marker.read_text())))
        assert child
        try:
            assert kernel.WaitForSingleObject(child, 0) == 258
            rpc("session_kill", id=sid)
            sid = None
            assert kernel.WaitForSingleObject(child, 8000) == 0
        finally:
            kernel.CloseHandle(child)
        print("Session termination closed the live child process")
    finally:
        try:
            if proc.poll() is None:
                if sid:
                    rpc("session_kill", id=sid)
                rpc("station_exit", confirm=True)
                proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
