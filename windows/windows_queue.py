"""Windows entry point for the shared assignment, usage and event stores."""

import argparse
from contextlib import ExitStack, contextmanager
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys
import time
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


@contextmanager
def idle_locks(*names):
    """Use the same byte ranges as the Mini, GPU and T3 controllers."""
    with ExitStack() as stack:
        for name in names:
            path = root / name
            if path.resolve() != path:
                raise ValueError("Unexpected controller lock link")
            handle = stack.enter_context(path.open("a+b"))
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError("Controller busy. Wait for the active job to finish.") from exc
        yield


def retire_seed(generation):
    """Remove only boot secrets in this generation's scratch directory."""
    for folder in root.glob(f"boot-{generation}-*"):
        if folder.resolve() != folder or not folder.is_dir():
            raise ValueError("Unexpected boot directory")
        for relative in ("guest.iso", "guest/key.pem", "host/key.pem"):
            path = folder / "session" / relative
            if path.resolve() != path:
                raise ValueError("Unexpected boot secret link")
            path.unlink(missing_ok=True)


def recover(task, generation):
    """An interrupted claim is ambiguous. Only the owner can send it to review."""
    row = assignments.recent(root, 1, task)
    if row["state"] != "claimed" or row["generation"] != generation:
        raise ValueError("Expected the current claimed generation")
    locks = {
        "python": ("mini-1.lock", "mini-2.lock"),
        "fixture": ("browser.lock",),
        "shell": ("browser.lock",),
        "text": ("local-claim.lock", "mini-gpu.lock"),
    }
    with idle_locks(*locks[row["kind"]]):
        if row["kind"] in ("fixture", "shell"):
            retire_seed(generation)
        with assignments.store(root) as db:
            changed = db.execute(
                "UPDATE assignments SET state='review', goal=NULL, updated=CAST(strftime('%s','now') AS INTEGER) "
                "WHERE id=? AND kind=? AND generation=? AND state='claimed'",
                (task, row["kind"], generation),
            )
            if changed.rowcount != 1:
                raise ValueError("Assignment changed during recovery")
        if row["kind"] == "python":
            for slot in (1, 2):
                marker = root / f"mini-{slot}.active"
                if (marker.resolve() == marker and marker.is_file()
                        and marker.stat().st_size <= 64 and marker.read_bytes().strip() == generation.encode()):
                    marker.unlink()
    return dict(id=task, generation=generation, state="review", station=station.notify(root, task))


def run_child(cmd, data=None):
    """Terminate the worker process tree if the queue controller disappears."""
    with t3.lifetime() as attach:
        with subprocess.Popen(cmd, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                              stdout=subprocess.PIPE) as proc:
            try:
                attach(proc)
                output, _ = proc.communicate(data)
            except BaseException:
                proc.kill()
                raise
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, cmd)
            return json.loads(output)


def validate_text(row, model):
    if not model or model.suffix.lower() != ".gguf" or not model.is_file():
        raise ValueError("Select a trusted GGUF model with --model")
    with model.open("rb") as stream:
        if stream.read(4) != b"GGUF":
            raise ValueError("Invalid GGUF model")
    prompt = row["goal"].encode()
    if not prompt.strip() or len(prompt) > 1536 or b"\0" in prompt:
        raise ValueError("Expected a nonempty prompt up to 1536 UTF-8 bytes")
    return prompt


def local_task(row, model):
    prompt = validate_text(row, model)
    generation = uuid.uuid4().hex
    folder = root / "local-jobs" / generation
    if folder.resolve() != folder:
        raise ValueError("Unexpected local results link")
    folder.mkdir(parents=True, exist_ok=False)
    artifact = folder / "result.json"
    kind, goal = assignments.claim(root, row["id"], generation)
    try:
        if kind != "text" or goal != row["goal"]:
            raise ValueError("Assignment changed")
        result = run_child([runner, "local", "--confirm", "--model", model], prompt)
        if result.get("runtime") != "windows-local" or not result.get("text"):
            raise ValueError("Missing local completion")
        result.update(id=row["id"], generation=generation)
        t3.publish(artifact, result)
    except BaseException:
        assignments.finish(root, row["id"], "review")
        raise
    result["artifact"] = str(artifact)
    result["assignment"] = assignments.finish(root, row["id"], "completed")
    return result


