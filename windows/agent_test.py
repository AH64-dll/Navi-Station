"""Offline Windows agent and scoped MCP integration checks on disposable projects."""
import base64
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import time
import sys

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
exe = pkg / "navid.exe"


def rpc(op, ok=True, **params):
    result = subprocess.run([exe, "rpc", json.dumps(dict(op=op, params=params))], env=env,
                            capture_output=True, timeout=25)
    if result.returncode:
        raise RuntimeError(result.stderr[:200])
    reply = json.loads(result.stdout)
    assert ok is None or reply["ok"] == ok, (op, reply.get("error"))
    return reply.get("result")


def mcp(pid, other):
    def call(i, tool, **args):
        return dict(id=i, method="tools/call", params=dict(name=tool, arguments=args))
    requests = [
        dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18",
             capabilities={}, clientInfo=dict(name="navi-test", version="1"))),
        dict(method="notifications/initialized"), dict(id=2, method="tools/list"),
        call(3, "navi_progress"),
        call(4, "navi_track_task", task="Fixture scoped task", state="done", evidence="Test passed"),
        call(5, "navi_report_progress", percent=37, evidence="Scoped integration test"),
        call(6, "navi_track_task", task="Unwanted task", state="done", evidence="Test", project_id=other),
        call(7, "navi_progress", project=other),
        call(8, "navi_report_progress", percent=101, evidence="Invalid"),
        call(9, "navi_run_in_vm", language="cmd", script="dir"),
        call(10, "navi_run_in_vm", language="bash", script="uname -a")]
    data = "".join(json.dumps(dict(q, jsonrpc="2.0"))+"\n" for q in requests)
    out = subprocess.run([exe, "mcp", "--project-id", pid], input=data.encode(), capture_output=True,
                         env=dict(env, NAVI_PROJECT_ID=other), check=True, timeout=20)
    replies = {r["id"]:r for r in map(json.loads,out.stdout.splitlines())}
    assert set(replies) == set(range(1,11)), str(replies)[:300]
    assert {t["name"] for t in replies[2]["result"]["tools"]} == {
        "navi_progress", "navi_track_task", "navi_report_progress", "navi_run_in_vm", "navi_vm_result", "navi_os_run", "navi_os_output", "navi_os_computer"}
    for i in range(3,11):
        assert replies[i]["result"]["isError"] == (6 <= i <= 9), str(replies[i])[:300]
    # The job starts by itself, and only the same project can read it back.
    job = re.search(r"[0-9a-f]{32}", replies[10]["result"]["content"][0]["text"]).group()
    def result(project):
        lines = "".join(json.dumps(dict(q, jsonrpc="2.0"))+"\n" for q in
                        [requests[0], requests[1], call(2, "navi_vm_result", job=job)])
        raw = subprocess.run([exe, "mcp", "--project-id", project], input=lines.encode(), capture_output=True,
                             env=env, check=True, timeout=20).stdout
        return next(r for r in map(json.loads, raw.splitlines()) if r["id"] == 2)["result"]
    own, foreign = result(pid), result(other)
    for _ in range(60):
        if "Reason:" in own["content"][0]["text"]:
            break
        time.sleep(.5)
        own = result(pid)
    # No Navi OS disk is linked here, and the agent must learn why nothing ran.
    assert not own["isError"] and re.search("Did not start. Reason: .*(not linked|guest worker)", own["content"][0]["text"]), own
    assert foreign["isError"] and "uname" not in str(foreign), foreign
    db = sqlite3.connect(home/"data/station.sqlite3")
    try:
        assert db.execute("SELECT project_id,title FROM tasks").fetchall() == [(pid,"Fixture scoped task")]
        assert db.execute("SELECT DISTINCT project_id FROM signals").fetchall() == [(pid,)]
    finally:
        db.close()
    print("Scoped MCP read, task, report, invalid data and cross-project refusal passed",flush=True)


