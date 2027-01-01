"""Computer use inside Navi OS: a private screen for every agent.

The host sends this file to the guest when an agent first needs a screen, so the
disk image does not change with it. It runs as the desktop user and answers one
JSON request per connection on a private socket.

Each screen has its own X server, mouse, keyboard focus, message bus and browser
profile. Agents that share a desktop take the focus from each other, and programs
that allow one instance open on the wrong agent's screen. Here they cannot.

cua-driver (MIT, https://github.com/trycua/cua) reads the windows and sends the
input. It is pinned by checksum, with telemetry and updates off.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import select
import shlex
import shutil
import socket
import subprocess
import tarfile
import threading
import time
import urllib.request

VERSION = "0.91.1"
URL = f"https://github.com/trycua/cua/releases/download/cua-driver-rs-v{VERSION}/cua-driver-rs-{VERSION}-linux-x86_64-cli.tar.gz"
SHA256 = "97568397509b7efc2ca8d28affa316252d8524585613fbdbf9cea7981016da48"
SIZE = "1280x800"
FIRST = 200  # T3 OS uses displays from :99 to :140 and xvfb-run starts at :99.
SCREENS = 12
IDLE = 30 * 60  # A screen closes after this time without a request.
REST = 5 * 60  # The driver alone closes after this time. The apps stay open.
FREE_MIB = 600
ROWS = 14000  # Characters of window content in one reply.
IMAGE = 700 * 1024
PASSED = ("view", "actions", "query", "window", "wait_for", "wait_ms")
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "navi-screens"


class Problem(RuntimeError):
    """Something the agent can act on."""


# ---- The driver ----

installing = threading.Lock()


def driver():
    """The pinned driver. An image can contain it. Otherwise it is downloaded once."""
    for folder in (Path("/opt/navi/cua-driver"), Path.home() / ".local/share/navi/cua-driver"):
        if (path := folder / VERSION / "cua-driver").is_file():
            return path
    with installing:
        if path.is_file():
            return path
        try:
            with urllib.request.urlopen(URL, timeout=30) as reply:
                data = reply.read(64 * 1024**2)
        except OSError as exc:
            raise Problem(f"The screen tools could not be downloaded ({exc}). "
                          "Navi OS needs the internet once for this.") from None
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise Problem("The downloaded screen tools are not the expected version, so they were not used.")
        work = path.parent.with_name(f".{VERSION}-{os.getpid()}")
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            for name in ("cua-driver", "LICENSE", "THIRD_PARTY_NOTICES.md"):
                (work / name).write_bytes(archive.extractfile(name).read())
        (work / "cua-driver").chmod(0o755)
        shutil.rmtree(path.parent, ignore_errors=True)
        work.rename(path.parent)
        return path


class Driver:
    """One cua-driver process, which only sees one screen."""

    def __init__(self, env, log):
        env = dict(env, CUA_TELEMETRY="0", DO_NOT_TRACK="1", CUA_DRIVER_RS_TELEMETRY_ENABLED="0")
        # The screen belongs to one agent, so input can use the real focus. Chrome ignores anything else.
        with open(log, "ab") as out:
            self.proc = subprocess.Popen(
                [driver(), "mcp", "--foreground", "--no-overlay", "--image-format", "jpeg", "--image-quality", "70"],
                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=out, bufsize=0)
        self.serial = 0
        self.pending = bytearray()
        self.request("initialize", dict(protocolVersion="2025-06-18", capabilities={},
                                        clientInfo=dict(name="navi-os", version="1")))
        self.send(dict(method="notifications/initialized"))

    def send(self, message):
        try:
            self.proc.stdin.write(json.dumps(dict(message, jsonrpc="2.0")).encode() + b"\n")
        except OSError:
            raise ConnectionError("The screen driver stopped") from None

    def request(self, method, params, timeout=60):
        self.serial += 1
        self.send(dict(id=self.serial, method=method, params=params))
        end = time.monotonic() + timeout
        while True:
            while (stop := self.pending.find(b"\n")) >= 0:
                line = bytes(self.pending[:stop])
                del self.pending[:stop + 1]
                reply = json.loads(line)
                if reply.get("id") == self.serial:
                    if "error" in reply:
                        raise Problem(reply["error"].get("message", "The request was refused")[:800])
                    return reply["result"]
            if not select.select([self.proc.stdout], [], [], max(0, end - time.monotonic()))[0]:
                self.close()
                raise ConnectionError("The screen driver did not answer in time")
            chunk = os.read(self.proc.stdout.fileno(), 1 << 20)
            if not chunk:
                raise ConnectionError("The screen driver stopped")
            self.pending += chunk

    def call(self, name, **arguments):
        """A tool's text and image. Its own errors come back as text, with the view after them."""
        result = self.request("tools/call", dict(name=name, arguments=arguments))
        text = "\n".join(c["text"] for c in result["content"] if c["type"] == "text")
        image = next((c for c in result["content"] if c["type"] == "image"), None)
        return text, image, bool(result.get("isError"))

    def close(self):
        self.proc.kill()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


