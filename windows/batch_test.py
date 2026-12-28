"""Check batch boundaries against the packaged queue without starting a guest."""

import argparse
import os
from pathlib import Path
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(os.environ["NAVI_TEST_PACKAGE"]).resolve() / "t3"))
import windows_queue as queue


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        override = patch.object(queue, "root", self.root)
        override.start()
        self.addCleanup(override.stop)
        self.opts = argparse.Namespace(slot=None, model=None, graphics=False, diagnostic=False)

    def add(self, kind="python"):
        return queue.assignments.enqueue(self.root, kind, "print(42)")["id"]

    def test_pause_and_late_arrival(self):
        tasks = [self.add(), self.add()]
        def run(selected):
            self.assertEqual(selected.task, tasks[0])
            self.assertEqual(selected.slot, 1)
            self.add()
            (self.root / ".paused").touch()
            return {"assignment": {"state": "completed"}}
        with patch.object(queue, "dispatch", side_effect=run) as dispatch:
            result = queue.batch(self.opts, tasks)
        self.assertEqual(dispatch.call_count, 1)
        self.assertEqual(result["remaining"], 1)

    def test_mixed_routing(self):
        tasks = [self.add("fixture"), self.add(), self.add("text")]
        self.opts.graphics = True
        self.opts.slot = 2
        self.opts.model = self.root / "fixture.gguf"
        self.opts.model.write_bytes(b"GGUF")
        with patch.object(queue, "dispatch", return_value={"assignment": {"state": "completed"}}) as run:
            result = queue.batch(self.opts, tasks)
        selected = [call.args[0] for call in run.call_args_list]
        self.assertEqual([o.task for o in selected], tasks)
        self.assertEqual([o.slot for o in selected], [None, 2, None])
        self.assertEqual([o.graphics for o in selected], [True, False, False])
        self.assertEqual([o.model for o in selected], [None, None, self.opts.model])
        self.assertEqual(result["remaining"], 0)

    def test_inference_failure_requires_review(self):
        tasks = [self.add("text"), self.add()]
        self.opts.model = self.root / "fixture.gguf"
        self.opts.model.write_bytes(b"GGUF")
        with patch.object(queue, "run_child", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                queue.batch(self.opts, tasks)
        states = [queue.assignments.recent(self.root, 1, task)["state"] for task in tasks]
        self.assertEqual(states, ["review", "queued"])

    def test_recovery_respects_each_runtime_lock(self):
        for kind, name in [("text", "local-claim.lock"), ("text", "mini-gpu.lock"),
                           ("fixture", "browser.lock"), ("python", "mini-2.lock")]:
            with self.subTest(lock=name):
                task = self.add(kind)
                generation = uuid.uuid4().hex
                queue.assignments.claim(self.root, task, generation, software=kind == "python")
                with queue.idle_locks(name), self.assertRaisesRegex(RuntimeError, "busy"):
                    queue.recover(task, generation)
                row = queue.assignments.recent(self.root, 1, task)
                self.assertEqual(row["state"], "claimed")
                self.assertIsNotNone(row["goal"])
                self.assertEqual(queue.recover(task, generation)["state"], "review")
                with self.assertRaises(ValueError):
                    queue.recover(task, generation)


if __name__ == "__main__":
    unittest.main()
