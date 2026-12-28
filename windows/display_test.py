"""Offline mapped-window test. No public DNS, sockets, credentials or desktop."""

import sys
import os
import tempfile
import time
import uuid
from pathlib import Path

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "apps/navi/scripts")]
import sandbox
import workspace as ws
import private_display
import workspace_browser as browser

sandbox.configure()
name = "display-" + uuid.uuid4().hex[:10]
os.environ["DISPLAY"] = ":0"
with tempfile.TemporaryDirectory() as td:
    cmd = ws.boundary(str(sandbox.TOOLS / "bwrap")) + [
        "--bind",
        td,
        "/tmp/.X11-unix",
        "--chdir",
        "/tmp",
        "--",
        "/usr/bin/Xvfb",
        ":0",
        "-nolisten",
        "tcp",
        "-screen",
        "0",
        "1280x900x24",
        "-noreset",
    ]
    with browser.child(cmd, env=ws.CLEAN) as outer:
        x0 = Path(td) / "X0"
        for _ in range(50):
            if x0.exists():
                break
            time.sleep(0.1)
        assert x0.exists()
        browser.display = lambda exe, auth: private_display.display(exe, auth, x0)
        browser.resolve_grants = lambda names, *args: {n: [] for n in names}
        sandbox.operation("start", name)
        ws.private_boundary = sandbox.browser_boundary
        seen = []

        def mapped(event):
            assert event["window_verified"]
            print(
                "Private browser mapped, stopping station to verify revocation",
                flush=True,
            )
            seen.append(event)
            sandbox.operation("stop", name)

        try:
            result = browser.manual(name, ["example.org"], True, mapped)
            assert result["closed"] and seen
            print("Verified browser shutdown")
        finally:
            sandbox.operation("stop", name)
