"""Agents use Navi OS on Linux through their project link. Needs KVM and a Navi OS disk.

    python3 -B linux_machine_live.py PART --navid target/dist/navid --image navi-os.qcow2 --work DIR

PART is agents, jobs or recovery. Each uses its own Station and VM folder, so
they can run at the same time if there is enough memory. The disk is only read.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("part", choices=("agents", "jobs", "recovery"))
parser.add_argument("--navid", type=Path, required=True)
parser.add_argument("--image", type=Path, required=True)
parser.add_argument("--work", type=Path, required=True, help="an existing folder with several GB free")
opts = parser.parse_args()
navid = opts.navid.resolve()
os.umask(0o077)


def check(value, note):
    if not value:
        raise AssertionError(note)


def timed(label, work):
    begun = time.monotonic()
    value = work()
    print(f"{label}: {time.monotonic() - begun:.2f} s", flush=True)
    return value


with tempfile.TemporaryDirectory(prefix="live-", dir=opts.work) as big, tempfile.TemporaryDirectory(prefix="nl-") as small:
    vm, home, run_dir = Path(big).resolve() / "vm", Path(small).resolve() / "home", Path(small).resolve() / "rt"
    for folder in (vm, home, run_dir):
        folder.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(HOME=str(home), NAVI_VM_ROOT=str(vm), NAVI_RUNTIME_DIR=str(run_dir), NAVI_DATA_DIR=str(home / "data"))
    images = Path.home() / ".local/share/navi/mini"
    mini = all((images / name).is_file() for name in ("vmlinuz", "base.cpio"))
    if mini:
        private = home / ".local/share/navi/mini"
        private.mkdir(parents=True)
        for name in ("vmlinuz", "base.cpio"):
            shutil.copyfile(images / name, private / name)

    def cli(*args, ok=True):
        done = subprocess.run([navid, "vm", *args], env=env, capture_output=True, text=True, timeout=240)
        check((done.returncode == 0) == ok, done.stderr or done.stdout)
        return json.loads(done.stdout) if ok else done.stderr

    def tool(project, name, **arguments):
        messages = [
            dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18", capabilities={},
                                                        clientInfo=dict(name="test", version="1"))),
            dict(method="notifications/initialized"),
            dict(id=2, method="tools/call", params=dict(name=name, arguments=arguments))]
        out = subprocess.run([navid, "mcp", "--project-id", project], env=env, timeout=240, capture_output=True,
                             input="".join(json.dumps(dict(m, jsonrpc="2.0")) + "\n" for m in messages).encode()).stdout
        return next(m for m in map(json.loads, out.splitlines()) if m.get("id") == 2)["result"]["content"][0]["text"]

    def run(project, command, **more):
        for _ in range(8):
            text = tool(project, "navi_os_run", command=command, **more)
            if "still starting" not in text:
                return text
        raise AssertionError("Navi OS did not start")

    def shut_down():
        check(cli("os", "shutdown", "--wait", "200")["state"] == "stopped", "Navi OS did not shut down")

    cli("os", "link", "--image", str(opts.image.resolve()))
    daemon = subprocess.Popen([navid, "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if (run_dir / "station.sock").exists():
                break
            time.sleep(0.1)
        ids = []
        for name in ("Web Shop!", "Second"):
            (home / name).mkdir()
            request = dict(op="project_add", params=dict(name=name, path=str(home / name)))
            out = subprocess.run([navid, "rpc", json.dumps(request)], env=env, capture_output=True, timeout=30).stdout
            ids.append(json.loads(out)["result"]["project"]["id"])
        shop, second = ids

        if opts.part == "agents":
            # No setup and no question: the first command starts the machine.
            text = timed("First command, including startup", lambda: run(
                shop, "pwd; sudo -n id -u; curl -sm15 -o /dev/null -w '%{http_code}' https://example.com", wait_seconds=90))
            check("/Code/web-shop\n0\n200" in text, text)
            check("again" in timed("Next command", lambda: run(shop, "echo again")), "second command")

            # This PC and the local network stay out of reach, and lookups work.
            server = subprocess.Popen([sys.executable, "-m", "http.server", "0", "--bind", "0.0.0.0"], cwd=run_dir,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=dict(env, PYTHONUNBUFFERED="1"))
            port = re.search(r"port (\d+)", server.stdout.readline()).group(1)
            addresses = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout.split()
            targets = ["10.0.2.2", *[a for a in addresses if "." in a]]
            text = run(shop, "; ".join(f"curl -sm3 -o /dev/null http://{t}:{port}/ && echo REACHED {t}" for t in targets) + "; echo done")
            server.kill()
            check("done" in text and "REACHED" not in text, text)

            # Files and background services stay. Long commands can be followed and stopped.
            run(shop, "echo kept > note; (setsid python3 -m http.server 8123 >/dev/null 2>&1 &)")
            check("200" in run(shop, "sleep 1; curl -s -o /dev/null -w '%{http_code}' localhost:8123"), "service ended")
            ident = re.search("id ([0-9a-f]{12})", run(shop, "echo one; sleep 4; echo two; exit 7", wait_seconds=1)).group(1)
            text = tool(shop, "navi_os_output", id=ident, wait_seconds=20)
            check(text.startswith("Exit code 7.") and "two" in text and "one" not in text, text)

            # Another project cannot read or stop anything here.
            ident = re.search("id ([0-9a-f]{12})", run(shop, "echo secret; sleep 100", wait_seconds=1)).group(1)
            for more in ({}, dict(stop=True)):
                check("secret" not in tool(second, "navi_os_output", id=ident, wait_seconds=1, **more), "leaked")
            check("Still running" in tool(shop, "navi_os_output", id=ident, wait_seconds=1), "stopped by another project")
            check(tool(shop, "navi_os_output", id=ident, stop=True).startswith("Stopped"), "not stopped")

            # Several agents at once.
            results = {}
            threads = [threading.Thread(target=lambda n=n: results.update(
                {n: run((shop, second)[n % 2], f"sleep 2; echo result-{n}")})) for n in range(6)]

            def together():
                [t.start() for t in threads]
                [t.join() for t in threads]
            timed("Six commands of 2 s together", together)
            check(all(f"result-{n}\n" in results[n] for n in range(6)), results)

            # The owner can turn the internet off while it runs, and pause everything.
            options = cli("os-settings")["settings"]
            options["security"]["network_policy"] = "isolated"
            cli("os-settings", "--config", json.dumps(options))
            time.sleep(2)
            check("Exit code 0" not in run(shop, "curl -sm4 https://example.com"), "still online")
            cli("pause")
            check("paused" in tool(shop, "navi_os_run", command="id"), "ran while paused")
            cli("resume")

            # A restart inside the guest is survivable, and so is a restart of Station.
            run(shop, "sudo systemctl --no-block reboot", wait_seconds=2)
            time.sleep(4)

            def back():
                text, end = "", time.monotonic() + 90
                while "kept" not in text and time.monotonic() < end:
                    text = tool(shop, "navi_os_run", command="cat note", wait_seconds=30)
                check("kept" in text, text)
            timed("Usable again after a restart inside", back)
            daemon.terminate()
            daemon.wait(20)
            check("kept" in run(shop, "cat note"), "ended with Station")

            timed("Shutdown and save", shut_down)
            check((vm / "console/saved.qcow2").exists() and not (vm / "console/pending.qcow2").exists(), "not saved")
            check("kept" in timed("Start again and read a saved file", lambda: run(shop, "cat note", wait_seconds=90)), "files lost")
            rows = cli("os", "history")
            check(rows[0]["script"] == "cat note" and rows[0]["exit"] == 0, rows[:2])
            shut_down()
            print("PASS agents")

        if opts.part == "jobs":
            work = [("bash", "ls ~/note; echo $((6*7)); curl -sm3 https://example.com || echo offline"), ("bash", "exit 3")]
            if mini:
                work.append(("python", "print(6*7)"))
            else:
                print("SKIPPED the Python job: run navid vm prepare-mini first")
            begun = time.monotonic()
            jobs = [re.search("[0-9a-f]{32}", tool(shop, "navi_run_in_vm", language=l, script=s)).group() for l, s in work]
            texts, seen = [], set()
            while time.monotonic() - begun < 240:
                texts = [tool(shop, "navi_vm_result", job=j) for j in jobs]
                for n, text in enumerate(texts):
                    if n not in seen and not re.match("Waiting|Running", text):
                        seen.add(n)
                        print(f"Job {n + 1} ({work[n][0]}) finished after {time.monotonic() - begun:.1f} s", flush=True)
                if len(seen) == len(jobs):
                    break
                time.sleep(0.5)
            check("42\noffline" in texts[0] and "Exit code 3." in texts[1], texts)
            check(not mini or texts[2].rstrip().endswith("42"), texts)
            check("does not belong" in tool(second, "navi_vm_result", job=jobs[0]), "another project read the job")
            # The fixed browser page renders exactly as on Windows.
            task = cli("enqueue", "--kind", "fixture")["id"]
            receipt = timed("Browser job", lambda: cli("os", "job", "--task", task))
            print("Browser screenshot", receipt["sha256"] if "sha256" in receipt else receipt["artifact"])
            import hashlib
            digest = hashlib.sha256(Path(receipt["artifact"]).read_bytes()).hexdigest()
            check(digest.startswith("15fa982aa6856d0d"), digest)
            check(not list(vm.glob("*/run.qcow2")) and not list(vm.glob("*/host")), "disk or keys left behind")
            print("PASS jobs")

        if opts.part == "recovery":
            check("first" in run(shop, "echo first > note; sync; cat note", wait_seconds=90), "start")
            shut_down()
            check("first" in run(shop, "cat note; echo second >> note; sync", wait_seconds=90), "second start")
            state = cli("os", "state")
            os.kill(state["pid"], signal.SIGKILL)
            time.sleep(1)
            check(not subprocess.run(["pgrep", "-f", str(vm) + "/console"], capture_output=True).stdout, "QEMU outlived its owner")
            check(cli("os", "state")["state"] == "stopped", "state after a crash")
            check("--recover" in tool(shop, "navi_os_run", command="cat note"), "no recovery hint")
            cli("os", "start", "--recover", "--wait", "60")
            check("first\nsecond" in run(shop, "cat note", wait_seconds=60), "recovery lost synced files")
            # Logging out asks it to stop. It must save first.
            run(shop, "echo third >> note")
            os.kill(cli("os", "state")["pid"], signal.SIGTERM)
            for _ in range(200):
                if cli("os", "state")["state"] == "stopped":
                    break
                time.sleep(0.5)
            check("third" in run(shop, "cat note", wait_seconds=90), "not saved on SIGTERM")
            shut_down()
            print("PASS recovery")
    finally:
        subprocess.run([navid, "vm", "os", "shutdown", "--wait", "30"], env=env, capture_output=True)
        if daemon.poll() is None:
            daemon.terminate()
            daemon.wait(20)
        subprocess.run(["tmux", "-S", run_dir / "terminals.sock", "kill-server"], capture_output=True)
        error = vm / "machine-error.json"
        if error.exists():
            print("Machine error:", error.read_text())
        log = vm / "machine-qemu.log"
        if log.exists() and log.stat().st_size:
            print("QEMU log:", log.read_text()[-1500:])
