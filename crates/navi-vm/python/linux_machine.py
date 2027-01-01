"""Navi OS on Linux: the machine that stays on for agents, and one-off jobs beside it.

The Windows counterpart is windows/navi_machine.py. Both speak to the same guest
service (guest_live.py), so one disk image works on both. Here QEMU runs directly
under KVM. Its control channels are inherited socket pairs, which no other
program can open, and it ends with the program that started it.
"""
import argparse
import base64
from contextlib import contextmanager
import ctypes
import fcntl
import hashlib
import ipaddress
import json
from multiprocessing.connection import Client, Listener
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid

import assignments
import bootstrap
import certificates
import computer
import gate
import monitor
import navi_os_settings
import net_guard
import os_image
import overlay
import preflight
import station
import tuning
import watch
from console_disk import ConsoleDisk

here = Path(__file__).resolve().parent
LABEL = "Navi OS"
SCRIPT = 65536
LOG = 2 * 1024**2
MAX_WAIT = 600
MIB = 1024**2
LOW_MEMORY = 1500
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
BOOT = "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module('control',run_name='__main__')"
MISSING = "Navi OS is not installed. Link its disk with: navid vm os link --image /path/to/navi-os.qcow2"


class Busy(RuntimeError):
    """Another job has the machine. Waiting can help."""


@contextmanager
def held(path, message, attempts=10):
    with path.open("a") as lock:
        for attempt in range(attempts):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if attempt == attempts - 1:
                    raise Busy(message) from None
                time.sleep(0.05)
        yield


def write(path, data):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as out:
        json.dump(data, out)
    try:
        os.replace(out.name, path)
    finally:
        Path(out.name).unlink(missing_ok=True)


def image(root):
    found = os_image.find(root)
    if not found:
        raise RuntimeError(MISSING)
    return found


# ---- Projects and history ----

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
    with held(root / "projects.lock", "The project list is busy. Try again.", 100):
        known = projects(root)
        if project not in known:
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or project
            taken = {p["folder"] for p in known.values()}
            known[project] = dict(name=name or project, folder=f"{slug}-{project[4:]}" if slug in taken else slug)
            write(root / "projects.json", known)
        return known[project]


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


