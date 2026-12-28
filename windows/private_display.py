"""Nested X server with private sockets on WSLg's read-only X11 mount."""

import contextlib
import os
from pathlib import Path
import selectors
import stat
import subprocess
import tempfile
import workspace as ws
import workspace_browser as browser

TOOLS = Path("/var/lib/navi-windows/runtime")


@contextlib.contextmanager
def display(xephyr, auth, outer=Path("/tmp/.X11-unix/X0")):
    with tempfile.TemporaryDirectory(prefix="navi-x-") as td:
        sockets = Path(td)
        # Only this nested server sees the outer socket. Firefox sees X1 only.
        cmd = ws.boundary(str(TOOLS / "bwrap"))
        cmd += [
            "--die-with-parent",
            "--bind",
            td,
            "/tmp/.X11-unix",
            "--ro-bind",
            str(outer),
            "/tmp/.X11-unix/X0",
            "--ro-bind",
            str(auth),
            "/run/auth",
            "--ro-bind",
            str(TOOLS / "libxcb-xv.so.0"),
            "/app/libxcb-xv.so.0",
            "--ro-bind",
            str(TOOLS / "Xephyr"),
            "/app/Xephyr",
            "--setenv",
            "DISPLAY",
            ":0",
            "--setenv",
            "LD_LIBRARY_PATH",
            "/app",
            "--setenv",
            "HOME",
            "/tmp",
            "--chdir",
            "/tmp",
            "--",
            "/app/Xephyr",
            ":1",
            "-auth",
            "/run/auth",
            "-nolisten",
            "tcp",
            "-noreset",
            "-screen",
            "1160x760",
            "-title",
            "Navi / Private browser",
        ]
        with os.fdopen(os.memfd_create("navi-display-log"), "w+b") as log:
            with browser.child(
                cmd, env=ws.CLEAN, stdout=subprocess.DEVNULL, stderr=log
            ) as proc:
                import time

                endpoint = sockets / "X1"
                for _ in range(90):
                    if proc.poll() is not None:
                        log.seek(0)
                        raise RuntimeError(
                            "Private X display stopped. "
                            + log.read(480).decode(errors="replace")
                        )
                    if endpoint.exists():
                        s = endpoint.lstat()
                        if not stat.S_ISSOCK(s.st_mode) or s.st_uid != os.geteuid():
                            raise RuntimeError("Untrusted display socket")
                        yield endpoint, proc
                        return
                    time.sleep(0.1)
                raise RuntimeError("Private X display did not start")
