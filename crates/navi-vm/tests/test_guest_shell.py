"""The script runner that agents reach inside Navi OS."""
import sys
import time
import unittest

import guest_shell


def job(script, seconds=100):
    return dict(id="job", generation="gen", goal=script, deadline=time.time() + seconds)


@unittest.skipUnless(sys.platform == "linux", "runs inside a Linux guest")
class Shell(unittest.TestCase):
    def test_exit_code_and_both_outputs(self):
        result = guest_shell.run(job("echo out; echo err >&2; exit 3"))
        self.assertEqual((result["exit"], result["timed_out"]), (3, False))
        self.assertIn("out", result["output"])
        self.assertIn("err", result["output"])

    def test_time_limit_stops_background_children(self):
        begin = time.monotonic()
        result = guest_shell.run(job("echo begun; sleep 60 & sleep 60"), seconds=2)
        self.assertTrue(result["timed_out"])
        self.assertIn("begun", result["output"])
        self.assertLess(time.monotonic() - begin, 15)

    def test_long_output_keeps_the_start_and_the_end(self):
        result = guest_shell.run(job("echo START; head -c 300000 /dev/zero | tr '\\0' a; echo END"))
        self.assertTrue(result["output"].startswith("START") and result["output"].endswith("END\n"))
        self.assertLess(len(result["output"].encode()), 91000)
        self.assertEqual(result["output_bytes"], 300010)


if __name__ == "__main__":
    unittest.main()
