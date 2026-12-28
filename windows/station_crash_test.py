"""Kill the Windows Station daemon and check that data and sessions recover honestly."""
from contextlib import closing
import ctypes as ct
from ctypes import wintypes as wt
import base64
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time

import migrate

package = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
exe = package / "navid.exe"
kernel = ct.WinDLL("kernel32", use_last_error=True)
kernel.OpenProcess.restype = wt.HANDLE

with tempfile.TemporaryDirectory(prefix="Navi crash ") as tmp:
    home = Path(tmp).resolve()
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_WINDOWS_HOME=str(home), NAVI_APP_DIR=str(package / "app"),
               NAVI_VM_ROOT=str(home / "vm"))
    procs = []

    def rpc(op, **params):
        out = subprocess.run([exe, "rpc", json.dumps(dict(op=op, params=params))],
                             env=env, capture_output=True, timeout=15)
        reply = json.loads(out.stdout or b"{}")
        if out.returncode or not reply.get("ok"):
            raise ValueError(f"{op}: {str(reply)[:200]} {out.stderr[:200]!r}")
        return reply["result"]

    def state(session):
        rows = {row["id"]: row["state"] for row in rpc("status")["sessions"]}
        return rows.get(session)

    def start():
        # Redirected output is deliberate. Terminals once inherited these handles and exited.
        proc = subprocess.Popen([exe, "serve"], env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(proc)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            assert proc.poll() is None, "Station exited during startup"
            try:
                if rpc("ping")["pid"] == proc.pid:
                    return proc
            except (ValueError, json.JSONDecodeError):
                pass
            time.sleep(.2)
        raise TimeoutError("Station did not answer after startup")

    child = None
    try:
        proc = start()
        folder = home / "Project café"
        folder.mkdir()
        project = rpc("project_add", name="Example", path=str(folder))["project"]["id"]
        sid = rpc("create", profile="terminal", cwd=str(folder))["id"]
        line = base64.b64encode(b"Set-Content -Encoding ascii -Path shell.pid -Value $PID\r").decode()
        rpc("session_raw_input", id=sid, b64=line)
        marker = folder / "shell.pid"
        for _ in range(150):
            if marker.exists() and marker.stat().st_size:
                break
            time.sleep(.1)
        else:
            raise TimeoutError("Terminal did not start")
        child = wt.HANDLE(kernel.OpenProcess(0x100000, False, int(marker.read_text())))
        assert child and kernel.WaitForSingleObject(child, 0) == 258

        # Acknowledged edits must survive a kill issued straight after the reply.
        for number in range(12):
            rpc("task_add", project_id=project, title=f"Acknowledged {number}")
        assert state(sid) not in (None, "exited")
        proc.kill()
        proc.wait()
        assert kernel.WaitForSingleObject(child, 10000) == 0, "Terminal outlived a killed Station"

        proc = start()
        graph = json.dumps(rpc("graph_get", project_id=project))
        assert all(f"Acknowledged {number}" in graph for number in range(12))
        assert state(sid) == "exited", "Dead terminal reported as live"
        fresh = rpc("create", profile="terminal", cwd=str(folder))["id"]
        assert fresh != sid
        rpc("session_kill", id=fresh)
        rpc("station_exit", confirm=True)
        assert proc.wait(15) == 0
        # A leftover endpoint delays the next launch by two seconds.
        assert not (home / "runtime/station.sock").exists()
        with closing(sqlite3.connect(home / "data/station.sqlite3")) as db:
            migrate.verify(db)
            assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 12
        print("Passed daemon kill, acknowledged edits, terminal cleanup, session state and restart")
    finally:
        if child:
            kernel.CloseHandle(child)
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
