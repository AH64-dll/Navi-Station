"""End-to-end machine-local test. Never edits the user's Navi profile."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import winreg
from pathlib import Path

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
sys.path.insert(0, str(pkg / "t3"))
import t3_browser as test


def override():
    path = str((pkg / "qemu/qemu-system-x86_64.exe").resolve())
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\DirectX\UserGpuPreferences"
        ) as key:
            return winreg.QueryValueEx(key, path)
    except FileNotFoundError:
        return None


def check(vendor):
    previous = override()
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        env = dict(os.environ, NAVI_VM_ROOT=str(home))
        for name in ["acer-bridge-v1.qcow2", "acer-render-v2.qcow2"]:
            shutil.copyfile(test.layer.with_name(name), home / name)
        prefs = dict(dynamic=True, max_cpus=3, max_gib=10, gpu=vendor)
        result = subprocess.check_output(
            [pkg / "navid.exe", "vm", "settings", "--resources", "-"],
            input=json.dumps(prefs).encode(),
            env=env,
        )
        assert json.loads(result) == prefs
        for _ in range(75):
            if test.available() > 5420:
                break
            time.sleep(2)
        try:
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    pkg / "t3/t3_browser.py",
                    "--confirm",
                    "--diagnostic",
                    "--graphics",
                ],
                env=env,
                check=True,
                timeout=310,
            )
        finally:
            assert override() == previous, "Windows preference changed"
        (receipt,) = (home / "browser-results").glob("*/receipt.json")
        data = json.loads(receipt.read_text())
        assert (
            data["graphics_verified"]
            and data["preference"] == vendor
            and data["cpus"] == 3
        )
        assert data["job"]["state"] == "completed"
        assert not list(home.rglob("*.pem")) and not list(home.rglob("*.iso"))
        print(json.dumps(data), flush=True)


if __name__ == "__main__":
    check(sys.argv[1])
