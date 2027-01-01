"""How projects reach the always-on Navi OS, checked without starting a virtual machine."""
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(os.environ["NAVI_TEST_PACKAGE"]).resolve() / "t3"))
SHOP, OTHER = "prj-00000001", "prj-00000002"


def refused(work, words):
    try:
        work()
    except (RuntimeError, ValueError, OSError) as exc:
        assert words in str(exc), exc
        return
    raise AssertionError(f"Not refused: {words}")


with tempfile.TemporaryDirectory(prefix="Navi permission ") as tmp:
    root = Path(tmp).resolve()
    os.environ["NAVI_VM_ROOT"] = str(root)
    import navi_machine as m
    import t3_browser

    # Projects
    assert m.register(root, SHOP, " Web\n Shop ") == dict(name="Web Shop", folder="web-shop")
    assert m.register(root, SHOP, "Renamed")["folder"] == "web-shop", "the folder moved"
    assert m.register(root, OTHER, "web shop")["folder"] == "web-shop-00000002"
    for bad in ("prj-1", "prj-00000001\n", "../x", None):
        refused(lambda bad=bad: m.register(root, bad), "Unknown project")
    (root / "projects.json").write_text(json.dumps({SHOP: {"folder": 1}, OTHER: "x"}))
    assert m.projects(root) == {}, "damaged entries were accepted"
    m.register(root, SHOP, "Web Shop")
    m.register(root, OTHER, "Other")

    # The internet is on by default and follows the owner's choice.
    import navi_os_settings as settings
    assert m.online(root)
    values = settings.load_os_settings(root)
    values["security"]["network_policy"] = "isolated"
    settings.save_os_settings(root, values)
    assert not m.online(root)

    # The owner of the machine checks every request, whatever the client claims.
    class Channel:
        closed = False
        ready = threading.Event()

        def __init__(self, *_):
            self.sent = []

        def ask(self, request, timeout):
            self.sent.append(request)
            if request["op"] == "screen":
                return dict(text=request["folder"], image="QUJD", mime="image/jpeg")
            return dict(running=request["op"] == "run", exit=None, stopped=False, elapsed_ms=5, output="x" * 300000)

        def close(self):
            self.closed = True

    with patch.object(m, "Channel", Channel):
        machine = m.Machine(root, "0" * 32, 1)
    ask = lambda **request: m.call(root, request, 10)
    assert ask(op="run", project=SHOP, script="ls", wait=0) == {"starting": True}
    Channel.ready.set()
    reply = ask(op="run", project=SHOP, script="ls", wait=1)
    assert len(reply["output"]) == 200000 and machine.channel.sent[-1]["folder"] == "web-shop"
    ident = reply["command"]
    # Screens carry the project too, and the history has no typed text.
    look = dict(open="xterm", actions=[dict(type=dict(row=1, value="secret"))])
    reply = ask(op="screen", project=SHOP, request=look, wait=1)
    assert reply == dict(text="web-shop", failed=False, image="QUJD", mime="image/jpeg"), reply
    assert machine.channel.sent[-1]["project"] == SHOP
    refused(lambda: ask(op="screen", project=SHOP, request=dict(project=OTHER), wait=1), "Unknown or wrong value")
    entry = m.history(root)[0]
    assert "open xterm" in entry["script"] and "secret" not in json.dumps(entry) and entry["exit"] == 0, entry
    refused(lambda: ask(op="read", project=OTHER, command=ident), "no longer available")
    refused(lambda: ask(op="stop", project=OTHER, command=ident), "no longer available")
    refused(lambda: ask(op="run", project="prj-0000000f", script="ls"), "Unknown project")
    refused(lambda: ask(op="run", project=SHOP, script="x" * 70000), "64 KiB")
    refused(lambda: ask(op="reboot", project=SHOP), "Unknown request")
    (root / ".paused").touch()
    refused(lambda: ask(op="run", project=SHOP, script="ls"), "paused")
    (root / ".paused").unlink()
    assert ask(op="stop", project=SHOP, command=ident)["command"] == ident
    log = m.history(root)
    assert [e["script"] for e in log][1:] == ["ls"] and log[1]["project"] == SHOP
    # A program that does not know the key gets nothing.
    info = json.loads((root / "machine.key").read_text())
    from multiprocessing import AuthenticationError
    from multiprocessing.connection import Client
    try:
        Client(info["address"], "AF_PIPE", authkey=b"wrong")
        raise AssertionError("Accepted a wrong key")
    except AuthenticationError:
        pass
    assert ask(op="stop", project=SHOP, command=ident), "stopped answering after a wrong key"
    machine.close()
    assert m.call(root, dict(op="window", show=True)) is None

    # A new project is looked up in Navi Console, and only known ones get in.
    def station(op, **_):
        return dict(projects=[dict(id="prj-0000000a", name="New")]) if op == "status" else {}
    with patch("os_image.find", return_value=root), patch.object(m, "station", station):
        refused(lambda: m.run(root, "prj-0000000b", 0, op="run", script="ls"), "Unknown project")
        assert m.run(root, "prj-0000000a", 0, op="run", script="ls") == {"starting": True}
        assert m.projects(root)["prj-0000000a"]["folder"] == "new"
    with patch("os_image.find", return_value=None):
        refused(lambda: m.run(root, OTHER, 1, op="run", script="ls"), "not installed")
    assert t3_browser.current(True) == {"state": "stopped"}
print("Navi OS access passed: projects, internet setting, pausing, project separation and private access")
