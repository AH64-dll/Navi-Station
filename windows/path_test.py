"""Start terminals in ordinary, longest allowed, overlong and network folders."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
exe = pkg / "navid.exe"
LONG = "\\\\?\\"


def rpc(op, **params):
    out = subprocess.run([exe, "rpc", json.dumps(dict(op=op, params=params))],
                         env=env, capture_output=True, timeout=20)
    reply = json.loads(out.stdout or b"{}")
    if not reply.get("ok"):
        raise ValueError(reply.get("error", out.stderr[-200:]))
    return reply["result"]


def check(folder):
    sid = rpc("create", profile="terminal", cwd=folder, allow_unregistered=True)["id"]
    line = b"Set-Content -LiteralPath made.txt -Value (40+2)\r"
    rpc("session_raw_input", id=sid, b64=base64.b64encode(line).decode())
    made = Path((folder if folder.startswith("\\\\") else LONG + folder) + "\\made.txt")
    try:
        for _ in range(100):
            if made.exists() and made.read_text().strip() == "42":
                return
            time.sleep(.2)
        raise AssertionError("The terminal did not start in the requested folder")
    finally:
        rpc("session_kill", id=sid)


def folder(length):
    path = str(home / "nested é")
    while len(path) < length - 60:
        path += "\\" + "n" * 40
    path += "\\" + "x" * (length - len(path) - 1)
    os.makedirs(LONG + path)
    return path


with tempfile.TemporaryDirectory(prefix="Navi paths ", ignore_cleanup_errors=True) as tmp:
    home = Path(tmp).resolve()
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_WINDOWS_HOME=str(home), NAVI_APP_DIR=str(pkg / "app"))
    proc = subprocess.Popen([exe, "serve"], env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(100):
            try:
                assert rpc("ping")["pid"] == proc.pid
                break
            except (ValueError, json.JSONDecodeError):
                time.sleep(.1)
        check(folder(120))
        check(folder(240))
        for path in (folder(259), folder(300)):
            try:
                check(path)
            except ValueError as error:
                assert "258 characters" in str(error), error
            else:
                raise AssertionError("Overlong working directory accepted")
        print("Passed ordinary and long folders with a clear refusal beyond the Windows limit")
        network = Path(r"\\wsl.localhost\Debian\tmp") if os.environ.get("NAVI_TEST_WSL") else None
        if network:
            network /= "navi-path-test-" + home.name[-8:]
            network.mkdir()
            try:
                check(str(network))
                print("Passed network folder")
            finally:
                shutil.rmtree(network, ignore_errors=True)
    finally:
        try:
            rpc("station_exit", confirm=True)
            proc.wait(10)
        finally:
            proc.kill()
        shutil.rmtree(LONG + str(home), ignore_errors=True)
