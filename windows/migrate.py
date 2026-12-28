"""Stage a stopped Fedora Station database as a new, private Windows profile."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing

TABLES = ("projects", "aspects", "tasks", "plans", "signals", "checkpoints", "progress_days")


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprint(source):
    check(not Path(str(source) + "-journal").exists(), "Unexpected rollback journal")
    return {suffix: digest(Path(str(source) + suffix)) for suffix in ("", "-wal")
            if not suffix or Path(str(source) + suffix).exists()}


def verify(db):
    db.execute("PRAGMA trusted_schema=OFF")
    check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "Database integrity failed")
    check(not db.execute("PRAGMA foreign_key_check").fetchone(), "Broken relationships")


def snapshot(source, output):
    # Opening a live WAL database can modify shared memory even for a reader.
    before = fingerprint(source)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        copy = Path(tmp) / "copy"
        for suffix, expected in before.items():
            shutil.copyfile(str(source) + suffix, str(copy) + suffix)
            check(digest(Path(str(copy) + suffix)) == expected, "Source changed during copy")
        check(before == fingerprint(source), "Stop Fedora Station before copying")
        with closing(sqlite3.connect(copy)) as db, closing(sqlite3.connect(output)) as backup:
            verify(db)
            db.backup(backup)
            backup.execute("PRAGMA journal_mode=DELETE")
            verify(backup)
    return before


def station(package, profile):
    with tempfile.TemporaryDirectory(dir=profile.parent) as runtime:
        return probe(package, profile, Path(runtime))


def probe(package, profile, runtime):
    env = dict(os.environ, NAVI_WINDOWS_HOME=str(profile), NAVI_APP_DIR=str(package / "app"),
               NAVI_VM_ROOT=str(profile / "vm"))
    env.pop("NAVI_DATA_DIR", None)
    env["NAVI_RUNTIME_DIR"] = str(runtime)
    exe = package / "navid.exe"

    def rpc(op):
        raw = subprocess.check_output([exe, "rpc", json.dumps(dict(op=op, params={"confirm": True}))],
                                      env=env, timeout=15, stderr=subprocess.DEVNULL)
        response = json.loads(raw)
        check(response["ok"], "Station RPC failed")
        return response["result"]

    proc = subprocess.Popen([exe, "serve"], env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(150):
            check(proc.poll() is None, "Station stopped unexpectedly")
            if (runtime / "station.sock").is_file():
                break
            time.sleep(.1)
        else:
            raise TimeoutError("Station startup timed out")
        projects = rpc("projects")["projects"]
        rpc("station_exit")
        check(proc.wait(15) == 0, "Station shutdown failed")
        return projects
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def mapped(path, prefix, root):
    original = PurePosixPath(path)
    check(original.is_absolute() and prefix.is_absolute(), "Absolute Linux paths required")
    parts = original.relative_to(prefix).parts
    dest = root
    for part in parts:
        check(part != ".." and not re.search(r'[\\:*?"<>|\x00-\x1f]', part)
              and not part.endswith((" ", ".")) and not Path(part).is_reserved(), "Unsafe path")
        dest /= part
        check(not (dest.stat(follow_symlinks=False).st_file_attributes & 1024), "Reparse point")
    check(dest.resolve(strict=True).is_relative_to(root) and dest.is_dir(), "Invalid project path")
    return str(dest)


def transfer(src, db, prefix, root):
    db.execute("PRAGMA foreign_keys=ON")
    counts = {}
    paths = set()
    with db:
        for table in TABLES:
            cols = [row[1] for row in db.execute(f"PRAGMA table_info({table})")]
            check(cols and not db.execute(f"SELECT 1 FROM {table}").fetchone(), "Expected empty profile")
            fields = ",".join(cols)
            rows = src.execute(f"SELECT {fields} FROM {table}")
            count = 0
            for values in rows:
                row = dict(zip(cols, values))
                if table == "projects":
                    path = mapped(row["path"], prefix, root)
                    check(path.casefold() not in paths, "Project paths collide on Windows")
                    paths.add(path.casefold())
                    row.update(path=path, git_root=None, git_head=None, git_dirty=0, path_state="ok")
                db.execute(f"INSERT INTO {table} ({fields}) VALUES ({','.join('?' for _ in cols)})",
                           tuple(row.values()))
                count += 1
            counts[table] = count
        def settings(conn):
            row = conn.execute("SELECT value FROM settings WHERE id=1").fetchone()
            return json.loads(row[0]) if row else {}
        old, current = settings(src), settings(db)
        check("profiles" in current, "Missing Windows defaults")
        for action in ("focus", "fullscreen"):
            key = old.get("shortcuts", {}).get(action)
            if isinstance(key, str) and re.fullmatch(r"F(?:[1-9]|1[0-2])", key):
                current["shortcuts"][action] = key
        current.update(microphone=False, speak=False, active_session=None)
        db.execute("UPDATE settings SET value=? WHERE id=1", (json.dumps(current),))
        verify(db)
    return counts


def stage(source, destination, prefix, root, package):
    root = root.resolve(strict=True)
    check(root.is_dir(), "Missing Windows path")
    destination.mkdir(parents=True, exist_ok=False)
    backup = destination / "fedora-backup.sqlite3"
    before = snapshot(source, backup)
    home = destination / "Windows"
    check(not station(package, home), "Expected new Station profile")
    target = home / "data/station.sqlite3"
    with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(target)) as db:
            counts = transfer(src, db, prefix, root)
        # Restore the original backup to an independent scratch file and compare all tables.
        with tempfile.TemporaryDirectory(dir=destination) as tmp:
            with closing(sqlite3.connect(Path(tmp) / "restore")) as restored:
                src.backup(restored)
                verify(restored)
                check(list(src.iterdump()) == list(restored.iterdump()), "Restore mismatch")
    loaded = station(package, home)
    with closing(sqlite3.connect(target)) as db:
        verify(db)
        for table, count in counts.items():
            check(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == count, table)
        ids = {r[0] for r in db.execute("SELECT id FROM projects WHERE archived=0")}
        check(ids <= {r["id"] for r in loaded}, "Station did not return imported projects")
        for table in ("sessions", "assistant_sessions", "messages"):
            check(not db.execute(f"SELECT 1 FROM {table}").fetchone(), "Unexpected session data")
    check(before == fingerprint(source), "Source changed during migration")
    report = dict(counts=counts, restored=True, station_verified=True, source_unchanged=True,
                  backup_sha256=digest(backup))
    (destination / "verified.json").write_text(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("linux_prefix", type=PurePosixPath)
    parser.add_argument("windows_root", type=Path)
    args = parser.parse_args()
    print(json.dumps(stage(args.source.resolve(strict=True), args.destination.resolve(),
                           args.linux_prefix, args.windows_root, Path(__file__).resolve().parent)))
