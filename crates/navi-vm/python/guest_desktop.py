"""Computer use inside Navi OS: a private screen for every agent.

The host sends this file to the guest when an agent first needs a screen, so the
disk image does not change with it. It runs as the desktop user and answers one
JSON request per connection on a private socket.

Each screen has its own X server, mouse, keyboard focus, message bus and browser
profile. Agents that share a desktop take the focus from each other, and programs
that allow one instance open on the wrong agent's screen. Here they cannot.

cua-driver (MIT, https://github.com/trycua/cua) reads the windows and sends the
input. Web addresses open in Blood Browser (MIT,
https://github.com/context-dot-dev/blood-browser) without a screen, because it
needs much less memory than Chrome. Both are pinned by checksum, with telemetry
and updates off.
"""
import base64
import gzip
import hashlib
import io
import itertools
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
import tempfile
import threading
import time
import urllib.parse
import urllib.request

VERSION = "0.91.1"
URL = f"https://github.com/trycua/cua/releases/download/cua-driver-rs-v{VERSION}/cua-driver-rs-{VERSION}-linux-x86_64-cli.tar.gz"
SHA256 = "97568397509b7efc2ca8d28affa316252d8524585613fbdbf9cea7981016da48"
BLOOD = "0.1.14"  # The disk has 0.1.3 for offline jobs. It does not find fields by their label.
BLOOD_URL = f"https://github.com/context-dot-dev/blood-browser/releases/download/v{BLOOD}/blood-browser-linux-x64.gz"
BLOOD_SHA256 = "415e7da0b603b87ada0b6d73ee000b3125f3924b2be27360ba12cc6a5bdd13cd"
SIZE = "1280x800"
FIRST = 200  # T3 OS uses displays from :99 to :140 and xvfb-run starts at :99.
SCREENS = 12
PAGES = 24
IDLE = 30 * 60  # A screen closes after this time without a request.
REST = 5 * 60  # The driver alone closes after this time. The apps stay open.
FREE_MIB = 600
ROWS = 14000  # Characters of window content in one reply.
PAGE_ROWS = 8000  # The same for Blood Browser, which shows the whole page and not only the visible part.
IMAGE = 700 * 1024
PASSED = ("view", "actions", "query", "window", "wait_for", "wait_ms")
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "navi-screens"


class Problem(RuntimeError):
    """Something the agent can act on."""


class Stuck(Problem):
    """A page that Blood Browser cannot run. Chrome can take it over."""


# ---- Tools ----

installing = threading.Lock()


def install(name, version, url, sha256, unpack):
    """A pinned program. An image can contain it. Otherwise it is downloaded once."""
    for folder in (Path("/opt/navi") / name, Path.home() / ".local/share/navi" / name):
        if (path := folder / version / name).is_file():
            return path
    with installing:
        if path.is_file():
            return path
        try:
            with urllib.request.urlopen(url, timeout=30) as reply:
                data = reply.read(64 * 1024**2)
        except OSError as exc:
            raise Problem(f"{name} could not be downloaded ({exc}). Navi OS needs the internet once for this.") from None
        if hashlib.sha256(data).hexdigest() != sha256:
            raise Problem(f"The downloaded {name} is not the expected version, so it was not used.")
        path.parent.parent.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(dir=path.parent.parent, prefix=f".{version}-"))
        unpack(data, work)
        (work / name).chmod(0o755)
        shutil.rmtree(path.parent, ignore_errors=True)
        work.rename(path.parent)
        return path


def driver():
    def unpack(data, work):
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            for name in ("cua-driver", "LICENSE", "THIRD_PARTY_NOTICES.md"):
                (work / name).write_bytes(archive.extractfile(name).read())
    # The screen belongs to one agent, so input can use the real focus. Chrome ignores anything else.
    return [install("cua-driver", VERSION, URL, SHA256, unpack), "mcp", "--foreground", "--no-overlay",
            "--image-format", "jpeg", "--image-quality", "70"]


def blood():
    path = install("blood-browser", BLOOD, BLOOD_URL, BLOOD_SHA256,
                   lambda data, work: (work / "blood-browser").write_bytes(gzip.decompress(data)))
    # The project's own server runs in Navi OS, so private addresses must work.
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect", "--slice=navi-screen-pages.slice",
            "--property=MemoryMax=2G", "--", path, "mcp", "--allow-private-networks", "--window-size", SIZE]


