"""Export the pinned T3 OS snapshot, preserving executable modes for Linux builds."""
import argparse
import io
from pathlib import Path
import subprocess
import tarfile

# Current pinned upstream T3 OS release: v0.0.8 (MIT License)
# Previous baseline (Acer reference): 64f8339fbc3339f6f07db2ece8818860bf2983a2 / tree bd8fbb27e2c6b30fe23cd22bffb0b739b2fcfe58
version_tag = "v0.0.8"
commit = "d40d76f0d684dceb67251a382da00bfffab57d78"
tree = "87d7134f41cdeb4455163f96a7bb384e512c36e9"
previous_commit = "64f8339fbc3339f6f07db2ece8818860bf2983a2"
previous_tree = "bd8fbb27e2c6b30fe23cd22bffb0b739b2fcfe58"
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
