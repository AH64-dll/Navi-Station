"""The command service that runs inside Navi OS."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import guest_live


class Stream:
    """A pair of pipes that behaves like the guest's serial port."""

    def __init__(self):
        self.guest_in, self.host_out = os.pipe()
        self.host_in, self.guest_out = os.pipe()

    def read(self, size):
        return os.read(self.guest_in, size)

    def write(self, data):
        return os.write(self.guest_out, data)


@unittest.skipUnless(sys.platform == "linux", "runs in the Linux guest")
class GuestLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.TemporaryDirectory()
        os.environ["HOME"] = cls.home.name
        cls.stream = Stream()
        cls.lines = os.fdopen(cls.stream.host_in, "rb")
        threading.Thread(target=guest_live.serve, args=(cls.stream, None), daemon=True).start()

    def ask(self, **request):
        os.write(self.stream.host_out, json.dumps(dict(request, ticket=7)).encode() + b"\n")
        reply = json.loads(self.lines.readline())
        self.assertEqual(reply.pop("ticket"), 7)
        return reply

    def run_command(self, ident, script, wait=10, group="a"):
        return self.ask(op="run", id=ident, group=group, folder="shop", script=script, wait=wait)

    def test_runs_in_the_project_folder(self):
        reply = self.run_command("1", "pwd; echo wrong >&2; exit 3")
        self.assertEqual((reply["exit"], reply["running"]), (3, False))
        self.assertEqual(reply["output"], f"{self.home.name}/Code/shop\nwrong\n")

    def test_follow_and_stop(self):
        reply = self.run_command("2", "echo one; sleep 1.5; echo two", wait=0.5)
        self.assertEqual((reply["running"], reply["output"]), (True, "one\n"))
        reply = self.ask(op="read", id="2", wait=10)
        self.assertEqual((reply["running"], reply["output"]), (False, "two\n"))
        self.run_command("3", "trap '' TERM; sleep 60 & sleep 60", wait=0.3)
        start = time.monotonic()
        self.assertTrue(self.ask(op="stop", id="3")["stopped"])
        self.assertLess(time.monotonic() - start, 10)

    def test_background_service_does_not_block(self):
        start = time.monotonic()
        self.assertEqual(self.run_command("4", "sleep 20 & echo started")["output"], "started\n")
        self.assertLess(time.monotonic() - start, 5)
        self.ask(op="stop_group", group="a")

    def test_only_the_group_stops(self):
        self.run_command("5", "sleep 30", wait=0.1, group="b")
        self.run_command("6", "sleep 30", wait=0.1, group="c")
        self.ask(op="stop_group", group="b")
        self.assertFalse(self.ask(op="read", id="5", wait=5)["running"])
        self.assertTrue(self.ask(op="read", id="6", wait=0)["running"])
        self.ask(op="stop", id="6")

    def test_long_output_keeps_both_ends(self):
        output = self.run_command("7", "seq 1 400000")["output"]
        self.assertLess(len(output), guest_live.REPLY + 200)
        self.assertIn("left out by Navi", output)
        self.assertTrue(output.endswith("400000\n"))

    def test_bad_requests_get_an_answer(self):
        self.assertIn("error", self.ask(op="read", id="none", wait=0))
        self.assertIn("error", self.ask(op="unknown"))
        os.write(self.stream.host_out, b"not json\n")
        self.assertIsNone(json.loads(self.lines.readline())["ticket"])


if __name__ == "__main__":
    unittest.main()
