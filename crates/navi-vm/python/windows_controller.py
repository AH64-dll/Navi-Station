"""Native Windows admission checks and front end for Navi's Rust job ledger."""
import argparse
import ctypes
import importlib.util
import json
import msvcrt
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager

BASE = Path(os.environ["LOCALAPPDATA"]) / "Navi"
# A packaged parent app redirects this folder only once it exists. Create it first
# so later link checks compare the final path.
BASE.mkdir(parents=True, exist_ok=True)
BASE = BASE.resolve()


def own(name):
    """Windows gives packaged apps a private copy of single subfolders. Any other link stays refused."""
    path = BASE / name
    path.mkdir(exist_ok=True)
    final = path.resolve()
    packages = Path(os.environ["LOCALAPPDATA"]) / "Packages"
    if final.is_relative_to(packages) and final.parts[len(packages.parts) + 1:] == ("LocalCache", "Local", "Navi", name):
        return final
    return path


ROOT = Path(os.environ["NAVI_VM_ROOT"]) if "NAVI_VM_ROOT" in os.environ else own("t3")
MINI = Path(os.environ["NAVI_MINI_ROOT"]) if "NAVI_MINI_ROOT" in os.environ else own("mini")
BIN = Path(sys.argv[1]).resolve()
IMAGES = BIN.parent / "mini" if not os.getenv("NAVI_MINI_ROOT") and (BIN.parent / "mini").is_dir() else MINI
QEMU = Path(os.environ.get("NAVI_QEMU", BIN.parent / "qemu" / "qemu-system-x86_64.exe"))


def available():
    # MEMORYSTATUSEX holds two DWORDs followed by seven DWORDLONGs.
    data = (ctypes.c_ulonglong * 8)()
    data[0] = ctypes.sizeof(data)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(data)):
        raise ctypes.WinError()
    return data[2] // 1048576


def private(path):
    if not path.is_absolute():
        raise ValueError("An absolute local VM directory is required")
    path.mkdir(parents=True, exist_ok=True)
    if not path.is_dir() or path.resolve() != path or path.lstat().st_file_attributes & 0x400:
        raise ValueError("VM directories cannot be links")


