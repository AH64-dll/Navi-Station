"""Repeat real T3 boots and report timing, host memory and leftovers.

Requires the read-only Acer setup. Every run uses a disposable VM directory.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
sys.path.insert(0, str(pkg / "t3"))
import t3_browser
import tuning
from guest_usage import Watch

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--runs", type=int, default=5)
parser.add_argument("--graphics", action="store_true")
parser.add_argument("--diagnostic", action="store_true", help="Use the small 1280 MiB guest")
parser.add_argument("--wait", type=float, default=0, metavar="MINUTES",
                    help="Wait this long before each run while other programs hold the memory")
parser.add_argument("--report", type=Path)
opts = parser.parse_args()


def settle(floor):
    """Wait for Windows to reclaim guest memory before the next measured boot."""
    start = time.monotonic()
    while time.monotonic() - start < 60:
        if tuning.windows_memory()[0] >= floor:
            break
        time.sleep(1)
    return round(time.monotonic() - start, 1), tuning.windows_memory()[0]


rows, stopped = [], None
need = 5504 if opts.diagnostic else 8832
with tempfile.TemporaryDirectory(prefix="Navi endurance ") as tmp:
    root = Path(tmp).resolve()
    names = [t3_browser.layer.name]
    if opts.graphics:
        names.append("acer-render-v2.qcow2")
    for name in names:
        shutil.copyfile(t3_browser.layer.with_name(name), root / name)
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_VM_ROOT=str(root), NAVI_WINDOWS_HOME=str(root))
    command = [pkg / "navid.exe", "vm", "fixture", "--confirm"]
    if opts.graphics:
        command.append("--graphics")
    if opts.diagnostic:
        command.append("--diagnostic")
    initial = tuning.windows_memory()[0]
    for number in range(opts.runs):
        deadline = time.monotonic() + opts.wait * 60
        while min(tuning.windows_memory()) < need and time.monotonic() < deadline:
            time.sleep(1)
        start = time.monotonic()
        with Watch(pkg) as watch:
            out = subprocess.run(command, env=env, capture_output=True, timeout=300)
        elapsed = round(time.monotonic() - start, 1)
        error = out.stderr.decode(errors="replace")
        if rows and "Need " in error and " MiB " in error:
            stopped = "Refused for low host memory"
            break
        assert out.returncode == 0, error[-500:]
        result = json.loads(out.stdout)
        assert result["job"]["state"] == "completed" and result["diagnostic"] == opts.diagnostic
        assert not list(root.glob("boot-*")), "Boot directory left behind"
        assert not (root / "active.json").exists()
        wait, free = settle(initial - 1024)
        rows.append(dict(seconds=elapsed, memory_mib=result["memory_mib"], cpus=result["cpus"],
                         changes=len(result["changes"]), **watch.result(), reclaim_seconds=wait, free_mib=free))
        print(number + 1, rows[-1], flush=True)
    assert rows and len({row["cpus"] for row in rows}) == 1

times = sorted(row["seconds"] for row in rows)
report = dict(requested=opts.runs, runs=len(rows), stopped=stopped, graphics=opts.graphics, diagnostic=opts.diagnostic, median_seconds=statistics.median(times),
              slowest_seconds=times[-1], start_free_mib=initial, end_free_mib=rows[-1]["free_mib"],
              rows=rows)
# With --wait other programs are expected to change free memory between runs.
assert opts.wait or report["end_free_mib"] >= initial - 1536, "Host memory did not recover"
if opts.report:
    opts.report.write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps({k: v for k, v in report.items() if k != "rows"}))
if stopped:
    sys.exit(stopped)
