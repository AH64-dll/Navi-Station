"""Find and link the Navi OS disk image. The image may live on any local drive."""
import json
import os
import struct
import tempfile
from pathlib import Path

LINK = "navi-os.json"
LOCAL = "navi-os-base.qcow2"


def header(path):
    """Check that a file is a self-contained QCOW2 disk. Returns its virtual size."""
    path = Path(path)
    if not path.is_absolute() or not path.is_file():
        raise ValueError(f"Navi OS image not found: {path}")
    with path.open("rb") as stream:
        raw = stream.read(32)
    if len(raw) < 32 or raw[:4] != b"QFI\xfb":
        raise ValueError(f"{path.name} is not a Navi OS disk image")
    version, backing, _, _, size = struct.unpack(">IQIIQ", raw[4:32])
    if backing:
        raise ValueError(f"{path.name} depends on another disk and cannot be linked")
    if version not in (2, 3) or size < 1024**3:
        raise ValueError(f"{path.name} is not a supported Navi OS disk image")
    return size


def link(root, image):
    root = Path(root)
    image = Path(image).resolve(strict=True)
    header(image)
    info = image.stat()
    record = dict(image=str(image), bytes=info.st_size, modified_ns=info.st_mtime_ns)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=root, delete=False, encoding="utf-8") as out:
        json.dump(record, out, indent=2)
        out.flush()
        os.fsync(out.fileno())
    try:
        os.replace(out.name, root / LINK)
    finally:
        Path(out.name).unlink(missing_ok=True)
    return record


def unlink(root):
    (Path(root) / LINK).unlink(missing_ok=True)


def find(root):
    """Return the linked image, or None. Raises if a link exists but is broken."""
    override = os.environ.get("NAVI_OS_BASE")
    if override:
        path = Path(override).resolve(strict=True)
        header(path)
        return path
    root = Path(root)
    record = root / LINK
    if record.is_file():
        data = json.loads(record.read_text("utf-8"))
        path = Path(data["image"])
        header(path)
        info = path.stat()
        if (info.st_size, info.st_mtime_ns) != (data["bytes"], data["modified_ns"]):
            raise ValueError("The Navi OS image changed since it was linked. Link it again in Navi Setup.")
        return path
    local = root / LOCAL
    if local.is_file():
        header(local)
        return local.resolve(strict=True)
    return None


def status(root):
    try:
        path = find(root)
    except (OSError, ValueError, KeyError) as exc:
        return dict(linked=False, error=str(exc))
    return dict(linked=path is not None, image=str(path) if path else None)