class Tool:
    """One program that answers MCP requests on its standard input."""

    def __init__(self, command, env, log):
        with open(log, "ab") as out:
            self.proc = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=out,
                                         bufsize=0)
        self.serial = 0
        self.pending = bytearray()
        self.request("initialize", dict(protocolVersion="2025-06-18", capabilities={},
                                        clientInfo=dict(name="navi-os", version="1")))
        self.send(dict(method="notifications/initialized"))

    def send(self, message):
        try:
            self.proc.stdin.write(json.dumps(dict(message, jsonrpc="2.0")).encode() + b"\n")
        except OSError:
            raise ConnectionError("The screen program stopped") from None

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
                raise TimeoutError("The screen program did not answer in time")
            chunk = os.read(self.proc.stdout.fileno(), 1 << 20)
            if not chunk:
                raise ConnectionError("The screen program stopped")
            self.pending += chunk

    def call(self, name, /, answer_in=60, **arguments):
        """A tool's text and image. Its own errors come back as text, with the view after them."""
        result = self.request("tools/call", dict(name=name, arguments=arguments), answer_in)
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
    return shorten(text, ROWS)


def shorten(text, most):
    if len(text) <= most:
        return text
    return text[:most].rsplit("\n", 1)[0] + "\n... more rows were left out. Use query to find a control, or scroll."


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


def photo(display):
    """What a screen shows now, without the driver."""
    done = subprocess.run(["import", "-display", display, "-window", "root", "-quality", "60", "jpeg:-"],
                          capture_output=True, timeout=8)
    return dict(image=base64.b64encode(done.stdout).decode(), mime="image/jpeg") if done.stdout else {}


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
                    quiet = dict(CUA_TELEMETRY="0", DO_NOT_TRACK="1", CUA_DRIVER_RS_TELEMETRY_ENABLED="0")
                    self.driver = Tool(driver(), dict(self.env, **quiet), self.place / "driver.log")
                    if self.app:
                        self.driver.call("apps", select=self.app, focus=True)
                return self.driver.call(name, **arguments)
            except (ConnectionError, TimeoutError) as exc:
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


# ---- Pages in Blood Browser ----

CHROME = 'Open the address again with "browser":"chrome"'
NODE = re.compile(r'^( *)e(\d+) (\S+) "((?:[^"\\]|\\.)*)"(.*)$')
FIELDS = {"textbox", "searchbox", "combobox", "listbox", "slider", "spinbutton", "Date", "DateTime", "InputTime",
          "ColorWell"}
CONTROLS = FIELDS | {"button", "link", "checkbox", "radio", "switch", "tab", "menuitem", "option", "DisclosureTriangle"}
KEYS = dict(enter="Enter", tab="Tab", escape="Escape", space="Space", backspace="Backspace", delete="Delete", home="Home",
            end="End", pageup="PageUp", pagedown="PageDown", up="ArrowUp", down="ArrowDown", left="ArrowLeft",
            right="ArrowRight")
# Its rows do not show what a field contains.
VALUES = """[...document.querySelectorAll('input,textarea,select,[contenteditable]')].filter(e =>
!/^(hidden|checkbox|radio|button|submit|reset|image|file)$/.test(e.type) && e.getClientRects().length).map(e =>
e.type == 'password' ? null : e.tagName == 'SELECT' ? (e.selectedOptions[0]?.label ?? '') :
(e.value ?? e.textContent).slice(0, 200))"""

# The project's own pages on this machine can be small, and they do not check the browser.
THIN = """(text => !/^(localhost|127[.]|10[.]|192[.]168[.]|\\[)/.test(location.hostname)
&& text.length < (document.scripts.length ? 200 : 50))((document.body?.innerText ?? '').trim())"""
# Blood 0.1.14 loses the next page when a page uses its cookies or a synchronous request while it is left, as GitHub and
# YouTube do. So a page cannot do that in this moment. Fixed in Blood's source after 0.1.14: remove it with the next version.
LEAVING = """(key => {
  if (window[key]) return
  const open = XMLHttpRequest.prototype.open
  const leave = () => {
    Object.defineProperty(document, 'cookie', {configurable: true, get: () => '', set() {}})
    XMLHttpRequest.prototype.open = function (method, url) { return open.call(this, method, url) }
    setTimeout(() => { delete document.cookie; XMLHttpRequest.prototype.open = open })
  }
  for (const event of ['pagehide', 'visibilitychange', 'unload']) addEventListener(event, leave, true)
  Object.defineProperty(window, key, {value: true})
})(Symbol.for('navi'))"""


