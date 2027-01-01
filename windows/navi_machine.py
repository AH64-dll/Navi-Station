"""The always-on Navi OS machine, and how commands reach it.

Agents linked to a project use it without asking. The program that runs the
virtual machine owns the only channel into it, keeps each project to its own
commands and records what ran. Agents talk to it through a private pipe.
"""
import argparse
import base64
import ctypes
from contextlib import contextmanager
from ctypes import wintypes as wt
import json
import msvcrt
from multiprocessing.connection import Client, Listener
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import uuid

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))

import computer
import watch

SCRIPT = 65536
LOG = 2 * 1024**2
MAX_WAIT = 600
UNIT = b"""[Unit]
Description=Navi command channel
After=network.target
[Service]
ImportCredential=navi.live
ExecStart=/usr/bin/python3 -I %d/navi.live 1000
Restart=on-failure
RestartSec=1
OOMScoreAdjust=-500
"""


# ---- Projects ----

@contextmanager
def held(root):
    """Serialize changes to the project list."""
    with (root / "projects.lock").open("a+b") as lock:
        for attempt in range(100):
            try:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if attempt == 99:
                    raise RuntimeError("The project list is busy. Try again.") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def write(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as out:
        json.dump(data, out)
    try:
        for attempt in range(20):
            try:
                os.replace(out.name, path)
                break
            except PermissionError:  # Another program is reading it.
                if attempt == 19:
                    raise
                time.sleep(0.05)
    finally:
        Path(out.name).unlink(missing_ok=True)


def projects(root):
    try:
        data = json.loads((root / "projects.json").read_text("utf-8"))
    except FileNotFoundError:
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and isinstance(v.get("folder"), str)}


def valid(project):
    if not isinstance(project, str) or not re.fullmatch(r"prj-[0-9a-f]{8}", project):
        raise ValueError("Unknown project")
    return project


def register(root, project, name=""):
    """Give a project its own folder in Navi OS the first time an agent uses it."""
    valid(project)
    name = " ".join(str(name).split())[:80]
    with held(root):
        known = projects(root)
        if project not in known:
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or project
            taken = {p["folder"] for p in known.values()}
            known[project] = dict(name=name or project, folder=f"{slug}-{project[4:]}" if slug in taken else slug)
            write(root / "projects.json", known)
        return known[project]


def online(root):
    import navi_os_settings
    return navi_os_settings.load_os_settings(root)["security"]["network_policy"] == "internet"


# ---- History ----

def record(root, entry):
    path = root / "machine-log.jsonl"
    if path.exists() and path.stat().st_size > LOG:
        os.replace(path, root / "machine-log.old.jsonl")
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps(entry) + "\n")


def history(root, count=30):
    """The newest commands, with their outcome once it is known."""
    found = {}
    for name in ("machine-log.old.jsonl", "machine-log.jsonl"):
        try:
            lines = (root / name).read_text("utf-8").splitlines()
        except FileNotFoundError:
            continue
        for line in lines:
            try:
                entry = json.loads(line)
                found.setdefault(entry["id"], {}).update(entry)
            except (ValueError, KeyError):
                continue
    return [e for e in found.values() if "script" in e][-count:][::-1]


def note(root):
    """Why the machine stopped or did not start, if that was not the owner's choice."""
    try:
        return json.loads((root / "machine-error.json").read_text("utf-8"))["error"]
    except (OSError, ValueError, KeyError):
        return None


# ---- Window ----

def qemu_window(pid):
    user = ctypes.WinDLL("user32")
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def look(handle, _):
        owner = wt.DWORD()
        user.GetWindowThreadProcessId(wt.HWND(handle), ctypes.byref(owner))
        if owner.value == pid:
            name = ctypes.create_unicode_buffer(32)
            user.GetClassNameW(wt.HWND(handle), name, 32)
            if name.value == "SDL_app":
                found.append(handle)
        return True

    user.EnumWindows(look, 0)
    return found[0] if found else None


def show_window(pid, visible, wait=0.0):
    """Show or hide the machine's window, and make sure it cannot be closed by accident."""
    user = ctypes.WinDLL("user32")
    user.GetSystemMenu.restype = wt.HMENU
    end = time.monotonic() + wait
    while (handle := qemu_window(pid)) is None:
        if time.monotonic() >= end:
            return False
        time.sleep(0.005)
    handle = wt.HWND(handle)
    user.ShowWindow(handle, 9 if visible else 0)
    # Closing the window would switch the machine off without saving.
    user.EnableMenuItem(wt.HMENU(user.GetSystemMenu(handle, False)), 0xF060, 1)
    if visible:
        user.SetForegroundWindow(handle)
    return True


