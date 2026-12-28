import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import control
import elastic
import tuning


class Settings(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(control, "ROOT", self.root))
        self.enterContext(patch.object(control, "require_storage"))

    def save(self, **changes):
        values = dict(tuning.DEFAULTS, **changes)
        control.commands(["settings", "--resources", json.dumps(values)])
        self.assertEqual(control.commands(["settings"]), values)

    def test_validation_preserves_previous(self):
        self.save(max_cpus=6, gpu="AMD")
        for change in (dict(max_gib=7), dict(max_cpus=True), dict(gpu="bad"),
                       dict(dynamic="false"), dict(max_cpus=-1)):
            with self.assertRaises(ValueError):
                self.save(**change)
        self.assertEqual(tuning.load(self.root)["max_cpus"], 6)

    def test_auto_and_limits(self):
        with (patch("control.cpu_count", return_value=12),
              patch("control.usable", return_value=20480),
              patch("control.doctor", return_value={"ready": True}),
              patch("control.auto_balance") as spawn,
              patch.object(control.Machine, "start", side_effect=lambda *a: {"uuid": "test"}) as boot):
            spawn.return_value.pid = 99
            self.assertEqual(control.commands(["start"])["monitor_pid"], 99)
            boot.assert_called_with(control.BIN, False, 8192, 12)
            self.save(max_gib=11, max_cpus=6)
            control.commands(["start"])
            boot.assert_called_with(control.BIN, False, 3072, 6)
            for args in (["--cpus","8"], ["--extra-gib","4"]):
                with self.assertRaises(ValueError):
                    control.commands(["start", *args])
            self.save(dynamic=False, max_cpus=3)
            spawn.reset_mock()
            control.commands(["start"])
            boot.assert_called_with(control.BIN, False, 0, 3)
            spawn.assert_not_called()

    def test_headroom(self):
        with self.assertRaises(RuntimeError):
            tuning.plan(tuning.DEFAULTS, 12287, 12)
        self.assertEqual(tuning.plan(tuning.DEFAULTS, 12288, 12), (12, 0))
        self.assertEqual(tuning.plan(tuning.DEFAULTS, 14400, 6), (6, 2048))

    def test_gpu(self):
        devices = ("Vulkan0: AMD Radeon(TM) Graphics (8192 MiB, 6000 MiB free)\n"
                   "Vulkan1: NVIDIA GeForce RTX 4050 Laptop GPU (6141 MiB, 4000 MiB free)")
        for vendor, expected in (("Auto", "Vulkan1"), ("AMD", "Vulkan0"), ("NVIDIA", "Vulkan1")):
            self.assertEqual(tuning.choose_gpu(devices, 2000, vendor), expected)
        self.assertIsNone(tuning.choose_gpu(devices, 4000, "NVIDIA"))
        self.assertEqual(tuning.choose_gpu(devices, 4000, "Auto"), "Vulkan0")

    def test_stale_monitor(self):
        vm = unittest.mock.Mock()
        vm.status.return_value = "new"
        elastic.monitor(vm, None, "old")
        vm.lock.assert_not_called()