def launch_version(name, folder):
    sid = rpc("create", profile=name, cwd=str(folder))["id"]
    try:
        for _ in range(75):
            time.sleep(.12)
            raw = base64.b64decode(rpc("session_poll_output", id=sid, since=0)["data"])
            match = re.search(rb"\d+\.\d+\.\d+", re.sub(rb"\x1b\[[0-9;?]*[a-zA-Z]", b"", raw))
            if match:
                print(name, "ConPTY version", match.group().decode(),flush=True)
                return
        raise AssertionError((name, raw[:160]))
    finally:
        rpc("session_kill", id=sid, ok=None)


with tempfile.TemporaryDirectory(prefix="Navi agent ") as tmp:
    home = Path(tmp).resolve()
    env = dict(os.environ, NAVI_APP_DIR=str(pkg/"app"), NAVI_WINDOWS_HOME=str(home), NAVI_VM_ROOT=str(home/"vm"),
               NAVI_DATA_DIR=str(home/"data"), NAVI_RUNTIME_DIR=str(home/"runtime"),
               USERPROFILE=str(home), HOME=str(home), APPDATA=str(home/"Roaming"),
               LOCALAPPDATA=str(home/"Local"), XDG_CONFIG_HOME=str(home/"config"),
               CODEX_HOME=str(home/"codex"), CLAUDE_CONFIG_DIR=str(home/"claude"),
               OPENCODE_DISABLE_AUTOUPDATE="1", OPENCODE_DISABLE_MODELS_FETCH="1")
    for name in ["Roaming","Local","config","codex","claude"]:
        (home/name).mkdir()
    daemon = subprocess.Popen([exe,"serve"],env=env,cwd=home,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(100):
            if (home/"runtime/station.sock").exists():
                break
            time.sleep(.1)
        folder = home / "Project A"
        folder.mkdir()
        second = home / "Project B"
        second.mkdir()
        rpc("create",ok=False,profile="terminal",cwd=str(folder))
        pid = rpc("project_add",name="Project A",path=str(folder))["project"]["id"]
        other = rpc("project_add",name="Project B",path=str(second))["project"]["id"]
        mcp(pid, other)
        harnesses = rpc("harness_list")["harnesses"]
        print("Discovery",[(r["name"],r["found"],r["version"]) for r in harnesses],flush=True)
        settings = rpc("status",sections=["settings"])["settings"]
        for profile in settings["profiles"]:
            profile.update(args=["--version"], link=False)
        settings["profiles"].append(dict(id="custompy", name="Local Python", harness="shell",
                                         executable=sys.executable, args=["--version"], link=False))
        if any(r["name"]=="agy" and r["found"] for r in harnesses):
            settings["profiles"].append(dict(id="agy", name="Antigravity", harness="agy",
                                              executable="agy", args=["--version"], link=False))
        rpc("settings",**settings)
        launch_version("custompy",folder)
        for r in harnesses:
            if r["name"] in ("claude","codex","opencode","pi","agy"):
                if r["found"]:
                    launch_version(r["name"],folder)
                else:
                    rpc("create",ok=False,profile=r["name"],cwd=str(folder))
        if any(r["name"]=="codex" and r["found"] for r in harnesses):
            codex = next(p for p in settings["profiles"] if p["id"]=="codex")
            codex.update(link=True,args=["mcp","get","navi","--json"])
            rpc("settings",**settings)
            sid = rpc("create",profile="codex",cwd=str(folder))["id"]
            try:
                for _ in range(55):
                    time.sleep(.14)
                    raw = base64.b64decode(rpc("session_poll_output",id=sid,since=0)["data"])
                    if pid.encode() in raw and b"--project-id" in raw and b"NAVI_RUNTIME_DIR" in raw:
                        break
                else:
                    raise AssertionError(("Missing project registration",raw[:280]))
                assert other.encode() not in raw
                print("Codex CLI read its launch-specific MCP configuration for the selected project")
            finally:
                rpc("session_kill",id=sid,ok=None)
    finally:
        try:
            rpc("station_exit",confirm=True)
            daemon.wait(12)
        finally:
            if daemon.poll() is None:
                daemon.kill()
                daemon.wait()