def navi_os(prefs, cpu):
    """Whether a Navi OS image is linked and could start now."""
    helper = BIN.parent / "t3" / "os_image.py"
    if not helper.is_file():
        return dict(linked=False, error="This installation does not include the Navi OS tools")
    spec = importlib.util.spec_from_file_location("os_image", helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    state = module.status(ROOT)
    if state["linked"]:
        vm = load_os_settings(ROOT)["virtual_machine"]
        try:
            n, memory, _ = os_plan(prefs, *windows_memory(), windows_total(), cpu,
                                   vm["host_reserve_mib"], vm["power_policy"])
            state["capacity"] = dict(cpus=n, ceiling_mib=memory)
        except RuntimeError as exc:
            state["capacity_error"] = str(exc)
    return state


def checks():
    ram = available()
    cpu = min(128, os.cpu_count() or 1)
    prefs = load(ROOT)
    space = shutil.disk_usage(ROOT).free
    whpx = ctypes.c_uint()
    written = ctypes.c_uint()
    try:
        hr = ctypes.WinDLL("WinHvPlatform.dll").WHvGetCapability(
            0, ctypes.byref(whpx), 4, ctypes.byref(written))
        hypervisor = not hr and bool(whpx.value)
    except OSError:
        hypervisor = False
    mini = {
        "qemu": QEMU.is_absolute() and QEMU.is_file(),
        "kernel": (IMAGES / "vmlinuz").is_file(),
        "image": (IMAGES / "base.cpio").is_file(),
        "memory": ram >= 768, "space": space > 128 * 1024**2,
        "standard_user": not ctypes.windll.shell32.IsUserAnAdmin(),
        "unpaused": not os.path.lexists(ROOT / ".paused"),
    }
    report = dict(available_mib=ram, cpus=cpu, free_bytes=space,
                  whpx=hypervisor, settings=prefs,
                  mini=dict(ready=all(mini.values()), checks=mini, network=False),
                  t3=dict(ready=False,
                          sealed_base=(ROOT / "base.qcow2").is_file() or (ROOT / "navi-os-base.qcow2").is_file(),
                          navi_os_base=(ROOT / "navi-os-base.qcow2").is_file() or bool(os.environ.get("NAVI_OS_BASE")),
                          storage=space >= 64 * 1024**3,
                          fixture=all((BIN.parent / "t3" / f).is_file()
                                      for f in ("t3_browser.py", "navi-vm-linux")),
                          reason="Offline T3 browser and virtual graphics tests only. General sessions are not qualified."))
    try:
        n, memory = browser_plan(prefs, *windows_memory(), cpu)
        report["t3"]["browser_capacity"] = dict(cpus=n, ceiling_mib=memory)
    except RuntimeError as exc:
        report["t3"]["browser_capacity_error"] = str(exc)
    report["navi_os"] = navi_os(prefs, cpu)
    if ram >= 12288 and (prefs["max_gib"] or 8) >= 8:
        n, extra = plan(prefs, ram, cpu)
        report["t3"]["capacity"] = dict(cpus=n, ceiling_mib=8192+extra)
    return report


@contextmanager
def exclusive(slot):
    with (ROOT / f"mini-{slot}.lock").open("a+b") as f:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def sweep(before):
    """Remove boot scratch left by a killed Mini. Jobs cannot run for an hour."""
    for folder in MINI.glob("tmp*"):
        try:
            info = folder.lstat()
            if (info.st_file_attributes & 0x400 or not folder.is_dir() or info.st_mtime > before
                    or [item.name for item in folder.iterdir()] != ["boot"]):
                continue
            (folder / "boot").unlink()
            folder.rmdir()
        except OSError:
            continue


def main():
    parser = argparse.ArgumentParser(prog="navid vm")
    parser.add_argument("command", choices=["doctor","settings","os-settings","mini","stop-mini","pause","resume","local","devices"])
    parser.add_argument("--model", type=Path)
    parser.add_argument("--task")
    parser.add_argument("--resources")
    parser.add_argument("--config")
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--slot", type=int, choices=(1,2), default=1)
    opts = parser.parse_args(sys.argv[2:])
    private(ROOT)
    if opts.resources is not None and opts.command != "settings":
        parser.error("--resources requires settings")
    if opts.config is not None and opts.command != "os-settings":
        parser.error("--config requires os-settings")
    if opts.command == "os-settings":
        if opts.config is not None:
            payload = json.loads(sys.stdin.buffer.read(32768) if opts.config == "-" else opts.config)
            res = save_os_settings(ROOT, payload)
            return dict(res, effective=os_effective_state(ROOT, platform_name="windows"))
        return os_effective_state(ROOT, platform_name="windows")
    if opts.command == "settings":
        if opts.resources is not None:
            save(ROOT, json.loads(sys.stdin.buffer.read(4096) if opts.resources == "-" else opts.resources))
        return load(ROOT)
    if opts.command in ("local","devices"):
        runtime = BIN.parent / "llama" / "llama-completion.exe"
        if not runtime.is_file():
            raise RuntimeError("Windows Vulkan runtime missing")
        if opts.command == "devices":
            return dict(devices=local_devices(runtime), preference=load(ROOT)["gpu"])
        if not opts.confirm or not opts.model:
            parser.error("Local inference requires --confirm --model FILE.gguf and a reviewed prompt on stdin")
        model = opts.model.resolve(strict=True)
        if not model.is_file() or model.suffix.lower() != ".gguf":
            raise ValueError("Select a trusted GGUF file")
        with model.open("rb") as data:
            if data.read(4) != b"GGUF":
                raise ValueError("Invalid GGUF file")
        prompt = sys.stdin.buffer.read(1537)
        if not prompt.strip() or len(prompt)>1536 or b"\0" in prompt:
            raise ValueError("Use a nonempty UTF-8 prompt, up to 1536 bytes")
        prompt.decode("utf-8")
        with exclusive("gpu"):
            if os.path.lexists(ROOT / ".paused"):
                raise RuntimeError("Local work paused")
            size = (model.stat().st_size+1048575)//1048576
            pref = load(ROOT)["gpu"]
            gpu = choose_gpu(local_devices(runtime), size, pref)
            if not gpu or available() < size+4096:
                raise RuntimeError("Insufficient model headroom or preferred GPU unavailable")
            if os.path.lexists(ROOT / ".paused"):
                raise RuntimeError("Local work paused")
            return dict(runtime="windows-local", device=gpu, preference=pref,
                        text=infer(runtime,model,gpu,prompt))
    if opts.command == "doctor":
        return checks()
    if opts.command in ("pause","resume"):
        flag = ROOT / ".paused"
        if opts.command == "pause":
            flag.touch()
        else:
            flag.unlink(missing_ok=True)
        return dict(paused=flag.exists())
    private(MINI)
    active = ROOT / f"mini-{opts.slot}.active"
    if opts.command == "stop-mini":
        generation = uuid.UUID(hex=active.read_text().strip()).hex
        (MINI / ("stop-" + generation)).touch()
        return dict(stop_requested=generation)
    if not opts.confirm:
        parser.error("Review the program first, then use mini --confirm with UTF-8 stdin")
    if opts.task:
        sys.path.insert(0,str(BIN.parent/"t3"))
        import assignments
        queued=assignments.recent(ROOT,1,opts.task)
        if queued["kind"]!="python" or queued["state"]!="queued":
            raise ValueError("Only a queued Python assignment may use Mini")
        code=queued["goal"].encode()
    else:
        code = sys.stdin.buffer.read(65537)
    if not code.strip() or len(code) > 65536:
        raise ValueError("Expected a non-empty program of at most 64 KiB")
    with exclusive(opts.slot):
        sweep(time.time() - 3600)
        status = checks()["mini"]
        if not status["ready"] or shutil.disk_usage(MINI).free < 128 * 1024**2:
            raise RuntimeError(f"Mini unavailable: {status}")
        generation = uuid.uuid4().hex
        folder = ROOT / "mini-jobs" / generation
        private(folder)
        job = dict(id=opts.task or uuid.uuid4().hex, generation=generation, kind="python",
                   goal=code.decode("utf-8"), deadline=int(time.time())+110)
        claimed=False
        try:
            if opts.task:
                kind,goal=assignments.claim(ROOT,opts.task,generation,software=True)
                claimed=True
                if goal!=job["goal"]:raise ValueError("Assignment changed")
            active.write_text(generation)
            proc = subprocess.run([BIN, "mini", folder], input=json.dumps(job).encode(),
                stdout=subprocess.PIPE, check=True,
                env=dict(os.environ, NAVI_QEMU=str(QEMU), NAVI_MINI_ROOT=str(MINI), NAVI_MINI_IMAGES=str(IMAGES)))
            receipt = json.loads(proc.stdout)
            receipt["slot"] = opts.slot
            if claimed:
                result=json.loads(Path(receipt["artifact"]).read_bytes())
                receipt["assignment"]=assignments.finish(ROOT,opts.task,"completed" if result["exit"]==0 else "review")
                claimed=False
            return receipt
        finally:
            active.unlink(missing_ok=True)
            (MINI / ("stop-" + generation)).unlink(missing_ok=True)
            if claimed:assignments.finish(ROOT,opts.task,"review")


try:
    print(json.dumps(main(), indent=2))
except Exception as e:
    sys.exit(str(e))