def tidy(text):
    """Leave out rows that say nothing. Row numbers are part of each row, so they stay right."""
    text = re.sub(r'^ *- (?:static|label) = "[\s\ufffc]*"\n', "", text + "\n", flags=re.M)
    text = re.sub(r'^ *- \[\d+\] (?:panel|paragraph|section|filler|generic) ""[^\n]*\n', "", text, flags=re.M)
    # A label that only repeats the text below it.
    text = re.sub(r'^ *- label = "([^"\n]*?)\s*\ufffc"\n(?= *- static = "\1)', "", text, flags=re.M)
    text = re.sub(r" \[(enabled=false )?actions=\[[^\]\n]*\]\]", lambda m: " [disabled]" if m[1] else "", text).rstrip()
    if len(text) > ROWS:
        text = text[:ROWS].rsplit("\n", 1)[0] + "\n... more rows were left out. Use query to find a control, or scroll."
    return text


# ---- Dropdowns ----
# cua-driver 0.91.1 does not show the chosen option of a dropdown. When it is asked for the option that is
# already chosen, it clears the dropdown, and a form then sends nothing. So Navi reads the options itself.

CHOICES = """
import json
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi
every, one = Atspi.CollectionMatchType.ALL, Atspi.CollectionMatchType.ANY
def find(item, states, roles, most):
    rule = Atspi.MatchRule.new(Atspi.StateSet.new(states), every, {}, every, roles, one, [], every, False)
    return item.get_collection_iface().get_matches(rule, Atspi.CollectionSortOrder.CANONICAL, most, True)
desk, found = Atspi.get_desktop(0), []
for app in filter(None, map(desk.get_child_at_index, range(desk.get_child_count()))):
    for window in filter(None, map(app.get_child_at_index, range(app.get_child_count()))):
        try:
            boxes = find(window, [], [Atspi.Role.COMBO_BOX], 60)
        except Exception:
            continue
        for box in boxes:
            try:
                chosen = find(box.get_child_at_index(0), [Atspi.StateType.SELECTED], [], 1)
                found.append([app.get_process_id(), box.get_name(), chosen[0].get_name() if chosen else ""])
            except Exception:
                found.append([app.get_process_id(), box.get_name(), None])
print(json.dumps(found))
"""
TEXT_STEPS = ("set", "type", "insert")  # These fill in a field and do not change a dropdown.
# GTK dropdowns have a value in their row and do not need this.
BOX = re.compile(r'^( *- \[(\d+)\] combo box "((?:[^"\\\n]|\\.)*)")(?! value=)', re.M)


def match_boxes(text, found):
    """The chosen option for each dropdown row of a view, by row number. Rows that are not certain are left out."""
    rows = BOX.findall(text)
    names = [name for _, _, name in rows]
    if names == [name for name, _ in found]:  # Also tells apart dropdowns with the same name.
        pairs = zip(rows, found, strict=True)
    else:
        pairs = [(row, next(f for f in found if f[0] == row[2])) for row in rows
                 if names.count(row[2]) == 1 and [n for n, _ in found].count(row[2]) == 1]
    return {int(row[1]): (row[2], chosen) for row, (_, chosen) in pairs if chosen is not None}


