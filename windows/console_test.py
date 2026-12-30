"""Run the actual SDL console on an isolated test desktop. Never enter guest credentials."""
import ctypes as c
from ctypes import wintypes as wt
import os
import json
import subprocess
import tempfile
import time
import uuid
import sys
import hashlib
from types import SimpleNamespace
from pathlib import Path

user, kernel = c.WinDLL("user32", use_last_error=True), c.WinDLL("kernel32", use_last_error=True)
pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
exe = pkg / "navid.exe"
# In the optional input test, inspect only the known login prompt and cursor cells.
# Never transmit or persist screen contents outside the disposable VM directory.
def observe(cmd, folder):
    if (root / "echoed").exists():
        return
    file = folder / "frame.ppm"
    cmd("screendump", filename=str(file))
    header, dims, depth, pixels = file.read_bytes().split(b"\n", 3)
    file.unlink()
    if header != b"P6" or depth != b"255" or dims != b"1280 800":
        return
    # T3 can start with either of two console fonts, so match which 8 by 16 cells hold text.
    # The background is not pure black. The top 13 rows exclude the underline cursor.
    def lit(column, top=384):
        return any(pixels[(y*1280+x)*3] > 100 for y in range(top, top+13) for x in range(column*8, column*8+8))
    prompt = "navi-pilot login: "
    if [lit(i) for i in range(len(prompt))] != [char != " " for char in prompt] or lit(0, 400):
        return
    typed = [lit(i) for i in (18, 19, 20)]
    if not (root / "login").exists():
        if typed == [False] * 3:
            # A hidden desktop never gives the SDL window focus, so it ignores window messages.
            # Use the guest's keyboard device. Typing in the window needs a manual check.
            for _ in range(2):
                cmd("send-key", keys=[{"type": "qcode", "data": "x"}])
                time.sleep(.3)
            (root / "login").touch()
    elif typed == [True, True, False]:
        (root / "echoed").touch()


if "--observe" in sys.argv:
    root = Path(os.environ["NAVI_VM_ROOT"])
    sys.path.insert(0, str(pkg / "t3"))
    import t3_browser
    opts = SimpleNamespace(command="console", accel="whpx", diagnostic="--diagnostic" in sys.argv, persistent="--persistent" in sys.argv,
                           probe_balloon=False, graphics=False)
    try:
        t3_browser.run_fixture(opts, observer=observe if "--keyboard" in sys.argv else None)
    except Exception:
        import traceback
        (root / "failure").write_text(traceback.format_exc())
        raise
    sys.exit(0)


desktop = "NaviTest" + uuid.uuid4().hex
user.CreateDesktopW.restype = wt.HANDLE
handle = user.CreateDesktopW(desktop, None, None, 0, 0x1ff, None)
if not handle:
    raise c.WinError(c.get_last_error())
desk = wt.HANDLE(handle)


def windows():
    titles = []

    @c.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def record(hwnd, _):
        title = c.create_unicode_buffer(512)
        user.GetWindowTextW(wt.HWND(hwnd), title, len(title))
        if user.IsWindowVisible(wt.HWND(hwnd)) and "Navi T3 OS" in title.value:
            titles.append((hwnd, title.value))
        return True

    user.EnumDesktopWindows(desk, record, 0)
    return titles


def command(*args, ok=True):
    result = subprocess.run([exe, "vm", *args], capture_output=True, timeout=20)
    assert (result.returncode == 0) == ok, result.stderr[-500:]
    if ok:
        return json.loads(result.stdout)


def pressure():
    """Use up spare host memory, then release it, and watch a dynamic guest follow."""
    def until(check, what):
        for _ in range(60):
            state = command("status")
            assert state["state"] == "running", state
            if check(state):
                return state
            time.sleep(1.5)
        raise AssertionError(what)

    start = command("status")
    ceiling = start["ceiling_mib"]
    assert start["dynamic"] and ceiling > 4096, "Need a dynamic guest above its 4096 MiB floor"
    until(lambda state: state["memory_mib"] == ceiling, "Guest did not start at its full size")
    ballast = []
    try:
        # Navi shrinks the guest below 4096 MiB free and stops it below 1500 MiB.
        while command("telemetry")["available_mib"] > 3700:
            ballast.append(bytearray(os.urandom(4096) * (128 * 256)))
            assert len(ballast) < 200
        # Shrinking limits further growth. QEMU on Windows cannot return pages already used.
        goal = max(4096, ceiling - 512)
        low = until(lambda state: state["memory_mib"] <= goal, "Guest kept its memory under pressure")
        print("Under pressure", low["memory_mib"], "of", ceiling, "MiB with", low["available_mib"], "free", flush=True)
    finally:
        ballast.clear()
    back = until(lambda state: state["memory_mib"] == ceiling, "Guest did not grow back")
    print("After release", back["memory_mib"], "MiB with", back["available_mib"], "free", flush=True)


