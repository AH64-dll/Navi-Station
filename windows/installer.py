"""Installs Navi Station for the current user. Navi Setup runs this file."""

import argparse
import ctypes
import hashlib
import importlib.util
import json
import msvcrt
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
import winreg
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

MANIFEST = "navi-package.json"
STATE = "installed.json"
# Navi Station is made of three parts. Files not listed here are shared.
PARTS = ("console", "vm", "os")
CONSOLE = (
    "Navi.exe",
    "NaviBrowserHost.exe",
    "anu-bot.exe",
    "bridge.js",
    "browser-host.ps1",
    "migrate.py",
    "Microsoft.Web.WebView2.",
    "WebView2",
    "app/",
    "sandbox/",
    "skills/",
)
VM = ("navi-vm.exe", "NaviVM.exe", "t3/", "qemu/", "llama/", "mini/")
SHARED_REQUIRED = {"navid.exe", "NaviLauncher.exe", "installer.py", "LICENSE"}
CONSOLE_REQUIRED = {
    "Navi.exe",
    "NaviBrowserHost.exe",
    "bridge.js",
    "app/ui/index.html",
    "app/ui/station.js",
    "Microsoft.Web.WebView2.Core.dll",
    "Microsoft.Web.WebView2.WinForms.dll",
    "WebView2Loader.dll",
}
VM_REQUIRED = {
    "navi-vm.exe",
    "NaviVM.exe",
    "t3/windows_queue.py",
    "t3/os_image.py",
}
REQUIRED = SHARED_REQUIRED | CONSOLE_REQUIRED | VM_REQUIRED
LAUNCHER = "Navi Launcher.exe"
SETUP = "Navi Setup.exe"
FOLDER = "Navi Station"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\NaviStation"


def part_of(name):
    """Which part a package file belongs to, or None when parts share it."""
    for part, prefixes in (("console", CONSOLE), ("vm", VM)):
        if any(name == p or (p[-1] in "/." and name.startswith(p)) or (p == "WebView2" and name.startswith(p))
               for p in prefixes):
            return part
    return None


def parts(names):
    chosen = [p for p in PARTS if p in names]
    check(chosen and set(names) <= set(PARTS), "Choose Navi Console, Navi VM or Navi OS")
    # Navi OS is a disk for the virtual machine, so it cannot run without Navi VM.
    if "os" in chosen and "vm" not in chosen:
        chosen.insert(chosen.index("os"), "vm")
    return chosen


def required(chosen):
    return (SHARED_REQUIRED | (CONSOLE_REQUIRED if "console" in chosen else set())
            | (VM_REQUIRED if "vm" in chosen else set()))


def check(ok, message):
    if not ok:
        raise ValueError(message)


def plain(path):
    check(path.resolve() == path, f"Unexpected redirected path: {path.name}")
    if os.path.lexists(path):
        info = path.lstat()
        check(
            not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            f"Unexpected reparse point: {path.name}",
        )
        check(
            stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode),
            "Unexpected file type",
        )
    return path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def files(base):
    # Walk actual directory entries. Never construct a path from an untrusted manifest.
    pending = [plain(base)]
    while pending:
        for path in pending.pop().iterdir():
            if plain(path).is_dir():
                pending.append(path)
            else:
                yield path


def inventory(base, chosen=PARTS):
    items = {}
    for path in files(base):
        name = path.relative_to(base).as_posix()
        if name != MANIFEST:
            items[name] = [path.stat().st_size, digest(path)]
    check(required(chosen) <= items.keys(), "Incomplete Windows package")
    if "console" in chosen:
        check(items["navid.exe"] == items["NaviBrowserHost.exe"], "Browser host mismatch")
    return items


