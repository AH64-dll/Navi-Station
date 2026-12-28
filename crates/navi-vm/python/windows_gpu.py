"""Run a single explicitly reviewed host completion, with no HTTP listener."""
import os
import ctypes as ct
from ctypes import wintypes as wt
import subprocess
import time
import uuid
from pathlib import Path


def local_devices(runtime):
    result = subprocess.run([runtime, "--list-devices"], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=15, check=True)
    return result.stdout + result.stderr


def infer(runtime, model, device, prompt):
    # The completion binary reads the prompt via std::ifstream. A one-use
    # local byte pipe keeps the prompt out of argv and off the filesystem.
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateNamedPipeW
    create.restype = wt.HANDLE
    create.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.LPVOID]
    name = "\\\\.\\pipe\\navi-prompt-" + uuid.uuid4().hex
    handle = create(name, 0x00080002, 0x00000009, 1, 65536, 0, 5000, None)
    if handle == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    pipe = wt.HANDLE(handle)
    child = None
    try:
        args = [runtime, "--offline", "--device", device, "--split-mode", "none",
                "-ngl", "99", "-m", model, "-c", "2048", "-t", "3", "-n", "128",
                "--no-warmup", "--no-conversation", "--no-display-prompt",
                "--no-escape", "--temp", "0", "-f", name]
        env = {k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","LOCALAPPDATA","USERPROFILE") if k in os.environ}
        env["PATH"] = str(runtime.parent) + ";" + str(Path(env["SystemRoot"]) / "System32")
        child = subprocess.Popen(args, cwd=runtime.parent, env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 15
        while not kernel.ConnectNamedPipe(pipe, None):
            err = ct.get_last_error()
            if err == 535:  # ERROR_PIPE_CONNECTED
                break
            if err != 536 or child.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("Local GPU worker did not open the prompt pipe")
            time.sleep(.02)
        client = wt.ULONG()
        if not kernel.GetNamedPipeClientProcessId(pipe, ct.byref(client)) or client.value != child.pid:
            raise RuntimeError("Unexpected GPU worker identity")
        sent = wt.DWORD()
        if not kernel.WriteFile(pipe, prompt, len(prompt), ct.byref(sent), None) or sent.value != len(prompt):
            raise RuntimeError("Incomplete prompt transfer")
        kernel.CloseHandle(pipe)
        pipe = None
        result, _ = child.communicate(timeout=150)
        if child.returncode or not result.strip() or len(result) > 65536:
            raise RuntimeError("Local inference returned no valid completion")
        return result.decode("utf-8")
    finally:
        if pipe is not None:
            kernel.CloseHandle(pipe)
        if child is not None and child.poll() is None:
            child.kill()
            child.wait()

