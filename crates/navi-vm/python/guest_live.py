"""Command service inside a running Navi OS machine.

Navi passes this file to the guest at startup, so the disk image does not need
to change with it. It reads one JSON request per line from a private channel to
the host and answers each one. Commands run as the desktop user.
"""
import json
import os
import pwd
import signal
import socket
import subprocess
import sys
import threading
import time

PORT = "/dev/virtio-ports/org.navi.live"
KEEP = 1024**2  # Output kept per command. Older output is dropped.
REPLY = 48 * 1024
RUNNING = 24
FINISHED = 60


class Output:
    """The newest output of one command, and how much of it was already read."""

    def __init__(self):
        self.data = bytearray()
        self.start = 0
        self.seen = 0
        self.lock = threading.Lock()

    def add(self, chunk):
        with self.lock:
            self.data += chunk
            extra = len(self.data) - KEEP
            if extra > 0:
                del self.data[:extra]
                self.start += extra

    def take(self):
        with self.lock:
            missed = max(0, self.start - self.seen)
            fresh = bytes(self.data[max(0, self.seen - self.start):])
            self.seen = self.start + len(self.data)
        # Failures are usually explained at the end, so keep both ends.
        if len(fresh) > REPLY:
            cut = len(fresh) - REPLY
            fresh = fresh[:REPLY // 3] + b"\n... %d bytes left out by Navi ...\n" % cut + fresh[-(REPLY * 2 // 3):]
        if missed:
            fresh = b"... %d earlier bytes left out by Navi ...\n" % missed + fresh
        return fresh.decode("utf-8", "replace")


def login(account):
    """Environment and identity of the desktop user."""
    env = dict(PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", LANG="C.UTF-8", NAVI_OS="1",
               HOME=account.pw_dir if account else os.environ.get("HOME", "/tmp"))
    if not account:
        return env, {}
    env.update(USER=account.pw_name, LOGNAME=account.pw_name, SHELL="/bin/bash",
               XDG_RUNTIME_DIR=f"/run/user/{account.pw_uid}")
    return env, dict(user=account.pw_uid, group=account.pw_gid,
                     extra_groups=os.getgrouplist(account.pw_name, account.pw_gid))


class Command:
    def __init__(self, ident, folder, script, account):
        self.id = ident
        self.output = Output()
        self.started = time.monotonic()
        self.elapsed = None
        self.stopped = False
        env, who = login(account)
        work = os.path.join(env["HOME"], "Code", folder)
        env.update(TERM="dumb", NO_COLOR="1", PAGER="cat", GIT_TERMINAL_PROMPT="0", DEBIAN_FRONTEND="noninteractive")
        # The login shell makes the folder, so it belongs to the user.
        start = 'mkdir -p "$1" && cd "$1" && exec bash -c "$2"'
        self.proc = subprocess.Popen(["/bin/bash", "-lc", start, "navi", work, script], env=env, cwd="/",
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, start_new_session=True,
                                     preexec_fn=prepare, **who)
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.reader.start()
        self.done = threading.Event()
        threading.Thread(target=self.wait, daemon=True).start()

    def read(self):
        # A server left running in the background keeps this open after the shell ends.
        while chunk := os.read(self.proc.stdout.fileno(), 65536):
            self.output.add(chunk)

    def wait(self):
        self.proc.wait()
        self.elapsed = time.monotonic() - self.started
        self.reader.join(0.5)
        self.done.set()

    def stop(self):
        self.stopped = True
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.proc.pid, sig)
            except ProcessLookupError:
                return
            self.done.wait(3)

    def report(self):
        finished = self.done.is_set()
        return dict(id=self.id, running=not finished, output=self.output.take(), stopped=self.stopped,
                    exit=self.proc.returncode if finished else None,
                    elapsed_ms=round((self.elapsed if finished else time.monotonic() - self.started) * 1000))


def prepare():
    # The service is protected when memory runs out. A command must not be.
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("300")
    except OSError:
        pass


class Desktop:
    """Runs guest_desktop.py, which the host sends when an agent first needs a screen."""

    def __init__(self, account):
        self.account = account
        self.code = None
        self.proc = None
        self.lock = threading.Lock()

    def start(self, code):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                if code == self.code:
                    return
                self.proc.kill()
                self.proc.wait()
            self.code = code
            env, who = login(self.account)
            # A pipe instead of an argument, because one argument can hold 128 KiB at most.
            self.proc = subprocess.Popen(["/usr/bin/python3", "-I", "-"], env=env, cwd="/", stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, start_new_session=True, preexec_fn=prepare, **who)
            self.proc.stdin.write(code.encode())
            self.proc.stdin.close()
            # It first closes what an earlier run left behind.
            if self.proc.stdout.readline() != b"ready\n":
                self.proc.kill()
                self.proc.wait()
                raise RuntimeError("The screen service did not start")

    def ask(self, request):
        if self.proc is None or self.proc.poll() is not None:
            return dict(missing=True)
        folder = self.account.pw_uid if self.account else os.getuid()
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(request["wait"])
            client.connect(f"/run/user/{folder}/navi-screens/control.sock")
            with client.makefile("rwb") as stream:
                stream.write(json.dumps(request).encode() + b"\n")
                stream.flush()
                return json.loads(stream.read())


class Service:
    def __init__(self, account):
        self.account = account
        self.commands = {}
        self.lock = threading.Lock()
        self.desktop = Desktop(account)

    def handle(self, request):
        op = request["op"]
        if op == "hello":
            return dict(ready=True)
        if op == "screen-start":
            self.desktop.start(request["code"])
            return dict(ready=True)
        if op == "screen":
            return self.desktop.ask(request)
        if op == "run":
            with self.lock:
                if sum(not c.done.is_set() for c in self.commands.values()) >= RUNNING:
                    raise RuntimeError("Too many commands are running. Stop one or wait for it to finish.")
                old = [k for k, c in self.commands.items() if c.done.is_set()]
                for ident in old[:max(0, len(old) - FINISHED)]:
                    del self.commands[ident]
                command = Command(request["id"], request["folder"], request["script"], self.account)
                self.commands[command.id] = command
            command.done.wait(request["wait"])
            return command.report()
        command = self.commands.get(request["id"])
        if command is None:
            raise RuntimeError("That command is no longer available. Navi OS may have restarted since.")
        if op == "stop":
            command.stop()
        elif op == "read":
            command.done.wait(request["wait"])
        else:
            raise RuntimeError("Unknown request")
        return command.report()


def serve(stream, account):
    service = Service(account)
    sending = threading.Lock()

    def answer(line):
        ticket = None
        try:
            request = json.loads(line)
            ticket = request["ticket"]
            reply = service.handle(request)
        except Exception as exc:  # The host must always get an answer.
            reply = dict(error=str(exc) or type(exc).__name__)
        data = json.dumps(dict(reply, ticket=ticket)).encode() + b"\n"
        with sending:
            view = memoryview(data)
            while view:
                view = view[stream.write(view):]

    pending = bytearray()
    while True:
        chunk = stream.read(65536)
        if not chunk:
            time.sleep(0.1)
            continue
        pending += chunk
        while (end := pending.find(b"\n")) >= 0:
            line = bytes(pending[:end])
            del pending[:end + 1]
            threading.Thread(target=answer, args=(line,), daemon=True).start()


if __name__ == "__main__":
    for _ in range(100):
        if os.path.exists(PORT):
            break
        time.sleep(0.1)
    with open(PORT, "r+b", buffering=0) as port:
        serve(port, pwd.getpwuid(int(sys.argv[1])))