def skip_chosen(actions, boxes):
    """Leave out each step that would choose the option a dropdown already has.
    A step before it may have changed the dropdown. Then stop there, so that the agent can look first."""
    now, unsure = dict(boxes), set()
    kept, notes = [], []
    for number, action in enumerate(actions, 1):
        kind = next(iter(action), None) if isinstance(action, dict) else None
        target = action[kind] if kind == "set" and isinstance(action[kind], dict) else None
        rows = []
        if target:
            rows = [target["row"]] if "row" in target else [n for n, (name, _) in now.items() if name == target.get("name")]
        if len(rows) == 1 and rows[0] in now:
            row, value = rows[0], target.get("value")
            name, chosen = now[row]
            if chosen == value and row in unsure:
                notes.append(f'Stopped before step {number}. "{name}" was "{value}", but an earlier step may have changed '
                             "it. Look at the result and send the remaining steps.\n")
                break
            if chosen == value:
                notes.append(f'"{name}" already was "{value}", so step {number} was left out.\n')
                continue
            now[row] = (name, value)
            unsure = set(now) - {row}  # One dropdown often changes the next, such as country and city.
        elif kind not in TEXT_STEPS:
            unsure = set(now)
        kept.append(action)
    return kept, "".join(notes)


# ---- Screens ----

def control(*arguments, **options):
    return subprocess.run(["systemctl", "--user", *arguments], capture_output=True, text=True, **options)


def free_mib():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return 0


