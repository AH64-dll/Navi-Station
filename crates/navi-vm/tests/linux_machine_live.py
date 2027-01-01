"""Agents use Navi OS on Linux through their project link. Needs KVM and a Navi OS disk.

    python3 -B linux_machine_live.py PART --navid target/dist/navid --image navi-os.qcow2 --work DIR

PART is agents, screens, pages, jobs or recovery. Each uses its own Station and VM folder, so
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
import urllib.parse
import urllib.request

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("part", choices=("agents", "screens", "pages", "jobs", "recovery"))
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

    def result(project, name, **arguments):
        messages = [
            dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18", capabilities={},
                                                        clientInfo=dict(name="test", version="1"))),
            dict(method="notifications/initialized"),
            dict(id=2, method="tools/call", params=dict(name=name, arguments=arguments))]
        out = subprocess.run([navid, "mcp", "--project-id", project], env=env, timeout=240, capture_output=True,
                             input="".join(json.dumps(dict(m, jsonrpc="2.0")) + "\n" for m in messages).encode()).stdout
        return next(m for m in map(json.loads, out.splitlines()) if m.get("id") == 2)["result"]

    def tool(project, name, **arguments):
        return result(project, name, **arguments)["content"][0]["text"]

    def screen(project, **arguments):
        """What an agent gets from one use of its screen: the text, the image and whether it failed."""
        for _ in range(8):
            reply = result(project, "navi_os_computer", **arguments)
            text = reply["content"][0]["text"]
            if "still starting" not in text:
                return text, reply["content"][1:], reply["isError"]
        raise AssertionError("Navi OS did not start")

    def act(project, text, *actions, **more):
        view = int(re.search(r"Current view (\d+)", text).group(1))
        return screen(project, view=view, actions=list(actions), **more)

    def run(project, command, **more):
        for _ in range(8):
            text = tool(project, "navi_os_run", command=command, **more)
            if "still starting" not in text:
                return text
        raise AssertionError("Navi OS did not start")

    def watch():
        """What the owner's page shows: each title, whether it is a light browser, and its image."""
        page = subprocess.Popen([navid, "vm", "os", "watch"], env=dict(env, BROWSER="true"), stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True)
        try:
            address = next(line for line in page.stderr if "http://" in line).split()[-1]

            def get(name):
                with urllib.request.urlopen(address + name, timeout=60) as reply:
                    return reply.read()
            rows = json.loads(get("list"))["screens"]
            return {r["title"]: (r["light"], get("view?" + urllib.parse.urlencode(dict(id=r["id"])))) for r in rows}
        finally:
            page.terminate()
            page.wait(20)
            page.stderr.close()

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

        if opts.part == "pages":
            # Web addresses open in Blood Browser, without a screen.
            page = ("<title>Form</title><form onsubmit=\"event.preventDefault();document.cookie='who='+n.value;"
                    "setTimeout(()=>{out.textContent='DONE '+n.value+'|'+b.checked+'|'+r.value},200)\"><label>Name <input id=n>"
                    "</label><label><input type=checkbox id=b> Breakfast</label><label>Room <select id=r><option value=1>Single"
                    "<option value=2>Double</select></label><button>Book now</button></form><p id=out>"
                    "<script>out.textContent='cookie '+document.cookie</script>")
            address = "http://127.0.0.1:8123"
            run(shop, f"cat > form.html <<'X'\n{page}\nX\necho '<input type=password aria-label=Secret>' > login.html\n"
                "setsid python3 -m http.server 8123 --bind 127.0.0.1 >/dev/null 2>&1 &")

            def book(text, name, **more):
                return act(shop, text, {"set": {"name": "Name", "value": name}}, {"click": {"name": "Breakfast"}},
                           {"set": {"name": "Room", "value": "Double"}}, {"click": {"name": "Book now"}},
                           {"expect": "DONE"}, **more)
            text, image, failed = timed("First page, including the browser", lambda: screen(shop, open=f"{address}/form.html"))
            check(not failed and '"Book now"' in text and image[0]["mimeType"] in ("image/jpeg", "image/png"), text)
            old = text
            text, _, failed = timed("Fill in and send a form", lambda: book(text, "Amr é 中文 عمرو"))
            check(not failed and "DONE Amr é 中文 عمرو|true|2" in text and 'value="Double"' in text, text)
            timed("Look again", lambda: screen(shop))
            text, _, failed = act(shop, old, {"click": {"name": "Book now"}})
            check(failed and "Nothing was done" in text, "an old view was accepted")
            text, _, failed = act(shop, text, {"click": {"name": "Nothing"}}, {"click": {"name": "Book now"}})
            check(failed and "Step 1 failed" in text, text)

            done = {}

            def visitor(n):
                text = screen(shop, screen=f"agent-{n}", open=f"{address}/form.html")[0]
                done[n] = text, book(text, f"agent {n}", screen=f"agent-{n}")[0]
            threads = [threading.Thread(target=visitor, args=(n,)) for n in range(8)]

            def together():
                [t.start() for t in threads]
                [t.join() for t in threads]
            timed("Eight agents at once, each opens and sends a form", together)
            check(all(f"DONE agent {n}|true|2" in done[n][1] for n in range(8)), done)
            check(not any("who=" in first for first, _ in done.values()), "agents share cookies")
            # Each browser has child processes, so count everything in their group.
            print("Browsers", run(shop, "cat $(find /sys/fs/cgroup -path '*navi-screen-pages.slice*' -name cgroup.procs) | while "
                                  "read p; do awk '/^Pss:/{print $2}' /proc/$p/smaps_rollup; done | "
                                  "awk '{s+=$1} END {print NR, \"processes,\", int(s/1024), \"MB for nine agents\"}'").split("\n")[-2])
            check("who=Amr" in screen(shop, open=f"{address}/form.html")[0], "the browser forgot its cookie")
            check("No window is open" in screen(second)[0], "another project saw this page")

            # Some things need Chrome, and the reply must say so. The same name can change to it and back.
            text = screen(shop, open=f"{address}/login.html")[0]
            check('"browser":"chrome"' in text, text)
            text, _, failed = act(shop, text, {"set": {"name": "Secret", "value": "hunter2"}})
            check(failed and "does not take passwords" in text, text)
            text = screen(shop, open=f"{address}/login.html", browser="chrome")[0]
            check("DISPLAY=" in text and "DISPLAY=" in act(shop, text, {"set": {"name": "Secret", "value": "hunter2"}})[0], text)
            check("Navi's browser" in screen(shop, open=f"{address}/form.html")[0], "did not return to the light browser")
            rows = json.dumps(cli("os", "history"), ensure_ascii=False)
            check("[screen main]; open http" in rows and "عمرو" not in rows and "hunter2" not in rows, rows[:600])

            # Blood 0.1.14 loses the next page when a page uses cookies or waits for a reply while it is left.
            run(shop, "cat > leave.html <<'X'\n<a href=form.html>Go on</a><script>addEventListener('pagehide', () => {"
                "document.cookie = 'left=1'; const r = new XMLHttpRequest; r.open('GET', 'form.html', false); r.send()})"
                "</script>\nX")
            text = screen(shop, screen="leave", open=f"{address}/leave.html")[0]
            text, _, failed = timed("Leave a page with a link", lambda: act(shop, text, {"click": {"name": "Go on"}},
                                                                            {"click": {"name": "Book now"}}, screen="leave"))
            check(not failed and "Navi's browser" in text and "DONE" in text, text)
            shown = watch()
            check(shown["Web Shop!: leave"][0] and len(shown["Web Shop!: leave"][1]) > 1000, shown.keys())
            screen(shop, screen="leave", close=True)

            # A script that never ends: the page moves to Chrome, and so does the site from then on.
            run(shop, "echo '<button onclick=\"while(!window.chrome){}\">Loop</button>' > loop.html")
            text = screen(shop, screen="loop", open=f"{address}/loop.html")[0]
            text, _, failed = timed("A stuck page opens in Chrome", lambda: act(shop, text, {"click": {"name": "Loop"}},
                                                                               screen="loop"))
            check(not failed and "opened again in Chrome" in text and "DISPLAY=" in text and '"Loop"' in text, text)
            check("before" in screen(shop, screen="loop", open=f"{address}/loop.html")[0], "the site was forgotten")
            text = screen(shop, screen="loop", open=f"{address}/form.html", browser="navi")[0]
            check("Navi's browser" in text, "the choice of the agent was ignored")
            screen(shop, screen="loop", close=True)

            screen(shop, open=f"{address}/form.html", browser="navi")
            run(shop, "pkill -f 'blood-browser mc[p]'; true")
            check("Open the address again" in screen(shop)[0], "a stopped browser was not reported")
            check("Book now" in screen(shop, open=f"{address}/form.html", browser="navi")[0], "the browser did not come back")
            check("Closed" in screen(shop, close=True)[0], "not closed")
            shut_down()
            print("PASS pages")

        if opts.part == "screens":
            # Nothing is prepared: the first use starts the machine and fetches the pinned driver.
            page = ("<title>Form</title><form onsubmit=\"event.preventDefault();document.title='DONE '+n.value+'|'+b.checked"
                    "+'|'+r.value\"><label>Name <input id=n></label><label><input type=checkbox id=b> Breakfast</label>"
                    "<label>Room <select id=r><option>Single<option>Double</select></label><button>Book now</button></form>")
            # A program that refuses a second instance on the same message bus, as most GNOME programs do.
            single = ("import gi; gi.require_version('Gtk','3.0'); from gi.repository import Gtk\n"
                      "a=Gtk.Application(application_id='org.navi.Single')\n"
                      "def go(a):\n w=Gtk.ApplicationWindow(application=a,title='Single'); w.add(Gtk.Button(label='Only me')); "
                      "w.show_all()\na.connect('activate',go); a.run()\n")
            run(shop, f"cat > form.html <<'X'\n{page}\nX\ncat > single.py <<'X'\n{single}X\n"
                "sudo apt-get update -qq; sudo apt-get install -y -qq gir1.2-gtk-3.0", wait_seconds=150)
            folder = "file:///home/pilot/Code/web-shop"
            text, image, failed = timed("First screen, including the driver", lambda: screen(shop, open=f"{folder}/form.html"))
            check(not failed and '"Book now"' in text, text)
            check(image and image[0]["type"] == "image" and image[0]["mimeType"] == "image/jpeg", "no image")

            def fill(text, name, **more):
                return act(shop, text, {"set": {"name": "Name", "value": name}}, {"click": {"name": "Breakfast"}},
                           {"set": {"name": "Room", "value": "Double"}}, {"click": {"name": "Book now"}}, **more)
            text, _, failed = timed("Fill in and send a form", lambda: fill(text, "Amr é 中文 عمرو"))
            check("DONE Amr é 中文 عمرو|true|Double" in text, text)
            _, image, _ = timed("Look again", lambda: screen(shop))
            print("Image", len(image[0]["data"]) * 3 // 4, "bytes, rows", len(text), "characters")
            check(not timed("Look without an image", lambda: screen(shop, image=False))[1], "image was sent")
            # The driver clears a dropdown that already has the wanted option, so Navi leaves that step out.
            text = act(shop, screen(shop)[0], {"set": {"name": "Room", "value": "Double"}}, {"click": {"name": "Book now"}})[0]
            check("|Double" in text and 'chosen="Double"' in text, text)
            text, _, failed = screen(shop, view=1, actions=[{"click": {"name": "Book now"}}])
            check(failed and "No actions sent" in text, "an old view was accepted")

            # Agents that work at the same time, each on its own screen.
            done = {}

            def agent(n):
                text, _, _ = screen(shop, screen=f"agent-{n}", open=f"{folder}/form.html")
                done[n] = fill(text, f"agent {n}", screen=f"agent-{n}")[0]
            threads = [threading.Thread(target=agent, args=(n,)) for n in range(4)]

            def together():
                [t.start() for t in threads]
                [t.join() for t in threads]
            timed("Four agents at once, each opens and sends a form", together)
            check(all(f"DONE agent {n}|true|Double" in done.get(n, "") for n in range(4)), done)
            print("Guest memory", run(shop, "free -m | awk '/Mem/{print $3\" MB used\"}'").split("\n")[-2])

            # Subagents share one link to Navi. A long command of one must not hold up the others.
            messages = [dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18", capabilities={},
                                                                    clientInfo=dict(name="test", version="1"))),
                        dict(method="notifications/initialized"),
                        dict(id=2, method="tools/call", params=dict(name="navi_os_run", arguments=dict(command="sleep 6"))),
                        dict(id=3, method="tools/call", params=dict(name="navi_os_computer", arguments=dict(screen="agent-1")))]
            link = subprocess.Popen([navid, "mcp", "--project-id", shop], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            link.stdin.write("".join(json.dumps(dict(m, jsonrpc="2.0")) + "\n" for m in messages).encode())
            link.stdin.close()
            begun = time.monotonic()
            order = [(json.loads(line)["id"], round(time.monotonic() - begun, 1)) for line in link.stdout]
            link.wait(20)
            print("Replies on one link:", order)
            check([n for n, _ in order] == [1, 3, 2] and order[1][1] < 3, "one agent held up another")

            shown = timed("The owner's page with every screen", watch)
            check({"Web Shop!: main", *(f"Web Shop!: agent-{n}" for n in range(4))} <= shown.keys(), shown.keys())
            check(not any(light or image[:2] != b"\xff\xd8" for light, image in shown.values()), "no live image")

            # The same program opens on both screens, and projects do not see each other's screens.
            for name in ("one", "two"):
                check("Only me" in screen(shop, screen=name, open="python3 single.py")[0], f"no window on screen {name}")
            check("No window is open" in screen(second)[0], "another project saw this screen")

            # Typed text stays out of the owner's history, and pausing works here too.
            rows = json.dumps(cli("os", "history"), ensure_ascii=False)
            check("[screen main]; open file" in rows and "عمرو" not in rows, rows[:600])
            cli("pause")
            check("paused" in screen(shop)[0], "used while paused")
            cli("resume")

            # The driver, the screen and the whole service can end without harm.
            run(shop, "pkill -x cua-driver; true")
            check("DONE Amr" in screen(shop)[0], "driver did not come back")
            run(shop, "pkill -f 'Xvnc :200 '; true")
            time.sleep(1)
            check("No window is open" in screen(shop)[0], "screen did not come back")
            run(shop, "pkill -f '^/usr/bin/python3 -I -$'; true")
            time.sleep(1)
            check("Book now" in screen(shop, open=f"{folder}/form.html")[0], "service did not come back")
            check("Closed" in screen(shop, close=True)[0], "not closed")
            left = run(shop, "sleep 1; pgrep -c Xvnc; ls $XDG_RUNTIME_DIR/navi-screens")
            check("main" not in left and "control.sock" in left, left)
            shut_down()
            print("PASS screens")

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