# ---- The side that owns the machine ----

def arguments(generation):
    """QEMU options that add the channel and the guest service."""
    def credential(name, data):
        return ["-smbios", f"type=11,value=io.systemd.credential.binary:{name}={base64.b64encode(data).decode()}"]

    return [
        "-device", "virtio-serial-pci",
        "-chardev", "pipe,id=live,path=navi-live-" + generation,
        "-device", "virtserialport,chardev=live,name=org.navi.live",
        *credential("navi.live", (here / "guest_live.py").read_bytes()),
        *credential("systemd.extra-unit.navi-live.service", UNIT),
        *credential("systemd.unit-dropin.multi-user.target", b"[Unit]\nWants=navi-live.service\n"),
    ]


class Channel:
    """Requests and replies over the machine's serial port."""

    def __init__(self, generation, pid):
        path = r"\\.\pipe\navi-live-" + generation
        for _ in range(150):
            try:
                self.pipe = open(path, "r+b", buffering=0)  # noqa: SIM115 - closed in close()
                break
            except OSError:
                time.sleep(0.05)
        else:
            raise RuntimeError("The Navi OS command channel did not open")
        self.handle = wt.HANDLE(msvcrt.get_osfhandle(self.pipe.fileno()))
        owner = wt.ULONG()
        if (not ctypes.windll.kernel32.GetNamedPipeServerProcessId(self.handle, ctypes.byref(owner))
                or owner.value != pid):
            self.pipe.close()
            raise RuntimeError("Unexpected owner of the Navi OS command channel")
        self.waiting = {}
        self.lock = threading.Lock()
        self.serial = 0
        self.closed = False
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()
        threading.Thread(target=self.greet, daemon=True).start()

    def greet(self):
        while not self.closed and not self.ready.is_set():
            try:
                self.ask(dict(op="hello"), 3)
                self.ready.set()
            except (OSError, RuntimeError):
                time.sleep(0.2)

    def read(self):
        pending = bytearray()
        size = wt.DWORD()
        try:
            while not self.closed:
                # A blocked read would also block writing, so only read what is there.
                if not ctypes.windll.kernel32.PeekNamedPipe(self.handle, None, 0, None, ctypes.byref(size), None):
                    break
                if not size.value:
                    time.sleep(0.01)
                    continue
                pending += self.pipe.read(size.value)
                while (end := pending.find(b"\n")) >= 0:
                    line = bytes(pending[:end])
                    del pending[:end + 1]
                    try:
                        reply = json.loads(line)
                        slot = self.waiting.pop(reply["ticket"], None)
                    except (ValueError, KeyError, TypeError):
                        continue  # The guest is not trusted to send valid messages.
                    if slot:
                        slot[1] = reply
                        slot[0].set()
                if len(pending) > 1024**2:
                    pending.clear()
        except OSError:
            pass
        self.fail()

    def fail(self):
        """Forget what the guest was doing, for example because it restarted."""
        self.ready.clear()
        for slot in [self.waiting.pop(k) for k in list(self.waiting)]:
            slot[0].set()

    def restarted(self):
        self.fail()
        threading.Thread(target=self.greet, daemon=True).start()

    def ask(self, request, timeout):
        slot = [threading.Event(), None]
        with self.lock:
            if self.closed:
                raise RuntimeError("Navi OS is shutting down")
            self.serial += 1
            ticket = self.serial
            self.waiting[ticket] = slot
            self.pipe.write(json.dumps(dict(request, ticket=ticket)).encode() + b"\n")
        slot[0].wait(timeout)
        self.waiting.pop(ticket, None)
        if slot[1] is None:
            raise RuntimeError("Navi OS did not answer. It may be restarting or very busy.")
        if "error" in slot[1]:
            raise RuntimeError(str(slot[1]["error"])[:500])
        return slot[1]

    def close(self):
        self.closed = True
        self.thread.join(2)
        self.fail()
        self.pipe.close()