def free_slot():
    for slot in (1, 2):
        try:
            with idle_locks(f"mini-{slot}.lock"):
                return slot
        except (OSError, RuntimeError):
            continue
    raise RuntimeError("Both Navi Mini machines are busy. Try again when a job finishes.")


def dispatch(opts):
    if os.path.lexists(root / ".paused"):
        raise RuntimeError("Local work paused")
    row = assignments.recent(root, 1, opts.task)
    if row["state"] != "queued":
        raise ValueError("Task has already been claimed or closed")
    if row["kind"] == "text":
        if opts.slot or opts.graphics or opts.diagnostic:
            raise ValueError("Local text tasks cannot use Mini or T3 options")
        with idle_locks("local-claim.lock"):
            return local_task(row, opts.model)
    if opts.model:
        raise ValueError("Only text tasks accept a model")
    if row["kind"] in ("fixture", "shell"):
        if opts.slot:
            raise ValueError("Navi OS jobs cannot use Mini slots")
        return t3.run_fixture(opts, opts.task)
    if row["kind"] != "python" or opts.graphics or opts.diagnostic:
        raise ValueError("Only reviewed Python tasks can target Mini")
    cmd = [runner, "mini", "--confirm", "--slot", str(opts.slot or free_slot()), "--task", opts.task]
    return run_child(cmd)


def unattended(opts):
    """Run a job for an agent. Wait for a free machine, and record why it could not start."""
    end = time.monotonic() + 600
    while True:
        try:
            return dispatch(opts)
        except Exception as exc:
            if assignments.recent(root, 1, opts.task)["state"] != "queued":
                raise
            if "busy" in str(exc) and time.monotonic() < end:
                time.sleep(2)
                continue
            folder = root / "not-started"
            folder.mkdir(exist_ok=True)
            t3.publish(folder / f"{opts.task}.json", dict(error=str(exc)[:2000]))
            assignments.finish(root, opts.task, "cancelled")
            raise


def outcome(task):
    """What happened to one job, including its output. Used by linked agents."""
    row = assignments.recent(root, 1, task)
    result = {k: row[k] for k in ("id", "kind", "state", "created", "updated")}
    result["project_id"] = row["project"]
    if row["state"] == "queued":
        result["goal"] = row["goal"]
        return result
    reason = root / "not-started" / f"{row['id']}.json"
    if row["state"] == "cancelled" and reason.is_file():
        result["error"] = json.loads(reason.read_bytes())["error"]
        return result
    generation = row["generation"]
    if not generation or uuid.UUID(hex=generation).hex != generation:
        return result
    for folder in ("browser-results", "mini-jobs"):
        path = root / folder / generation / f"{row['id']}.json"
        if path.resolve() == path and path.is_file() and path.stat().st_size <= 1024**2:
            data = json.loads(path.read_bytes())
            result.update({k: data[k] for k in ("exit", "timed_out", "output", "elapsed_ms", "error") if k in data})
            break
    return result


