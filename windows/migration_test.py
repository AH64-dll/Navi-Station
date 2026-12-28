"""Offline WAL migration regression using only synthetic data and the real Windows daemon."""
import json
import os
from pathlib import Path, PurePosixPath
import sqlite3
import tempfile
import migrate

package = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp).resolve()
    home = root / "mock"
    migrate.station(package, home)
    source = home / "data/station.sqlite3"
    prefix = PurePosixPath("/home/demo")
    folder = root / "Windows workspace"
    folder.mkdir()
    output = root / "New station"
    db = sqlite3.connect(source)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("INSERT INTO projects(id,name,path,created) VALUES('test','Example',?,1)",
                   (str(prefix / folder.name),))
        db.execute("INSERT INTO tasks(id,project_id,title,created,updated) VALUES('t','test','Example task',1,1)")
        db.execute("UPDATE settings SET value=?", (json.dumps(dict(microphone=True, profiles=[],
                   shortcuts=dict(focus="F7", fullscreen="unsafe"), assistant=dict(token="sentinel"))),))
        db.commit()
        assert Path(str(source) + "-wal").stat().st_size > 32
        report = migrate.stage(source, output, prefix, root, package)
        assert report["counts"]["tasks"] == 1 and report["station_verified"]
        try:
            migrate.stage(source, output, prefix, root, package)
            raise AssertionError("Existing profile accepted")
        except FileExistsError:
            pass
    finally:
        db.close()
    copy = sqlite3.connect(output / "Windows/data/station.sqlite3")
    try:
        value = copy.execute("SELECT value FROM settings").fetchone()[0]
        settings = json.loads(value)
        assert settings["profiles"] and not settings["microphone"] and not settings["speak"]
        assert settings["shortcuts"] == {"focus": "F7", "fullscreen": "F11"}
        assert "sentinel" not in value
        assert copy.execute("SELECT path FROM projects").fetchone()[0] == str(folder)
    finally:
        copy.close()
    for bad in ["../escape", "bad:ads", "aux", "back\\slash", "trailing.", "/other/path"]:
        try:
            migrate.mapped(str(prefix / bad), prefix, root)
            raise AssertionError("Unsafe path accepted")
        except ValueError:
            pass
    print("Passed pending WAL, restore, RPC reload, safe defaults, path checks and overwrite refusal")
