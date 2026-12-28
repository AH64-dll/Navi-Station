"""Run one terminal, both Mini slots and status requests together for a long time.

Checks for lost terminal output, failed jobs, growing daemon memory and leaked handles.
Uses disposable profiles. Example: python windows/soak_test.py --minutes 60
"""
import argparse
import base64
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import threading
import time

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--minutes", type=float, default=60)
parser.add_argument("--report", type=Path)
opts = parser.parse_args()
pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
exe = pkg / "navid.exe"
kernel = ct.WinDLL("kernel32", use_last_error=True)
psapi = ct.WinDLL("psapi", use_last_error=True)


class Memory(ct.Structure):
    _fields_ = [("cb", wt.DWORD), ("faults", wt.DWORD), ("sizes", ct.c_size_t * 8), ("private", ct.c_size_t)]


def usage():
    handle, count, info = wt.HANDLE(int(proc._handle)), wt.DWORD(), Memory(cb=ct.sizeof(Memory))
    assert kernel.GetProcessHandleCount(handle, ct.byref(count))
    assert psapi.GetProcessMemoryInfo(handle, ct.byref(info), info.cb)
    return dict(private_mib=round(info.private / 2**20, 1), handles=count.value)


def rpc(op, **params):
    out = subprocess.run([exe, "rpc", json.dumps(dict(op=op, params=params))],
                         env=env, capture_output=True, timeout=30)
    reply = json.loads(out.stdout or b"{}")
    if not reply.get("ok"):
        raise ValueError(reply.get("error", out.stderr[-200:]))
    return reply["result"]


def summary(values):
    values = sorted(values)
    return dict(median=round(statistics.median(values), 1), p95=round(values[int(len(values) * .95)], 1),
                slowest=round(values[-1], 1), samples=len(values))


errors, stop, jobs = [], threading.Event(), {1: [], 2: []}


def mini(slot):
    try:
        number = 0
        while not stop.is_set():
            number += 1
            begin = time.monotonic()
            out = subprocess.run([exe, "vm", "mini", "--slot", str(slot), "--confirm"],
                                 input=f"print({number}*{slot}+7)".encode(), env=env, cwd=pkg,
                                 capture_output=True, timeout=180)
            assert out.returncode == 0, out.stderr[-3000:].decode(errors="replace")
            result = json.loads(Path(json.loads(out.stdout)["artifact"]).read_text())
            assert result["exit"] == 0 and result["output"].strip() == str(number * slot + 7), result
            jobs[slot].append(time.monotonic() - begin)
            stop.wait(5)
    except Exception as error:
        errors.append(f"Mini {slot}: {error!r}")
        stop.set()


with tempfile.TemporaryDirectory(prefix="Navi soak ", ignore_cleanup_errors=True) as tmp:
    home = Path(tmp).resolve()
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_WINDOWS_HOME=str(home / "station"), NAVI_APP_DIR=str(pkg / "app"), LOCALAPPDATA=str(home))
    proc = subprocess.Popen([exe, "serve"], env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    workers = [threading.Thread(target=mini, args=(slot,)) for slot in (1, 2)]
    try:
        for _ in range(100):
            try:
                assert rpc("ping")["pid"] == proc.pid
                break
            except (ValueError, json.JSONDecodeError):
                time.sleep(.1)
        sid = rpc("create", profile="terminal", cwd=str(home), allow_unregistered=True)["id"]
        script = "$i=0; while($true){ $i++; Write-Output ('tick:{0}:{1}' -f $i,('x'*400)); Start-Sleep -Milliseconds 200 }"
        rpc("session_raw_input", id=sid, b64=base64.b64encode((script + "\r").encode()).decode())
        for worker in workers:
            worker.start()
        offset, tail, last, calls, samples = 0, b"", 0, [], []
        begin = mark = time.monotonic()
        while time.monotonic() - begin < opts.minutes * 60 and not stop.is_set():
            start = time.perf_counter()
            rpc("status")
            calls.append((time.perf_counter() - start) * 1000)
            update = rpc("session_poll_output", id=sid, since=offset)
            assert update["alive"], "Terminal closed"
            offset = update["offset"]
            tail += base64.b64decode(update["data"])
            parts = tail.split(b"tick:")
            for part in parts[1:-1]:
                number = part.split(b":")[0]
                if number.isdigit():
                    assert int(number) == last + 1, f"Terminal output jumped from {last} to {int(number)}"
                    last = int(number)
            tail = b"tick:" + parts[-1] if len(parts) > 1 else tail
            if len(calls) == 20 or time.monotonic() - mark > 300:
                mark = time.monotonic()
                samples.append(dict(minute=round((mark - begin) / 60, 1), **usage()))
                print(samples[-1], "ticks", last, "jobs", len(jobs[1]), len(jobs[2]), flush=True)
            time.sleep(2)
        samples.append(dict(minute=round((time.monotonic() - begin) / 60, 1), **usage()))
    finally:
        stop.set()
        for worker in workers:
            if worker.ident:
                worker.join(200)
        try:
            rpc("station_exit", confirm=True)
            proc.wait(15)
        finally:
            proc.kill()

assert not errors, errors
assert last > opts.minutes * 60 and all(jobs.values())
report = dict(minutes=samples[-1]["minute"], terminal_lines_in_order=last,
              mini_jobs={slot: len(times) for slot, times in jobs.items()},
              mini_seconds=summary(jobs[1] + jobs[2]), status_ms=summary(calls),
              status_first_half_ms=summary(calls[:len(calls) // 2]), status_second_half_ms=summary(calls[len(calls) // 2:]),
              daemon=[samples[0], samples[-1]])
if opts.report:
    opts.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
print(json.dumps(report))
grown = samples[-1]["private_mib"] - samples[0]["private_mib"]
assert grown < 32 and samples[-1]["handles"] - samples[0]["handles"] < 100, "Daemon resources kept growing"
print("Passed: no lost output, failed job or resource growth")
