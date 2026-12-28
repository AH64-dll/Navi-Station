"""Edit, reopen and restore a migrated project through the real Windows daemon.

Uses synthetic data unless a verified staging directory is supplied. A supplied
directory is copied first and is never opened by Station or SQLite.
"""
import argparse
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import subprocess
import tempfile
import time

import migrate

package = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
GIT_FIELDS = {"git_root", "git_head", "git_dirty", "path_state"}


@contextmanager
def station(home, runtime, base=package):
    exe = base / "navid.exe"
    env = {k: v for k, v in os.environ.items() if not k.startswith("NAVI_")}
    env.update(NAVI_WINDOWS_HOME=str(home), NAVI_APP_DIR=str(base / "app"),
               NAVI_VM_ROOT=str(home / "vm"), NAVI_RUNTIME_DIR=str(runtime))

    def rpc(op, **params):
        out = subprocess.run([exe, "rpc", json.dumps(dict(op=op, params=params))],
                             env=env, capture_output=True, timeout=15)
        reply = json.loads(out.stdout or b"{}")
        if out.returncode or not reply.get("ok"):
            raise ValueError(f"{op} was refused")
        return reply["result"]

    runtime.mkdir()
    proc = subprocess.Popen([exe, "serve"], env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            assert proc.poll() is None, "Station stopped unexpectedly"
            if (runtime / "station.sock").is_file():
                break
            time.sleep(.1)
        else:
            raise TimeoutError("Station startup timed out")
        yield rpc
        rpc("station_exit", confirm=True)
        assert proc.wait(15) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def contents(path):
    """Read every migrated table, leaving out Git state that Station refreshes itself."""
    with closing(sqlite3.connect(path)) as db:
        migrate.verify(db)
        db.row_factory = sqlite3.Row
        return {table: {json.dumps({k: row[k] for k in row.keys() if k not in GIT_FIELDS},
                                   sort_keys=True) for row in db.execute(f"SELECT * FROM {table}")}
                for table in migrate.TABLES}


def refused(call, **params):
    try:
        call("task_set", **params)
    except ValueError:
        return
    raise AssertionError("Invalid edit accepted")


def synthetic(root):
    migrate.station(package, root / "mock")
    source = root / "mock/data/station.sqlite3"
    (root / "Workspace café").mkdir()
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("INSERT INTO projects(id,name,path,created) VALUES('p','Example',"
                   "'/home/demo/Workspace café',1)")
        for number in range(3):
            db.execute("INSERT INTO tasks(id,project_id,title,created,updated) VALUES(?,'p',?,1,1)",
                       (f"t{number}", f"Task {number}"))
    output = root / "stage"
    migrate.stage(source, output, PurePosixPath("/home/demo"), root, package)
    return output


def private_copy(stage, root):
    """Copy a verified stage and return the copy with its original fingerprints."""
    report = json.loads((stage / "verified.json").read_text())
    backup, original = stage / "fedora-backup.sqlite3", stage / "Windows/data/station.sqlite3"
    assert migrate.digest(backup) == report["backup_sha256"], "Backup does not match its receipt"
    before = {path: migrate.fingerprint(path) for path in (backup, original)}

    home = root / "copy"
    database = home / "data/station.sqlite3"
    database.parent.mkdir(parents=True)
    for suffix in before[original]:
        shutil.copyfile(str(original) + suffix, str(database) + suffix)
    # Point the copy at empty folders so Station cannot touch the real project files.
    with closing(sqlite3.connect(database)) as db, db:
        for number, (project,) in enumerate(db.execute("SELECT id FROM projects").fetchall()):
            folder = root / f"project-{number}"
            folder.mkdir()
            db.execute("UPDATE projects SET path=? WHERE id=?", (str(folder), project))
        task, project = db.execute("SELECT id,project_id FROM tasks WHERE state<>'dropped' "
                                   "ORDER BY id LIMIT 1").fetchone()
    assert {name: len(rows) for name, rows in contents(database).items()} == report["counts"]
    return home, database, task, project, before


def exercise(stage, root):
    home, database, task, project, before = private_copy(stage, root)
    baseline = contents(database)
    saved = root / "before-edit.sqlite3"
    with closing(sqlite3.connect(database)) as src, closing(sqlite3.connect(saved)) as dst:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")

    title = "Edited on Windows café 東京"
    with station(home, root / "run-1") as rpc:
        rpc("task_set", id=task, title=title, state="blocked")
        added = rpc("task_add", project_id=project, title="Added on Windows")
        refused(rpc, id=task, state="invented")
        refused(rpc, id="missing", title="Nothing")
    new_id = added.get("id") or added["task"]["id"]

    edited = contents(database)
    old_tasks = {json.loads(row)["id"]: row for row in baseline["tasks"]}
    new_tasks = {json.loads(row)["id"]: row for row in edited["tasks"]}
    assert set(new_tasks) - set(old_tasks) == {new_id}
    assert {key for key in old_tasks if old_tasks[key] != new_tasks[key]} == {task}
    changed = json.loads(new_tasks[task])
    assert (changed["title"], changed["state"]) == (title, "blocked")
    for table in ("aspects", "plans", "checkpoints"):
        assert edited[table] == baseline[table], table
    assert baseline["signals"] <= edited["signals"]

    with station(home, root / "run-2") as rpc:
        graph = json.dumps(rpc("graph_get", project_id=project), ensure_ascii=False)
        assert title in graph and "Added on Windows" in graph
    assert contents(database)["tasks"] == edited["tasks"]

    for suffix in ("-wal", "-shm", ""):
        Path(str(database) + suffix).unlink(missing_ok=True)
    shutil.copyfile(saved, database)
    assert contents(database) == baseline, "Restored profile differs"
    first_day = int(time.time() // 86400)
    with station(home, root / "run-3") as rpc:
        graph = json.dumps(rpc("graph_get", project_id=project), ensure_ascii=False)
        assert title not in graph and "Added on Windows" not in graph
    # Reading a graph records today's percentage. Nothing else may change.
    final = contents(database)
    history = final.pop("progress_days")
    expected = dict(baseline)
    kept = expected.pop("progress_days")
    assert final == expected, "Opening the restored profile changed project data"
    today = {first_day, int(time.time() // 86400)}
    assert all(json.loads(row)["day"] in today for row in history ^ kept), "Progress history changed"
    assert before == {path: migrate.fingerprint(path) for path in before}, "Source changed"
    return {name: len(rows) for name, rows in baseline.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path, nargs="?")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        stage = args.stage.resolve(strict=True) if args.stage else synthetic(root)
        counts = exercise(stage, root)
    print("Passed live edit, invalid edit refusal, reopen, full restore and unchanged source:", counts)
