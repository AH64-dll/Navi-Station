"""Per-user Windows preview installer. Run with Python 3.11+ from a trusted package."""

import argparse
import ctypes
import hashlib
import json
import msvcrt
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

MANIFEST = "navi-package.json"
STATE = "installed.json"
REQUIRED = {
    "Navi.exe",
    "navid.exe",
    "navi-vm.exe",
    "NaviBrowserHost.exe",
    "installer.py",
    "bridge.js",
    "app/ui/index.html",
    "app/ui/station.js",
    "t3/windows_queue.py",
    "Microsoft.Web.WebView2.Core.dll",
    "Microsoft.Web.WebView2.WinForms.dll",
    "WebView2Loader.dll",
    "LICENSE",
}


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


def inventory(base):
    items = {}
    for path in files(base):
        name = path.relative_to(base).as_posix()
        if name != MANIFEST:
            items[name] = [path.stat().st_size, digest(path)]
    check(REQUIRED <= items.keys(), "Incomplete Windows package")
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
    check(inventory(source) == data["files"], "Changed, missing or extra package files")
    return data, checksum


def require_idle(base):
    """Ask Windows for exclusive access without modifying the executable."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    for name in (
        "Navi.exe",
        "navid.exe",
        "navi-vm.exe",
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


def shell_folder(startup):
    # Ask Windows for the current user's Programs or Startup directory.
    path = ctypes.create_unicode_buffer(260)
    hr = ctypes.windll.shell32.SHGetFolderPathW(
        None, 7 if startup else 2, None, 0, path
    )
    check(hr == 0 and path.value, "Cannot locate the Windows shortcut folder")
    return Path(path.value)


def shortcut(root, folder, enabled):
    link = plain(folder / "Navi Station.lnk")
    if not enabled and not link.exists():
        return
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    check(pythonw.is_file(), "Python for Windows with pythonw.exe is required")
    args = subprocess.list2cmdline(["-I", "-B", str(root / "installer.py"), "launch"])
    # Supply paths as data so PowerShell never interprets folder names as commands.
    env = dict(
        os.environ,
        NAVI_LINK=str(link),
        NAVI_PYTHONW=str(pythonw),
        NAVI_ARGUMENTS=args,
        NAVI_PROGRAM=str(root),
        NAVI_ENABLE=str(int(enabled)),
    )
    script = """
    $ErrorActionPreference = 'Stop'
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($env:NAVI_LINK)
    if (Test-Path -LiteralPath $env:NAVI_LINK) {
        if ($link.TargetPath -ne $env:NAVI_PYTHONW -or $link.Arguments -ne $env:NAVI_ARGUMENTS) {
            throw 'Shortcut belongs to a different installation'
        }
    }
    if ($env:NAVI_ENABLE -eq '1') {
        $link.TargetPath = $env:NAVI_PYTHONW
        $link.Arguments = $env:NAVI_ARGUMENTS
        $link.WorkingDirectory = $env:NAVI_PROGRAM
        $link.Description = 'Launch the verified Navi Station build'
        $link.Save()
    }
    """
    powershell = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
        check=True,
        timeout=15,
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if not enabled:
        link.unlink()


class Installer:
    def __init__(self, root):
        self.root = plain(root)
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

    def deploy(self, source, repair=False, expected=None):
        data = self.read()
        check(
            not self.root.is_relative_to(source)
            and not source.is_relative_to(self.root),
            "Use a separate trusted source package",
        )
        info, checksum = verify(source, expected)
        current = data["active"]
        if current:
            require_idle(plain(self.root / current))
        if repair:
            check(
                current and data["versions"][current]["sha256"] == checksum,
                "Repair requires the original matching package",
            )
        elif current:
            self.checked(data)
            if data["versions"][current]["sha256"] == checksum:
                return current
        size = sum(v[0] for v in info["files"].values())
        check(
            shutil.disk_usage(self.root).free >= size + 256 * 1024**2,
            "Insufficient space to stage the new build and retain the existing version",
        )
        key = "build-" + uuid.uuid4().hex
        stage = self.root / key
        bootstrap = plain(self.root / "installer.py")
        check(current or not bootstrap.exists(), "Unexpected installer file")
        old = bootstrap.read_bytes() if bootstrap.is_file() else None
        stage.mkdir()
        try:
            for path in files(source):
                target = stage / path.relative_to(source)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
            verify(stage, checksum)
            if not repair:
                data["previous"] = current
            data["versions"][key] = {"version": info["version"], "sha256": checksum}
            data["active"] = key
            data["bootstrap"] = info["files"]["installer.py"][1]
            write(bootstrap, (stage / "installer.py").read_bytes())
            try:
                save(self.state, data)
            except OSError:
                if old is None:
                    bootstrap.unlink()
                else:
                    write(bootstrap, old)
                raise
        except BaseException:
            # A signal can arrive immediately after the pointer was replaced.
            # Keep the activated copy if that happened.
            if self.read()["active"] != key:
                shutil.rmtree(stage)
            raise
        return key

    def rollback(self):
        data = self.read()
        if data["active"]:
            require_idle(plain(self.root / data["active"]))
        self.checked(data, "previous")
        data["active"], data["previous"] = data["previous"], data["active"]
        save(self.state, data)
        return data["active"]

    def set_link(self, name, enabled):
        data = self.read()
        check(data["active"], "No installation")
        if enabled:
            self.checked(data)
        shortcut(self.root, shell_folder(name == "startup"), enabled)
        data[name] = enabled
        save(self.state, data)
        return {name: enabled}

    def uninstall(self):
        data = self.read()
        check(data["active"], "No installation")
        # Only remove files whose hashes still match their installed versions.
        # Keep changed files, unrelated additions, all projects and profiles.
        retained = []
        for key in data["versions"]:
            require_idle(plain(self.root / key))
        for name in ("shortcut", "startup"):
            if data.get(name):
                self.set_link(name, False)
        for key, meta in data["versions"].items():
            base = plain(self.root / key)
            if not base.exists():
                continue
            manifest = plain(base / MANIFEST)
            if not manifest.is_file() or digest(manifest) != meta["sha256"]:
                retained.append(key)
                continue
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
        bootstrap = plain(self.root / "installer.py")
        if bootstrap.is_file() and digest(bootstrap) == data["bootstrap"]:
            bootstrap.unlink()
        elif bootstrap.exists():
            retained.append(bootstrap.name)
        self.state.unlink()
        return retained


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=[
            "install",
            "repair",
            "verify",
            "launch",
            "status",
            "rollback",
            "uninstall",
            "shortcut",
            "startup",
        ],
    )
    parser.add_argument("--mode", choices=["on", "off"])
    parser.add_argument("--sha256")
    parser.add_argument("--confirm", action="store_true")
    opts = parser.parse_args()
    if (opts.command in ("shortcut", "startup")) != bool(opts.mode):
        parser.error("Use --mode on or off with shortcut or startup")
    app = Installer(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "Navi Station")
    source = Path(__file__).resolve().parent
    with app.locked():
        if opts.command in ("install", "repair"):
            result = app.deploy(source, opts.command == "repair", opts.sha256)
        elif opts.command in ("shortcut", "startup"):
            result = app.set_link(opts.command, opts.mode == "on")
        elif opts.command == "uninstall":
            check(opts.confirm, "Uninstall requires --confirm. User data is kept.")
            result = {"retained": app.uninstall()}
        elif opts.command == "rollback":
            result = app.rollback()
        elif opts.command == "status":
            result = app.read()
        else:
            base = app.checked(app.read())
            result = str(base / "Navi.exe")
            if opts.command == "launch":
                subprocess.Popen([result], cwd=base)
    print(json.dumps(result))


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
