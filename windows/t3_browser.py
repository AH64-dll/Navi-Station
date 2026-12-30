import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
import winreg
from contextlib import contextmanager
from pathlib import Path

here = Path(__file__).resolve().parent
import argparse
import hashlib
import msvcrt
import tempfile

sys.path.insert(0, str(here))
import bootstrap
import certificates
import navi_machine
import net_guard
import os_image
import tuning

os.environ["PATH"] = r"C:\Program Files\Git\usr\bin;" + os.environ["PATH"]
q = here.parent / "qemu"
runner = here.parent / "navi-vm.exe"
local = Path(os.environ["LOCALAPPDATA"])
if "NAVI_VM_ROOT" in os.environ:
    root = Path(os.environ["NAVI_VM_ROOT"])
else:
    # A packaged parent app redirects this folder only once it exists.
    (local / "Navi/t3").mkdir(parents=True, exist_ok=True)
    root = (local / "Navi/t3").resolve()
layer = root / "acer-bridge-v1.qcow2"
if not layer.exists() and "NAVI_VM_ROOT" not in os.environ:
    # An unpackaged launch can see a different LocalAppData than Codex.
    layer = (
        local
        / "Packages/OpenAI.Codex_2p2nqsd0c76g0/LocalCache/Local/Navi/t3"
        / layer.name
    )



def keep_log(source, log, limit=1024**2):
    """Copy QEMU messages up to a limit, and keep draining so QEMU never blocks.

    QEMU cannot discard or prefetch guest pages on Windows and warns about every
    page when guest memory changes. Those lines are dropped.
    """
    with source:
        for line in source:
            if b"MADV" not in line and log.tell() + len(line) <= limit:
                log.write(line)
                log.flush()


def available():
    stats = (ctypes.c_ulonglong * 8)()
    stats[0] = 64
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stats)):
        raise ctypes.WinError()
    return stats[2] // 1048576


