"""Single-writer T3 console storage. The caller owns the VM admission lock."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid


def linked(path):
    """Whether a path is a link, or any other reparse point on Windows."""
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)


def regular(path):
    if not os.path.lexists(path):
        return False
    if (linked(path) or not path.is_file()
            or path.resolve(strict=True) != path or path.stat().st_nlink != 1):
        raise RuntimeError("Unexpected link or non-file in T3 console storage")
    return True


class ConsoleDisk:
    def __init__(self, root, image_tool, base):
        self.directory = root / "console"
        self.tool = image_tool
        self.base = base
        self.pending = self.directory / "pending.qcow2"
        self.saved = self.directory / "saved.qcow2"

    def tool_run(self, *args):
        return subprocess.check_output([self.tool, *args], timeout=90, stderr=subprocess.PIPE)

    def check(self, path):
        if not regular(path):
            raise RuntimeError("Missing T3 console overlay")
        info = json.loads(self.tool_run("info", "-f", "qcow2", "--output=json", path))
        if (info.get("format") != "qcow2" or info.get("backing-filename-format") != "qcow2"
                or Path(info.get("backing-filename", "")) != self.base
                or info.get("virtual-size") != 64 * 1024**3):
            raise RuntimeError("Unexpected backing disk in T3 console overlay")
        self.tool_run("check", "-q", "-f", "qcow2", path)

    def start(self, recovery, budget):
        self.directory.mkdir(exist_ok=True)
        if (linked(self.directory)
                or self.directory.resolve(strict=True) != self.directory):
            raise RuntimeError("Unexpected console storage path")
        interrupted = regular(self.pending)
        if interrupted and not recovery:
            if os.name != "nt":
                raise RuntimeError("Navi OS was not shut down properly last time. Keep that session with: navid vm os start --recover. Or return to the last save with: navid vm os start --rollback.")
            raise RuntimeError("Navi OS was not shut down properly last time. In the Navi menu near the clock, choose Open Navi OS and keep changes, then Recover interrupted session. (Command line: console --persistent --recover or --rollback.)")
        if recovery and not interrupted:
            raise RuntimeError("No interrupted T3 session to recover")
        source = self.pending if recovery == "recover" else self.saved
        existing = regular(source)
        if recovery == "rollback" and not existing:
            raise RuntimeError("No saved T3 session for rollback")
        size = source.stat().st_size if existing else 0
        if shutil.disk_usage(self.directory).free < size + budget + 1152 * 1024**2:
            raise RuntimeError("Insufficient space for a working copy and host reserve")
        if existing:
            self.check(source)
        if interrupted:
            archive = self.directory / ("interrupted-" + uuid.uuid4().hex + ".qcow2")
            self.pending.rename(archive)
            if recovery == "recover":
                source = archive
        if existing:
            with source.open("rb") as src, self.pending.open("xb") as dst:
                shutil.copyfileobj(src, dst, 1024**2)
                dst.flush()
                os.fsync(dst.fileno())
        else:
            self.tool_run("create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", self.base, self.pending)
        self.check(self.pending)
        return self.pending

    def commit(self):
        self.check(self.pending)
        regular(self.saved)
        with self.pending.open("r+b") as f:
            os.fsync(f.fileno())
        os.replace(self.pending, self.saved)
