"""Agents use the always-on Navi OS through their project link. Needs a Navi OS disk.

Set NAVI_TEST_PACKAGE to the package and NAVI_TEST_OS to the disk. The disk is only read.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

package = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
sys.path.insert(0, str(package / "t3"))


def check(value, note):
    if not value:
        raise AssertionError(note)


with tempfile.TemporaryDirectory(prefix="Navi machine ", ignore_cleanup_errors=True) as tmp:
    home = Path(tmp).resolve()
    vm = home / "vm"
    vm.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_VM_ROOT=str(vm), NAVI_RUNTIME_DIR=str(home / "rt"), NAVI_DATA_DIR=str(home / "data"),
               NAVI_APP_DIR=str(package / "app"))
    os.environ["NAVI_VM_ROOT"] = str(vm)
    import navi_machine
    import os_image
    os_image.link(vm, os.environ["NAVI_TEST_OS"])

    def tool(project, name, **arguments):
        messages = [
            dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18", capabilities={},
                                                        clientInfo=dict(name="test", version="1"))),
            dict(method="notifications/initialized"),
            dict(id=2, method="tools/call", params=dict(name=name, arguments=arguments))]
        out = subprocess.run([package / "navid.exe", "mcp", "--project-id", project], env=env, timeout=200,
                             input="".join(json.dumps(dict(m, jsonrpc="2.0")) + "\n" for m in messages).encode(),
                             capture_output=True).stdout
        reply = next(m for m in map(json.loads, out.splitlines()) if m.get("id") == 2)["result"]
        return reply["content"][0]["text"]

    def run(project, command, **more):
        for _ in range(8):
            text = tool(project, "navi_os_run", command=command, **more)
            if "still starting" not in text:
                return text
        raise AssertionError("Navi OS did not start")

    def cli(*args):
        done = subprocess.run([package / "navi-vm.exe", *args], env=env, capture_output=True, text=True, timeout=60)
        check(done.returncode == 0, done.stderr)
        return json.loads(done.stdout)

    def shut_down():
        cli("stop", "--confirm", "--generation", cli("os", "state")["generation"])
        for _ in range(240):
            if cli("os", "state")["state"] == "stopped":
                return
            time.sleep(0.5)
        raise AssertionError("Navi OS did not shut down")

    daemon = subprocess.Popen([package / "navid.exe", "serve"], env=env, cwd=package,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(80):
            if (home / "rt/station.sock").exists():
                break
            time.sleep(0.2)
        ids = []
        for name in ("Web Shop!", "Second"):
            (home / name.strip("!")).mkdir()
            request = dict(op="project_add", params=dict(name=name, path=str(home / name.strip("!"))))
            out = subprocess.run([package / "navid.exe", "rpc", json.dumps(request)], env=env,
                                 capture_output=True, timeout=30).stdout
            ids.append(json.loads(out)["result"]["project"]["id"])
        shop, second = ids

        # Nothing runs, and nothing starts, before the owner allows the project.
        check("asked the user to allow" in tool(shop, "navi_os_run", command="id"), "ran without permission")
        check(navi_machine.projects(vm)[shop]["state"] == "asked", "request not recorded")
        check(cli("os", "state")["state"] == "stopped", "started without permission")
        cli("os", "decide", "--project-id", second, "--state", "declined", "--confirm")
        check("Do not ask again" in tool(second, "navi_os_run", command="id"), "declined project ran")
        cli("os", "decide", "--project-id", shop, "--state", "allowed", "--confirm")

        start = time.monotonic()
        text = run(shop, "pwd; sudo -n id -u; curl -sm15 -o /dev/null -w '%{http_code}' https://example.com")
        print("First command after", round(time.monotonic() - start, 1), "s")
        check("/Code/web-shop\n0\n200" in text, text)
        start = time.monotonic()
        check("again" in run(shop, "echo again"), "second command")
        print("Next command", round(time.monotonic() - start, 2), "s")

        # Files and background services stay. Long commands can be followed and stopped.
        run(shop, "echo kept > note; (setsid python3 -m http.server 8123 >/dev/null 2>&1 &)")
        check("200" in run(shop, "sleep 1; curl -s -o /dev/null -w '%{http_code}' localhost:8123"), "service ended")
        text = run(shop, "echo one; sleep 4; echo two; exit 7", wait_seconds=1)
        ident = re.search("id ([0-9a-f]{12})", text).group(1)
        text = tool(shop, "navi_os_output", id=ident, wait_seconds=20)
        check(text.startswith("Exit code 7.") and "two" in text and "one" not in text, text)

        # The owner of another project cannot run, read or stop anything here.
        text = run(shop, "echo secret; sleep 100", wait_seconds=1)
        ident = re.search("id ([0-9a-f]{12})", text).group(1)
        for state in ("declined", "allowed"):
            cli("os", "decide", "--project-id", second, "--state", state, "--confirm")
            for more in ({}, dict(stop=True)):
                check("secret" not in tool(second, "navi_os_output", id=ident, wait_seconds=1, **more), "leaked")
        check("Still running" in tool(shop, "navi_os_output", id=ident, wait_seconds=1), "stopped by another project")

        # Several agents at once.
        results = {}
        threads = [threading.Thread(target=lambda n=n: results.update(
            {n: run((shop, second)[n % 2], f"sleep 2; echo result-{n}")})) for n in range(6)]
        start = time.monotonic()
        [t.start() for t in threads]
        [t.join() for t in threads]
        check(all(f"result-{n}\n" in results[n] for n in range(6)), results)
        print("Six commands of 2 s together", round(time.monotonic() - start, 1), "s")

        # Taking permission away stops what is running.
        cli("os", "decide", "--project-id", shop, "--state", "declined", "--confirm")
        time.sleep(3)
        check("sleep 100" not in run(second, "pgrep -af 'sleep 10[0]' || true"), "kept running after refusal")
        check("chose not to" in tool(shop, "navi_os_run", command="id"), "ran after refusal")
        cli("os", "decide", "--project-id", shop, "--state", "allowed", "--confirm")

        # The owner can turn the internet off while it runs, and pause everything.
        settings = navi_machine.online(vm)
        check(settings, "internet was not turned on")
        import navi_os_settings
        options = navi_os_settings.load_os_settings(vm)
        options["security"]["network_policy"] = "isolated"
        navi_os_settings.save_os_settings(vm, options)
        time.sleep(3)
        check("Exit code 0" not in run(shop, "curl -sm4 https://example.com"), "still online")
        cli("pause")
        check("paused" in tool(shop, "navi_os_run", command="id"), "ran while paused")
        cli("resume")

        # A one-off job can run beside it, and a restart inside the guest is survivable.
        run(shop, "sudo systemctl --no-block reboot", wait_seconds=2)
        time.sleep(4)
        start = time.monotonic()
        text = ""
        while "kept" not in text and time.monotonic() - start < 90:
            text = tool(shop, "navi_os_run", command="cat note", wait_seconds=30)
        check("kept" in text, text)
        print("Usable again", round(time.monotonic() - start + 4, 1), "s after a restart")

        shut_down()
        check((vm / "console/saved.qcow2").exists() and not (vm / "console/pending.qcow2").exists(), "not saved")
        check("kept" in run(shop, "cat note"), "files lost after shutdown")
        rows = navi_machine.history(vm)
        check(rows[0]["script"] == "cat note" and rows[0]["exit"] == 0, rows[:2])
        shut_down()
        print("Navi OS machine passed: permission, persistence, commands kept to their project, revocation, internet switch, restart and save")
    finally:
        state = cli("os", "state")
        if state.get("generation"):
            cli("stop", "--confirm", "--generation", state["generation"])
            time.sleep(8)
        subprocess.run([package / "navid.exe", "rpc", '{"op":"station_exit","params":{"confirm":true}}'],
                       env=env, capture_output=True)
        daemon.wait(15)
        error = vm / "machine-error.json"
        if error.exists():
            print(error.read_text())

# Low memory saves instead of failing, and a killed machine can be recovered.
with tempfile.TemporaryDirectory(prefix="Navi machine ", ignore_cleanup_errors=True) as tmp:
    from types import SimpleNamespace

    import t3_browser as t3
    root = Path(tmp).resolve()
    t3.root = root
    os_image.link(root, os.environ["NAVI_TEST_OS"])
    project = "prj-0a0b0c0d"
    navi_machine.decide(root, project, "allowed", "Recovery")

    def session(recovery=None):
        options = SimpleNamespace(command="console", persistent=True, hidden=True, accel="whpx", diagnostic=False,
                                  probe_balloon=False, graphics=False, recovery=recovery)
        outcome = {}

        def work():
            try:
                outcome.update(t3.run_fixture(options))
            except RuntimeError as exc:
                outcome["error"] = str(exc)

        thread = threading.Thread(target=work)
        thread.start()
        while thread.is_alive() and not t3.current(True).get("ready"):
            time.sleep(0.3)
        return thread, outcome

    def ask(script):
        return navi_machine.call(root, dict(op="run", project=project, script=script, wait=20), 60)["output"]

    real = t3.available
    thread, outcome = session()
    check(ask("echo first > note; sync; cat note") == "first\n", outcome)
    t3.available = lambda: 1200
    thread.join(120)
    t3.available = real
    check(outcome.get("low_on") == "memory" and "Your changes were saved" in navi_machine.note(root), outcome)

    thread, outcome = session()
    check(ask("cat note; echo second >> note; sync") == "first\n", outcome)
    started = subprocess.check_output(["powershell", "-NoProfile", "-Command",
                                       "(Get-CimInstance Win32_Process -Filter \"Name='qemu-system-x86_64.exe'\" | "
                                       f"Where-Object CommandLine -like '*{t3.current(True)['generation']}*').ProcessId"])
    subprocess.run(["taskkill", "/F", "/PID", str(int(started))], capture_output=True, check=True)
    thread.join(60)
    check("stopped unexpectedly" in outcome["error"], outcome)
    thread, outcome = session()
    thread.join(60)
    check("Recover interrupted session" in outcome["error"], outcome)
    thread, outcome = session("recover")
    check(ask("cat note") == "first\nsecond\n", "recovery lost synced files")
    (root / ("stop-" + t3.current(True)["generation"])).touch()
    thread.join(120)
    check(outcome.get("low_on", 1) is None, outcome)
    print("Low memory saved everything, and a killed machine was recovered")
