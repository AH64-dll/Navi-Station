"""Close and relaunch WebView2 while a single Station-owned PowerShell stays alive."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
exe = pkg / "navid.exe"


def rpc(op, **params):
    request = json.dumps({"op": op, "params": params})
    reply = json.loads(subprocess.check_output([exe, "rpc", request], env=env, timeout=12))
    assert reply["ok"], reply.get("error")
    return reply["result"]


with tempfile.TemporaryDirectory(prefix="Navi reconnect ") as tmp:
    home = Path(tmp).resolve()
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_WINDOWS_HOME=str(home), NAVI_APP_DIR=str(pkg / "app"),
               NAVI_VM_ROOT=str(home / "vm"), NAVI_HOST_TEST="1")
    proc = subprocess.Popen([exe, "serve"], cwd=pkg, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(80):
            if (home / "runtime/station.sock").exists():
                break
            time.sleep(.1)
        session = rpc("create", profile="terminal", cwd=str(home), allow_unregistered=True)["id"]
        for launch, command in enumerate((
            "$naviCheck=67320; Write-Output ($naviCheck+1)",
            "Write-Output ($naviCheck+13109)",
        )):
            rpc("session_raw_input", id=session, data=command + "\r")
            ui = subprocess.run([pkg / "Navi.exe"], cwd=pkg, timeout=42,
                env=dict(env, NAVI_TEST_RECONNECT=session, NAVI_TEST_SECOND=str(launch)))
            if ui.returncode:
                raise RuntimeError((home / "host-error.log").read_text()[-500:])
            marker = ("67321", "80429")[launch]
            assert (home / "reconnected.txt").read_text() == f"{session} {marker}"
            assert rpc("ping")["pid"] == proc.pid
            assert rpc("session_poll_output", id=session, since=0)["alive"]
            print("WebView2 rendered terminal output on launch", launch + 1, flush=True)
        rpc("session_kill", id=session)
    finally:
        try:
            rpc("station_exit", confirm=True)
            proc.wait(10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            # WebView2 subprocesses may briefly retain the disposable browser profile.
            time.sleep(1)
