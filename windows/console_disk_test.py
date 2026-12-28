"""Check recovery against real QCOW2 files on a synthetic sparse base."""
import tempfile
import sys
import os
from pathlib import Path
import subprocess
from unittest.mock import patch

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
sys.path.insert(0, str(pkg / "t3"))
from console_disk import ConsoleDisk


def reject(fn):
    try:
        fn()
    except (RuntimeError, subprocess.CalledProcessError):
        return
    raise AssertionError("Unexpected admission")


with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp).resolve()
    tool = pkg / "qemu/qemu-img.exe"
    base = home / "test base.qcow2"
    subprocess.run([tool, "create", "-q", "-f", "qcow2", base, "64G"], check=True)
    pristine = base.read_bytes()
    disk = ConsoleDisk(home, tool, base)
    disk.start(None, 0)
    disk.commit()
    original = disk.saved.read_bytes()
    assert disk.start(None, 0).read_bytes() == original
    reject(lambda: disk.start(None, 0))
    disk.pending.write_bytes(b"damaged")
    reject(lambda: disk.commit())
    reject(lambda: disk.start("recover", 0))
    assert disk.saved.read_bytes() == original
    assert disk.start("rollback", 0).read_bytes() == original
    assert any(f.read_bytes() == b"damaged" for f in disk.directory.glob("interrupted-*"))
    disk.commit()
    disk.tool_run("create", "-q", "-f", "qcow2", "-F", "qcow2", "-o", "cluster_size=131072",
                  "-b", base, disk.pending)
    interrupted = disk.pending.read_bytes()
    assert interrupted != original
    assert disk.start("recover", 0).read_bytes() == interrupted
    assert disk.saved.read_bytes() == original
    disk.commit()
    assert disk.saved.read_bytes() == interrupted
    with patch("console_disk.shutil.disk_usage") as space:
        space.return_value.free = 1024**3
        reject(lambda: disk.start(None, 0))
    assert not disk.pending.exists()
    other = home / "other.qcow2"
    other.write_bytes(pristine)
    reject(lambda: ConsoleDisk(home, tool, other).start(None, 0))
    assert base.read_bytes() == pristine
    print("Passed exact resume, failed save, rollback, recovery, space refusal and backing mismatch")
