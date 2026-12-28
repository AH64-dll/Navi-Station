"""Run only the original restricted Navi workspace operations, in Debian."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workspace as ws

HOME = Path("/var/lib/navi-windows")
TOOLS = HOME / "runtime"
original_boundary = ws.boundary


def boundary(bwrap):
    args = original_boundary(bwrap)
    # The distro may export WSL graphics drivers or host helpers here.
    for path in ("/usr/lib/wsl", "/usr/libexec/wsl"):
        if Path(path).is_dir():
            args += ["--tmpfs", path]
    return args


def browser_boundary(profile, fd):
    return original_private(profile, fd) + [
        "--ro-bind",
        str(TOOLS / "firefox-esr"),
        "/opt/firefox",
        "--setenv",
        "LD_LIBRARY_PATH",
        "/opt/firefox",
    ]


original_private = ws.private_boundary


def configure():
    if os.getuid() != 61041 or Path.home() != HOME or HOME.resolve() != HOME:
        raise RuntimeError("Unexpected WSL profile")
    ws.owned(HOME)
    os.environ["NAVI_TEST_BINARY"] = str(TOOLS / "navid")
    ws.boundary = boundary

    def program(*names):
        if names == ("bwrap",):
            return str(TOOLS / "bwrap")
        if names == ("Xephyr",):
            return str(TOOLS / "Xephyr")
        if names == ("firefox", "firefox-esr"):
            return "/opt/firefox/firefox-esr"
        return None

    ws.prog = program


def operation(action, name):
    configure()
    if action == "manual":
        import private_display
        import workspace_browser

        approved = json.loads(sys.stdin.buffer.readline(4097))
        if approved.get("confirm") is not True or not isinstance(
            approved.get("hosts"), list
        ):
            raise ValueError("Explicit host approval required")
        os.environ["DISPLAY"] = ":0"
        ws.private_boundary = browser_boundary
        workspace_browser.display = private_display.display
        return workspace_browser.manual(
            name,
            approved["hosts"],
            True,
            lambda event: print(json.dumps(event), flush=True),
        )
    if action == "start":
        result = ws.launch(name)
        if not result["os_sandbox"] or not result["ready"]:
            raise RuntimeError("Private workspace not verified")
    elif action == "practice":
        ws.private_boundary = browser_boundary
        return ws.practice(name)
    elif action == "stop":
        profile = ws.profile(name)
        if ws.running(profile):
            result = ws.rpc(profile, {"op": "workspace_stop"})
            if result.get("ok") is not True:
                raise RuntimeError("Private station refused stop")
            for _ in range(100):
                if not ws.running(profile):
                    break
                time.sleep(0.05)
            else:
                raise TimeoutError("Could not confirm stop")
        return {"stopped": True}
    elif action != "status":
        raise ValueError("Unknown private workspace action")
    profile = ws.profile(name)
    boot = ws.station_incarnation(profile)
    return {"name": name, "mode": "sandbox", "verified": bool(boot), "boot": boot}


if __name__ == "__main__":
    try:
        print(json.dumps(operation(sys.argv[1], sys.argv[2])))
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": str(exc)}))
        sys.exit(1)