class Machine:
    """Serves local requests while the machine runs."""

    def __init__(self, root, generation, pid):
        self.root = root
        self.generation = generation
        self.pid = pid
        self.channel = Channel(generation, pid)
        self.owners = {}
        self.finished = set()
        self.stopping = False
        self.network = None
        self.stamp = None
        key = secrets.token_bytes(32)
        address = r"\\.\pipe\navi-machine-" + secrets.token_hex(16)
        self.listener = Listener(address, "AF_PIPE", authkey=key)
        write(root / "machine.key", dict(generation=generation, address=address, key=key.hex()))
        threading.Thread(target=self.listen, daemon=True).start()

    def listen(self):
        while not self.channel.closed:
            try:
                connection = self.listener.accept()
            except Exception:  # A client that failed to prove itself, or went away.
                if self.channel.closed:
                    return
                time.sleep(0.02)
                continue
            threading.Thread(target=self.answer, args=(connection,), daemon=True).start()

    def answer(self, connection):
        with connection:
            try:
                request = connection.recv_bytes(512 * 1024)
            except (OSError, EOFError):
                return
            try:
                reply = self.handle(json.loads(request))
            except Exception as exc:
                reply = dict(error=str(exc) or type(exc).__name__)
            try:
                connection.send_bytes(json.dumps(reply).encode())
            except OSError:
                pass

    def handle(self, request):
        op = request["op"]
        if op == "window":
            return dict(shown=show_window(self.pid, bool(request["show"]), 2))
        if op == "watch":
            if self.stopping or not self.channel.ready.is_set():
                return dict(screens=[])
            return computer.look(self.channel.ask, request["watch"], projects(self.root))
        project = valid(request["project"])
        wait = min(MAX_WAIT, max(0, float(request.get("wait", 0))))
        if op != "stop":
            if os.path.lexists(self.root / ".paused"):
                raise RuntimeError("The user paused virtual machine work in Navi")
            if project not in projects(self.root):
                raise RuntimeError("Unknown project")
        if self.stopping:
            raise RuntimeError("Navi OS is shutting down")
        if op == "run":
            script = request["script"]
            if not isinstance(script, str) or not script.strip() or len(script.encode()) > SCRIPT or "\0" in script:
                raise ValueError("The command must be text of at most 64 KiB")
            start = time.monotonic()
            if not self.channel.ready.wait(wait):
                return dict(starting=True)
            wait = max(1, wait - (time.monotonic() - start))
            ident = secrets.token_hex(6)
            self.owners[ident] = project
            record(self.root, dict(id=ident, project=project, at=int(time.time()), script=script[:2000]))
            message = dict(op="run", id=ident, script=script, wait=wait,
                           folder=projects(self.root)[project]["folder"])
        elif op == "screen":
            if not self.channel.ready.wait(wait):
                return dict(starting=True)
            return computer.serve(self.channel.ask, project, projects(self.root)[project]["folder"],
                                  request["request"], lambda entry: record(self.root, entry))
        elif op in ("read", "stop"):
            ident = request["command"]
            if self.owners.get(ident) != project:
                raise RuntimeError("That command is no longer available. Navi OS may have restarted since.")
            message = dict(op=op, id=ident, wait=wait)
        else:
            raise ValueError("Unknown request")
        reply = self.channel.ask(message, wait + 30)
        result = {k: reply.get(k) for k in ("running", "exit", "stopped", "elapsed_ms", "output")}
        result["output"] = str(result["output"] or "")[:200000]
        result["command"] = ident
        if not result["running"] and ident not in self.finished:
            self.finished.add(ident)
            record(self.root, dict(id=ident, exit=result["exit"], stopped=result["stopped"],
                                   elapsed_ms=result["elapsed_ms"]))
        return result

    def tick(self, command):
        """Apply changed settings. The caller owns the QEMU monitor."""
        try:
            stamp = (self.root / "navi-os-settings.json").stat().st_mtime_ns
        except FileNotFoundError:
            stamp = 0
        if stamp == self.stamp:
            return
        wanted = online(self.root)
        if wanted != self.network:
            command("set_link", name="net0", up=wanted)
            self.network = wanted
        self.stamp = stamp

    def close(self):
        (self.root / "machine.key").unlink(missing_ok=True)
        self.channel.close()
        self.listener.close()


# ---- The side that asks ----

