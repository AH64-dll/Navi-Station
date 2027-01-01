import ipaddress
import json
import os
import socket
import struct
import subprocess
import tempfile
import threading
import unittest
from contextlib import suppress
from pathlib import Path
from unittest.mock import patch

import assignments
import guest_live
import linux_machine as m
import monitor
import net_guard
from console_disk import ConsoleDisk

PROJECT, OTHER = "prj-0123abcd", "prj-89abcdef"


def frame(target, port=443, protocol=6):
    header = bytes([0x45, 0]) + struct.pack(">HHH", 40, 1, 0) + bytes([64, protocol, 0, 0])
    header += ipaddress.ip_address("10.0.2.15").packed + ipaddress.ip_address(target).packed
    return bytes(12) + b"\x08\x00" + header + struct.pack(">HH", 40000, port) + bytes(16)


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()


class Filter(unittest.TestCase):
    def test_only_the_internet_passes(self):
        for good in (frame("1.1.1.1"), frame("10.0.2.3", 53, 17), frame("10.0.2.2", 67, 17)):
            self.assertTrue(net_guard.permitted(good))
        for bad in (frame("10.0.2.2", 22), frame("127.0.0.1"), frame("192.168.1.1"), frame("100.100.1.1")):
            self.assertFalse(net_guard.permitted(bad))

    def test_frames_cross_the_socket_pairs_and_own_addresses_do_not(self):
        with patch("linux_machine.local_addresses", return_value={ipaddress.ip_address("93.184.216.34")}):
            guard = m.Guard()
            self.addCleanup(guard.out.close)
            self.addCleanup(guard.back.close)
            guard.start()
            for data in (frame("93.184.216.34"), frame("192.168.1.1"), frame("1.1.1.1")):
                guard.out.sendall(struct.pack(">I", len(data)) + data)
            guard.back.settimeout(5)
            wanted = frame("1.1.1.1")
            self.assertEqual(guard.back.recv(4096), struct.pack(">I", len(wanted)) + wanted)
            self.assertEqual(guard.blocked, 2)
            guard.close()

    def test_this_pc_is_known(self):
        self.assertIn(ipaddress.ip_address("127.0.0.1"), m.local_addresses())


class Requests(Folder):
    def setUp(self):
        super().setUp()
        for project in (PROJECT, OTHER):
            m.register(self.root, project, "My Shop")
        ours, guest = socket.socketpair()
        stream = guest.makefile("rwb", buffering=0)
        self.addCleanup(guest.close)
        self.addCleanup(stream.close)
        home = patch.dict(os.environ, HOME=str(self.root))
        home.start()
        self.addCleanup(home.stop)

        def serve():
            with suppress(OSError, ValueError):  # The test closes the channel.
                guest_live.serve(stream, None)

        threading.Thread(target=serve, daemon=True).start()
        sockets = self.root / "run"
        sockets.mkdir()
        self.machine = m.Machine(self.root, "0" * 32, ours, sockets)
        self.addCleanup(self.machine.close)

    def ask(self, **request):
        return m.call(self.root, request)

    def test_commands_stay_with_their_project(self):
        self.assertEqual({p["folder"] for p in m.projects(self.root).values()}, {"my-shop", "my-shop-89abcdef"})
        reply = self.ask(op="run", project=PROJECT, script="basename $PWD; exit 4", wait=10)
        self.assertEqual((reply["exit"], reply["output"]), (4, "my-shop\n"))
        self.assertEqual(m.history(self.root)[0]["exit"], 4)
        for op in ("read", "stop"):
            with self.assertRaisesRegex(RuntimeError, "no longer available"):
                self.ask(op=op, project=OTHER, command=reply["command"])
        (self.root / ".paused").touch()
        with self.assertRaisesRegex(RuntimeError, "paused"):
            self.ask(op="run", project=PROJECT, script="true", wait=10)

    def test_a_wrong_key_is_refused(self):
        info = json.loads((self.root / "machine.key").read_text())
        self.assertEqual((self.root / "machine.key").stat().st_mode & 0o077, 0)
        (self.root / "machine.key").write_text(json.dumps(dict(info, key="00" * 32)))
        with self.assertRaises(Exception):
            self.ask(op="run", project=PROJECT, script="true", wait=1)


