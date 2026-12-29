"""Time local AI completions on each GPU, alone and while both Mini slots work.

Set NAVI_TEST_PACKAGE and NAVI_TEST_MODEL. Uses a disposable VM profile. Each
time covers the whole request: process start, model load, up to 128 tokens, exit.
"""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import threading
import time

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
model = Path(os.environ["NAVI_TEST_MODEL"]).resolve()
CODE = b"print(sum(i * i for i in range(200000)))"
ANSWER = str(sum(i * i for i in range(200000)))


def summary(values):
    values = sorted(values)
    return dict(median=round(statistics.median(values), 2), slowest=round(values[-1], 2), samples=len(values)) if values else None


def vm(env, *args, data=None):
    out = subprocess.run([pkg / "navid.exe", "vm", *map(str, args)], input=data, env=env,
                         capture_output=True, timeout=200)
    assert out.returncode == 0, out.stderr.decode(errors="replace")[-400:]
    return json.loads(out.stdout)


def complete(env, vendor, runs):
    times = []
    for _ in range(runs):
        start = time.monotonic()
        reply = vm(env, "local", "--confirm", "--model", model, data=b"The capital of France is")
        times.append(time.monotonic() - start)
        assert reply["text"].strip() and reply["preference"] == vendor, reply
    return times, reply["device"]


def mini(env, slot, stop, times, errors):
    try:
        while not stop.is_set():
            start = time.monotonic()
            reply = vm(env, "mini", "--confirm", "--slot", slot, data=CODE)
            assert ANSWER in Path(reply["artifact"]).read_text(encoding="utf-8"), "Wrong Mini result"
            times.append(time.monotonic() - start)
    except Exception as exc:
        errors.append(exc)


parser = argparse.ArgumentParser()
parser.add_argument("--runs", type=int, default=12)
parser.add_argument("--report", type=Path)
opts = parser.parse_args()
report = dict(model=model.name, model_mib=round(model.stat().st_size / 2**20))
with tempfile.TemporaryDirectory(prefix="navi-inference-") as tmp:
    env = dict(os.environ, NAVI_VM_ROOT=str(Path(tmp).resolve()))
    for vendor in ("AMD", "NVIDIA"):
        prefs = dict(dynamic=True, max_cpus=3, max_gib=10, gpu=vendor)
        vm(env, "settings", "--resources", "-", data=json.dumps(prefs).encode())
        alone, device = complete(env, vendor, opts.runs)
        stop, jobs, errors = threading.Event(), [], []
        workers = [threading.Thread(target=mini, args=(env, slot, stop, jobs, errors)) for slot in (1, 2)]
        for worker in workers:
            worker.start()
        try:
            # Keep going until both slots have finished work beside a completion.
            busy = []
            while (len(busy) < opts.runs or len(jobs) < 4) and not errors:
                busy += complete(env, vendor, 1)[0]
        finally:
            stop.set()
            for worker in workers:
                worker.join()
        if errors:
            raise errors[0]
        report[vendor] = dict(device=device, alone_seconds=summary(alone), with_two_mini_seconds=summary(busy),
                              mini_seconds=summary(jobs))
        print(vendor, json.dumps(report[vendor]), flush=True)
if opts.report:
    opts.report.write_text(json.dumps(report, indent=1), encoding="utf-8")
