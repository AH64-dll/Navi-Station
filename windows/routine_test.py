"""Check that Navi Connect runs scheduled routines unattended in an empty profile.

No AI provider is configured, so each run ends in a saved "could not finish" note.
That note is the evidence that the schedule fired. Takes about five minutes.
"""
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
NAME = "Windows routine check"


class Connect:
    def __init__(self, home):
        self.home = home
        system = os.environ["SystemRoot"]
        # A short PATH keeps installed AI command line tools out of this test.
        env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP", "WINDIR") if k in os.environ}
        env.update(PATH=f"{system}\\System32;{system}", ANU_BOT_DATA_DIR=str(home))
        env.update({k: str(home) for k in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA")})
        state = home / "runtime.state"
        state.unlink(missing_ok=True)
        self.proc = subprocess.Popen(
            [pkg / "navid.exe", "connect", "--no-open", "--port", "0"], env=env, cwd=home,
            creationflags=subprocess.CREATE_NO_WINDOW, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 30
        while not state.exists():
            assert self.proc.poll() is None and time.monotonic() < deadline, "Connect did not start"
            time.sleep(.1)
        self.conf = json.loads(state.read_bytes())

    def call(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.conf["port"], timeout=8)
        with closing(conn):
            conn.request(method, path, json.dumps(body) if body else None,
                         {"Content-Type": "application/json", "x-csrf-token": self.conf["csrf_token"]})
            reply = conn.getresponse()
            data = reply.read()
            assert reply.status == 200, (path, reply.status, data[:200])
            return json.loads(data)

    def stop(self):
        if self.proc.poll() is None:
            subprocess.run(["taskkill.exe", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True, timeout=8)
            self.proc.wait(timeout=5)
        time.sleep(2)


def runs(home):
    with closing(sqlite3.connect(home / "anu.db", timeout=10)) as db:
        return db.execute("SELECT count(*) FROM messages WHERE role='assistant' AND content LIKE ?",
                          (NAME + "%",)).fetchone()[0]


def wait(home, count, seconds):
    deadline = time.monotonic() + seconds
    while runs(home) < count:
        assert time.monotonic() < deadline, f"Expected run {count} within {seconds} seconds"
        time.sleep(1)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    home = Path(td)
    app = Connect(home)
    try:
        app.call("POST", "/api/schedules/routine", {"name": NAME, "schedule": "every 1m", "prompt": "Say hello"})
        started = time.monotonic()
        assert runs(home) == 0
        wait(home, 1, 100)
        assert time.monotonic() - started >= 55, "The routine ran early"
        wait(home, 2, 100)
        # The loop checks every 30 seconds, so a duplicate would appear before the next due time.
        time.sleep(35)
        assert runs(home) == 2, "A due time ran twice"
        app.stop()
        before = runs(home)
        time.sleep(75)
        assert runs(home) == before, "A routine ran while Connect was closed"
        app = Connect(home)
        assert [r["name"] for r in app.call("GET", "/api/schedules")["routines"]] == [NAME]
        wait(home, before + 1, 45)
        time.sleep(20)
        assert runs(home) == before + 1, "A missed routine ran more than once"
        routine = app.call("GET", "/api/schedules")["routines"][0]["id"]
        app.call("DELETE", f"/api/schedules/routine/{routine}")
        time.sleep(95)
        assert runs(home) == before + 1, "A deleted routine still ran"
    finally:
        app.stop()
print("Routines passed: on time, once per due time, saved across a restart, one catch-up run, and stopped after deletion")