class Screen:
    def __init__(self, number, folder):
        self.number = number
        self.display = f":{number}"
        self.slice = f"navi-screen-{number}.slice"
        self.folder = folder
        self.place = RUNTIME / str(number)
        self.lock = threading.Lock()
        self.used = time.monotonic()
        self.driver = None
        self.app = None
        self.view = ""  # The rows that the agent saw last.
        self.viewer = None
        self.dead = False
        shutil.rmtree(self.place, ignore_errors=True)
        self.place.mkdir(mode=0o700, parents=True)
        self.env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG", "PATH", "SHELL", "XDG_RUNTIME_DIR")
                    if k in os.environ}
        self.env.update(DISPLAY=self.display, DBUS_SESSION_BUS_ADDRESS=f"unix:path={self.place}/bus", NAVI_OS="1",
                        XDG_SESSION_TYPE="x11", GDK_BACKEND="x11", QT_QPA_PLATFORM="xcb", BROWSER="google-chrome",
                        # Without these, some programs do not describe their windows to the driver.
                        GTK_A11Y="atspi", QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1", ACCESSIBILITY_ENABLED="1")
        try:
            self.start()
        except BaseException:
            self.close()
            raise

    def start(self):
        control("stop", self.slice)
        total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        # A runaway program ends with its own screen and not with the machine.
        control("set-property", "--runtime", self.slice, f"MemoryMax={min(6 * 1024**3, total * 6 // 10)}",
                "MemorySwapMax=1G")
        # Chrome hands a page to a running Chrome with the same profile, on any screen.
        tools = self.place / "bin"
        tools.mkdir()
        for name in ("google-chrome", "google-chrome-stable"):
            (tools / name).write_text(
                '#!/bin/sh\ncase " $*" in *" --user-data-dir"*) ;; *) set -- '
                f'"--user-data-dir={self.place}/chrome" --no-first-run --no-default-browser-check '
                '--password-store=basic --start-maximized --force-renderer-accessibility "$@" ;; esac\n'
                'exec /usr/bin/google-chrome-stable "$@"\n')
            (tools / name).chmod(0o755)
        self.unit("dbus-daemon", "--session", "--nofork", "--nopidfile", f"--address=unix:path={self.place}/bus")
        gpu = sorted(Path("/dev/dri").glob("renderD*"))[:1] if Path("/dev/dri").is_dir() else []
        view = self.place / "view.sock"
        self.unit("Xvnc", self.display, "-geometry", SIZE, "-depth", "24", "-rfbport", "-1", "-rfbunixpath", str(view),
                  "-rfbunixmode", "0600", "-SecurityTypes", "None", "-AlwaysShared", "-AcceptSetDesktopSize=0",
                  "-nolisten", "tcp", "-desktop", f"Navi screen {self.number}",
                  *(["-rendernode", str(gpu[0])] if gpu else []))
        self.watch(view)
        config = Path("/etc/xdg/t3os/openbox-rc.xml")
        self.unit("openbox", *(["--config-file", str(config)] if config.is_file() else []))
        for _ in range(100):
            if subprocess.run(["xprop", "-root", "_NET_SUPPORTING_WM_CHECK"], env=self.env, capture_output=True,
                              text=True).stdout.count("window id"):
                return
            time.sleep(0.03)
        raise RuntimeError("The screen's window manager did not start")

    def unit(self, *command, folder=None):
        done = subprocess.run(
            ["systemd-run", "--user", "--quiet", "--collect", "--expand-environment=no", "--property=ExitType=cgroup",
             f"--slice={self.slice}", *[f"--setenv={k}={v}" for k, v in self.env.items()],
             *([f"--working-directory={folder}"] if folder else []), "--", *command], capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(f"{command[0]} did not start: {done.stderr.strip()[:300]}")

    def watch(self, path):
        """Stay connected as a viewer. Without one, Xvnc draws one frame per second.
        The end of this connection also shows that the screen is gone."""
        for _ in range(200):
            self.viewer = socket.socket(socket.AF_UNIX)
            try:
                self.viewer.connect(str(path))
                break
            except OSError:
                self.viewer.close()
                time.sleep(0.03)
        else:
            raise RuntimeError("The screen did not start")
        self.viewer.settimeout(10)
        stream = self.viewer.makefile("rb")
        stream.read(12)
        self.viewer.sendall(b"RFB 003.008\n")
        stream.read(stream.read(1)[0])
        self.viewer.sendall(b"\x01")
        if stream.read(4) != bytes(4):
            raise RuntimeError("The screen refused its viewer")
        self.viewer.sendall(b"\x01")
        self.viewer.settimeout(None)

        def wait():
            try:
                while stream.read1(65536):
                    pass
            except (OSError, ValueError):
                pass
            self.dead = True

        threading.Thread(target=wait, daemon=True).start()

    def close(self):
        self.dead = True
        if self.driver:
            self.driver.close()
            self.driver = None
        if self.viewer:
            try:
                self.viewer.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.viewer.close()
        control("stop", self.slice)
        shutil.rmtree(self.place, ignore_errors=True)
        for left in (f"/tmp/.X11-unix/X{self.number}", f"/tmp/.X{self.number}-lock"):
            Path(left).unlink(missing_ok=True)

    def rest(self):
        """Give back the driver's memory. The next request starts it again."""
        if self.driver:
            self.driver.close()
            self.driver = None

    # ---- What an agent asks for ----

    def call(self, name, **arguments):
        for attempt in range(2):
            try:
                if self.driver is None:
                    self.driver = Driver(self.env, self.place / "driver.log")
                    if self.app:
                        self.driver.call("apps", select=self.app, focus=True)
                return self.driver.call(name, **arguments)
            except ConnectionError as exc:
                self.rest()
                # Input may already have arrived, so only repeat what just looks.
                if attempt or arguments.get("actions"):
                    raise Problem(f"{exc}. Look at the screen again before you repeat anything.") from None

    def apps(self):
        text, _, _ = self.call("apps")
        try:
            found, _ = json.JSONDecoder().raw_decode(text, text.index("["))
        except ValueError:
            return []
        return [a for a in found if a.get("windows")]

    def choose(self, app):
        self.app = app["pid"]
        text, _, failed = self.call("apps", select=self.app, focus=True)
        if failed:
            raise Problem(text[:500])

    def open(self, what, wait):
        """Start a program or web page and choose the window that it opens."""
        page = re.match(r"(?:https?|file)://\S+$", what)
        command = f"exec google-chrome {shlex.quote(what)}" if page else what

        def shown(app):
            # A page opens as a tab if the browser is already there, which only changes the title.
            return {(w["window_id"], w["title"] if page else "") for w in app["windows"]}

        before = set().union(*map(shown, self.apps()))
        self.folder.mkdir(parents=True, exist_ok=True)
        self.unit("bash", "-lc", 'PATH="$1:$PATH"; export PATH; eval "$2"', "navi", str(self.place / "bin"), command,
                  folder=self.folder)
        end = time.monotonic() + wait
        while time.monotonic() < end:
            for app in self.apps():
                if shown(app) - before:
                    self.choose(app)
                    self.settle(min(end, time.monotonic() + 8))
                    return ""
            time.sleep(0.1)
        return f"No new window opened within {wait:.0f} s. The program may still be starting, or it ended. "

    def settle(self, end):
        """Wait until a new window stops changing, so the first view is worth reading."""
        last, same = None, 0
        while time.monotonic() < end and same < 2:
            text = re.sub(r"view \d+", "", self.call("computer")[0])
            same = same + 1 if text == last and text.count("\n") > 3 else 0
            last = text
            time.sleep(0.15)

    def boxes(self, text):
        if "combo box" not in text:
            return {}
        try:
            done = subprocess.run(["/usr/bin/python3", "-I", "-c", CHOICES], env=self.env, capture_output=True, timeout=5)
            found = [(name, chosen) for pid, name, chosen in json.loads(done.stdout) if pid == self.app]
        except (subprocess.TimeoutExpired, ValueError):
            return {}
        return match_boxes(text, found)

    def press(self, keys):
        if not isinstance(keys, str) or not re.fullmatch(r"[A-Za-z0-9_+ ]{1,200}", keys):
            raise Problem('keys must be key names, for example "ctrl+l" or "alt+F4 Return"')
        done = subprocess.run(["xdotool", "key", "--delay", "30", "--", *keys.split()], env=self.env,
                              capture_output=True, text=True, timeout=30)
        if done.returncode or "No such key name" in done.stderr:
            raise Problem("\n".join(dict.fromkeys(done.stderr.strip().splitlines()))[:300])
        time.sleep(0.15)

    def find(self, wanted):
        apps = self.apps()
        if not apps:
            return None
        if wanted:
            word = str(wanted).lower()
            for app in apps:
                if word == str(app["pid"]) or word in f"{app['app']}\n{app.get('title')}".lower():
                    return app
            raise Problem(f"No open window matches {wanted!r}. Open: {titles(apps)}")
        return next((a for a in apps if a["pid"] == self.app), apps[0])

    def handle(self, request):
        note = ""
        if what := request.get("open"):
            note = self.open(what, min(30, max(2, float(request.get("open_wait", 15)))))
        elif not request.get("actions"):
            # Input must go to the window that the agent saw, so only choose one when it looks.
            app = self.find(request.get("app"))
            if app and (app["pid"] != self.app or request.get("app")):
                self.choose(app)
        if request.get("keys"):
            self.press(request["keys"])
        apps = self.apps()
        head = f"DISPLAY={self.display}. "
        if not apps:
            return dict(text=head + note + "No window is open on this screen. Start a program or page with open.")
        if self.app not in {a["pid"] for a in apps}:
            if request.get("actions"):
                raise Problem(f"The program you were using has closed. Open: {titles(apps)}. Look again without actions.")
            self.choose(apps[0])
        passed = {k: request[k] for k in PASSED if request.get(k) is not None}
        if any("set" in a for a in passed.get("actions", []) if isinstance(a, dict)):
            passed["actions"], more = skip_chosen(passed["actions"], self.boxes(self.view))
            note += more
            if not passed["actions"]:
                passed = {}
        text, image, failed = self.call("computer", **passed)
        self.view = text
        chosen = self.boxes(text)
        text = BOX.sub(lambda m: f'{m[1]} chosen="{chosen[int(m[2])][1]}"' if int(m[2]) in chosen else m[1], text)
        reply = dict(text=head + note + tidy(text), failed=failed)
        after = self.apps()
        if len(after) > 1:
            reply["text"] += f"\nOther programs on this screen: {titles([a for a in after if a['pid'] != self.app])}"
        if image and request.get("image", True) and len(image["data"]) <= IMAGE:
            reply.update(image=image["data"], mime=image["mimeType"])
        return reply


def titles(apps):
    return ", ".join(f"{a['app']} (\"{str(a.get('title'))[:60]}\")" for a in apps)


class Desk:
    """All screens. Each belongs to one project, and agents choose its name."""

    def __init__(self):
        self.screens = {}
        self.lock = threading.Lock()
        self.starting = {}  # One lock for each screen, so agents do not wait for each other.
        self.pending = set()  # Numbers of screens that are starting.
        threading.Thread(target=self.clean, daemon=True).start()

    def clean(self):
        while True:
            time.sleep(20)
            with self.lock:
                now = time.monotonic()
                old = [k for k, s in self.screens.items() if s.dead or now - s.used > IDLE]
                closing = [self.screens.pop(k) for k in old if not self.screens[k].lock.locked()]
                resting = [s for s in self.screens.values() if s.driver and now - s.used > REST]
            for screen in closing:
                screen.close()
            for screen in resting:
                if screen.lock.acquire(blocking=False):
                    try:
                        screen.rest()
                    finally:
                        screen.lock.release()

    def get(self, key, folder):
        """This agent's screen. Two agents can start theirs at the same time."""
        with self.lock:
            gate = self.starting.setdefault(key, threading.Lock())
        with gate:
            with self.lock:
                screen = self.screens.get(key)
                if screen and not screen.dead:
                    return screen
                if screen:
                    del self.screens[key]
                if len(self.screens) + len(self.pending) >= SCREENS:
                    raise Problem(f"All {SCREENS} screens are in use. Close one with close.")
                if free_mib() < FREE_MIB:
                    raise Problem("Navi OS is low on memory. Close a screen or a program first.")
                taken = {s.number for s in self.screens.values()} | self.reserved()
                number = next(n for n in range(FIRST, FIRST + 1000) if n not in taken)
                self.pending.add(number)
            try:
                if screen:
                    screen.close()
                made = Screen(number, folder)
                with self.lock:
                    self.screens[key] = made
                return made
            finally:
                with self.lock:
                    self.pending.discard(number)

    def reserved(self):
        used = {int(p.name[1:]) for p in Path("/tmp/.X11-unix").glob("X*") if p.name[1:].isdigit()}
        return used | self.pending

    def handle(self, request):
        project, name = request["project"], request.get("screen") or "main"
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", name):
            raise Problem("screen must be a short name of letters, digits, - and _")
        key = (project, name)
        if request.get("close"):
            with self.lock:
                screen = self.screens.pop(key, None)
            if screen:
                with screen.lock:
                    screen.close()
            return dict(text="Closed." if screen else "That screen is not open.")
        new = key not in self.screens
        while True:
            screen = self.get(key, Path.home() / "Code" / request["folder"])
            with screen.lock:
                if screen.dead:  # It closed while this request waited for it.
                    continue
                screen.used = time.monotonic()
                try:
                    reply = screen.handle(request)
                finally:
                    screen.used = time.monotonic()
                break
        if new and not request.get("open") and (request.get("actions") or request.get("view")):
            reply["text"] = "This screen is new, so earlier views are gone. " + reply["text"]
        return reply


def answer(desk, connection):
    with connection, connection.makefile("rwb") as stream:
        try:
            reply = desk.handle(json.loads(stream.readline()))
        except Exception as exc:  # The caller must always get an answer.
            reply = dict(text=str(exc) or type(exc).__name__, failed=True)
        try:
            stream.write(json.dumps(reply).encode())
        except OSError:
            pass


def main():
    os.umask(0o077)
    # Commands work earlier in the startup than the user's own services, which run the screens.
    end = time.monotonic() + 45
    while control("is-active", "--quiet", "basic.target").returncode and time.monotonic() < end:
        time.sleep(0.1)
    RUNTIME.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Screens of an earlier run have no owner any more.
    control("stop", "navi-screen-*.slice")
    for left in RUNTIME.iterdir():
        shutil.rmtree(left, ignore_errors=True) if left.is_dir() else left.unlink()
    desk = Desk()
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(RUNTIME / "control.sock"))
        server.listen(32)
        print("ready", flush=True)
        while True:
            connection, _ = server.accept()
            threading.Thread(target=answer, args=(desk, connection), daemon=True).start()


if __name__ == "__main__":
    main()
