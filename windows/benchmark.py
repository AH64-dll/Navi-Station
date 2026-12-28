"""Measure Station startup, RPC, terminal response and idle cost on this PC.

Uses disposable profiles. Results describe one machine and one build.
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
import time

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
exe = pkg / "navid.exe"
kernel = ct.WinDLL("kernel32", use_last_error=True)
psapi = ct.WinDLL("psapi", use_last_error=True)


class Memory(ct.Structure):
    _fields_ = [("cb", wt.DWORD), ("faults", wt.DWORD), ("peak", ct.c_size_t),
                ("working", ct.c_size_t), ("quota", ct.c_size_t * 4),
                ("pagefile", ct.c_size_t), ("peak_pagefile", ct.c_size_t), ("private", ct.c_size_t)]


def usage(proc):
    handle = wt.HANDLE(int(proc._handle))
    times = [wt.FILETIME() for _ in range(4)]
    assert kernel.GetProcessTimes(handle, *map(ct.byref, times))
    info = Memory(cb=ct.sizeof(Memory))
    assert psapi.GetProcessMemoryInfo(handle, ct.byref(info), info.cb)
    cpu = sum((t.dwHighDateTime << 32) + t.dwLowDateTime for t in times[2:]) / 1e7
    return cpu, info.private / 2**20


def summary(values):
    values = sorted(values)
    return dict(median=round(statistics.median(values), 1),
                p95=round(values[max(0, -(-len(values) * 95 // 100) - 1)], 1), samples=len(values))


class Station:
    def __init__(self, home):
        self.home = home
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
        self.env.update(NAVI_WINDOWS_HOME=str(home), NAVI_APP_DIR=str(pkg / "app"),
                        NAVI_VM_ROOT=str(home / "vm"))

    def rpc(self, op, **params):
        out = subprocess.run([exe, "rpc", json.dumps(dict(op=op, params=params))],
                             env=self.env, capture_output=True, timeout=20)
        reply = json.loads(out.stdout or b"{}")
        if not reply.get("ok"):
            raise ValueError(reply.get("error", out.stderr[-200:]))
        return reply["result"]

    def __enter__(self):
        begin = time.perf_counter()
        self.proc = subprocess.Popen([exe, "serve"], env=self.env, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
        while True:
            assert self.proc.poll() is None and time.perf_counter() - begin < 30
            try:
                if self.rpc("ping")["pid"] == self.proc.pid:
                    break
            except (ValueError, json.JSONDecodeError):
                time.sleep(.01)
        self.ready_ms = (time.perf_counter() - begin) * 1000
        return self

    def __exit__(self, *_):
        try:
            self.rpc("station_exit", confirm=True)
            self.proc.wait(15)
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--starts", type=int, default=10)
parser.add_argument("--idle", type=int, default=60, help="Idle sample in seconds")
parser.add_argument("--report", type=Path)
opts = parser.parse_args()
report = {"windows_build": os.sys.getwindowsversion().build, "logical_cpus": os.cpu_count(),
          "package": json.loads((pkg / "navi-package.json").read_bytes())["version"]}

with tempfile.TemporaryDirectory(prefix="Navi benchmark ") as tmp:
    root = Path(tmp).resolve()
    fresh, warm = [], []
    for number in range(opts.starts):
        with Station(root / f"fresh-{number}") as station:
            fresh.append(station.ready_ms)
        with Station(root / f"fresh-{number}") as station:
            warm.append(station.ready_ms)
    report["start_new_profile_ms"] = summary(fresh)
    report["start_existing_profile_ms"] = summary(warm)

    with Station(root / "steady") as station:
        calls = []
        for _ in range(100):
            begin = time.perf_counter()
            station.rpc("status")
            calls.append((time.perf_counter() - begin) * 1000)
        report["status_rpc_ms_including_client_start"] = summary(calls)

        project = root / "project"
        project.mkdir()
        sid = station.rpc("create", profile="terminal", cwd=str(project),
                          allow_unregistered=True)["id"]
        echoes, offset = [], 0
        for number in range(20):
            line = base64.b64encode(f"Write-Output ({number}+70000)\r".encode()).decode()
            begin = time.perf_counter()
            station.rpc("session_raw_input", id=sid, b64=line)
            seen = b""
            while str(70000 + number).encode() not in seen.replace(b"+70000", b""):
                assert time.perf_counter() - begin < 20
                update = station.rpc("session_poll_output", id=sid, since=offset)
                offset = update["offset"]
                seen += base64.b64decode(update["data"])
            echoes.append((time.perf_counter() - begin) * 1000)
        report["terminal_command_ms_including_two_clients"] = summary(echoes[1:])
        station.rpc("session_kill", id=sid)

        time.sleep(3)
        cpu, _ = usage(station.proc)
        begin = time.perf_counter()
        time.sleep(opts.idle)
        after, private = usage(station.proc)
        report["idle_cpu_percent_of_one_core"] = round(
            (after - cpu) / (time.perf_counter() - begin) * 100, 2)
        report["idle_private_mib"] = round(private, 1)

if opts.report:
    opts.report.write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report, indent=2))