def publish(path, data):
    with tempfile.NamedTemporaryFile(dir=root, delete=False, mode="w") as f:
        tmp = Path(f.name)
        json.dump(data, f)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def current(machine=False):
    """The one-off session, or the saved machine that stays on between commands."""
    name = "machine" if machine else "browser"
    with (root / f"{name}.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            try:
                data = json.loads((root / ("machine.json" if machine else "active.json")).read_bytes())
            except FileNotFoundError:
                return {"state": "initializing"}
            if uuid.UUID(hex=data["generation"]).hex != data["generation"]:
                raise RuntimeError("Invalid T3 generation")
            return data
        return {"state": "stopped"}


def inspect(command, confirm, expected):
    if command == "list":
        entries = sorted(
            (root / "browser-results").glob("*/receipt.json"),
            key=lambda x: x.stat().st_mtime,
            reverse=True,
        )
        return [
            json.loads(p.read_bytes())
            for p in entries[:25]
            if p.stat().st_size <= 65536
        ]
    active = current()
    saved = current(True)
    if active["state"] == "stopped" or command == "stop" and expected == saved.get("generation"):
        active = saved
    if command == "telemetry":
        return {
            "t3": active,
            "available_mib": available(),
            "free_bytes": shutil.disk_usage(root).free,
            "settings": tuning.load(root),
            "paused": os.path.lexists(root / ".paused"),
        }
    if command == "stop":
        if not confirm or not expected or expected != active.get("generation"):
            raise ValueError(
                "Stop requires --confirm --generation and the current T3 generation from status"
            )
        (root / ("stop-" + expected)).touch(exist_ok=True)
        return {"stop_requested": expected}
    return active


def load_os_config():
    try:
        import navi_os_settings
        return navi_os_settings.load_os_settings(root)
    except Exception:
        return {
            "virtual_machine": {"storage_bus": "auto", "power_policy": "balanced"},
            "navi_os": {"profile": "worker", "desktop_on_demand": False},
            "security": {
                "network_policy": "isolated",
                "clipboard_enabled": False,
                "telemetry_enabled": False,
            },
        }


def resolve_storage_bus(requested=None, acer=True):
    bus = requested or load_os_config().get("virtual_machine", {}).get("storage_bus", "auto")
    if bus == "auto":
        # Only Navi OS images are known to include the VirtIO boot driver.
        bus = "ide" if acer else "virtio-scsi"
    if bus not in ("ide", "virtio-blk", "virtio-scsi"):
        raise ValueError(f"Unsupported storage bus: {bus}")
    return bus


def storage_device_args(bus):
    if bus == "virtio-blk":
        return ["-device", "virtio-blk-pci,drive=rootdisk,bootindex=1"]
    if bus == "virtio-scsi":
        return [
            "-device", "virtio-scsi-pci,id=scsi0",
            "-device", "scsi-hd,bus=scsi0.0,drive=rootdisk,bootindex=1",
        ]
    return ["-device", "ide-hd,bus=ide.1,drive=rootdisk,bootindex=1"]


def is_acer_backed(image_path):
    """Return True if the QCOW2 header references /mnt/wsl/acer (or is inside it)."""
    p = Path(image_path)
    if "mnt\\wsl\\acer" in str(p).lower() or "mnt/wsl/acer" in str(p).lower():
        return True
    try:
        with p.open("rb") as fh:
            header = fh.read(65536)
        return b"mnt/wsl/acer" in header or b"mnt\\wsl\\acer" in header
    except OSError:
        return False


def prepare(gen, folder, os_seed=None):
    session = folder / "session"
    certificates.issue(session)
    (session / "generation.txt").write_text(gen)
    bootstrap.seed(
        session / "guest.iso",
        session / "guest",
        here / "navi-vm-linux",
        here,
        gen,
        os_seed=os_seed,
    )
    return session / "guest.iso"


def worker(gen, folder, proc, graphics, task, attach, kind="fixture", goal=None):
    session = folder / "session"
    path = r"\\.\pipe\navi-t3-" + gen
    for _ in range(300):
        if ctypes.windll.kernel32.WaitNamedPipeW(path, 50):
            break
        if proc.poll() is not None:
            raise RuntimeError((folder / "qemu.log").read_text()[-500:])
        time.sleep(0.05)
    else:
        raise TimeoutError("no guest pipe")
    job = {
        "kind": kind,
        "generation": gen,
        "id": task or "offline-browser",
        "goal": goal
        if kind == "shell"
        else "Navi graphics check"
        if graphics
        else "Render the existing offline browser fixture",
        "deadline": int(time.time()) + 210,
    }
    with (folder / "client.log").open("wb") as out:
        p = subprocess.Popen(
            [runner, "send-port", session, str(proc.pid)],
            stdin=subprocess.PIPE,
            stdout=out,
            stderr=out,
        )
    try:
        attach(p)
        p.stdin.write(json.dumps(job).encode())
        p.stdin.close()
    except BaseException:
        p.kill()
        p.wait()
        raise
    return p


def check_base(graphics, console=False):
    if not console and not (here / "navi-vm-linux").is_file():
        raise RuntimeError("Missing optional T3 guest worker. Install the T3 package to run fixtures.")
    # A linked Navi OS image needs neither the Acer SSD nor WSL.
    image = os_image.find(root)
    if image:
        return image
    if not layer.is_file():
        raise RuntimeError("Navi OS is not linked. Open Navi Setup and choose Navi OS.")
    selected = layer.with_name("acer-render-v2.qcow2") if graphics else layer
    expected = (
        "4d92420e704b423cb42acb016e6eca8038bb1c7575925766364cbb8a6599931a"
        if graphics
        else "ee98cf5e23eb2eb9ff8b170171fed4caf52ec50ff60540f0aaffddad2a943f65"
    )
    import acer
    acer.probe()
    base = Path(r"\\wsl.localhost\Debian\mnt\wsl\acer") / acer.DIRECTORY / "base.qcow2"
    if base.stat().st_size != 15634137088:
        raise RuntimeError("Unexpected Acer image size through Windows")
    if console:
        return base
    if (
        selected.stat().st_size > 8 * 1024**2
        or hashlib.sha256(selected.read_bytes()).hexdigest() != expected
    ):
        raise RuntimeError("Acer compatibility layer changed")
    return selected


@contextmanager
def gpu_preference(vendor):
    """Apply a per-executable hint only for this run, preserving user overrides."""
    if vendor == "Auto":
        yield
        return
    path = str((q / "qemu-system-x86_64.exe").resolve(strict=True))
    hint = {"NVIDIA": "GpuPreference=2;", "AMD": "GpuPreference=1;", "Intel": "GpuPreference=1;"}[vendor]
    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER, r"Software\Microsoft\DirectX\UserGpuPreferences"
    ) as key:
        try:
            current = winreg.QueryValueEx(key, path)
        except FileNotFoundError:
            current = None
        if current is not None:
            if current != (hint, winreg.REG_SZ):
                raise RuntimeError(
                    "Existing Windows graphics preference for this QEMU conflicts with Navi. Choose Auto to preserve it."
                )
            yield
            return
        winreg.SetValueEx(key, path, 0, winreg.REG_SZ, hint)
        try:
            yield
        finally:
            try:
                if winreg.QueryValueEx(key, path) == (hint, winreg.REG_SZ):
                    winreg.DeleteValue(key, path)
            except FileNotFoundError:
                pass


