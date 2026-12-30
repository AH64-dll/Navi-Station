"""Opt-in live check of signed-in agents through a disposable Station.

Each run sends one short prompt with the account already signed in on this PC and
uses a small part of its allowance. No credentials are read by this script.
"""
import argparse
import base64
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
exe = pkg / "navid.exe"
TITLE = "Navi live link check"
LINKED = (f'Call the navi_track_task tool once with task "{TITLE}", state "done" and evidence '
          '"live check". Use no other tools. Then reply with only NAVI-OK.')
PLAIN = "Reply with only NAVI-OK. Do not use tools."
AGENTS = {
    "claude": ["-p", LINKED, "--model", "haiku", "--max-turns", "4"],
    "codex": ["exec", "--skip-git-repo-check", "--sandbox", "read-only", LINKED],
    "opencode": ["run", "--format", "json", LINKED],
    "agy": ["-p", PLAIN, "--print-timeout", "120s"],
}

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("agents", nargs="+", choices=AGENTS)
parser.add_argument("--confirm", action="store_true", help="Allow live provider requests")
parser.add_argument("--navi-os", type=Path, metavar="DISK",
                    help="Instead ask the agent to run a command in Navi OS")
parser.add_argument("--model", help="Override the model for one agent")
opts = parser.parse_args()
if not opts.confirm or opts.model and len(opts.agents) != 1:
    parser.error("Pass --confirm to send live prompts. Use --model with one agent.")

OS_PROMPT = ("Use the navi_os_run tool once to run exactly this command: echo NAVI-$((6*7)) . Use no other tools. "
             "Then reply with only the line it printed.")
if opts.navi_os:
    AGENTS = {name: [OS_PROMPT if a == LINKED else a for a in args] for name, args in AGENTS.items()}
    if "agy" in opts.agents:
        parser.error("Antigravity has no project link to test")
failed = []
with tempfile.TemporaryDirectory(prefix="Navi provider ", ignore_cleanup_errors=True) as tmp:
    home = Path(tmp).resolve()
    # Drop settings inherited from an agent that may be running this test.
    env = {k: v for k, v in os.environ.items()
           if not re.match(r"NAVI_|CLAUDE|ANTHROPIC_|CODEX_|OPENAI_|OPENCODE", k, re.I)}
    env.update(NAVI_WINDOWS_HOME=str(home), NAVI_APP_DIR=str(pkg / "app"))
    if opts.navi_os:
        env["NAVI_VM_ROOT"] = os.environ["NAVI_VM_ROOT"] = str(home / "vm")
        sys.path.insert(0, str(pkg / "t3"))
        import navi_machine
        import os_image
        os_image.link(home / "vm", opts.navi_os)

    def rpc(op, **params):
        reply = json.loads(subprocess.check_output(
            [exe, "rpc", json.dumps(dict(op=op, params=params))], env=env, timeout=20))
        assert reply["ok"], reply.get("error")
        return reply["result"]

    def vm(*args):
        return json.loads(subprocess.check_output([pkg / "navi-vm.exe", *args], env=env, timeout=60))

    def session(name, folder):
        """Run the agent once and return whether it ended, and its text."""
        begin = time.monotonic()
        sid = rpc("create", profile=name, cwd=str(folder), resume="new")["id"]
        while time.monotonic() - begin < 180:
            update = rpc("session_poll_output", id=sid, since=0)
            if not update["alive"]:
                time.sleep(.5)
                update = rpc("session_poll_output", id=sid, since=0)
                break
            time.sleep(.5)
        rpc("session_kill", id=sid)
        text = re.sub(r"\x1b(\[[0-9;?]*[A-Za-z]|\][^\x07]*\x07)", "",
                      base64.b64decode(update["data"]).decode(errors="replace"))
        return not update["alive"], text

    daemon = subprocess.Popen([exe, "serve"], env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(100):
            if (home / "runtime/station.sock").exists():
                break
            time.sleep(.1)
        for name in opts.agents:
            folder = home / f"project-{name}"
            folder.mkdir()
            project = rpc("project_add", name=name, path=str(folder))["project"]["id"]
            settings = rpc("status", sections=["settings"])["settings"]
            profile = next((p for p in settings["profiles"] if p["id"] == name), None)
            if profile is None:
                profile = dict(id=name, name=name, harness=name, executable=name)
                settings["profiles"].append(profile)
            args = list(AGENTS[name])
            if opts.model:
                args = [a for i, a in enumerate(args) if "--model" not in args[max(0, i-1):i+1]]
                args[1:1] = ["--model", opts.model]
            linked = LINKED in args or bool(opts.navi_os)
            profile.update(args=args, link=linked)
            rpc("settings", **settings)
            if opts.navi_os:
                begin = time.monotonic()
                ended, text = session(name, folder)
                ran = [e for e in navi_machine.history(home / "vm") if e["project"] == project and e.get("exit") == 0]
                passed = ended and bool(ran) and "NAVI-42" in text
                print(json.dumps(dict(agent=name, passed=passed, ran=bool(ran), answered="NAVI-42" in text,
                                      seconds=round(time.monotonic() - begin, 1))), flush=True)
                if not passed:
                    failed.append(name)
                    print(text.strip()[-1200:], flush=True)
                continue
            begin = time.monotonic()
            ended, text = session(name, folder)
            replied = "NAVI-OK" in text.replace(PLAIN, "").replace(LINKED, "")
            with closing(sqlite3.connect(home / "data/station.sqlite3")) as db:
                rows = db.execute("SELECT project_id,state FROM tasks WHERE title=?", (TITLE,)).fetchall()
            tracked = (project, "done") in rows
            passed = ended and replied and (tracked or not linked)
            print(json.dumps(dict(agent=name, passed=passed, replied=replied,
                                  project_task=tracked if linked else "not linked",
                                  seconds=round(time.monotonic() - begin, 1))), flush=True)
            if not passed:
                failed.append(name)
                print(text.strip()[-600:], flush=True)
    finally:
        if opts.navi_os and (state := vm("os", "state")).get("generation"):
            vm("stop", "--confirm", "--generation", state["generation"])
            for _ in range(200):
                if vm("os", "state")["state"] == "stopped":
                    break
                time.sleep(.5)
        try:
            rpc("station_exit", confirm=True)
            daemon.wait(15)
        finally:
            if daemon.poll() is None:
                daemon.kill()
                daemon.wait()
raise SystemExit(bool(failed))