def batch(opts, tasks):
    jobs = []
    for task in tasks:
        row = assignments.recent(root, 1, task)
        kind = row["kind"]
        if row["state"] != "queued" or kind not in ("fixture", "python", "text", "shell"):
            raise ValueError("Every selected task must be queued and supported")
        if kind == "text":
            validate_text(row, opts.model)
        jobs.append((task, kind))
    kinds = {kind for _, kind in jobs}
    if ((opts.slot and "python" not in kinds) or (opts.model and "text" not in kinds)
            or (opts.graphics and "fixture" not in kinds) or (opts.diagnostic and not kinds & {"fixture", "shell"})):
        raise ValueError("Runtime option does not match any selected task")
    receipts = []
    for task, kind in jobs:
        if os.path.lexists(root / ".paused"):
            break
        selected = argparse.Namespace(**vars(opts))
        selected.task = task
        selected.slot = (opts.slot or 1) if kind == "python" else None
        selected.model = opts.model if kind == "text" else None
        if kind != "fixture":
            selected.graphics = False
        if kind not in ("fixture", "shell"):
            selected.diagnostic = False
        result = dispatch(selected)
        assignment = result.get("assignment", {})
        state = assignment.get("state", "review")
        receipts.append(dict(id=task, kind=kind, state=state,
                             artifact=result.get("artifact"), station=station.notify(root, task)))
        if state != "completed":
            break
    return {"receipts": receipts, "remaining": len(jobs) - len(receipts)}


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument(
        "command",
        choices=[
            "queue",
            "result",
            "enqueue",
            "dispatch",
            "batch",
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
    parser.add_argument("--task", action="append", default=[])
    parser.add_argument("--recover-generation")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--kind", choices=["python", "fixture", "text", "shell"])
    parser.add_argument("--project-id")
    parser.add_argument("--count", type=int, default=25)
    parser.add_argument("--daily-limit", type=int, choices=range(21))
    parser.add_argument("--slot", type=int, choices=(1, 2))
    parser.add_argument("--graphics", action="store_true")
    parser.add_argument("--diagnostic", action="store_true")
    parser.add_argument("--unattended", action="store_true")
    opts = parser.parse_args()
    opts.accel = "whpx"
    opts.probe_balloon = False
    cmd = opts.command
    if not root.is_absolute() or root.resolve() != root:
        parser.error("Expected a local VM profile")
    root.mkdir(parents=True, exist_ok=True)
    if not 1 <= opts.count <= 200:
        parser.error("Count must be 1 to 200")
    tasks = opts.task
    if any(uuid.UUID(hex=task).hex != task for task in tasks):
        parser.error("Invalid assignment ID")
    if cmd == "batch":
        if not 1 <= len(tasks) <= 32 or len(set(tasks)) != len(tasks):
            parser.error("Supply 1..32 distinct reviewed task IDs")
    elif len(tasks) > 1:
        parser.error("Only batch accepts multiple tasks")
    opts.task = tasks[0] if tasks else None
    if opts.recover_generation is not None:
        if cmd != "queue" or not opts.task or not opts.confirm:
            parser.error("Recovery requires queue --task ID --recover-generation ID --confirm")
        if uuid.UUID(hex=opts.recover_generation).hex != opts.recover_generation:
            parser.error("Invalid recovery generation")
    if cmd in ("dispatch", "cancel", "sync", "result") and not opts.task:
        parser.error("Choose --task ID")
    if cmd in ("batch", "dispatch", "cancel") and not opts.confirm:
        parser.error("Review the task and pass --confirm")
    if cmd != "enqueue" and (opts.kind or opts.project_id):
        parser.error("Only enqueue accepts a project or kind")
    if cmd not in ("dispatch", "batch") and (opts.slot or opts.graphics or opts.diagnostic or opts.model):
        parser.error("Only dispatch and batch accept runtime options")
    if cmd != "budget" and opts.daily_limit is not None:
        parser.error("Use budget --daily-limit")
    if cmd == "queue":
        if opts.recover_generation:
            return recover(opts.task, opts.recover_generation)
        return assignments.recent(root, opts.count, opts.task)
    if cmd == "result":
        return outcome(opts.task)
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
                machine=t3.current(True),
                machine_note=t3.navi_machine.note(root),
                projects=t3.navi_machine.projects(root),
                history=t3.navi_machine.history(root),
                navi_os=t3.os_image.status(root),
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
        code = "" if opts.kind == "fixture" else read_input(1536 if opts.kind == "text" else 65536)
        if opts.kind == "text" and "\0" in code:
            parser.error("Unexpected NUL in prompt")
        return assignments.enqueue(root, opts.kind, code, opts.project_id)
    if cmd == "batch":
        return batch(opts, tasks)
    result=unattended(opts) if opts.unattended else dispatch(opts)
    result["station"]=station.notify(root,opts.task)
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