@contextmanager
def lifetime():
    """Keep the VM tied to this controller even on abrupt controller exit."""
    from ctypes import wintypes as wt

    class Limits(ctypes.Structure):
        _fields_ = [
            ("times", ctypes.c_int64 * 2), ("flags", wt.DWORD),
            ("working_sets", ctypes.c_size_t * 2), ("processes", wt.DWORD),
            ("affinity", ctypes.c_size_t), ("priority", wt.DWORD), ("schedule", wt.DWORD),
            ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wt.HANDLE
    job = wt.HANDLE(kernel.CreateJobObjectW(None, None))
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = Limits()
        limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())

        def attach(proc):
            if not kernel.AssignProcessToJobObject(job, wt.HANDLE(int(proc._handle))):
                raise ctypes.WinError(ctypes.get_last_error())

        yield attach
    finally:
        kernel.CloseHandle(job)


def boot(accel, folder, diagnostic, probe, graphics, gen, task, console=False, observer=None, persistent=False, recovery=None, storage_bus=None, kind="fixture", goal=None, admitted=None, hidden=False):
    selected = check_base(graphics, console)
    standalone_base = not is_acer_backed(selected)
    os_cfg = load_os_config()
    bus = resolve_storage_bus(storage_bus, acer=not standalone_base)
    vm_cfg = os_cfg.get("virtual_machine", {})
    power = vm_cfg.get("power_policy", "balanced")
    label = "Navi OS" if standalone_base else "Navi T3 OS"
    state_file = root / ("machine.json" if persistent else "active.json")
    # The saved Navi OS also takes commands from projects the owner allowed.
    live_machine = persistent and standalone_base
    # One-off agent jobs always stay offline.
    online = console and standalone_base and os_cfg.get("security", {}).get("network_policy") == "internet"
    profile = os_cfg.get("navi_os", {}).get("profile", "worker")
    if console and (task or graphics or probe):
        raise ValueError("The T3 console cannot accept worker jobs or graphics probes")
    budget = (128 if diagnostic and not persistent else 768) * 1024**2
    if standalone_base and not diagnostic:
        # Room for real work, such as installing tools, while keeping half the free space.
        budget = max(budget, min((16 if persistent else 4) * 1024**3, shutil.disk_usage(root).free // 2))
    if shutil.disk_usage(root).free < 1024**3 + budget + 128 * 1024**2:
        raise RuntimeError("Not enough scratch space to keep 1 GiB free")
    if not console:
        seed_meta = {
            "navi_os_version": "0.1.0",
            "profile": profile,
            "storage_bus": bus,
            "power_policy": os_cfg.get("virtual_machine", {}).get("power_policy", "balanced"),
            "network_policy": os_cfg.get("security", {}).get("network_policy", "isolated"),
            "desktop_on_demand": bool(os_cfg.get("navi_os", {}).get("desktop_on_demand", False)),
            "clipboard_enabled": bool(os_cfg.get("security", {}).get("clipboard_enabled", False)),
            "telemetry_enabled": bool(os_cfg.get("security", {}).get("telemetry_enabled", False)),
            "standalone_base": standalone_base,
        }
        prepare(gen, folder, os_seed=seed_meta)
    prefs = tuning.load(root)
    count = os.cpu_count() or 1
    reserve = tuning.host_reserve(tuning.windows_total()) if standalone_base else 4096
    if diagnostic:
        cpus = min(4, count, prefs["max_cpus"] or count)
        ram = 1280
    elif admitted:
        # Measured just before the job was claimed. The check below still protects Windows.
        cpus, ram, reserve = admitted
    elif standalone_base:
        cpus, ram, reserve = tuning.os_plan(prefs, *tuning.windows_memory(), tuning.windows_total(),
                                            count, vm_cfg.get("host_reserve_mib", 0), power)
    else:
        cpus, ram = tuning.browser_plan(prefs, *tuning.windows_memory(), count)
    if available() < reserve + ram:
        raise RuntimeError(f"Need {reserve + ram} MiB free including host reserve")
    if os.path.lexists(root / ".paused"):
        raise RuntimeError("Local work paused")
    stop = root / ("stop-" + gen)
    if stop.exists():
        raise RuntimeError("T3 cancelled before launch")
    disk = None
    if persistent:
        from console_disk import ConsoleDisk
        disk = ConsoleDisk(root, q / "qemu-img.exe", selected)
        run = disk.start(recovery, budget)
        budget += run.stat().st_size
    else:
        run = folder / "run.qcow2"
        subprocess.run(
            [
                q / "qemu-img.exe",
                "create",
                "-q",
                "-f",
                "qcow2",
                "-F",
                "qcow2",
                "-b",
                selected,
                run,
            ],
            check=True,
        )
    name = "navi-qmp-" + gen
    args = [
        q / "qemu-system-x86_64.exe",
        "-S",  # Resume only after lifetime and QMP ownership checks.
        "-machine",
        "q35,accel=" + accel,
        "-smp",
        f"{cpus},sockets=1,cores={cpus},threads=1",
        "-m",
        str(ram),
        "-nodefaults",
        "-no-user-config",
        "-display",
        "sdl,gl=off,window-close=off" if live_machine else "sdl,gl=off" if console else "egl-headless" if graphics else "none",
        "-device",
        "virtio-vga-gl" if graphics else "VGA",
        "-nic",
        "none",
        "-monitor",
        "none",
        "-qmp",
        "pipe:" + name,
        "-serial",
        "none",
        "-L",
        q / "share",
        "-drive",
        f"file={run.name},format=qcow2,if=none,id=rootdisk" + (",discard=unmap" if bus != "ide" else ""),
        *storage_device_args(bus),
    ]
    guard = None
    if online or live_machine:
        guard = net_guard.Guard()
        args += ["-netdev", "user,id=net0,ipv6=off", "-device", "virtio-net-pci,netdev=net0", *guard.arguments()]
    if console:
        if persistent:
            args += ["-no-shutdown"]
        if live_machine:
            args += navi_machine.arguments(gen)
        elif persistent:
            args += ["-no-reboot"]
        title = (f"{label} - changes are saved when you shut it down" if live_machine else
                 f"{label} - {'internet on' if online else 'offline'} - "
                 f"{'changes are kept after shutdown' if persistent else 'changes are discarded'}")
        args += ["-name", title, "-audiodev", "none,id=silent"]
    else:
        # Navi OS skips its desktop when it sees this credential.
        args += [
            "-smbios", "type=11,value=io.systemd.credential:navi.job=1",
            "-device", "virtio-serial-pci",
            "-chardev", "pipe,id=transport,path=navi-t3-" + gen,
            "-device", "virtserialport,chardev=transport,name=org.navi.worker",
        ]
    args += [
        "-cpu", "max",
        "-rtc", "base=utc,clock=host",
        "-object", "rng-builtin,id=rng0",
        "-device", "virtio-rng-pci,rng=rng0",
    ]
    if prefs["dynamic"] or probe:
        args += ["-device", "virtio-balloon-pci,id=balloon0,deflate-on-oom=on"]
    if not console:
        args += [
            "-drive",
            "file=session/guest.iso,if=none,format=raw,id=seed,readonly=on",
            "-device",
            "ide-cd,drive=seed,bus=ide.0",
        ]
    with (
        (folder / "qemu.log").open("wb") as log,
        gpu_preference(prefs["gpu"] if graphics else "Auto"),
        lifetime() as attach,
    ):
        proc = subprocess.Popen(
            args,
            cwd=run.parent,
            stderr=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            # Background jobs should not slow down the apps in front of them.
            creationflags=subprocess.CREATE_NO_WINDOW
            | (0 if console and not hidden or power == "performance" else subprocess.BELOW_NORMAL_PRIORITY_CLASS),
        )
        copier = threading.Thread(target=keep_log, args=(proc.stderr, log), daemon=True)
        copier.start()
        start = time.monotonic()
        client = None
        pipe = None
        machine = None
        pressure = None
        try:
            attach(proc)
            if live_machine:
                threading.Thread(target=navi_machine.show_window, args=(proc.pid, not hidden, 30), daemon=True).start()
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError((folder / "qemu.log").read_text()[-480:])
                try:
                    pipe = open("\\\\.\\pipe\\" + name, "r+b", buffering=0)  # noqa: SIM115 - closed in finally
                    break
                except OSError:
                    time.sleep(0.1)
            if not pipe:
                raise RuntimeError("no QMP")
            import msvcrt

            h = ctypes.c_void_p(msvcrt.get_osfhandle(pipe.fileno()))
            owner = ctypes.c_ulong()
            if (
                not ctypes.windll.kernel32.GetNamedPipeServerProcessId(
                    h, ctypes.byref(owner)
                )
                or owner.value != proc.pid
            ):
                raise RuntimeError("Unexpected monitor owner")
            if live_machine:
                machine = navi_machine.Machine(root, gen, proc.pid)
            if not console:
                client = worker(gen, folder, proc, graphics, task, attach, kind, goal)

            guest_shutdown = False
            powerdown = None
            fallback_sent = False

            def receive(timeout=12):
                nonlocal guest_shutdown
                until = time.monotonic() + timeout
                while time.monotonic() < until:
                    avail = ctypes.c_ulong()
                    if not ctypes.windll.kernel32.PeekNamedPipe(
                        h, None, 0, None, ctypes.byref(avail), None
                    ):
                        raise OSError("QMP closed")
                    if not avail.value:
                        time.sleep(0.04)
                        continue
                    msg = json.loads(pipe.readline())
                    if msg.get("event") == "RESET" and machine:
                        machine.channel.restarted()
                    if msg.get("event") == "SHUTDOWN":
                        reason = msg.get("data", {}).get("reason")
                        guest_shutdown |= reason == "guest-shutdown" or (reason == "guest-reset" and powerdown is not None)
                    if "event" not in msg:
                        return msg
                raise TimeoutError("Monitor timed out")

            def cmd(op, **args):
                try:
                    pipe.write(
                        json.dumps({"execute": op, "arguments": args}).encode() + b"\n"
                    )
                    ans = receive()
                except TimeoutError:
                    raise
                except (OSError, ValueError) as exc:
                    # The monitor closes a moment before the process is reported as ended.
                    try:
                        proc.wait(5)
                    except subprocess.TimeoutExpired:
                        raise exc from None
                    raise RuntimeError(f"{label} stopped unexpectedly") from None
                if "error" in ans:
                    raise RuntimeError(ans)
                return ans["return"]

            if "QMP" not in receive():
                raise RuntimeError("Invalid monitor greeting")
            cmd("qmp_capabilities")
            if machine:
                machine.tick(cmd)
            cmd("cont")
            if not cmd("query-status")["running"]:
                raise RuntimeError("Windows reported a stopped VM")
            live = {
                "state": "running",
                "mode": "console" if console else kind,
                "navi_os": standalone_base,
                "persistent": persistent,
                "generation": gen,
                "cpus": cpus,
                "ceiling_mib": ram,
                "accelerator": accel,
                "storage_bus": bus,
                "navi_os_profile": profile,
                "standalone_base": standalone_base,
                "graphics": graphics,
                "diagnostic": diagnostic,
                "network": online,
                "dynamic": prefs["dynamic"] and not diagnostic,
            }
            publish(state_file, live)
            changes = []
            last = start

            def resize(target):
                before_rss = None
                try:
                    import hardware as _hw
                    before_rss = _hw.measure_process_host_rss_mib(proc.pid)
                except Exception:
                    pass
                cmd("balloon", value=target * 1048576)
                for _ in range(100 if probe else 12):
                    actual = cmd("query-balloon")["actual"] // 1048576
                    if actual == target:
                        break
                    time.sleep(0.2)
                after_rss = None
                try:
                    import hardware as _hw
                    after_rss = _hw.measure_process_host_rss_mib(proc.pid)
                except Exception:
                    pass
                changes.append({
                    "requested_mib": target,
                    "actual_mib": actual,
                    "host_rss_before_mib": before_rss,
                    "host_rss_after_mib": after_rss,
                })

            while console or client.poll() is None:
                if console and proc.poll() is not None:
                    if proc.returncode:
                        raise RuntimeError(f"{label} stopped unexpectedly")
                    break
                if console and observer is not None:
                    observer(cmd, folder)
                if machine:
                    machine.tick(cmd)
                    if live["network"] != machine.network or live.get("ready") != machine.channel.ready.is_set():
                        live.update(network=machine.network, ready=machine.channel.ready.is_set())
                        publish(state_file, live)
                if persistent:
                    if cmd("query-status")["status"] == "shutdown":
                        cmd("quit")
                        proc.wait(15)
                        break
                    if (stop.exists() or pressure) and powerdown is None:
                        if machine:
                            machine.stopping = True
                            cmd("set-action", reboot="shutdown")
                        # Navi OS 0.1.0+ honors ACPI powerdown; retain Ctrl+Alt+Del fallback for legacy 0.0.5.
                        cmd("system_powerdown")
                        powerdown = time.monotonic()
                        fallback_sent = False
                        live["state"] = "stopping"
                        publish(state_file, live)
                    if powerdown and not fallback_sent and time.monotonic() - powerdown > 10:
                        cmd("send-key", keys=[{"type": "qcode", "data": key}
                                              for key in ("ctrl", "alt", "delete")])
                        fallback_sent = True
                    if powerdown and time.monotonic() - powerdown > 180:
                        raise RuntimeError("Shutdown timed out. Unfinished T3 disk retained for recovery.")
                elif stop.exists():
                    cmd("system_powerdown")
                    try:
                        proc.wait(8)
                    except subprocess.TimeoutExpired:
                        cmd("quit")
                    if console:
                        break
                    raise RuntimeError("T3 stop requested for this generation")
                if proc.poll() is not None:
                    raise RuntimeError("T3 stopped unexpectedly")
                if not console and time.monotonic() - start > 205:
                    raise TimeoutError("Guest timed out")
                overlay_now = run.stat().st_size
                avail_now = available()
                free_now = shutil.disk_usage(root).free
                if machine and not pressure and (overlay_now > budget or avail_now < 1500 or free_now < 1024**3):
                    # Shut down properly while there is still room to, so nothing is lost.
                    pressure = "memory" if avail_now < 1500 else "disk space"
                if pressure and avail_now > 600 and free_now > 256 * 1024**2:
                    time.sleep(0.5)
                    continue
                if (
                    overlay_now > budget
                    or avail_now < 1500
                    or free_now < 1024**3
                ):
                    raise RuntimeError(
                        f"Stopping T3 under resource pressure (overlay={overlay_now // 1048576}/{budget // 1048576}MiB avail={avail_now}MiB free={free_now // 1048576}MiB elapsed={round(time.monotonic()-start,1)}s)"
                    )
                if time.monotonic() - last > 5:
                    last = time.monotonic()
                    actual = (
                        cmd("query-balloon")["actual"] // 1048576
                        if prefs["dynamic"] or probe
                        else ram
                    )
                    free = available()
                    live.update(
                        memory_mib=actual,
                        available_mib=free,
                        overlay_bytes=run.stat().st_size,
                        elapsed_seconds=round(last - start, 1),
                    )
                    publish(state_file, live)
                    floor = tuning.OS_FLOOR if standalone_base else 4096
                    if live["dynamic"] and floor <= actual <= ram:
                        target = tuning.balance(actual, ram, free, floor, reserve)
                        if target != actual:
                            resize(target)
                time.sleep(0.5)
            if disk:
                if not guest_shutdown or proc.returncode != 0:
                    raise RuntimeError("Guest shutdown unconfirmed. Pending T3 disk retained for recovery.")
                check_base(False, True)
                disk.commit()
            if console:
                return dict(mode="console", generation=gen, cpus=cpus, memory_mib=ram,
                            dynamic=live["dynamic"], network=online, temporary=not persistent,
                            low_on=pressure,
                            changes=changes, elapsed_seconds=round(time.monotonic()-start, 1))
            if client.returncode:
                raise RuntimeError((folder / "client.log").read_text()[-450:])
            if probe:
                resize(max(4096 if not diagnostic and not standalone_base else 0, ram - 64))
                resize(ram)
                if any(x["actual_mib"] != x["requested_mib"] for x in changes):
                    raise RuntimeError("Guest did not acknowledge live RAM targets")
            boot_job_seconds = round(time.monotonic() - start, 2)
            host_rss_mib = None
            try:
                import hardware as _hw
                host_rss_mib = _hw.measure_process_host_rss_mib(proc.pid)
            except Exception:
                pass
            publish(state_file, dict(live, state="stopping"))
            shutdown_start = time.monotonic()
            acpi_graceful = False
            cmd("system_powerdown")
            try:
                proc.wait(15)
                acpi_graceful = True
            except subprocess.TimeoutExpired:
                cmd("quit")
            shutdown_seconds = round(time.monotonic() - shutdown_start, 2)
        finally:
            if machine:
                machine.close()
            if guard:
                guard.close()
            if proc.poll() is None:
                try:
                    proc.wait(4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            copier.join(5)
            if pipe:
                pipe.close()
            if client and client.poll() is None:
                client.kill()
                client.wait()
    check_base(graphics)
    session = folder / "session"
    jobs = json.loads(subprocess.check_output([runner, "list", session], timeout=10))
    if len(jobs) != 1 or jobs[0]["state"] != "completed":
        raise RuntimeError("Incomplete job")
    result = root / "browser-results" / gen
    result.mkdir(parents=True)
    png = result / ((task or "offline-browser") + (".json" if kind == "shell" else ".png"))
    shutil.copyfile(session / png.name, png)
    receipt = {
        "generation": gen,
        "accelerator": accel,
        "storage_bus": bus,
        "navi_os_profile": profile,
        "standalone_base": standalone_base,
        "cpus": cpus,
        "memory_mib": ram,
        "diagnostic": diagnostic,
        "dynamic": live["dynamic"],
        "changes": changes,
        "boot_to_job_seconds": boot_job_seconds,
        "shutdown_seconds": shutdown_seconds,
        "acpi_graceful_shutdown": acpi_graceful,
        "host_rss_mib": host_rss_mib,
        "sha256": hashlib.sha256(png.read_bytes()).hexdigest(),
        "job": jobs[0],
    }
    if graphics:
        report = json.loads((folder / "client.log").read_bytes())["graphics"]
        receipt["graphics"] = report
        receipt["preference"] = prefs["gpu"]
        renderer = next(
            (line for line in report.splitlines() if line.startswith("renderer ")), ""
        )
        detected = next(
            (vendor for vendor in ("NVIDIA", "AMD", "Intel") if vendor in renderer), None
        )
        receipt["graphics_verified"] = bool(
            detected
            and prefs["gpu"] in ("Auto", detected)
            and "virgl" in renderer
            and "pixel [0, 255, 0, 255]" in report.splitlines()
        )
    if kind == "shell":
        evidence = json.loads(png.read_bytes())
        receipt.update({k: evidence[k] for k in ("exit", "timed_out", "elapsed_ms", "output_bytes")})
    (result / "receipt.json").write_text(json.dumps(receipt, indent=2))
    if graphics:
        if not receipt["graphics_verified"]:
            raise RuntimeError(
                f"Requested GPU rendering was not verified. See {result / 'receipt.json'}"
            )
    return dict(receipt, artifact=str(png))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        nargs="?",
        default="fixture",
        choices=("fixture", "console", "status", "stop", "list", "telemetry"),
    )
    parser.add_argument("--generation")
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--diagnostic", action="store_true")
    parser.add_argument("--persistent", action="store_true")
    parser.add_argument("--hidden", action="store_true")
    recovery = parser.add_mutually_exclusive_group()
    recovery.add_argument("--recover", dest="recovery", action="store_const", const="recover")
    recovery.add_argument("--rollback", dest="recovery", action="store_const", const="rollback")
    parser.add_argument("--graphics", action="store_true")
    parser.add_argument("--probe-balloon", action="store_true")
    parser.add_argument("--accel", choices=["whpx", "tcg"], default="whpx")
    parser.add_argument("--storage-bus", choices=["ide", "virtio-blk", "virtio-scsi"], default=None)
    opts = parser.parse_args()
    if opts.persistent and opts.command != "console" or (opts.recovery or opts.hidden) and not opts.persistent:
        parser.error("Use recovery options only with console --persistent")
    if not root.is_absolute() or root.resolve() != root:
        raise ValueError("Use a local private VM directory")
    root.mkdir(parents=True, exist_ok=True)
    if opts.command not in ("fixture", "console"):
        print(json.dumps(inspect(opts.command, opts.confirm, opts.generation)))
        return
    if not opts.confirm:
        parser.error("Review the session and pass --confirm")
    result = run_fixture(opts)
    if opts.command == "console" or "fixture" in sys.argv[1:]:
        print(json.dumps(result))
    else:
        if opts.graphics:
            print("Virtual graphics verified by pixel readback", result["graphics"])
        print(result["cpus"], "vCPUs,", result["memory_mib"], "MiB at startup")
        print("Browser test passed", result["artifact"], sep="\n")


def release_base_cache(selected=None):
    if selected is not None and not is_acer_backed(selected):
        return
    import acer
    # WSL can retain several GiB of duplicate disk cache after QEMU exits.
    try:
        subprocess.run(
            ["wsl.exe", "-d", "Debian", "--exec", "python3", "-I", "-c",
             "import os,sys; f=open('/mnt/wsl/acer/'+sys.argv[1]+'/base.qcow2','rb');"
             "os.posix_fadvise(f.fileno(),0,0,os.POSIX_FADV_DONTNEED)", acer.DIRECTORY],
            timeout=8, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        pass


def admit(opts):
    """Refuse a job for lack of memory before claiming it, so it stays queued."""
    if opts.diagnostic:
        return None
    prefs, count = tuning.load(root), os.cpu_count() or 1
    if is_acer_backed(check_base(opts.graphics)):
        return *tuning.browser_plan(prefs, *tuning.windows_memory(), count), 4096
    cfg = load_os_config().get("virtual_machine", {})
    return tuning.os_plan(prefs, *tuning.windows_memory(), tuning.windows_total(), count,
                          cfg.get("host_reserve_mib", 0), cfg.get("power_policy", "balanced"))


def explain(generation, task, exc):
    """Keep the reason a claimed job failed, for the owner and the agent that asked."""
    folder = root / "browser-results" / generation
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{task}.json"
    if not path.exists():
        path.write_text(json.dumps(dict(error=str(exc)[:2000])), "utf-8")


def run_fixture(opts, task=None, observer=None):
    import assignments

    persistent = getattr(opts, "persistent", False)
    state_file = root / ("machine.json" if persistent else "active.json")
    # The saved machine can stay on while one-off jobs run beside it.
    with (root / ("machine.lock" if persistent else "browser.lock")).open("a+b") as lock:
        lock.seek(0)
        for attempt in range(10):
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except PermissionError:
                if attempt == 9:
                    raise RuntimeError("Navi OS is already on." if persistent else
                                       "The virtual machine is busy. Wait for the current job or window to close.") from None
                time.sleep(0.05)
        generation = uuid.uuid4().hex
        claimed = False
        kind, goal, admitted = "fixture", None, None
        if persistent:
            for name in ("machine.key", "machine-error.json"):
                (root / name).unlink(missing_ok=True)
        publish(state_file, {"state": "starting", "generation": generation})
        try:
            if os.path.lexists(root / ".paused"):
                raise RuntimeError("Local work paused")
            if task:
                admitted = admit(opts)
                kind, goal = assignments.claim(root, task, generation)
                claimed = True
                if kind not in ("fixture", "shell"):
                    raise ValueError("Expected a queued shell or browser job")
                if kind == "shell" and opts.graphics:
                    raise ValueError("Shell jobs do not use the graphics test")
            with tempfile.TemporaryDirectory(dir=root, prefix=f"boot-{generation}-") as tmp:
                selected_for_cache = check_base(opts.graphics, getattr(opts, "command", None) == "console")
                result = boot(
                    opts.accel,
                    Path(tmp),
                    opts.diagnostic,
                    opts.probe_balloon,
                    opts.graphics,
                    generation,
                    task,
                    console=getattr(opts, "command", None) == "console",
                    observer=observer,
                    persistent=persistent,
                    hidden=getattr(opts, "hidden", False),
                    recovery=getattr(opts, "recovery", None),
                    storage_bus=getattr(opts, "storage_bus", None),
                    kind=kind,
                    goal=goal,
                    admitted=admitted,
                )
            release_base_cache(selected_for_cache)
            if persistent and result.get("low_on"):
                navi_machine.write(root / "machine-error.json", dict(
                    error=f"Navi OS shut down because this PC was low on {result['low_on']}. Your changes were saved.",
                    at=int(time.time())))
            if claimed:
                result["assignment"] = assignments.finish(
                    root, task, "completed" if result.get("exit", 0) == 0 else "review")
                claimed = False
            return result
        except Exception as exc:
            if claimed:
                explain(generation, task, exc)
            if persistent:
                navi_machine.write(root / "machine-error.json", dict(error=str(exc)[:500], at=int(time.time())))
            raise
        finally:
            state_file.unlink(missing_ok=True)
            (root / ("stop-" + generation)).unlink(missing_ok=True)
            if claimed:
                assignments.finish(root, task, "review")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
