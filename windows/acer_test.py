"""No elevation or real mount changes. Use --live to verify an existing read-only mount."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import acer


class TestMedia(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(acer,"UUID","fixture-uuid"))
        self.enterContext(patch.object(acer,"PART","fixture-part"))
        self.disk["part"]=acer.PART

    disk = dict(name="Acer SSD SA100 240GB", number=7, part=acer.PART, safe=True,
                usb=True, size=240057401344)

    def test_disk(self):
        self.assertEqual(acer.select_disk([self.disk]), 7)
        for rows in ([], [self.disk, self.disk], *([dict(self.disk, **changes)] for changes in
                (dict(name="different"), dict(part="other"), dict(size=1), dict(number=-1),
                 dict(number="7"), dict(usb=False), dict(safe=False)))):
            with self.assertRaises(RuntimeError):
                acer.select_disk(rows)

    def test_connect(self):
        with patch.object(acer, "powershell") as ps, patch.object(acer, "probe", return_value="ok"):
            self.assertEqual(acer.connect(), "ok")
            ps.assert_not_called()
        with patch.object(acer, "powershell", side_effect=[json.dumps([self.disk]), ""]) as ps, \
             patch.object(acer, "probe", side_effect=[None, "ok"]):
            self.assertEqual(acer.connect(), "ok")
            self.assertIn(r"\\.\PHYSICALDRIVE7", ps.call_args.args[0])
            self.assertIn("--bare", ps.call_args.args[0])
        with patch.object(acer, "powershell", side_effect=[json.dumps([self.disk]),
                subprocess.CalledProcessError(1, "wsl")]), patch.object(acer, "probe", return_value=None):
            with self.assertRaises(subprocess.CalledProcessError):
                acer.connect()

    def test_mount(self):
        row = dict(partuuid=acer.PART, uuid=acer.UUID, name="/dev/sdz1", fstype="ext4", mountpoints=[])
        for rows, allowed in (([row], True), ([row, row], False), ([dict(row, uuid="other")], False),
                              ([dict(row, mountpoints=["/mnt/elsewhere"])], False), ([], False)):
            with patch.object(type(Path()), "is_mount", return_value=False), \
                 patch.object(type(Path()), "resolve", lambda self: self), \
                 patch.object(type(Path()), "mkdir"), patch.object(type(Path()), "iterdir", return_value=iter(())), \
                 patch.object(subprocess, "check_output", side_effect=[
                     json.dumps(dict(blockdevices=rows)), acer.UUID]), \
                 patch.object(subprocess, "run", side_effect=SystemExit("mount intercepted")) as mount, \
                 patch.object(sys, "argv", ["-", "connect", acer.PART, acer.UUID, acer.SHA, "navi-pilot-fixture"]):
                with self.assertRaises(SystemExit):
                    exec(acer.PROBE, {})
                self.assertEqual(mount.called, allowed)
                if allowed:
                    self.assertEqual(mount.call_args.args[0][:6],
                                     ["/usr/bin/mount", "-t", "ext4", "-o",
                                      "ro,noload,nosuid,nodev,noexec", "/dev/sdz1"])

    def test_wrong_mount(self):
        with patch.object(type(Path()), "is_mount", return_value=True), \
             patch.object(type(Path()), "resolve", lambda self: self), \
             patch.object(subprocess, "check_output", return_value="/dev/sdz1 ext4 rw"), \
             patch.object(subprocess, "run") as mount, \
             patch.object(sys, "argv", ["-", "connect", acer.PART, acer.UUID, acer.SHA, "navi-pilot-fixture"]):
            with self.assertRaisesRegex(SystemExit, "read-only"):
                exec(acer.PROBE, {})
            mount.assert_not_called()


if __name__ == "__main__":
    if "--live" in sys.argv:
        sys.argv.remove("--live")
        print(acer.probe(), "Disk", acer.locate())
    unittest.main()