def nodes(tree):
    """The rows of a page: indent, number, role, name and the rest."""
    return [(m[1], int(m[2]), m[3], m[4], m[5]) for m in map(NODE.match, tree.splitlines()) if m]


def match_values(tree, values):
    """What each field contains, by row number. Nothing if the two lists do not fit together."""
    main = tree.split("\nFrame ")[0]  # Pages inside the page come after it.
    fields = [n for _, n, role, _, _ in nodes(main) if role in FIELDS]
    return dict(zip(fields, values, strict=True)) if len(fields) == len(values) else {}


def page_rows(rows, known, query):
    """Rows in the same form as those of a window, without rows that say nothing."""
    words = [w.lower() for w in query.split("|")] if query else None
    lines = []
    for indent, number, role, name, rest in rows:
        if role == "LabelText" or role in ("generic", "form", "Canvas", "image", "img") and not name:
            continue
        if known.get(number) is not None and " value=" not in rest:
            rest = f" value={json.dumps(known[number], ensure_ascii=False)}{rest}"
        rest = rest.replace(f' value="{name}"', "") if role == "option" else rest
        line = f'{indent}- [{number}] {role} "{name}"{rest}'
        if words is None or any(w in line.lower() for w in words):
            lines.append(line)
    return "\n".join(lines)


def target_row(rows, target, seen, field):
    """The row that an action means. `seen` has the rows that the agent saw."""
    if not isinstance(target, dict) or ("row" in target) == ("name" in target):
        raise Problem(f"This needs a name or a row. For a point in the image: {CHROME}.")
    if "row" in target:
        row = next((r for r in rows if r[1] == target["row"]), None)
        if row is None or seen.get(target["row"]) != (row[2], row[3]):
            raise Problem("The page changed, so this row number is old. Use a name or look again.")
        return row
    found = [r for r in rows if r[3] == target["name"] and r[2] != "LabelText"]
    found = [r for r in found if r[2] in (FIELDS if field else CONTROLS)] or found
    if len(found) == 1:
        return found[0]
    if found:
        raise Problem("More than one control has this name. Use one of these rows: "
                      + ", ".join(f"[{r[1]}] {r[2]}" for r in found[:12]))
    raise Problem(f"No control has the exact name {str(target['name'])[:80]!r}.")


views = itertools.count(1)  # Shared, so a view of a closed page is never valid again.