class Jobs(Folder):
    def add(self, kind="shell"):
        return assignments.enqueue(self.root, kind, "true")["id"]

    def test_a_job_that_cannot_start_says_why(self):
        task = self.add()
        with self.assertRaisesRegex(RuntimeError, "not installed"):
            m.job(self.root, None, None, None, task)
        result = m.outcome(self.root, task)
        self.assertEqual(result["state"], "cancelled")
        self.assertIn("navid vm os link", result["error"])

    def test_a_busy_machine_is_waited_for(self):
        task, tries = self.add(), []

        def one_off(*_):
            tries.append(1)
            if len(tries) == 1:
                raise m.Busy("busy")
            return {"done": True}

        with patch("linux_machine.one_off", one_off), patch("linux_machine.time.sleep"):
            self.assertEqual(m.job(self.root, None, None, None, task), {"done": True})

    def test_a_failed_job_keeps_the_reason_and_no_secrets(self):
        task = self.add()
        plan = dict(cpus=1, ram=1536, reserve=2048, dynamic=True, bus="auto", nice=0)
        with (patch("linux_machine.image", return_value=self.root / "base"), patch("linux_machine.admit", return_value=plan),
              patch("linux_machine.preflight._vsock", return_value=True), patch("linux_machine.os.access", return_value=True),
              patch("linux_machine.overlay.overlay", side_effect=RuntimeError("disk trouble")),
              self.assertRaisesRegex(RuntimeError, "disk trouble")):
            m.job(self.root, None, None, None, task)
        result = m.outcome(self.root, task)
        self.assertEqual((result["state"], result["error"]), ("review", "disk trouble"))
        self.assertEqual(list(self.root.glob("*/*/key.pem")), [])

    def test_python_uses_the_free_slot(self):
        task, seen = self.add("python"), []

        def commands(args):
            seen.append(args[-1])
            if args[-1] == "1":
                raise RuntimeError("Another Mini guest is active")
            return "ok"

        self.assertEqual(m.python_job(self.root, commands, task), "ok")
        self.assertEqual(seen, ["1", "2"])


class State(Folder):
    def test_a_crash_is_not_reported_as_running(self):
        (self.root / "machine.json").write_text('{"state": "running"}')
        self.assertEqual(m.current(self.root), {"state": "stopped"})
        with m.held(self.root / "machine.lock", "on"):
            self.assertEqual(m.current(self.root)["state"], "running")
            with self.assertRaises(m.Busy):
                m.serve(self.root)

    def test_saved_disk_survives_an_interrupted_session(self):
        base = self.root / "base.qcow2"
        subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", base, "64G"], check=True)
        disk = ConsoleDisk(self.root, "qemu-img", base)
        disk.start(None, 0)
        disk.commit()
        saved = disk.saved.read_bytes()
        disk.start(None, 0)
        with self.assertRaisesRegex(RuntimeError, "--recover"):
            disk.start(None, 0)
        disk.pending.write_bytes(b"damaged")
        self.assertEqual(disk.start("rollback", 0).read_bytes(), saved)
        disk.pending.unlink()
        disk.pending.symlink_to(base)
        with self.assertRaisesRegex(RuntimeError, "Unexpected link"):
            disk.start("recover", 0)


class Memory(unittest.TestCase):
    def test_inactive_file_cache_counts_as_free(self):
        files = {
            "/proc/self/cgroup": "0::/agents\n",
            "/sys/fs/cgroup/agents/memory.max": str(16 << 30),
            "/sys/fs/cgroup/agents/memory.current": str(10 << 30),
            "/sys/fs/cgroup/agents/memory.stat": f"anon {2 << 30}\ninactive_file {6 << 30}\nactive_file {2 << 30}\n",
            "/proc/meminfo": "MemAvailable: 33554432 kB",
        }
        with patch("monitor._read", side_effect=lambda p: files.get(str(p), "")):
            self.assertEqual(monitor.usable(), 12 << 10)


if __name__ == "__main__":
    unittest.main()