def write(path, data):
    plain(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        Path(tmp.name).replace(path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def save(path, obj):
    write(path, (json.dumps(obj, sort_keys=True, indent=2) + "\n").encode())


def seal(source, version):
    check(re.fullmatch(r"[A-Za-z0-9._-]{1,80}", version), "Invalid version")
    save(
        source / MANIFEST, {"format": 1, "version": version, "files": inventory(source)}
    )
    return digest(source / MANIFEST)


def verify(source, expected=None):
    path = plain(source / MANIFEST)
    raw = path.read_bytes()
    checksum = hashlib.sha256(raw).hexdigest()
    check(expected is None or expected == checksum, "Manifest checksum mismatch")
    data = json.loads(raw)
    check(
        data.get("format") == 1 and isinstance(data.get("version"), str),
        "Invalid manifest",
    )
    chosen = parts(data.get("parts", PARTS))
    check(inventory(source, chosen) == data["files"], "Changed, missing or extra package files")
    return data, checksum


def require_idle(base):
    """Ask Windows for exclusive access without modifying the executable."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    for name in (
        "Navi.exe",
        "navid.exe",
        "navi-vm.exe",
        "NaviVM.exe",
        "NaviBrowserHost.exe",
        "anu-bot.exe",
        "qemu/qemu-system-x86_64.exe",
        "llama/llama-completion.exe",
    ):
        path = plain(base / name)
        if not path.exists():
            continue
        handle = kernel.CreateFileW(str(path), 0x40000000, 0, None, 3, 0, None)
        check(
            handle != wintypes.HANDLE(-1).value,
            f"Close running applications and check access to {name}",
        )
        kernel.CloseHandle(wintypes.HANDLE(handle))


def shell_folder(place):
    # Tests send every shortcut to one private folder.
    private = os.environ.get("NAVI_SETUP_LINKS")
    if private:
        folder = Path(private) / place
        folder.mkdir(parents=True, exist_ok=True)
        return folder
    # Ask Windows for the current user's Programs, Startup or Desktop directory.
    path = ctypes.create_unicode_buffer(260)
    number = {"menu": 2, "startup": 7, "desktop": 16}[place]
    hr = ctypes.windll.shell32.SHGetFolderPathW(None, number, None, 0, path)
    check(hr == 0 and path.value, "Cannot locate the Windows shortcut folder")
    return Path(path.value)


def shortcut(root, link, arguments, description, enabled):
    """Create or remove one shortcut. Never touch a shortcut to something else."""
    plain(link)
    if not enabled and not link.exists():
        return
    program = root / (SETUP if arguments == "" else LAUNCHER)
    # Supply paths as data so PowerShell never interprets folder names as commands.
    env = dict(
        os.environ,
        NAVI_LINK=str(link),
        NAVI_TARGET=str(program),
        NAVI_ARGUMENTS=arguments,
        NAVI_PROGRAM=str(root),
        NAVI_DESCRIPTION=description,
        NAVI_ENABLE=str(int(enabled)),
    )
    script = """
    $ErrorActionPreference = 'Stop'
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($env:NAVI_LINK)
    if (Test-Path -LiteralPath $env:NAVI_LINK) {
        if ($link.TargetPath -ne $env:NAVI_TARGET) {
            throw 'Shortcut belongs to a different installation'
        }
    }
    if ($env:NAVI_ENABLE -eq '1') {
        $link.TargetPath = $env:NAVI_TARGET
        $link.Arguments = $env:NAVI_ARGUMENTS
        $link.WorkingDirectory = $env:NAVI_PROGRAM
        $link.Description = $env:NAVI_DESCRIPTION
        $link.Save()
    }
    """
    powershell = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    if enabled:
        link.parent.mkdir(exist_ok=True)
    subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
        check=True,
        timeout=30,
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if not enabled:
        link.unlink()
        if link.parent.name == FOLDER and not any(link.parent.iterdir()):
            link.parent.rmdir()


def vm_root():
    override = os.environ.get("NAVI_VM_ROOT")
    if override:
        return Path(override)
    base = Path(os.environ["LOCALAPPDATA"]) / "Navi"
    base.mkdir(parents=True, exist_ok=True)
    return base.resolve() / "t3"


def os_tools(base):
    """Load the Navi OS image helper from a verified build."""
    spec = importlib.util.spec_from_file_location("os_image", base / "t3" / "os_image.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def hypervisor():
    found, written = ctypes.c_uint(), ctypes.c_uint()
    try:
        failed = ctypes.WinDLL("WinHvPlatform.dll").WHvGetCapability(
            0, ctypes.byref(found), 4, ctypes.byref(written)
        )
    except OSError:
        return False
    return not failed and bool(found.value)


def webview():
    client = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for hive, base in (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node"),
        (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE"),
        (winreg.HKEY_CURRENT_USER, "Software"),
    ):
        try:
            with winreg.OpenKey(hive, base + "\\" + client) as key:
                if winreg.QueryValueEx(key, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            continue
    return False


class Installer:
    def __init__(self, root, registry=None):
        self.root = plain(root)
        self.registry = registry
        self.state = root / STATE

    @contextmanager
    def locked(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with plain(self.root / "install.lock").open("a+b") as lock:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            yield

    def read(self):
        if not plain(self.state).exists():
            return {"active": None, "previous": None, "versions": {}}
        data = json.loads(self.state.read_bytes())
        for key in data["versions"]:
            check(re.fullmatch(r"build-[0-9a-f]{32}", key), "Invalid build ID")
        for field in ("active", "previous"):
            check(
                data[field] is None or data[field] in data["versions"],
                "Invalid build reference",
            )
        return data

    def checked(self, data, field="active"):
        key = data[field]
        check(key, f"No {field} installation")
        base = plain(self.root / key)
        verify(base, data["versions"][key]["sha256"])
        return base

    def deploy(self, source, repair=False, expected=None, chosen=("console", "vm"), progress=None):
        """Copy the chosen parts of a verified package into a new build and activate it."""
        chosen = [p for p in parts(chosen) if p != "os"]
        data = self.read()
        inside = source.is_relative_to(self.root)
        check(
            not self.root.is_relative_to(source)
            and (not inside or (data["active"] and source == self.root / data["active"])),
            "Use a separate trusted source package",
        )
        info, checksum = verify(source, expected)
        check(set(chosen) <= set(info.get("parts", PARTS)),
              "This copy of Navi Setup does not contain that part. Open the original Navi Setup file.")
        package = info.get("package", checksum)
        current = data["active"]
        meta = data["versions"].get(current, {})
        same = meta.get("package") == package and meta.get("parts") == chosen
        if current:
            require_idle(plain(self.root / current))
        if repair:
            check(current and same, "Repair requires the original matching package")
        elif current:
            self.checked(data)
            if same:
                return current
        items = {n: v for n, v in info["files"].items() if part_of(n) in (None, *chosen)}
        size = sum(v[0] for v in items.values())
        check(
            shutil.disk_usage(self.root).free >= size + 256 * 1024**2,
            f"Insufficient space. Navi needs {(size + 256 * 1024**2) / 1024**3:.1f} GB free on this drive.",
        )
        key = "build-" + uuid.uuid4().hex
        stage = self.root / key
        # The launcher and this file sit beside the builds so shortcuts never change.
        outer = {"installer.py": "installer.py", LAUNCHER: "NaviLauncher.exe"}
        old = {}
        for name in outer:
            path = plain(self.root / name)
            check(current or not path.exists(), f"Unexpected file: {name}")
            old[name] = path.read_bytes() if path.is_file() else None
        stage.mkdir()
        try:
            done = 0
            for name, (count, _) in items.items():
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / name, target)
                done += count
                if progress:
                    progress(done / size)
            save(stage / MANIFEST, {"format": 1, "version": info["version"], "files": items,
                                    "parts": chosen, "package": package})
            sealed = digest(stage / MANIFEST)
            verify(stage, sealed)
            if not repair:
                data["previous"] = current
            data["versions"][key] = {"version": info["version"], "sha256": sealed,
                                     "package": package, "parts": chosen}
            data["active"] = key
            data["outer"] = {name: items[inner][1] for name, inner in outer.items()}
            for name, inner in outer.items():
                write(self.root / name, (stage / inner).read_bytes())
            try:
                save(self.state, data)
            except OSError:
                for name, raw in old.items():
                    if raw is None:
                        (self.root / name).unlink()
                    else:
                        write(self.root / name, raw)
                raise
        except BaseException:
            # A signal can arrive immediately after the pointer was replaced.
            # Keep the activated copy if that happened.
            if self.read()["active"] != key:
                shutil.rmtree(stage)
            raise
        return key

    def prune(self):
        """Delete builds that are neither active nor the one to roll back to."""
        data = self.read()
        for key in [k for k in data["versions"] if k not in (data["active"], data["previous"])]:
            base = plain(self.root / key)
            if base.exists():
                require_idle(base)
                if self.erase(base, data["versions"][key]):
                    continue
            del data["versions"][key]
        save(self.state, data)

    def rollback(self):
        data = self.read()
        if data["active"]:
            require_idle(plain(self.root / data["active"]))
        self.checked(data, "previous")
        data["active"], data["previous"] = data["previous"], data["active"]
        save(self.state, data)
        return data["active"]

    def links(self, data):
        """Every shortcut for the installed parts, by place."""
        chosen = data["versions"][data["active"]].get("parts", ()) if data["active"] else ()
        names = [("Navi Console", "console", "Open Navi Console")] if "console" in chosen else []
        if "vm" in chosen:
            names.append(("Navi VM", "vm", "Run Navi OS and scripts in a virtual machine"))
        menu = names + [("Navi Setup", "", "Add, link, repair or remove Navi")]
        return {"shortcut": [(FOLDER + "/" + n, a, d) for n, a, d in menu],
                "desktop": names[:1],
                "startup": [n for n in names if n[1] == "console"]}

    def set_link(self, name, enabled):
        data = self.read()
        check(data["active"], "No installation")
        if enabled:
            self.checked(data)
        place = {"shortcut": "menu", "desktop": "desktop", "startup": "startup"}[name]
        wanted = self.links(data)[name] if enabled else []
        folder = shell_folder(place)
        for old in data.get(name) or []:
            if old not in [w[0] for w in wanted]:
                shortcut(self.root, folder / (old + ".lnk"), "" if old.endswith("Navi Setup") else "x", "", False)
        for link, arguments, description in wanted:
            shortcut(self.root, folder / (link + ".lnk"), arguments, description, True)
        data[name] = [w[0] for w in wanted]
        save(self.state, data)
        return {name: enabled}

    def register(self, setup=None):
        """List Navi in Windows Settings, under Installed apps."""
        data = self.read()
        base = self.root / data["active"]
        if setup:
            if not (self.root / SETUP).is_file() or digest(setup) != digest(self.root / SETUP):
                write(self.root / SETUP, setup.read_bytes())
            data["outer"][SETUP] = digest(self.root / SETUP)
            save(self.state, data)
        program = self.root / SETUP
        if not self.registry or not program.is_file():
            return
        size = sum(p.stat().st_size for p in files(base)) // 1024
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.registry) as key:
            for name, value in dict(
                DisplayName="Navi Station",
                DisplayVersion=data["versions"][data["active"]]["version"],
                Publisher="Navi",
                InstallLocation=str(self.root),
                DisplayIcon=str(program),
                ModifyPath=f'"{program}"',
                UninstallString=f'"{program}" --uninstall',
            ).items():
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
            winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, size)
            winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)

    def link_os(self, image, folder=None, progress=None):
        """Connect a Navi OS disk to Navi VM, optionally copying it first."""
        data = self.read()
        base = self.root / (data["active"] or "")
        check(data["active"] and (base / "t3/os_image.py").is_file(), "Install Navi VM before linking Navi OS")
        tools = os_tools(base)
        image = Path(image).resolve(strict=True)
        tools.header(image)
        root = vm_root()
        # Saved changes are layered on one exact disk and are useless on another.
        try:
            before = tools.find(root)
        except (OSError, ValueError, KeyError):
            before = None
        saved = [n for n in ("saved.qcow2", "pending.qcow2") if (root / "console" / n).exists()]
        target = image
        if folder:
            folder = Path(folder)
            check(folder.is_absolute(), "Choose a full folder path")
            folder.mkdir(parents=True, exist_ok=True)
            target = folder.resolve() / image.name
        if saved and before and target != before:
            raise ValueError("Navi OS has saved changes that only work with the disk linked now. "
                             "Keep using that disk, or move the console folder out of " + str(root) + " first.")
        if target != image:
            size = image.stat().st_size
            check(not target.exists() or target.stat().st_size == size, f"A different {target.name} is already in that folder")
            if not target.exists():
                check(shutil.disk_usage(folder).free >= size + 1024**3,
                      f"Copying Navi OS needs {(size + 1024**3) / 1024**3:.1f} GB free on that drive")
                partial = target.with_name(target.name + ".part")
                try:
                    with image.open("rb") as src, partial.open("wb") as dst:
                        done = 0
                        while block := src.read(8 * 1024**2):
                            dst.write(block)
                            done += len(block)
                            if progress:
                                progress(done / size)
                        dst.flush()
                        os.fsync(dst.fileno())
                    partial.rename(target)
                finally:
                    partial.unlink(missing_ok=True)
            data["os_copy"] = str(target)
        tools.link(root, target)
        save(self.state, data)
        return str(target)

    def report(self):
        """What is installed and whether the parts can reach each other."""
        data = self.read()
        if not data["active"]:
            return {"installed": False}
        meta = data["versions"][data["active"]]
        chosen = meta["parts"]
        rows = []

        def row(name, ok, text, fix=None):
            rows.append(dict(name=name, ok=ok, text=text, fix=None if ok else fix))

        try:
            self.checked(data)
            row("Files", True, "Every installed file matches the package")
        except (ValueError, OSError) as exc:
            row("Files", False, str(exc), "repair")
        base = self.root / data["active"]
        image = {"linked": False, "image": None}
        if "vm" in chosen:
            image = os_tools(base).status(vm_root())
        if "console" in chosen:
            found = webview()
            row("Navi Console", found, "Ready" if found else "Needs the Microsoft Edge WebView2 Runtime", "webview")
        if "vm" in chosen:
            found = hypervisor()
            row("Navi VM", found, "Ready" if found else "Windows Hypervisor Platform is turned off", "hypervisor")
        if "console" in chosen and "vm" in chosen:
            row("Console \u2194 VM", True, "Linked. Agents can ask to run jobs in the virtual machine")
        if "vm" in chosen:
            row("VM \u2194 Navi OS", image["linked"],
                f"Linked to {Path(image['image']).name}" if image["linked"]
                else image.get("error") or "Navi OS is not linked", "os")
        return dict(installed=True, version=meta["version"], root=str(self.root), rows=rows,
                    parts=chosen + (["os"] if image["linked"] else []), image=image.get("image"),
                    shortcut=bool(data.get("shortcut")), desktop=bool(data.get("desktop")),
                    startup=bool(data.get("startup")))

    def erase(self, base, meta):
        """Delete one build. Keep and report anything that is not exactly what was installed."""
        key, retained = base.name, []
        manifest = plain(base / MANIFEST)
        if not manifest.is_file() or digest(manifest) != meta["sha256"]:
            return [key]
        items = json.loads(manifest.read_bytes())["files"]
        paths = list(files(base))
        for path in paths:
            if path == manifest:
                continue
            name = path.relative_to(base).as_posix()
            if name in items and digest(path) == items[name][1]:
                path.unlink()
            else:
                retained.append(f"{key}/{name}")
        manifest.unlink()
        parents = {d for p in paths for d in p.parents if d.is_relative_to(base)}
        for folder in sorted(parents, key=lambda p: len(p.parts), reverse=True):
            if not any(folder.iterdir()):
                folder.rmdir()
        return retained

    def uninstall(self, progress=None):
        data = self.read()
        check(data["active"], "No installation")
        # Only remove files whose hashes still match their installed versions.
        # Keep changed files, unrelated additions, all projects, profiles and the Navi OS disk.
        retained = []
        for key in data["versions"]:
            if plain(self.root / key).exists():
                require_idle(self.root / key)
                list(files(self.root / key))
        for name in ("shortcut", "desktop", "startup"):
            if data.get(name):
                self.set_link(name, False)
        data = self.read()
        for number, (key, meta) in enumerate(data["versions"].items(), 1):
            if (self.root / key).exists():
                retained += self.erase(self.root / key, meta)
            if progress:
                progress(number / len(data["versions"]))
        for name, checksum in data["outer"].items():
            path = plain(self.root / name)
            if path.is_file() and digest(path) == checksum:
                # Navi Setup can take a moment to close after starting its temporary copy.
                for attempt in range(20):
                    try:
                        path.unlink()
                        break
                    except PermissionError:
                        if attempt == 19:
                            retained.append(name)
                        time.sleep(0.25)
            elif path.exists():
                retained.append(name)
        if self.registry:
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, self.registry)
            except FileNotFoundError:
                pass
        self.state.unlink()
        return retained


def emit(**message):
    print(json.dumps(message), flush=True)


def setup(app, source, opts):
    """Run one Navi Setup request and stream progress as JSON lines."""
    chosen = parts(opts.parts.split(","))
    want_os = "os" in chosen
    last = [0.0]

    def stage(text, start, end):
        emit(text=text, progress=start)

        def move(done):
            now = start + (end - start) * done
            if now - last[0] >= 0.01 or done >= 1:
                last[0] = now
                emit(progress=round(now, 3))

        return move

    copying = bool(want_os and opts.image and opts.copy_to)
    base = opts.repair and app.read()["active"]
    if base:
        chosen = app.read()["versions"][base]["parts"]
    move = stage("Copying Navi", 0.02, 0.45 if copying else 0.85)
    app.deploy(source, bool(opts.repair), opts.sha256, chosen, move)
    if want_os and opts.image:
        move = stage("Copying the Navi OS disk" if copying else "Linking Navi OS", 0.45 if copying else 0.86, 0.9)
        app.link_os(opts.image, opts.copy_to, move)
    elif not want_os and not opts.repair and (vm_root() / "navi-os.json").is_file():
        stage("Unlinking Navi OS", 0.88, 0.9)
        # The disk file itself stays where it is.
        (vm_root() / "navi-os.json").unlink()
    stage("Creating shortcuts", 0.92, 0.95)
    app.register(opts.setup)
    if not opts.repair:
        for name in ("shortcut", "desktop", "startup"):
            app.set_link(name, name in opts.links.split(","))
    app.prune()
    stage("Checking the links", 0.97, 1.0)
    emit(progress=1.0, report=app.report())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=[
            "install",
            "setup",
            "report",
            "repair",
            "verify",
            "launch",
            "status",
            "rollback",
            "uninstall",
            "link-os",
            "shortcut",
            "desktop",
            "startup",
        ],
    )
    parser.add_argument("--mode", choices=["on", "off"])
    parser.add_argument("--parts", default="console,vm", help="console, vm and os, separated by commas")
    parser.add_argument("--image", type=Path, help="Navi OS disk to link")
    parser.add_argument("--copy-to", type=Path, help="Copy the Navi OS disk to this folder first")
    parser.add_argument("--links", default="", help="shortcut, desktop and startup, separated by commas")
    parser.add_argument("--setup", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--source", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--repair", action="store_true")
    parser.add_argument("--sha256")
    parser.add_argument("--confirm", action="store_true")
    opts = parser.parse_args()
    links = ("shortcut", "desktop", "startup")
    if (opts.command in links) != bool(opts.mode):
        parser.error("Use --mode on or off with shortcut, desktop or startup")
    app = Installer(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Navi Station",
                    None if os.environ.get("NAVI_SETUP_LINKS") else UNINSTALL_KEY)
    source = (opts.source or Path(__file__).parent).resolve()
    if opts.command == "report" and not app.state.exists():
        return print(json.dumps({"installed": False}))
    with app.locked():
        if opts.command == "setup":
            return setup(app, source, opts)
        if opts.command == "report":
            result = app.report()
        elif opts.command in ("install", "repair"):
            result = app.deploy(source, opts.command == "repair", opts.sha256, opts.parts.split(","))
        elif opts.command in links:
            result = app.set_link(opts.command, opts.mode == "on")
        elif opts.command == "link-os":
            check(opts.image, "Choose a Navi OS disk with --image")
            result = {"image": app.link_os(opts.image, opts.copy_to)}
        elif opts.command == "uninstall":
            check(opts.confirm, "Uninstall requires --confirm. User data is kept.")
            result = {"retained": app.uninstall()}
        elif opts.command == "rollback":
            result = app.rollback()
        elif opts.command == "status":
            result = app.read()
        else:
            base = app.checked(app.read())
            console = base / "Navi.exe"
            result = str(console if console.is_file() else base / "NaviVM.exe")
            if opts.command == "launch":
                subprocess.Popen([result], cwd=base)
    print(json.dumps(result))
    if opts.command == "uninstall":
        # The lock file is ours and now unused.
        (app.root / "install.lock").unlink(missing_ok=True)
        if not any(app.root.iterdir()):
            app.root.rmdir()


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        if sys.stderr is None:
            ctypes.windll.user32.MessageBoxW(None, str(exc), "Navi Station", 0x10)
        sys.exit(str(exc))
