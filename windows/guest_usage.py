"""Sample CPU time and memory of the packaged QEMU process from outside."""
import ctypes as ct
from ctypes import wintypes as wt
import os
from pathlib import Path
import threading
import time

kernel = ct.WinDLL("kernel32", use_last_error=True)
psapi = ct.WinDLL("psapi", use_last_error=True)
kernel.OpenProcess.restype = wt.HANDLE


class Memory(ct.Structure):
    _fields_ = [("cb", wt.DWORD), ("faults", wt.DWORD), ("peak", ct.c_size_t),
                ("working", ct.c_size_t), ("quota", ct.c_size_t * 4),
                ("pagefile", ct.c_size_t), ("peak_pagefile", ct.c_size_t), ("private", ct.c_size_t)]


def find(exe):
    """Return a handle to the only running copy of this executable, or None."""
    pids, used = (wt.DWORD * 8192)(), wt.DWORD()
    assert psapi.EnumProcesses(pids, ct.sizeof(pids), ct.byref(used))
    found = []
    for pid in pids[:used.value // ct.sizeof(wt.DWORD)]:
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            continue
        name, size = ct.create_unicode_buffer(32768), wt.DWORD(32768)
        if (kernel.QueryFullProcessImageNameW(wt.HANDLE(handle), 0, name, ct.byref(size))
                and os.path.normcase(name.value) == os.path.normcase(str(exe))):
            found.append(handle)
        else:
            kernel.CloseHandle(wt.HANDLE(handle))
    assert len(found) < 2, "Expected one guest"
    return wt.HANDLE(found[0]) if found else None


def sample(handle):
    """CPU seconds used so far and resident MiB, or None once the process has exited."""
    if kernel.WaitForSingleObject(handle, 0) == 0:
        return None
    times = [wt.FILETIME() for _ in range(4)]
    assert kernel.GetProcessTimes(handle, *map(ct.byref, times))
    info = Memory(cb=ct.sizeof(Memory))
    assert psapi.GetProcessMemoryInfo(handle, ct.byref(info), info.cb)
    cpu = sum((t.dwHighDateTime << 32) + t.dwLowDateTime for t in times[2:]) / 1e7
    return cpu, info.working / 2**20


class Watch:
    """Follow one guest from start to exit in the background."""
    def __init__(self, package):
        self.exe = Path(package) / "qemu/qemu-system-x86_64.exe"
        self.done = threading.Event()
        self.first = self.last = None
        self.peak = 0
        self.thread = threading.Thread(target=self.follow)

    def follow(self):
        handle = None
        while not self.done.is_set() and not handle:
            handle = find(self.exe)
            self.done.wait(.2)
        while handle and not self.done.is_set():
            now = sample(handle)
            if not now:
                break
            self.last = time.monotonic(), now[0]
            self.first = self.first or self.last
            self.peak = max(self.peak, now[1])
            self.done.wait(.2)
        if handle:
            kernel.CloseHandle(handle)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.done.set()
        self.thread.join()

    def result(self):
        assert self.first and self.last[0] > self.first[0], "Guest was not observed"
        seconds = self.last[0] - self.first[0]
        return dict(guest_seconds=round(seconds, 1), cpu_seconds=round(self.last[1], 1),
                    average_cores=round(self.last[1] / seconds, 2), peak_mib=round(self.peak))
