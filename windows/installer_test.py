"""Exercise isolated Windows install, upgrade, failure recovery and data retention."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
import winreg
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import installer


class Installation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="Navi install café ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.app = installer.Installer(self.home / "Programs" / "Navi Station")
        self.source = self.home / "source"
        for name in installer.REQUIRED:
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("example")
        self.hash = installer.seal(self.source, "preview.1")

    def test_lifecycle(self):
        profile = self.home / "Navi/Windows/data"
        profile.mkdir(parents=True)
        database = profile / "station.sqlite3"
        database.write_bytes(b"keep this")
        with self.app.locked():
            initial = self.app.deploy(self.source, expected=self.hash)
            self.assertEqual(initial, self.app.deploy(self.source))
            first = self.app.checked(self.app.read())
            (self.source / "bridge.js").write_text("update")
            with self.assertRaises(ValueError):
                self.app.deploy(self.source)
            installer.seal(self.source, "preview.2")
            with self.assertRaises(ValueError):
                self.app.deploy(self.source, expected=self.hash)
            second = self.app.deploy(self.source)
            self.assertNotEqual(initial, second)
            self.assertEqual(initial, self.app.rollback())
            self.assertEqual(second, self.app.rollback())
            damaged = self.app.checked(self.app.read()) / "bridge.js"
            damaged.write_text("unexpected edit")
            with self.assertRaises(ValueError):
                self.app.checked(self.app.read())
            self.app.deploy(self.source, repair=True)
            self.assertEqual(
                (self.app.checked(self.app.read()) / "bridge.js").read_text(), "update"
            )
            self.assertEqual(first, self.app.checked(self.app.read(), "previous"))
            extra = first / "my notes.txt"
            extra.write_text("untouched")
            retained = self.app.uninstall()
            self.assertEqual(len(retained), 2)
            self.assertEqual(extra.read_text(), "untouched")
            self.assertEqual(damaged.read_text(), "unexpected edit")
            self.assertEqual(database.read_bytes(), b"keep this")
            self.assertIsNone(self.app.read()["active"])
            self.app.deploy(self.source)

    def test_faults(self):
        with self.app.locked():
            self.app.deploy(self.source)
            original = self.app.read()
            installer.seal(self.source, "preview.2")
            with patch.object(shutil, "disk_usage") as space:
                space.return_value.free = 1
                with self.assertRaisesRegex(ValueError, "Insufficient"):
                    self.app.deploy(self.source)
            for operation in ("save", "shutil.copyfile"):
                with (
                    patch(
                        "installer." + operation, side_effect=OSError("interruption")
                    ),
                    self.assertRaises(OSError),
                ):
                    self.app.deploy(self.source)
                self.assertEqual(self.app.read(), original)
                self.app.checked(original)
                self.assertEqual(len(list(self.app.root.glob("build-*"))), 1)
            with self.assertRaises(OSError), self.app.locked():
                self.fail("Second writer accepted")
            self.app.deploy(self.source)
            previous = self.app.checked(self.app.read(), "previous")
            (previous / "navid.exe").unlink()
            with self.assertRaises(ValueError):
                self.app.rollback()
            self.app.checked(self.app.read())

    def test_signal_after_activation(self):
        save = installer.save

        def interrupted(path, data):
            save(path, data)
            if path.name == installer.STATE:
                raise KeyboardInterrupt

        with self.app.locked():
            with (
                patch.object(installer, "save", interrupted),
                self.assertRaises(KeyboardInterrupt),
            ):
                self.app.deploy(self.source)
            self.app.checked(self.app.read())

    def test_redirect(self):
        other = self.home / "private"
        other.mkdir()
        (other / "notes").write_text("preserve")
        with self.app.locked():
            self.app.deploy(self.source)
            active = self.app.checked(self.app.read())
            link = active / "unexpected"
            subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", link, other],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            try:
                with self.assertRaises(ValueError):
                    self.app.checked(self.app.read())
                with self.assertRaises(ValueError):
                    self.app.uninstall()
                self.assertEqual((other / "notes").read_text(), "preserve")
            finally:
                link.rmdir()

    def test_shortcuts_are_opt_in(self):
        menu, startup, desktop = (self.home / n for n in ("menu", "startup", "desktop"))
        for folder in (menu, startup, desktop):
            folder.mkdir()
        (self.app.root).mkdir(parents=True)

        def entries(folder):
            return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*.lnk"))

        with (
            self.app.locked(),
            patch.object(
                installer,
                "shell_folder",
                side_effect=lambda place: self.home / place,
            ),
        ):
            self.app.deploy(self.source)
            self.assertFalse(any(startup.iterdir()))
            self.app.set_link("shortcut", True)
            self.assertEqual(entries(menu), [f"Navi Station/Navi {n}.lnk" for n in ("Console", "Setup", "VM")])
            self.assertFalse(any(startup.iterdir()))
            self.app.set_link("desktop", True)
            self.assertEqual(entries(desktop), ["Navi Console.lnk"])
            self.app.set_link("startup", True)
            self.assertEqual(entries(startup), ["Navi Console.lnk"])
            # Removing a part also removes its shortcuts.
            self.app.deploy(self.source, chosen=("vm",))
            self.app.set_link("shortcut", True)
            self.app.set_link("startup", True)
            self.assertEqual(entries(menu), ["Navi Station/Navi Setup.lnk", "Navi Station/Navi VM.lnk"])
            self.assertEqual(entries(startup), [])
            self.app.deploy(self.source)
            self.app.set_link("startup", True)
            self.app.set_link("startup", False)
            self.assertFalse(any(startup.iterdir()))
            self.app.uninstall()
            self.assertFalse(any(menu.iterdir()) or any(desktop.iterdir()))

    def test_parts(self):
        with self.app.locked():
            with self.assertRaises(ValueError):
                self.app.deploy(self.source, chosen=())
            self.app.deploy(self.source, chosen=("console",))
            build = self.app.checked(self.app.read())
            self.assertTrue((build / "Navi.exe").is_file() and (build / "navid.exe").is_file())
            self.assertFalse((build / "navi-vm.exe").exists() or (build / "t3").exists())
            with self.assertRaisesRegex(ValueError, "Install Navi VM"):
                self.app.link_os(self.home / "missing.qcow2")
            # An installed build can drop parts by itself, but cannot invent missing ones.
            with self.assertRaisesRegex(ValueError, "does not contain"):
                self.app.deploy(build, chosen=("console", "vm"))
            self.app.deploy(self.source)
            self.app.deploy(self.app.checked(self.app.read()), chosen=("vm",))
            build = self.app.checked(self.app.read())
            self.assertFalse((build / "Navi.exe").exists())
            self.app.prune()
            self.assertEqual(len(list(self.app.root.glob("build-*"))), 2)
        self.assertEqual(installer.parts(["os"]), ["vm", "os"])

    def test_installed_apps_entry(self):
        self.app.registry = "Software\\NaviSetupTest-" + uuid.uuid4().hex
        program = self.home / "setup.exe"
        program.write_bytes(b"setup")

        def entry():
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.app.registry) as key:
                return winreg.QueryValueEx(key, "UninstallString")[0]

        with self.app.locked():
            self.app.deploy(self.source)
            self.app.register(program)
            self.assertEqual(entry(), f'"{self.app.root / installer.SETUP}" --uninstall')
            self.assertEqual(self.app.uninstall(), [])
        with self.assertRaises(FileNotFoundError):
            entry()
        self.assertFalse((self.app.root / installer.SETUP).exists())

    def test_navi_os_link(self):
        shutil.copyfile(Path(__file__).resolve().parents[1] / "crates/navi-vm/python/os_image.py", self.source / "t3/os_image.py")
        installer.seal(self.source, "preview.1")

        def disk(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"QFI\xfb" + (3).to_bytes(4, "big") + bytes(12) + (16).to_bytes(4, "big")
                             + (64 * 1024**3).to_bytes(8, "big") + os.urandom(4096))
            return path

        first, second = disk(self.home / "one/navi-os.qcow2"), disk(self.home / "two/navi-os-2.qcow2")
        vm = self.home / "vm"
        with self.app.locked(), patch.dict(os.environ, NAVI_VM_ROOT=str(vm)):
            self.app.deploy(self.source)
            self.assertFalse(self.app.report()["image"])
            copied = Path(self.app.link_os(first, self.home / "copied"))
            self.assertEqual(copied.read_bytes(), first.read_bytes())
            self.assertEqual(self.app.report()["image"], str(copied))
            self.assertIn("os", self.app.report()["parts"])
            # Saved changes belong to one exact disk, so switching is refused.
            (vm / "console").mkdir()
            (vm / "console/saved.qcow2").write_text("changes")
            with self.assertRaisesRegex(ValueError, "saved changes"):
                self.app.link_os(second)
            self.assertEqual(self.app.report()["image"], str(copied))
            (self.home / "bad.qcow2").write_text("not a disk")
            with self.assertRaises(ValueError):
                self.app.link_os(self.home / "bad.qcow2")
            self.app.uninstall()
            self.assertTrue(copied.is_file() and (vm / "console/saved.qcow2").is_file())

    @unittest.skipUnless(os.getenv("NAVI_TEST_PACKAGE"), "requires a release package")
    def test_real_package(self):
        pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
        env = dict(
            os.environ,
            LOCALAPPDATA=str(self.home),
            USERPROFILE=str(self.home),
            NAVI_WINDOWS_HOME=str(self.home / "profile"),
            NAVI_VM_ROOT=str(self.home / "vm"),
        )

        def run(script, *args):
            return json.loads(
                subprocess.check_output(
                    [sys.executable, "-I", "-B", script, *args], env=env, timeout=60
                )
            )

        key = run(
            pkg / "installer.py",
            "install",
            "--sha256",
            installer.digest(pkg / installer.MANIFEST),
        )
        script = self.app.root / "installer.py"
        installed = Path(run(script, "verify")).parent
        self.assertEqual(installed.name, key)
        report = json.loads(
            subprocess.check_output(
                [installed / "navid.exe", "vm", "doctor"], env=env, timeout=20
            )
        )
        self.assertIn("settings", report)
        self.assertEqual(run(script, "uninstall", "--confirm"), {"retained": []})
        self.assertFalse(installed.exists())


if __name__ == "__main__":
    unittest.main()