class Page:
    """One agent's pages in Blood Browser. It answers like a screen but draws no window."""

    def __init__(self):
        self.lock = threading.Lock()
        self.used = time.monotonic()
        self.dead = False
        self.number = 0
        self.seen = {}
        self.address = None
        self.last = None  # The newest image that the agent got.
        self.log = tempfile.NamedTemporaryFile(dir=RUNTIME, prefix="page-")
        env = {k: os.environ[k] for k in ("HOME", "USER", "LANG", "PATH", "XDG_RUNTIME_DIR") if k in os.environ}
        self.tool = Tool(blood(), dict(env, BLOOD_BROWSER_NO_UPDATE_NOTIFIER="1", DO_NOT_TRACK="1"), self.log.name)

    def close(self):
        self.dead = True
        self.tool.close()
        self.log.close()

    def rest(self):
        """Its pages live in the program itself, so it cannot be restarted in between."""

    def call(self, name, /, **arguments):
        try:
            # A script that never ends blocks the page. Blood Browser gives up after 30 seconds and loses the page.
            text, image, failed = self.tool.call(name, answer_in=15 + arguments.get("timeoutMs", 0) / 1000, **arguments)
        except TimeoutError:
            self.close()
            raise Stuck("The page does not answer.") from None
        except ConnectionError:
            self.close()
            raise Problem("The browser stopped, so its pages are gone. Open the address again. "
                          f"If that repeats: {CHROME}.") from None
        text = re.sub(r"^(Untrusted page data|Tool error) \([^)]*\): ", "", text)
        if failed and "goto to recover" in text:
            self.close()
            raise Stuck("The page stopped.")
        if failed:
            raise Problem(text[:600])
        return text, image

    def rows(self):
        return nodes(self.call("tree", limit=64000)[0])

    def tabs(self):
        """Each tab: whether it is shown, its number, and its address and title."""
        text, _ = self.call("tabs", action="list")
        tabs = [(m[1] == "*", m[2], m[3].strip()) for m in re.finditer(r"^([*-]) (\S+) ?(.*)$", text, re.M)]
        shown = next((title.split(" ")[0] for now, _, title in tabs if now), "")
        if shown.startswith("http"):
            self.address = shown
        return tabs

    def settle(self, opened):
        """Wait until the page stops changing. Many sites first send an almost empty page with scripts, which checks
        the browser or loads the rest. Give a new page like that more time."""
        begun, last, same = time.monotonic(), None, 0
        while time.monotonic() - begun < (8 if opened else 2.5):
            try:
                self.call("evaluate", expression=LEAVING)
                tree, _ = self.call("tree", limit=64000)
                thin = opened and self.call("evaluate", expression=THIN)[0].strip() == "true"
            except Problem:  # The page is being replaced.
                if self.dead:
                    raise
                tree, thin = None, True
            same = same + 1 if tree == last else 0
            last = tree
            if same >= 2 and not thin:
                return
            time.sleep(0.1)

    def act(self, action):
        if not isinstance(action, dict) or len(action) != 1:
            raise Problem("Each action must be an object with exactly one field")
        kind, target = next(iter(action.items()))
        self.call("evaluate", expression=LEAVING)  # An earlier step may have opened another page.
        if kind in ("click", "set"):
            rows = self.rows()
            indent, number, role, name, rest = row = target_row(rows, target, self.seen, kind == "set")
            ref = f"e{number}"
            if kind == "click":
                return self.call("click", ref=ref)
            value = target.get("value")
            if not isinstance(value, str):
                raise Problem("set needs a value")
            if 'type="password"' in rest:
                raise Problem(f"Navi's browser does not take passwords. {CHROME} to sign in.")
            if role in ("combobox", "listbox"):
                options = []
                for deeper in rows[rows.index(row) + 1:]:
                    if len(deeper[0]) <= len(indent):
                        break
                    if deeper[2] == "option":
                        options.append((deeper[3], re.search(r' value="((?:[^"\\]|\\.)*)"', deeper[4])))
                if options:
                    # Agents see the text of an option, and the browser wants its value.
                    chosen = next((v[1] if v else label for label, v in options if label == value), value)
                    return self.call("select", ref=ref, value=chosen)
            if role in ("checkbox", "radio", "switch"):
                return self.call("check", ref=ref, checked=value.lower() not in ("false", "off", "no", "0", ""))
            return self.call("fill", ref=ref, value=value)
        if kind == "key" and target in KEYS:
            return self.call("press", key=KEYS[target])
        if kind == "scroll" and isinstance(target, dict):
            step = 100 * int(target.get("amount", 5))
            x, y = dict(up=(0, -step), down=(0, step), left=(-step, 0), right=(step, 0))[target.get("direction", "down")]
            return self.call("scroll", x=x, y=y)
        if kind == "expect" and isinstance(target, str):
            return self.call("wait", text=target, timeoutMs=10000)
        raise Problem(f"Navi's browser has no {kind!r} action. Use click, set, key, scroll or expect. Otherwise: {CHROME}.")

    def open(self, address, wait):
        """Open in a new tab and close the old one, so a page that does not open leaves the old one as it was."""
        old = next((t for now, t, title in self.tabs() if now and title != "about:blank"), None)
        if old:
            self.call("tabs", action="open")
        new = next((t for now, t, _ in self.tabs() if now), None)  # A new browser has no tab yet.
        try:
            self.call("goto", url=address, timeoutMs=int(wait * 1000))
        except Problem:
            if old and not self.dead:  # Stay on the page that works.
                self.call("tabs", action="switch", tab=old)
                self.call("tabs", action="close", tab=new)
            raise
        if old:
            self.call("tabs", action="close", tab=old)

    def press(self, keys):
        for key in str(keys).split():
            self.call("evaluate", expression=LEAVING)
            if script := {"alt+left": "history.back()", "alt+right": "history.forward()", "f5": "location.reload()",
                          "ctrl+r": "location.reload()"}.get(key.lower()):
                self.call("evaluate", expression=f"setTimeout(() => {script}, 0), 1")
                time.sleep(0.2)
            elif key.lower() == "ctrl+w":
                if len(tabs := self.tabs()) > 1:
                    self.call("tabs", action="close", tab=next(t for now, t, _ in tabs if now))
            else:
                *held, last = key.split("+")
                held = [dict(ctrl="Control", alt="Alt", shift="Shift").get(h.lower(), h) for h in held]
                self.call("press", key="+".join([*held, KEYS.get(last.lower(), last)]))

    def handle(self, request):
        note, failed = [], False
        if request.get("actions") and request.get("view") != self.number:
            note.append(f"Nothing was done, because view {request.get('view')} is old. Use the view below.")
            request, failed = dict(request, actions=None, keys=None), True
        what, before = request.get("open"), set()
        try:
            if what:
                self.open(what, min(60, max(2, float(request.get("open_wait", 30)))))
            before = {t for _, t, _ in self.tabs()}
            if wanted := str(request.get("app") or "").lower():
                tab = next((t for _, t, title in self.tabs() if wanted in title.lower()), None)
                if tab is None:
                    raise Problem(f"No open page matches {wanted!r}.")
                self.call("tabs", action="switch", tab=tab)
            for number, action in enumerate(request.get("actions") or [], 1):
                try:
                    self.act(action)
                except Stuck:
                    raise
                except Problem as exc:
                    raise Problem(f"Step {number} failed, and the steps after it were not done. {exc}") from None
            if request.get("keys"):
                self.press(request["keys"])
        except Problem as exc:
            if self.dead:
                raise
            note.append(str(exc))
            failed = True
        # A link can open a tab, which a person would then see.
        if before and (fresh := [t for _, t, _ in self.tabs() if t not in before]):
            self.call("tabs", action="switch", tab=fresh[-1])
        if any(request.get(k) for k in ("open", "actions", "keys", "app")):
            self.settle(bool(what) and not failed)
        tree, _ = self.call("tree", limit=64000)
        rows = nodes(tree)
        try:
            known = match_values(tree, json.loads(self.call("evaluate", expression=VALUES, limit=64000)[0]))
        except (Problem, ValueError, TypeError):
            if self.dead:
                raise
            known = {}
        self.seen = {n: (role, name) for _, n, role, name, _ in rows}
        self.number = next(views)
        if any('type="password"' in rest for *_, rest in rows):
            note.append(f"This page asks for a password, which Navi's browser does not take. {CHROME} to sign in.")
        shown = page_rows(rows, known, request.get("query"))
        tabs = self.tabs()
        if any(now and title.strip() == "about:blank" for now, _, title in tabs):
            note.append(f"The page stopped or did not open. {CHROME} if this repeats.")
        elif len(rows) < 4 and not request.get("query"):
            note.append(f"This page is almost empty here. If it should show more: {CHROME}.")
        text = [f"Navi's browser. Current view {self.number}", *note,
                "Page: " + next((title for now, _, title in tabs if now), "")]
        if len(tabs) > 1:
            others = "; ".join(title[:100] for now, _, title in tabs if not now)
            text.append(f"Other tabs, which app can switch to: {others}")
        reply = dict(text="\n".join([*text, shorten(shown, PAGE_ROWS)]), failed=failed)
        if request.get("image", True):
            try:
                self.last = self.picture()
                reply.update(self.last)
            except Problem:
                if self.dead:
                    raise
                reply["text"] += "\nThere is no image of this page."
        return reply

    def picture(self):
        _, image = self.call("screenshot")
        data = base64.b64decode(image["data"])
        try:  # A photo is several times smaller as a JPEG.
            done = subprocess.run(["convert", "png:-", "-quality", "70", "jpeg:-"], input=data, capture_output=True,
                                  timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            done = None
        if done and not done.returncode and len(done.stdout) < len(data):
            return dict(image=base64.b64encode(done.stdout).decode(), mime="image/jpeg")
        return dict(image=image["data"], mime="image/png") if len(image["data"]) <= IMAGE else {}


def site(address):
    return urllib.parse.urlsplit(address).hostname


def titles(apps):
    return ", ".join(f"{a['app']} (\"{str(a.get('title'))[:60]}\")" for a in apps)


class Desk:
    """All screens and pages. Each belongs to one project, and agents choose its name."""

    def __init__(self):
        self.screens = {}
        self.pages = {}  # For the names that use Blood Browser now. They can have a screen too.
        self.heavy = set()  # Sites that Blood Browser could not run.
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
                unused = [k for k, p in self.pages.items()
                          if (p.dead or now - p.used > IDLE) and not p.lock.locked()]
                closing += [self.pages.pop(k) for k in unused]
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

    def page(self, key):
        with self.lock:
            page = self.pages.get(key)
            if page and not page.dead:
                return page
            if len(self.pages) >= PAGES:
                raise Problem(f"All {PAGES} browsers are in use. Close one with close.")
        if free_mib() < FREE_MIB:
            raise Problem("Navi OS is low on memory. Close a screen or a program first.")
        made = Page()
        with self.lock:
            page = self.pages.get(key)
            if not page or page.dead:
                self.pages[key] = page = made
        if page is not made:
            made.close()
        return page

    def reserved(self):
        used = {int(p.name[1:]) for p in Path("/tmp/.X11-unix").glob("X*") if p.name[1:].isdigit()}
        return used | self.pending

    def watch(self, wanted):
        """For the owner: all screens, or the image of one. This does not keep a screen open or make its agent wait."""
        with self.lock:
            rows = {f"{kind}/{project}/{name}": (project, name, item)
                    for kind, items in (("screen", self.screens), ("page", self.pages))
                    for (project, name), item in items.items() if not item.dead}
        if not wanted:
            desktop = [dict(id="desktop")] if Path("/tmp/.X11-unix/X99").exists() else []
            return dict(screens=desktop + [dict(id=key, project=project, name=name, light=isinstance(item, Page))
                                           for key, (project, name, item) in sorted(rows.items())])
        if wanted == "desktop":
            return photo(":99")
        if wanted not in rows:
            return {}
        item = rows[wanted][2]
        return item.last or {} if isinstance(item, Page) else photo(item.display)

    def handle(self, request):
        if "watch" in request:
            return self.watch(request["watch"])
        project, name = request["project"], request.get("screen") or "main"
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", name):
            raise Problem("screen must be a short name of letters, digits, - and _")
        key, folder = (project, name), Path.home() / "Code" / request["folder"]
        if request.get("close"):
            with self.lock:
                found = [s for s in (self.screens.pop(key, None), self.pages.pop(key, None)) if s]
            for screen in found:
                with screen.lock:
                    screen.close()
            return dict(text="Closed." if found else "That screen is not open.")
        what = request.get("open")
        light = bool(what and re.match(r"https?://\S+$", what)) and request.get("browser") != "chrome"
        note = ""
        if light and site(what) in self.heavy and request.get("browser") != "navi":
            light, note = False, "This site stopped in Navi's own browser before, so it opens in Chrome.\n"
        if light or not what and key in self.pages:
            page = self.page(key)
            with page.lock:
                page.used = time.monotonic()
                try:
                    return page.handle(request)
                except Stuck:
                    what = what or page.address
                    if not what:
                        raise
                finally:
                    page.used = time.monotonic()
            self.heavy.add(site(what))
            note = ("This page stopped in Navi's own browser, so it was opened again in Chrome. "
                    "Look which of your last steps are still missing.\n")
            request = {k: v for k, v in request.items() if k in ("open_wait", "image")} | dict(open=what)
        if what:  # From now on this name means its screen.
            with self.lock:
                page = self.pages.pop(key, None)
            if page:
                with page.lock:
                    page.close()
        new = key not in self.screens
        while True:
            screen = self.get(key, folder)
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
        reply["text"] = note + reply["text"]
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