def call(root, request, timeout=40):
    """Send one request to the running machine. Returns None when it is off."""
    try:
        info = json.loads((root / "machine.key").read_text("utf-8"))
        connection = Client(info["address"], "AF_PIPE", authkey=bytes.fromhex(info["key"]))
    except (FileNotFoundError, ValueError, EOFError, ConnectionError):
        return None
    with connection:
        connection.send_bytes(json.dumps(request).encode())
        if not connection.poll(timeout):
            raise RuntimeError("Navi OS did not answer in time")
        reply = json.loads(connection.recv_bytes(4 * 1024**2))
    if "error" in reply:
        raise RuntimeError(reply["error"])
    return reply


def station(op, **params):
    raw = subprocess.run([here.parent / "navid.exe", "rpc", json.dumps(dict(op=op, params=params))],
                         capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        reply = json.loads(raw.stdout)
    except ValueError:
        raise RuntimeError("Navi Console is not running. Open it and try again.") from None
    if not reply.get("ok"):
        raise RuntimeError(reply.get("error") or "Navi Console refused the request")
    return reply["result"]


def started(root, wait):
    """Start the machine if needed. Returns the reason when it cannot start."""
    if (root / "machine.key").exists() and call_alive(root):
        return
    problem = root / "machine-error.json"
    problem.unlink(missing_ok=True)
    # The station starts it, so it does not end with the agent that asked first.
    station("navi_os_start")
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if problem.exists():
            raise RuntimeError(json.loads(problem.read_text("utf-8"))["error"])
        if (root / "machine.key").exists() and call_alive(root):
            return
        time.sleep(0.2)


def call_alive(root):
    import t3_browser
    return t3_browser.current(True)["state"] == "running"


def run(root, project, wait, **request):
    """Send a command or a screen request, and turn the machine on first if needed."""
    valid(project)
    import os_image
    if not os_image.find(root):
        raise RuntimeError("Navi OS is not installed. The user can add it with Navi Setup.")
    if project not in projects(root):
        found = [p for p in station("status", sections=["projects"])["projects"] if p["id"] == project]
        if not found:
            raise ValueError("Unknown project")
        register(root, project, found[0]["name"])
    if os.path.lexists(root / ".paused"):
        raise RuntimeError("The user paused virtual machine work in Navi")
    start = time.monotonic()
    started(root, wait)
    left = max(0, wait - (time.monotonic() - start))
    limit = left + (60 if request["op"] == "run" else 3 * computer.LONGEST)
    reply = call(root, dict(request, project=project, wait=left), limit)
    return reply or dict(starting=True)


def main():
    import t3_browser
    root = t3_browser.root
    parser = argparse.ArgumentParser(prog="navid vm os", allow_abbrev=False)
    parser.add_argument("command", choices=("run", "screen", "read", "stop", "projects", "show", "hide", "watch",
                                            "history", "state"))
    parser.add_argument("--project-id")
    parser.add_argument("--id")
    parser.add_argument("--wait", type=float, default=45)
    opts = parser.parse_args()
    if not root.is_absolute() or root.resolve() != root:
        parser.error("Expected a local VM profile")
    root.mkdir(parents=True, exist_ok=True)
    wait = min(MAX_WAIT, max(0, opts.wait))
    if opts.command == "projects":
        return projects(root)
    if opts.command == "history":
        return history(root)
    if opts.command == "state":
        return t3_browser.current(True)
    if opts.command in ("show", "hide"):
        reply = call(root, dict(op="window", show=opts.command == "show"))
        if reply is None:
            raise RuntimeError("Navi OS is not running")
        return reply
    if opts.command == "watch":
        return watch.watch(lambda wanted: call(root, dict(op="watch", watch=wanted), 90),
                           lambda: started(root, MAX_WAIT))
    if opts.command == "run":
        script = sys.stdin.buffer.read(SCRIPT + 1).decode("utf-8")
        return run(root, opts.project_id, wait, op="run", script=script)
    if opts.command == "screen":
        request = computer.check(json.loads(sys.stdin.buffer.read(computer.LIMIT + 1)))
        return run(root, opts.project_id, wait, op="screen", request=request)
    if not re.fullmatch(r"[0-9a-f]{12}", opts.id or ""):
        parser.error("Choose --id")
    reply = call(root, dict(op=opts.command, project=opts.project_id, command=opts.id, wait=wait), wait + 60)
    if reply is None:
        raise RuntimeError("Navi OS is not running, so that command has ended")
    return reply


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