def current(root):
    """State of the saved machine. Its lock ends with the program that runs it."""
    with (root / "machine.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                return json.loads((root / "machine.json").read_text("utf-8"))
            except (FileNotFoundError, ValueError):
                return {"state": "initializing"}
    return dict(state="stopped", **({"error": reason} if (reason := note(root)) else {}))


# ---- QEMU ----

def local_addresses():
    """Every IPv4 address of this PC, including public ones."""
    found, last = set(), None
    for line in Path("/proc/net/fib_trie").read_text().splitlines():
        parts = line.split()
        if parts[:1] == ["|--"]:
            last = parts[1]
        elif parts[-2:] == ["host", "LOCAL"] and last:
            found.add(ipaddress.ip_address(last))
    return found


class Guard(net_guard.Guard):
    """The same filter over inherited sockets. Nothing else can connect to it."""

    def __init__(self):
        self.listeners = []
        outward, self.out = socket.socketpair()
        inward, self.back = socket.socketpair()
        self.sockets = [outward, inward]
        self.blocked = 0
        self.local = local_addresses()
        self.checked = time.monotonic()

    def arguments(self):
        return [
            "-chardev", f"socket,id=guardout,fd={self.out.fileno()}",
            "-chardev", f"socket,id=guardin,fd={self.back.fileno()}",
            "-object", "filter-redirector,id=guard,netdev=net0,queue=rx,outdev=guardout,indev=guardin",
        ]

    def start(self):
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        self.pump(*self.sockets)

    def check(self, frame):
        # The PC can move to another network while the machine stays on.
        if time.monotonic() - self.checked > 5:
            self.local = local_addresses()
            self.checked = time.monotonic()
        return super().check(frame)

    def close(self):
        for item in self.sockets:
            try:
                item.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        super().close()


class Monitor:
    """QEMU's control channel. Events are handled while waiting for an answer."""

    def __init__(self, sock, on_event):
        self.sock = sock
        self.sock.settimeout(15)
        self.pending = bytearray()
        self.on_event = on_event
        if "QMP" not in self.receive():
            raise RuntimeError("Invalid QEMU greeting")
        self("qmp_capabilities")

    def receive(self):
        while True:
            while (end := self.pending.find(b"\n")) < 0:
                try:
                    chunk = self.sock.recv(65536)
                except TimeoutError:
                    raise RuntimeError("QEMU did not answer") from None
                except OSError:
                    chunk = b""
                if not chunk:
                    raise RuntimeError(f"{LABEL} stopped unexpectedly")
                self.pending += chunk
            message = json.loads(bytes(self.pending[:end]))
            del self.pending[:end + 1]
            if "event" not in message:
                return message
            self.on_event(message)

    def __call__(self, op, **arguments):
        try:
            self.sock.sendall(json.dumps(dict(execute=op, arguments=arguments)).encode() + b"\n")
        except OSError:
            raise RuntimeError(f"{LABEL} stopped unexpectedly") from None
        reply = self.receive()
        if "error" in reply:
            raise RuntimeError(f"QEMU refused {op}: {reply['error'].get('desc', '')}")
        return reply["return"]


def confined(nice):
    """End QEMU with this program, and keep background work out of the way."""
    libc = ctypes.CDLL(None, use_errno=True)
    parent = os.getpid()

    def prepare():
        libc.prctl(1, signal.SIGKILL, 0, 0, 0)  # PR_SET_PDEATHSIG
        if os.getppid() != parent:
            os._exit(1)
        os.nice(nice)

    return prepare


def storage_arguments(bus, disk):
    drive = ["-drive", f"file={str(disk).replace(',', ',,')},format=qcow2,if=none,id=rootdisk"
             + ("" if bus == "ide" else ",discard=unmap")]
    return drive + {
        "virtio-blk": ["-device", "virtio-blk-pci,drive=rootdisk,bootindex=1"],
        "virtio-scsi": ["-device", "virtio-scsi-pci,id=scsi0",
                        "-device", "scsi-hd,bus=scsi0.0,drive=rootdisk,bootindex=1"],
        "ide": ["-device", "ide-hd,bus=ide.1,drive=rootdisk,bootindex=1"],
    }["virtio-scsi" if bus == "auto" else bus]


def credential(name, data):
    return ["-smbios", f"type=11,value=io.systemd.credential.binary:{name}={base64.b64encode(data).decode()}"]


def admit(root):
    """Check this PC and size the machine from the memory that is free now."""
    preflight.require_storage(root)
    if not preflight._kvm():
        raise RuntimeError("Navi OS needs KVM. Turn on virtualization in the firmware and check access to /dev/kvm.")
    config = navi_os_settings.load_os_settings(root)["virtual_machine"]
    prefs = tuning.load(root)
    free = monitor.usable()
    cpus, ram, reserve = tuning.os_plan(prefs, free, free, monitor._meminfo_mib("MemTotal:"), monitor.cpu_count(),
                                        config["host_reserve_mib"], config["power_policy"])
    return dict(cpus=cpus, ram=ram, reserve=reserve, dynamic=prefs["dynamic"], bus=config["storage_bus"],
                nice=0 if config["power_policy"] == "performance" else 5)


class Qemu:
    """One running QEMU process and its control channel."""

    def __init__(self, plan, disk, extra, log, inherited=(), guard=None):
        ours, theirs = socket.socketpair()
        self.guest_shutdown = False
        self.stopping = False
        self.on_reset = None
        arguments = [
            "qemu-system-x86_64", "-S", "-machine", "q35,accel=kvm", "-cpu", "host",
            "-smp", f"{plan['cpus']},sockets=1,cores={plan['cpus']},threads=1", "-m", str(plan["ram"]),
            "-nodefaults", "-no-user-config", "-nic", "none", "-serial", "none", "-monitor", "none",
            "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
            "-chardev", f"socket,id=qmp,fd={theirs.fileno()}", "-mon", "chardev=qmp,mode=control",
            "-rtc", "base=utc,clock=host", "-device", "VGA",
            "-object", "rng-builtin,id=rng0", "-device", "virtio-rng-pci,rng=rng0",
            # Linux takes back pages the guest freed, without waiting for it to close.
            "-device", "virtio-balloon-pci,id=balloon0,deflate-on-oom=on,free-page-reporting=on",
            *storage_arguments(plan["bus"], disk), *extra,
        ]
        fds = [theirs, *inherited]
        try:
            with log.open("wb") as out:
                self.proc = subprocess.Popen(arguments, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=out,
                                             pass_fds=[s.fileno() for s in fds], start_new_session=True,
                                             preexec_fn=confined(plan["nice"]))
        except BaseException:
            ours.close()
            raise
        finally:
            for item in fds:
                item.close()
        self.sock = ours
        self.log = log
        if guard:
            guard.start()
        try:
            self.command = Monitor(ours, self.event)
        except BaseException as exc:
            self.close()
            reason = log.read_text(errors="replace").strip()[-480:]
            raise RuntimeError(reason or str(exc)) from None

    def event(self, message):
        reason = message.get("data", {}).get("reason")
        if message["event"] == "RESET" and self.on_reset:
            self.on_reset()
        if message["event"] == "SHUTDOWN":
            self.guest_shutdown |= reason == "guest-shutdown" or (reason == "guest-reset" and self.stopping)

    def balance(self, plan, floor=tuning.OS_FLOOR):
        """Give memory back while this PC is short of it."""
        actual = self.command("query-balloon")["actual"] // MIB
        if plan["dynamic"] and floor <= actual <= plan["ram"]:
            target = tuning.balance(actual, plan["ram"], monitor.usable(), floor, plan["reserve"])
            if target != actual:
                self.command("balloon", value=target * MIB)
        return actual

    def close(self):
        self.sock.close()
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()


# ---- The side that owns the saved machine ----

class Channel:
    """Requests and replies over the machine's serial port."""

    def __init__(self, sock):
        self.sock = sock
        # A guest that stopped reading must not block every later request.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("ll", 10, 0))
        self.waiting = {}
        self.lock = threading.Lock()
        self.serial = 0
        self.closed = False
        self.ready = threading.Event()
        threading.Thread(target=self.read, daemon=True).start()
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
        try:
            while chunk := self.sock.recv(65536):
                pending += chunk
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
                if len(pending) > MIB:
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
            self.sock.sendall(json.dumps(dict(request, ticket=ticket)).encode() + b"\n")
        slot[0].wait(timeout)
        self.waiting.pop(ticket, None)
        if slot[1] is None:
            raise RuntimeError("Navi OS did not answer. It may be restarting or very busy.")
        if "error" in slot[1]:
            raise RuntimeError(str(slot[1]["error"])[:500])
        return slot[1]

    def close(self):
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.fail()
        self.sock.close()


class Machine:
    """Serves local requests while the machine runs."""

    def __init__(self, root, generation, sock, folder):
        self.root = root
        self.channel = Channel(sock)
        self.folder = folder
        self.owners = {}
        self.finished = set()
        self.stopping = False
        self.network = None
        self.stamp = None
        key = secrets.token_bytes(32)
        address = str(folder / "machine.sock")
        self.listener = Listener(address, "AF_UNIX", authkey=key)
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
        if op == "watch":
            if self.stopping or not self.channel.ready.is_set():
                return dict(screens=[])
            return computer.look(self.channel.ask, request["watch"], projects(self.root))
        project = valid(request["project"])
        wait = min(MAX_WAIT, max(0, float(request.get("wait", 0))))
        if op != "stop":
            if gate.paused(self.root):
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
        wanted = navi_os_settings.load_os_settings(self.root)["security"]["network_policy"] == "internet"
        if wanted != self.network:
            command("set_link", name="net0", up=wanted)
            self.network = wanted
        self.stamp = stamp

    def close(self):
        (self.root / "machine.key").unlink(missing_ok=True)
        self.channel.close()
        self.listener.close()


def runtime_folder():
    """A short private path. Socket names are limited to about 100 characters."""
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(tempfile.mkdtemp(prefix="navi-os-", dir=base if os.path.isdir(base) else None))


def session(root, generation, recovery, asked):
    """Run the saved machine until it is shut down, then save its disk."""
    base = image(root)
    plan = admit(root)
    budget = min(16 * 1024**3, shutil.disk_usage(root).free // 2)
    if budget < 1024**3:
        raise RuntimeError("Not enough free space for Navi OS")
    disk = ConsoleDisk(root, "qemu-img", base)
    pending = disk.start(recovery, budget)
    budget += pending.stat().st_size
    folder = runtime_folder()
    guard = Guard()
    ours, theirs = socket.socketpair()
    machine = qemu = None
    low = powerdown = None
    stop = root / ("stop-" + generation)
    live = dict(state="running", generation=generation, pid=os.getpid(), cpus=plan["cpus"], ceiling_mib=plan["ram"],
                dynamic=plan["dynamic"], image=str(base), ready=False, network=None, display=str(folder / "screen.sock"))
    try:
        qemu = Qemu(plan, pending, [
            "-no-shutdown", "-name", LABEL, "-vnc", f"unix:{folder / 'screen.sock'}",
            "-netdev", "user,id=net0,ipv6=off", "-device", "virtio-net-pci,netdev=net0", *guard.arguments(),
            "-device", "virtio-serial-pci", "-chardev", f"socket,id=live,fd={theirs.fileno()}",
            "-device", "virtserialport,chardev=live,name=org.navi.live",
            *credential("navi.live", (here / "guest_live.py").read_bytes()),
            *credential("systemd.extra-unit.navi-live.service", UNIT),
            *credential("systemd.unit-dropin.multi-user.target", b"[Unit]\nWants=navi-live.service\n"),
        ], root / "machine-qemu.log", [theirs, guard.out, guard.back], guard)
        command = qemu.command
        machine = Machine(root, generation, ours, folder)
        qemu.on_reset = machine.channel.restarted
        machine.tick(command)
        command("cont")
        last = shown = None
        while True:
            if command("query-status")["status"] == "shutdown":
                command("quit")
                qemu.proc.wait(15)
                break
            machine.tick(command)
            live.update(network=machine.network, ready=machine.channel.ready.is_set())
            free = monitor.usable()
            space = shutil.disk_usage(root).free
            if not low and (pending.stat().st_size > budget or space < 1024**3 or free < LOW_MEMORY):
                # Shut down properly while there is still room to, so nothing is lost.
                low = "memory" if free < LOW_MEMORY else "disk space"
            if low and (free < 400 or space < 256 * MIB):
                raise RuntimeError(f"Navi OS was stopped because this PC ran out of {low}")
            if (low or asked.is_set() or stop.exists()) and powerdown is None:
                machine.stopping = qemu.stopping = True
                command("set-action", reboot="shutdown")
                command("system_powerdown")
                powerdown = time.monotonic()
                live["state"] = "stopping"
            if powerdown and time.monotonic() - powerdown > 180:
                raise RuntimeError("Navi OS did not shut down in time. Its disk was kept for recovery.")
            if last is None or time.monotonic() - last > 5:
                last = time.monotonic()
                live.update(memory_mib=qemu.balance(plan), available_mib=free, disk_bytes=pending.stat().st_size)
            if live != shown:
                write(root / "machine.json", live)
                shown = dict(live)
            time.sleep(0.5)
        if not qemu.guest_shutdown or qemu.proc.returncode:
            raise RuntimeError("Navi OS did not confirm its shutdown. Its disk was kept for recovery.")
        disk.commit()
        return low
    finally:
        if machine:
            machine.close()
        if qemu:
            qemu.close()
        guard.close()
        for item in (ours, theirs, guard.out, guard.back):
            item.close()
        stop.unlink(missing_ok=True)
        shutil.rmtree(folder, ignore_errors=True)


def serve(root, recovery=None):
    """Own the saved machine in the foreground. `start` runs this in the background."""
    asked = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, lambda *_: asked.set())
    with held(root / "machine.lock", "Navi OS is already on."):
        generation = uuid.uuid4().hex
        # A session that was killed leaves its sockets behind.
        try:
            old = Path(json.loads((root / "machine.key").read_text("utf-8"))["address"]).parent
            if old.name.startswith("navi-os-"):
                shutil.rmtree(old, ignore_errors=True)
        except (OSError, ValueError, KeyError):
            pass
        for name in ("machine.key", "machine-error.json"):
            (root / name).unlink(missing_ok=True)
        write(root / "machine.json", dict(state="starting", generation=generation))
        try:
            if gate.paused(root):
                raise RuntimeError("The user paused virtual machine work in Navi")
            low = session(root, generation, recovery, asked)
            if low:
                write(root / "machine-error.json", dict(
                    error=f"Navi OS shut down because this PC was low on {low}. Your changes were saved.",
                    at=int(time.time())))
            return dict(saved=True, low_on=low)
        except Exception as exc:
            write(root / "machine-error.json", dict(error=str(exc)[:500], at=int(time.time())))
            raise
        finally:
            (root / "machine.json").unlink(missing_ok=True)


# ---- One-off jobs ----

def one_off(root, binary, rust, task):
    """Run one claimed job in an offline machine that is deleted afterwards."""
    with held(root / "browser.lock", "The virtual machine is busy. Wait for the current job to finish."):
        base = image(root)
        plan = admit(root)
        if not (preflight._vsock() and os.access("/dev/vhost-vsock", os.R_OK | os.W_OK)):
            raise RuntimeError("Navi OS jobs need /dev/vhost-vsock. Load it with: sudo modprobe vhost_vsock")
        budget = min(4 * 1024**3, shutil.disk_usage(root).free // 2)
        if budget < 768 * MIB:
            raise RuntimeError("Not enough free space for a Navi OS job")
        generation = uuid.uuid4().hex
        folder = root / generation
        kind, goal = assignments.claim(root, task, generation)
        state, qemu = "review", None
        try:
            if kind not in ("shell", "fixture"):
                raise ValueError("Expected a shell or browser job")
            certificates.issue(folder)
            (folder / "generation.txt").write_text(generation)
            overlay.overlay(base, folder / "run.qcow2")
            bootstrap.seed(folder / "guest.iso", folder / "guest", binary, here, generation,
                           os_seed=dict(navi_os_version="0.1.0", profile="worker", network_policy="isolated"))
            cid = secrets.randbelow(2**30) + 3
            started = time.monotonic()
            qemu = Qemu(plan, folder / "run.qcow2", [
                "-display", "none", "-device", f"vhost-vsock-pci,guest-cid={cid}",
                "-drive", f"file={str(folder / 'guest.iso').replace(',', ',,')},if=none,format=raw,id=seed,readonly=on",
                "-device", "ide-cd,drive=seed,bus=ide.0",
                # Navi OS skips its desktop when it sees this credential.
                "-smbios", "type=11,value=io.systemd.credential:navi.job=1",
            ], folder / "qemu.log")
            qemu.command("cont")
            job = dict(id=task, kind=kind, goal=goal, generation=generation, deadline=int(time.time()) + 210)
            outcome = {}

            def send():
                try:
                    outcome["receipt"] = rust("send", folder, str(cid), data=job, timeout=240)
                except Exception as exc:
                    outcome["error"] = exc

            worker = threading.Thread(target=send, daemon=True)
            worker.start()
            last = time.monotonic()
            while worker.is_alive():
                qemu.command("query-status")
                if monitor.usable() < LOW_MEMORY:
                    raise RuntimeError("The job was stopped because this PC was low on memory")
                if (folder / "run.qcow2").stat().st_size > budget:
                    raise RuntimeError("The job was stopped because it wrote too much data")
                if time.monotonic() - last > 5:
                    last = time.monotonic()
                    qemu.balance(plan)
                worker.join(0.5)
            if "error" in outcome:
                raise outcome["error"]
            receipt = dict(outcome["receipt"], seconds=round(time.monotonic() - started, 1))
            if kind == "shell":
                receipt.update(json.loads((folder / f"{task}.json").read_text("utf-8")))
            try:
                qemu.command("system_powerdown")
                qemu.proc.wait(15)
            except (RuntimeError, subprocess.TimeoutExpired):
                pass  # Nothing in this machine is kept.
            state = "completed" if receipt.get("exit", 0) == 0 else "review"
            return receipt
        except Exception as exc:
            folder.mkdir(mode=0o700, exist_ok=True)
            path = folder / f"{task}.json"
            if not path.exists():
                path.write_text(json.dumps(dict(error=str(exc)[:2000])), "utf-8")
            raise
        finally:
            if qemu:
                qemu.close()
            for name in ("run.qcow2", "guest.iso"):
                (folder / name).unlink(missing_ok=True)
            for name in ("host", "guest"):
                shutil.rmtree(folder / name, ignore_errors=True)
            assignments.finish(root, task, state)


def python_job(root, commands, task):
    """Use whichever Navi Mini slot is free."""
    waiting, reason = False, None
    for slot in ("1", "2"):
        try:
            return commands(["mini", "--confirm", "--task", task, "--slot", slot])
        except (RuntimeError, BlockingIOError) as exc:
            if assignments.recent(root, 1, task)["state"] != "queued":
                raise
            reason = exc
            waiting |= isinstance(exc, BlockingIOError) or any(
                word in str(exc) for word in ("Another Mini", "admission busy", "concurrent Mini"))
    if waiting:
        raise Busy("Both Navi Mini machines are busy") from None
    raise reason


def job(root, binary, rust, commands, task):
    """Run a job for an agent. Wait for a free machine, and record why it could not start."""
    end = time.monotonic() + 600
    while True:
        try:
            gate.check_allowed(root, "dispatch")
            row = assignments.recent(root, 1, task)
            if row["state"] != "queued":
                raise ValueError("Task has already been claimed or closed")
            if row["kind"] == "python":
                return python_job(root, commands, task)
            result = one_off(root, binary, rust, task)
            station.notify(root, task)
            return result
        except Exception as exc:
            if assignments.recent(root, 1, task)["state"] != "queued":
                station.notify(root, task)
                raise
            if isinstance(exc, Busy) and time.monotonic() < end:
                time.sleep(2)
                continue
            folder = root / "not-started"
            folder.mkdir(mode=0o700, exist_ok=True)
            write(folder / f"{task}.json", dict(error=str(exc)[:2000]))
            assignments.finish(root, task, "cancelled")
            raise


def outcome(root, task):
    """What happened to one job, including its output. Used by linked agents."""
    row = assignments.recent(root, 1, task)
    result = {k: row[k] for k in ("id", "kind", "state", "created", "updated")}
    result["project_id"] = row["project"]
    if row["state"] == "queued":
        return dict(result, goal=row["goal"])
    reason = root / "not-started" / f"{row['id']}.json"
    if row["state"] == "cancelled" and reason.is_file():
        return dict(result, error=json.loads(reason.read_bytes())["error"])
    generation = row["generation"]
    if not generation or uuid.UUID(hex=generation).hex != generation:
        return result
    path = root / generation / f"{row['id']}.json"
    if path.resolve() == path and path.is_file() and path.stat().st_size <= MIB:
        data = json.loads(path.read_bytes())
        result.update({k: data[k] for k in ("exit", "timed_out", "output", "elapsed_ms", "error") if k in data})
    return result


# ---- The side that asks ----

def launch(binary, arguments, name):
    """Run in the background, so the work does not end with the agent that asked.

    A service of its own also survives a restart of Station, and lets the machine
    save its disk when the user logs out.
    """
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "NAVI_VM_ROOT", "NAVI_STATION_SOCKET", "NAVI_OS_BASE")
           if os.environ.get(k)}
    env.update(NAVI_VM_BINARY=str(binary), XDG_RUNTIME_DIR=runtime)
    command = [sys.executable, "-I", "-B", "-c", BOOT, str(here), "os", *arguments]
    if runner := shutil.which("systemd-run"):
        unit = f"navi-{name}-{secrets.token_hex(4)}"
        try:
            done = subprocess.run(
                [runner, "--user", "--quiet", "--collect", "--no-ask-password", "--unit", unit,
                 "--description", "Navi OS", "--property", "KillMode=mixed", "--property", "TimeoutStopSec=200",
                 *[f"--setenv={k}={v}" for k, v in env.items()], "--", *command],
                env=dict(os.environ, XDG_RUNTIME_DIR=runtime), stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
            if done.returncode == 0:
                return unit
        except (OSError, subprocess.TimeoutExpired):
            pass
    subprocess.Popen(command, env=env, cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return None


def call(root, request, timeout=40):
    """Send one request to the running machine. Returns None when it is off."""
    try:
        info = json.loads((root / "machine.key").read_text("utf-8"))
        connection = Client(info["address"], "AF_UNIX", authkey=bytes.fromhex(info["key"]))
    except (FileNotFoundError, ValueError, EOFError, ConnectionError):
        return None
    with connection:
        connection.send_bytes(json.dumps(request).encode())
        if not connection.poll(timeout):
            raise RuntimeError("Navi OS did not answer in time")
        reply = json.loads(connection.recv_bytes(4 * MIB))
    if "error" in reply:
        raise RuntimeError(reply["error"])
    return reply


def project_name(project):
    path = os.environ.get("NAVI_STATION_SOCKET")
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(15)
            client.connect(path or "")
            client.sendall(b'{"op":"status","params":{"sections":["projects"]}}\n')
            with client.makefile("rb") as stream:
                reply = json.loads(stream.readline(8 * MIB))
    except (OSError, ValueError):
        raise RuntimeError("Navi Station is not running. Open it and try again.") from None
    for row in reply.get("result", {}).get("projects", []):
        if row["id"] == project:
            return row["name"]
    raise ValueError("Unknown project")


def start(root, binary, wait, recovery=None):
    """Start the machine if needed. Raises the reason when it cannot start."""
    if current(root)["state"] in ("running", "stopping"):
        return
    image(root)
    problem = root / "machine-error.json"
    problem.unlink(missing_ok=True)
    launch(binary, ["serve", *([f"--{recovery}"] if recovery else [])], "os")
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if problem.exists():
            raise RuntimeError(note(root))
        if (root / "machine.key").exists() and current(root)["state"] == "running":
            return
        time.sleep(0.2)


def run(root, binary, project, wait, **request):
    """Send a command or a screen request, and turn the machine on first if needed."""
    valid(project)
    image(root)
    if project not in projects(root):
        register(root, project, project_name(project))
    if gate.paused(root):
        raise RuntimeError("The user paused virtual machine work in Navi")
    begun = time.monotonic()
    start(root, binary, wait)
    left = max(0, wait - (time.monotonic() - begun))
    limit = left + (60 if request["op"] == "run" else 3 * computer.LONGEST)
    return call(root, dict(request, project=project, wait=left), limit) or dict(starting=True)


def show(root):
    """Open the machine's screen in an installed viewer."""
    state = current(root)
    if state["state"] != "running":
        raise RuntimeError("Navi OS is not running")
    for name, address in (("remote-viewer", "vnc+unix://" + state["display"]), ("vncviewer", state["display"])):
        if viewer := shutil.which(name):
            subprocess.Popen([viewer, address], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return dict(shown=True)
    raise RuntimeError("Install virt-viewer or tigervnc to see the Navi OS screen")


def main(root, binary, rust, commands, arguments):
    parser = argparse.ArgumentParser(prog="navid vm os", allow_abbrev=False)
    parser.add_argument("command", choices=("run", "screen", "read", "stop", "projects", "history", "state", "start",
                                            "shutdown", "show", "watch", "link", "unlink", "start-job", "serve", "job"))
    parser.add_argument("--project-id")
    parser.add_argument("--id")
    parser.add_argument("--task")
    parser.add_argument("--image", type=Path)
    parser.add_argument("--wait", type=float, default=45)
    recovery = parser.add_mutually_exclusive_group()
    recovery.add_argument("--recover", dest="recovery", action="store_const", const="recover")
    recovery.add_argument("--rollback", dest="recovery", action="store_const", const="rollback")
    opts = parser.parse_args(arguments)
    root = root.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise PermissionError("Expected a private VM directory")
    wait = min(MAX_WAIT, max(0, opts.wait))
    command = opts.command
    if opts.recovery and command not in ("start", "serve"):
        parser.error("Use recovery options only with start")
    if command == "link":
        if not opts.image:
            parser.error("Choose --image FILE")
        if current(root)["state"] != "stopped":
            raise RuntimeError("Shut Navi OS down first")
        if (root / "console/saved.qcow2").exists() and os_image.find(root) != opts.image.resolve():
            raise RuntimeError("Your saved Navi OS changes only work with the disk they were made on")
        return os_image.link(root, opts.image)
    if command == "unlink":
        if current(root)["state"] != "stopped":
            raise RuntimeError("Shut Navi OS down first")
        os_image.unlink(root)
        return os_image.status(root)
    if command == "projects":
        return projects(root)
    if command == "history":
        return history(root)
    if command == "state":
        return dict(current(root), disk=os_image.status(root))
    if command == "show":
        return show(root)
    if command == "watch":
        return watch.watch(lambda wanted: call(root, dict(op="watch", watch=wanted), 90),
                           lambda: start(root, binary, MAX_WAIT))
    if command == "serve":
        return serve(root, opts.recovery)
    if command == "start":
        start(root, binary, wait, opts.recovery)
        return current(root)
    if command == "shutdown":
        state = current(root)
        if "generation" not in state:
            return state
        (root / ("stop-" + state["generation"])).touch()
        end = time.monotonic() + wait
        while time.monotonic() < end and current(root)["state"] != "stopped":
            time.sleep(0.3)
        return current(root)
    if command in ("start-job", "job"):
        if not re.fullmatch(r"[0-9a-f]{32}", opts.task or ""):
            parser.error("Choose --task")
        if command == "job":
            return job(root, binary, rust, commands, opts.task)
        return dict(started=True, unit=launch(binary, ["job", "--task", opts.task], "job"))
    if command == "run":
        script = sys.stdin.buffer.read(SCRIPT + 1).decode("utf-8")
        return run(root, binary, opts.project_id, wait, op="run", script=script)
    if command == "screen":
        request = computer.check(json.loads(sys.stdin.buffer.read(computer.LIMIT + 1)))
        return run(root, binary, opts.project_id, wait, op="screen", request=request)
    if not re.fullmatch(r"[0-9a-f]{12}", opts.id or ""):
        parser.error("Choose --id")
    reply = call(root, dict(op=command, project=opts.project_id, command=opts.id, wait=wait), wait + 60)
    if reply is None:
        raise RuntimeError("Navi OS is not running, so that command has ended")
    return reply
