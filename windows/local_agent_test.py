"""Run a real local completion through an interactive Station profile in a scratch project."""
import base64
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing


def agent(model):
    exe = os.environ["NAVI_BIN"]
    project = os.environ["NAVI_PROJECT_ID"]
    prompt = "The capital of France is"
    if input(f"Run local completion for '{prompt}' and report result? [yes/no] ") != "yes":
        print("DECLINED", flush=True)
        return
    # Deliberately isolate the queue from the user's default VM profile.
    env = dict(os.environ, NAVI_VM_ROOT=str(Path.cwd() / "queue"))

    def vm(*args, data=b""):
        return json.loads(subprocess.check_output([exe, "vm", *args], input=data, env=env, timeout=185))

    task = vm("enqueue", "--kind", "text", "--project-id", project, data=prompt.encode())["id"]
    result = vm("dispatch", "--task", task, "--confirm", "--model", model)
    assert result["station"]["project_id"] == project
    assert result["station"]["task_id"] == "tsk-vm-" + task
    assert result["generation"] == vm("queue", "--task", task)["generation"]
    text = re.sub(r"\x1b\[[0-9;]*m", "", result["text"]).strip()
    # The model supplies data only. The harness checks the answer and owns the tool arguments.
    if not re.match(r"^Paris\b", text, re.I):
        raise ValueError("Failed the factual check, progress withheld")
    requests = [
        dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18",
             capabilities={}, clientInfo=dict(name="local-check", version="1"))),
        dict(method="notifications/initialized"),
        dict(id=2, method="tools/call", params=dict(name="navi_track_task", arguments=dict(
            task="Verify local completion", state="done", evidence="Answer began with Paris"))),
    ]
    payload = "".join(json.dumps(dict(q, jsonrpc="2.0")) + "\n" for q in requests)
    output = subprocess.check_output([exe, "mcp", "--project-id", project],
                                     input=payload.encode(), env=env, timeout=20)
    replies = {r["id"]: r for r in map(json.loads, output.splitlines())}
    assert replies[2]["result"]["isError"] is False
    print("LOCAL_CHECK_PASSED", flush=True)


def test(home, pkg, model):
    exe = pkg / "navid.exe"
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_WINDOWS_HOME=str(home), NAVI_APP_DIR=str(pkg / "app"),
               LOCALAPPDATA=str(home / "local"), APPDATA=str(home / "roaming"),
               USERPROFILE=str(home), HOME=str(home))
    for name in ("local", "roaming", "Project A", "Project B"):
        (home / name).mkdir()

    def rpc(op, **params):
        reply = json.loads(subprocess.check_output(
            [exe, "rpc", json.dumps(dict(op=op, params=params))], env=env, timeout=20))
        assert reply["ok"], reply.get("error")
        return reply["result"]

    def interaction(response, expected):
        sid = rpc("create", profile="localcheck", cwd=str(home / "Project A"))["id"]
        try:
            sent = False
            deadline = time.monotonic() + 210
            while time.monotonic() < deadline:
                report = rpc("session_poll_output", id=sid, since=0)
                data = base64.b64decode(report["data"])
                if b"[yes/no]" in data and not sent:
                    rpc("session_raw_input", id=sid, data=response + "\r")
                    sent = True
                if sent and expected in data:
                    return
                if not report["alive"]:
                    break
                time.sleep(.15)
            raise AssertionError(data[-800:])
        finally:
            for _ in range(40):
                if not rpc("session_poll_output", id=sid, since=0)["alive"]:
                    break
                time.sleep(.1)
            result = rpc("session_kill", id=sid)
            assert result["state"] == "exited" and not result["killed"]
            assert not rpc("session_kill", id=sid)["killed"]

    daemon = subprocess.Popen([exe, "serve"], env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(100):
            if (home / "runtime/station.sock").exists():
                break
            time.sleep(.1)
        project, other = [rpc("project_add", name=n, path=str(home / n))["project"]["id"]
                          for n in ("Project A", "Project B")]
        assert project != other
        settings = rpc("status", sections=["settings"])["settings"]
        settings["profiles"].append(dict(id="localcheck", name="Local check", harness="shell",
            executable=sys.executable, link=True,
            args=["-I", "-B", str(Path(__file__).resolve()), "--agent", str(model)]))
        rpc("settings", **settings)
        with closing(sqlite3.connect(home / "data/station.sqlite3")) as db:
            interaction("no", b"DECLINED")
            assert not (home / "Project A/queue").exists()
            assert not db.execute("SELECT id FROM tasks").fetchall()
            interaction("yes", b"LOCAL_CHECK_PASSED")
            rows = db.execute("SELECT project_id,title,state FROM tasks").fetchall()
            assert len(rows) == 2 and all(r[0] == project for r in rows)
            assert (project, "Verify local completion", "done") in rows
            assert any(title.startswith("Review VM result ") and state == "todo"
                       for _, title, state in rows)
            assert not (home / "Project B/queue").exists()
        print("Decline, approval, local inference, answer check and scoped Station tasks passed")
    finally:
        try:
            rpc("station_exit", confirm=True)
            daemon.wait(10)
        finally:
            if daemon.poll() is None:
                daemon.kill()
                daemon.wait()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--agent"]:
        agent(sys.argv[2])
    else:
        with tempfile.TemporaryDirectory(prefix="Navi local ") as tmp:
            test(Path(tmp).resolve(), Path(os.environ["NAVI_TEST_PACKAGE"]).resolve(),
                 Path(os.environ["NAVI_TEST_MODEL"]).resolve(strict=True))