def idle(seconds=60):
    """Measure the guest while it waits at its login prompt."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import guest_usage
    handle = guest_usage.find(pkg / "qemu/qemu-system-x86_64.exe")
    assert handle, "Guest process not found"
    try:
        # Give startup services time to finish.
        time.sleep(60)
        start, before = time.monotonic(), guest_usage.sample(handle)
        time.sleep(seconds)
        after = guest_usage.sample(handle)
        used = (after[0] - before[0]) / (time.monotonic() - start)
        print(f"Startup used {before[0]:.1f} CPU seconds. Idle for {seconds} s: {used * 100:.1f}% of one core, "
              f"{after[1]:.0f} MiB resident", flush=True)
    finally:
        kernel.CloseHandle(handle)


def run(persistent=False, recovery=None):
    if persistent:
        for _ in range(75):
            if command("telemetry")["available_mib"] >= (5450 if os.environ.get("NAVI_SMALL_CONSOLE") else 8850):
                break
            time.sleep(2)
        else:
            raise RuntimeError("Insufficient host memory for the next persistent boot")
    command("console", ok=False)
    command("console", "--confirm", "--graphics", ok=False)
    command("pause")
    command("console", "--confirm", ok=False)
    command("resume")
    info = c.create_string_buffer(104)  # STARTUPINFOW on x64
    wt.DWORD.from_buffer(info).value = len(info)
    name = c.create_unicode_buffer(desktop)
    c.c_void_p.from_buffer(info, 16).value = c.addressof(name)
    pi = c.create_string_buffer(24)
    args = [str(exe), "vm", "console", "--confirm"]
    if persistent:
        args.append("--persistent")
        if recovery:
            args.append(recovery)
    if os.environ.get("NAVI_SMALL_CONSOLE") == "1":
        args.append("--diagnostic")
    if "--keyboard" in sys.argv or "--crash" in sys.argv or "--trace" in sys.argv:
        args = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--observe"] + args[4:] + (["--keyboard"] if "--keyboard" in sys.argv else [])
    cmd = c.create_unicode_buffer(subprocess.list2cmdline(args))
    if not kernel.CreateProcessW(args[0], cmd, None, None, False, 0x08000000,
                                 None, str(pkg), info, pi):
        raise c.WinError(c.get_last_error())
    proc = wt.HANDLE.from_buffer(pi)
    kernel.CloseHandle(wt.HANDLE.from_buffer(pi, 8))
    generation = None
    try:
        for _ in range(35):
            if kernel.WaitForSingleObject(proc, 400) == 0:
                raise RuntimeError("Console closed before startup")
            state = command("status")
            if state.get("mode") == "console":
                generation = state["generation"]
                break
        assert generation and not state["network"] and state["persistent"] == persistent
        command("stop", "--confirm", "--generation", uuid.uuid4().hex, ok=False)
        command("console", "--confirm", ok=False)
        if "--crash" in sys.argv:
            for _ in range(30):
                if windows():
                    break
                time.sleep(.2)
            assert windows()
            assert kernel.TerminateProcess(proc, 77)
            assert kernel.WaitForSingleObject(proc, 8000) == 0
            for _ in range(40):
                if not windows() and command("status")["state"] == "stopped":
                    break
                time.sleep(.25)
            assert not windows() and command("status")["state"] == "stopped"
            print("Forced test controller exit closed the SDL VM and released its lock")
            return
        if "--keyboard" in sys.argv:
            for _ in range(100):
                if (root / "login").exists() and windows():
                    break
                assert kernel.WaitForSingleObject(proc, 1000) != 0
            assert (root / "login").exists(), "Expected login prompt missing"
            for _ in range(20):
                if (root / "echoed").exists():
                    break
                time.sleep(.4)
            assert (root / "echoed").exists(), "Guest keyboard echo missing"
            print("Guest prompt matched. Guest keyboard echo verified without pressing Enter.", flush=True)
        for _ in range(36):
            assert kernel.WaitForSingleObject(proc, 1500) != 0
            if windows() and command("status").get("elapsed_seconds", 0) >= 35:
                break
        if "--pressure" in sys.argv:
            pressure()
        if "--idle" in sys.argv:
            idle()
        state = command("status")
        print(windows(), state, flush=True)
        assert windows() and state["generation"] == generation and state["overlay_bytes"] > 0
        assert not list(root.rglob("*.iso")) and not list(root.rglob("*.pem"))
    finally:
        if generation and kernel.WaitForSingleObject(proc, 0) != 0:
            command("stop", "--confirm", "--generation", generation)
        assert kernel.WaitForSingleObject(proc, 210000) == 0
        code = wt.DWORD()
        kernel.GetExitCodeProcess(proc, c.byref(code))
        kernel.CloseHandle(proc)
        assert code.value == (77 if "--crash" in sys.argv else 0), (root / "failure").read_text() if (root / "failure").exists() else code.value
    assert not windows() and command("status")["state"] == "stopped"
    if persistent:
        assert (root / "console/saved.qcow2").stat().st_size > 1024**2
        assert not (root / "console/pending.qcow2").exists()
    else:
        assert not list(root.rglob("*.qcow2"))
    print("Console, pause, ownership, duplicate rejection, stop and overlay cleanup passed")


try:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        os.environ["NAVI_VM_ROOT"] = str(root)
        if "--persistent" in sys.argv and "--crash" in sys.argv:
            run(True)
            sys.argv.remove("--crash")
            disk = root / "console"
            assert not (disk / "saved.qcow2").exists()
            digest = hashlib.sha256((disk / "pending.qcow2").read_bytes()).digest()
            command("console", "--persistent", "--diagnostic", "--confirm", ok=False)
            run(True, "--recover")
            archive, = disk.glob("interrupted-*.qcow2")
            assert hashlib.sha256(archive.read_bytes()).digest() == digest
            print("Recovered a forcibly interrupted console and preserved the original interrupted file")
        elif "--persistent" in sys.argv:
            run(True)
            saved = root / "console/saved.qcow2"
            before = hashlib.sha256(saved.read_bytes()).digest()
            print("First disk validated", saved.stat().st_size, flush=True)
            run(True)
            assert hashlib.sha256(saved.read_bytes()).digest() != before
            print("Two clean boots advanced the same saved T3 disk")
        else:
            run()
finally:
    user.CloseDesktop(desk)
