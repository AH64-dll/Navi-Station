"""Export the pinned T3 OS snapshot, preserving executable modes for Linux builds."""
import argparse
import io
from pathlib import Path
import subprocess
import tarfile

commit = "64f8339fbc3339f6f07db2ece8818860bf2983a2"
tree = "bd8fbb27e2c6b30fe23cd22bffb0b739b2fcfe58"
repo = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("destination", type=Path)
out = parser.parse_args().destination
def git(*args):
    return subprocess.check_output(["git", *args], cwd=repo)

if git("rev-parse", "HEAD:crates/navi-vm/t3os").decode().strip() != tree:
    raise SystemExit("T3 OS source differs from the pinned revision")
data = git("archive", "--format=tar", tree)
out.mkdir(parents=True, exist_ok=False)
with tarfile.open(fileobj=io.BytesIO(data)) as archive:
    for member in archive:
        if member.isdir():
            continue
        if not member.isfile() or not (out/member.name).resolve().is_relative_to(out.resolve()):
            raise SystemExit("Unexpected archive entry")
        target = out/member.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(archive.extractfile(member).read())
        target.chmod(member.mode & 0o755)
version = out / "VERSION"
version.write_bytes(version.read_bytes().replace(b"$Format:%H$", commit.encode()))
print("Exported T3 OS", commit, "to", out)
