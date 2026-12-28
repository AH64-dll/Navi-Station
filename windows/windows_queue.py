"""Windows entry point for the shared assignment, usage and event stores."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assignments
import activity
import meter
import station
import t3_browser as t3

root = t3.root
runner = t3.runner


def read_input(limit):
    buf = sys.stdin.buffer.read(limit + 1)
    if len(buf) > limit:
        raise ValueError("Input too long")
    return buf.decode("utf-8")


def relay(project, **fields):
    request = {"op": "vm_receipt", "params": {"project_id": project, **fields}}
    try:
        raw = subprocess.check_output(
            [runner.with_name("navid.exe"), "rpc", json.dumps(request)], timeout=8
        )
    except subprocess.SubprocessError as exc:
        raise OSError("Station unavailable. Check the project and retry sync.") from exc
    reply = json.loads(raw)
    result = reply.get("result", {})
    if not reply.get("ok") or result.get("project_id") != project:
        raise ValueError("Station did not verify that project")
    if fields and result.get("task_id") != "tsk-vm-" + fields["assignment"]:
        raise ValueError("Station acknowledgement mismatch")
    return result


station.request = relay


def dispatch(opts):
    row = assignments.recent(root, 1, opts.task)
    if row["state"] != "queued":
        raise ValueError("Task has already been claimed or closed")
    if row["kind"] == "fixture":
        if opts.slot:
            raise ValueError("T3 tasks cannot use Mini slots")
        return t3.run_fixture(opts, opts.task)
    if row["kind"] != "python" or not opts.slot or opts.graphics or opts.diagnostic:
        raise ValueError(
            "Only reviewed Python tasks can target Mini. Choose --slot 1 or 2"
        )
    cmd = [runner, "mini", "--confirm", "--slot", str(opts.slot), "--task", opts.task]
    return json.loads(subprocess.check_output(cmd, stdin=subprocess.DEVNULL))


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument(
        "command",
        choices=[
            "queue",
            "enqueue",
            "dispatch",
            "cancel",
            "event",
            "events",
            "inbox",
            "budget",
            "usage",
            "reconcile",
            "sync",
            "sync-pending",
            "dashboard",
        ],
    )
    parser.add_argument("--task")
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--kind", choices=["python", "fixture"])
    parser.add_argument("--project-id")
    parser.add_argument("--count", type=int, default=25)
    parser.add_argument("--daily-limit", type=int, choices=range(21))
    parser.add_argument("--slot", type=int, choices=(1, 2))
    parser.add_argument("--graphics", action="store_true")
    parser.add_argument("--diagnostic", action="store_true")
    opts = parser.parse_args()
    opts.accel = "whpx"
    opts.probe_balloon = False
    cmd = opts.command
    if not root.is_absolute() or root.resolve() != root:
        parser.error("Expected a local VM profile")
    root.mkdir(parents=True, exist_ok=True)
    if not 1 <= opts.count <= 200:
        parser.error("Count must be 1 to 200")
    if opts.task and uuid.UUID(hex=opts.task).hex != opts.task:
        parser.error("Invalid assignment ID")
    if cmd in ("dispatch", "cancel", "sync") and not opts.task:
        parser.error("Choose --task ID")
    if cmd in ("dispatch", "cancel") and not opts.confirm:
        parser.error("Review the task and pass --confirm")
    if cmd != "enqueue" and (opts.kind or opts.project_id):
        parser.error("Only enqueue accepts a project or kind")
    if cmd != "dispatch" and (opts.slot or opts.graphics or opts.diagnostic):
        parser.error("Only dispatch accepts runtime options")
    if cmd != "budget" and opts.daily_limit is not None:
        parser.error("Use budget --daily-limit")
    if cmd == "queue":
        return assignments.recent(root, opts.count, opts.task)
    if cmd == "cancel":
        return assignments.finish(root, opts.task, "cancelled")
    if cmd == "sync":
        return station.sync(root, opts.task)
    if cmd == "sync-pending":
        return station.pending(root, opts.count)
    if cmd == "inbox":
        return activity.inbox(root, opts.count)
    if cmd == "reconcile":
        return meter.reconcile(root, json.loads(read_input(65536)))
    if cmd in ("usage", "budget", "dashboard"):
        report = dict(
            meter.report(root),
            limit=activity.daily_limit(root, opts.daily_limit),
            paused=os.path.lexists(root / ".paused"),
        )
        if cmd == "dashboard":
            report.update(
                t3=t3.current(),
                queue=assignments.recent(root, opts.count),
                inbox=activity.inbox(root, opts.count),
                settings=t3.tuning.load(root),
                available_mib=t3.available(),
            )
        return report
    if cmd in ("event", "events"):
        events = json.loads(read_input(512 * 1024 if cmd == "events" else 8192))
        if cmd == "event":
            events = [events]
        if not isinstance(events, list):
            parser.error("Expected an array")
        results = json.loads(
            subprocess.check_output(
                [runner, "observe", root],
                input=json.dumps(events, ensure_ascii=False).encode(),
                timeout=15,
            )
        )
        return results[0] if cmd == "event" else results
    if os.path.lexists(root / ".paused"):
        raise RuntimeError("Local work paused")
    if cmd == "enqueue":
        if not opts.kind:
            parser.error("Choose an assignment kind")
        if opts.project_id:
            relay(opts.project_id)
        code = read_input(65536) if opts.kind == "python" else ""
        return assignments.enqueue(root, opts.kind, code, opts.project_id)
    result=dispatch(opts)
    result["station"]=station.notify(root,opts.task)
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
