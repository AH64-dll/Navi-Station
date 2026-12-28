"""Run the original multi-profile acceptance test with the WSL private tools."""

import runpy
import subprocess
import sys
from pathlib import Path

folder = Path(__file__).resolve().parent
source = folder.parent / "apps/navi/scripts"
sys.path[:0] = [str(folder), str(source)]
import sandbox
import workspace

workspace.boundary = sandbox.boundary
workspace.prog = lambda *names: (
    str(sandbox.TOOLS / "bwrap") if names == ("bwrap",) else "/opt/firefox/firefox-esr"
)
import os

os.environ["NAVI_TEST_BINARY"] = str(sandbox.TOOLS / "navid")
original_practice = workspace.practice


def practice(name):
    workspace.private_boundary = sandbox.browser_boundary
    try:
        return original_practice(name)
    finally:
        workspace.private_boundary = sandbox.original_private


workspace.practice = practice
check = subprocess.run(
    workspace.boundary(str(sandbox.TOOLS / "bwrap"))
    + [
        "--",
        "/usr/bin/python3",
        "-I",
        "-c",
        """import os,socket
for p in ('/mnt/c','/mnt/e','/mnt/wsl','/init','/dev/dxg','/run/WSL','/var/lib/navi-windows','/home','/tmp/.X11-unix','/usr/lib/wsl/lib/libcuda.so'):
    assert not os.path.exists(p),p
assert set(n for _,n in socket.if_nameindex()) <= {'lo'}
assert 'WSL_INTEROP' not in os.environ
print('No host drives, desktop endpoints, WSL interop or external network interfaces')
""",
    ],
    env=workspace.CLEAN,
    timeout=10,
    check=True,
)
runpy.run_path(str(source / "test_workspace_real.py"), run_name="__main__")
