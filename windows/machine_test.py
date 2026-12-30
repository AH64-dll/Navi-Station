"""Who may use the always-on Navi OS, checked without starting a virtual machine."""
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

    # Permission
    assert m.decide(root, SHOP, "asked", " Web\n Shop ")["name"] == "Web Shop"
    assert not m.allowed(root, SHOP) and not m.online(root)
    m.decide(root, SHOP, "declined")
    assert m.decide(root, SHOP, "asked")["state"] == "declined", "asking changed an answer"
    assert m.decide(root, SHOP, "allowed")["folder"] == "web-shop" and m.online(root)
    assert m.decide(root, OTHER, "allowed", "web shop")["folder"] == "web-shop-00000002"
    for bad in ("prj-1", "prj-00000001\n", "../x", None):
        refused(lambda bad=bad: m.decide(root, bad, "allowed"), "Unknown project")
    (root / "projects.json").write_text(json.dumps({SHOP: {"state": "yes"}, OTHER: "allowed"}))
    assert m.projects(root) == {}, "damaged entries were accepted"
    m.decide(root, SHOP, "allowed", "Web Shop")

    # The first permission turns the internet on. Later ones respect the owner's choice.
    import navi_os_settings as settings
    values = settings.load_os_settings(root)
    values["security"]["network_policy"] = "isolated"
    settings.save_os_settings(root, values)
    m.decide(root, OTHER, "allowed", "Other")
    assert not m.online(root)

    # The owner of the machine checks every request, whatever the client claims.
    class Channel:
        closed = False
        ready = threading.Event()

        def __init__(self, *_):
            self.sent = []

        def ask(self, request, timeout):
            self.sent.append(request)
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
    refused(lambda: ask(op="read", project=OTHER, command=ident), "no longer available")
    refused(lambda: ask(op="stop", project=OTHER, command=ident), "no longer available")
    refused(lambda: ask(op="run", project="prj-0000000f", script="ls"), "not allowed")
    refused(lambda: ask(op="run", project=SHOP, script="x" * 70000), "64 KiB")
    refused(lambda: ask(op="reboot", project=SHOP), "Unknown request")
    (root / ".paused").touch()
    refused(lambda: ask(op="run", project=SHOP, script="ls"), "paused")
    (root / ".paused").unlink()
    m.decide(root, SHOP, "declined")
    refused(lambda: ask(op="run", project=SHOP, script="ls"), "not allowed")
    refused(lambda: ask(op="read", project=SHOP, command=ident), "not allowed")
    assert ask(op="stop", project=SHOP, command=ident)["command"] == ident
    log = m.history(root)
    assert [e["script"] for e in log] == ["ls"] and log[0]["project"] == SHOP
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

    # Nothing starts for a project that is not allowed.
    with patch("os_image.find", return_value=root), patch.object(m, "station", side_effect=AssertionError("started")):
        assert m.run(root, SHOP, "ls", 1) == {"permission": "declined"}
    with patch("os_image.find", return_value=None):
        refused(lambda: m.run(root, OTHER, "ls", 1), "not installed")
    assert t3_browser.current(True) == {"state": "stopped"}
print("Navi OS permission passed: asking, allowing, refusing, pausing, project separation and private access")
