"""Drive the real Navi Setup window through install, change, repair and removal in private folders."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

setup = Path(os.environ["NAVI_TEST_SETUP"]).resolve(strict=True)
shots = Path(os.environ["NAVI_SETUP_PICTURES"]).resolve() if os.environ.get("NAVI_SETUP_PICTURES") else None


def main():
    with tempfile.TemporaryDirectory(prefix="Navi setup café ") as tmp:
        home = Path(tmp).resolve()
        # Only the header matters for linking, so a tiny stand-in disk is enough.
        disk = home / "Downloads" / "navi-os-test.qcow2"
        disk.parent.mkdir()
        disk.write_bytes(b"QFI\xfb" + (3).to_bytes(4, "big") + bytes(8) + bytes(4) + (16).to_bytes(4, "big")
                         + (64 * 1024**3).to_bytes(8, "big") + bytes(4096))
        env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
        env.update(LOCALAPPDATA=str(home), USERPROFILE=str(home), TEMP=str(home / "tmp"), TMP=str(home / "tmp"),
                   NAVI_VM_ROOT=str(home / "vm"), NAVI_SETUP_LINKS=str(home / "links"), NAVI_SETUP_SHOTS=str(home / "shots"))
        (home / "tmp").mkdir()
        root = home / "Programs" / "Navi Station"

        def run(plan, program=setup, *args):
            answer, failure = home / "shots" / f"{plan}.json", home / "shots/error.txt"
            answer.unlink(missing_ok=True)
            subprocess.run([program, *args], env=dict(env, NAVI_SETUP_PLAN=plan), timeout=400, check=True)
            # The installed copy continues from the temporary folder after its first process ends.
            for _ in range(1200):
                if answer.exists() or failure.exists():
                    break
                time.sleep(0.25)
            assert answer.exists(), failure.read_text("utf-8") if failure.exists() else "Setup did not finish"
            time.sleep(4 if program != setup else 0.2)
            return json.loads(answer.read_text("utf-8"))

        def state():
            data = json.loads((root / "installed.json").read_text())
            return data, root / data["active"]

        def links():
            return sorted(p.relative_to(home / "links").as_posix() for p in (home / "links").rglob("*.lnk"))

        try:
            run("look")
            assert not root.exists(), "Looking around must not install anything"
            # The bundle installs everything and links the disk it found by itself.
            result = run("console+vm+os")
            report = result["report"]
            assert report["parts"] == ["console", "vm", "os"], result
            names = {row["name"]: row["ok"] for row in report["rows"]}
            assert names["Files"] and names["Console ↔ VM"] and names["VM ↔ Navi OS"], result
            data, build = state()
            assert (build / "Navi.exe").is_file() and (build / "NaviVM.exe").is_file()
            assert json.loads((home / "vm/navi-os.json").read_text())["image"] == str(disk)
            assert links() == ["menu/Navi Station/Navi Console.lnk", "menu/Navi Station/Navi Setup.lnk", "menu/Navi Station/Navi VM.lnk"], links()
            assert (root / "Navi Setup.exe").stat().st_size < 1024**2
            # The installed program uses its own Python, even with none on PATH.
            bare = dict(env, PATH=str(Path(os.environ["SystemRoot"]) / "System32"), ProgramFiles=str(home))
            doctor = json.loads(subprocess.check_output([build / "navid.exe", "vm", "doctor"], env=bare, timeout=60))
            assert doctor["navi_os"]["linked"], doctor

            # Removing a part from the installed copy needs no download. The disk stays.
            installed = root / "Navi Setup.exe"
            result = run("console", installed)
            assert result["report"]["parts"] == ["console"], result
            _, build = state()
            assert not (build / "navi-vm.exe").exists() and not (build / "qemu").exists() and (build / "Navi.exe").is_file()
            assert not (home / "vm/navi-os.json").exists() and disk.is_file()
            assert "menu/Navi Station/Navi VM.lnk" not in links()
            missing = subprocess.run([build / "navid.exe", "vm", "doctor"], env=env, capture_output=True, timeout=60)
            assert missing.returncode

            # Adding the parts back links them again.
            result = run("vm+os")
            assert result["report"]["parts"] == ["vm", "os"], result
            _, build = state()
            assert not (build / "Navi.exe").exists() and (build / "NaviVM.exe").is_file()
            result = run("console+vm+os")
            assert result["report"]["parts"] == ["console", "vm", "os"], result
            data, build = state()
            assert len(data["versions"]) == 2 == len(list(root.glob("build-*"))), "Old builds were not cleaned up"

            # Repair replaces a damaged file and the launcher refuses it before that.
            (build / "bridge.js").write_text("damaged")
            blocked = subprocess.run([root / "Navi Launcher.exe", "console"], env=dict(env, NAVI_HOST_TEST="1"), capture_output=True, timeout=30)
            assert blocked.returncode == 1 and b"bridge.js" in blocked.stderr, blocked
            result = run("repair")
            assert all(row["ok"] for row in result["report"]["rows"] if row["name"] == "Files"), result
            assert (state()[1] / "bridge.js").read_text("utf-8") != "damaged"

            notes = root / "my notes.txt"
            notes.write_text("keep")
            result = run("uninstall", installed)
            assert result["title"] == "Navi is removed", result
            # The damaged build was kept and reported because its file had changed.
            assert disk.is_file() and notes.read_text() == "keep" and links() == [], links()
            assert not list((home / "tmp").glob("navi-setup*")), "Temporary files were left behind"
            left = sorted(p.name for p in root.iterdir())
            assert "installed.json" not in left and "Navi Launcher.exe" not in left and "Navi Setup.exe" not in left, left
        finally:
            if shots and (home / "shots").exists():
                shutil.copytree(home / "shots", shots, dirs_exist_ok=True)
    print("Navi Setup installs, links, changes, repairs and removes every part")


if __name__ == "__main__":
    main()
