"""Optional end-to-end OpenCode test with a disposable local llama.cpp server."""

import base64
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
exe = pkg / "navid.exe"
model = Path(os.environ["NAVI_TEST_MODEL"]).resolve(strict=True)
server = Path(os.environ["NAVI_TEST_SERVER"]).resolve(strict=True)


@contextmanager
def process(command, log):
    with log.open("wb") as f:
        child = subprocess.Popen(
            command,
            cwd=home,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=f,
            stderr=f,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            yield child
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(10)


def rpc(op, *, rejected=False, **params):
    request = json.dumps({"op": op, "params": params})
    reply = json.loads(
        subprocess.check_output([exe, "rpc", request], env=env, timeout=15)
    )
    if rejected:
        assert not reply["ok"] and "another project" in reply["error"]
        return
    assert reply["ok"], reply.get("error")
    return reply["result"]


def run_agent(project, sid=None):
    settings = rpc("status", sections=["settings"])["settings"]
    profile = next(p for p in settings["profiles"] if p["id"] == "opencode")
    args = [
        "run",
        "--standalone",
        "--format",
        "json",
        "--title",
        "Navi local",
        "--model",
        "localtest/small",
    ]
    args.append(
        "Give one word for the capital of France."
        if not sid
        else "Give one word for the capital of Italy."
    )
    profile.update(
        args=args,
        link=False,
        env={
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_DISABLE_MODELS_FETCH": "1",
            "OPENCODE_DISABLE_DEFAULT_PLUGINS": "1",
        },
    )
    rpc("settings", **settings)
    if sid:
        ident = rpc("session_resume", id=sid)["id"]
    else:
        ident = rpc("create", profile="opencode", cwd=str(project), resume="new")["id"]
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            report = rpc("session_poll_output", id=ident, since=0)
            if not report["alive"]:
                time.sleep(0.4)
                report = rpc("session_poll_output", id=ident, since=0)
                break
            time.sleep(0.25)
        assert not report["alive"], "OpenCode exceeded the test deadline"
        raw = base64.b64decode(report["data"])
        events = [
            json.loads(line) for line in raw.splitlines() if line.startswith(b"{")
        ]
        assert not any(e.get("type") == "error" for e in events)
        answers = [e for e in events if e.get("type") == "text"]
        assert answers and all(e["part"]["text"].strip() for e in answers)
        (db_path,) = home.rglob("opencode.db")
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute(
                "SELECT session_id,type,data FROM session_message ORDER BY seq"
            ).fetchall()
            texts = db.execute(
                "SELECT session_id,data FROM session_part WHERE type='text'"
            ).fetchall()
        assert all(e["sessionID"] == rows[0][0] for e in answers)
        expected = 2 if sid else 1
        assert sum(kind == "user" for _, kind, _ in rows) == expected
        assert len({session for session, _, _ in rows}) == 1
        assert (
            sum(
                kind == "idle" and json.loads(data)["outcome"] == "succeeded"
                for _, kind, data in rows
            )
            == expected
        )
        assert len(texts) >= expected
        assert answers[-1]["part"]["text"] in [
            json.loads(data)["text"] for _, data in texts
        ]
        assert [json.loads(data)["text"] for _, kind, data in rows if kind == "user"][
            -1
        ] == args[-1]
        assert (home / "server.log").read_bytes().count(b"prompt eval time") >= expected
        discovered = rpc("session_discover")["sessions"]
        owned = next(row for row in discovered if row["id"] == ident)
        assert owned["native_id"] == rows[0][0] and owned["project_id"] == project_id
        return ident, rows[0][0]
    finally:
        rpc("session_kill", id=ident)


with tempfile.TemporaryDirectory(prefix="Navi OpenCode ") as tmp:
    home = Path(tmp).resolve()
    project = home / "project"
    for d in (project, home / "local", home / "roaming", home / "config"):
        d.mkdir()
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "PATH",
            "SYSTEMROOT",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "PROGRAMFILES",
            "PROGRAMDATA",
            "PROCESSOR_ARCHITECTURE",
            "NUMBER_OF_PROCESSORS",
            "OS",
            "USERNAME",
            "COMPUTERNAME",
        }
    }
    env.update(
        NAVI_WINDOWS_HOME=tmp,
        NAVI_APP_DIR=str(pkg / "app"),
        TEMP=tmp,
        TMP=tmp,
        LOCALAPPDATA=str(home / "local"),
        APPDATA=str(home / "roaming"),
        HOME=tmp,
        USERPROFILE=tmp,
        XDG_CONFIG_HOME=str(home / "config"),
    )
    key = secrets.token_hex(32)
    auth = home / "key"
    auth.write_text(key, encoding="ascii")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    config = {
        "enabled_providers": ["localtest"],
        "autoupdate": False,
        "permission": {"*": "deny"},
        "provider": {
            "localtest": {
                "npm": "@ai-sdk/openai-compatible",
                "name": "Local",
                "options": {"baseURL": url + "/v1", "apiKey": key},
                "models": {
                    "small": {
                        "name": "Local",
                        "limit": {"context": 8192, "output": 128},
                    }
                },
            }
        },
    }
    (project / "opencode.json").write_text(json.dumps(config), encoding="ascii")
    cmd = [
        server,
        "--offline",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--api-key-file",
        auth,
        "--no-webui",
        "--no-slots",
        "-m",
        model,
        "--alias",
        "small",
        "-c",
        "8192",
        "-np",
        "1",
        "-n",
        "128",
        "--temp",
        "0",
        "--seed",
        "41",
        "-t",
        "3",
        "--no-warmup",
    ]
    with process(cmd, home / "server.log") as llama:
        http = build_opener(ProxyHandler({}))
        for _ in range(100):
            if llama.poll() is not None:
                raise RuntimeError(
                    (home / "server.log")
                    .read_text(errors="replace")[-300:]
                    .replace(key, "****")
                )
            try:
                with http.open(
                    Request(
                        url + "/v1/models", headers={"Authorization": "Bearer " + key}
                    ),
                    timeout=1,
                ) as r:
                    assert r.status == 200
                    break
            except OSError:
                time.sleep(0.15)
        else:
            raise TimeoutError("Local model server unavailable")
        for turn in range(2):
            with process([exe, "serve"], home / "station.log") as station:
                try:
                    for _ in range(15):
                        assert station.poll() is None, "Daemon stopped before readiness"
                        time.sleep(0.2)
                        try:
                            if rpc("ping")["pid"] == station.pid:
                                break
                        except subprocess.CalledProcessError:
                            continue
                    else:
                        raise TimeoutError("Station did not acknowledge restart")
                    if not turn:
                        project_id = rpc(
                            "project_add", name="Local", path=str(project)
                        )["project"]["id"]
                        first, native = run_agent(project)
                        print("Station captured the local OpenCode ID", flush=True)
                    else:
                        other = home / "other"
                        other.mkdir()
                        rpc("project_add", name="Other", path=str(other))
                        rpc("session_resume", id=first, cwd=str(other), rejected=True)
                        second, resumed = run_agent(project, first)
                        assert second != first and resumed == native
                        print(
                            "Cross-project refusal and resume after Station restart passed"
                        )
                finally:
                    rpc("station_exit", confirm=True)
                    station.wait(10)
