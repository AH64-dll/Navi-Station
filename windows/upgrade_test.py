"""Upgrade and roll back a real package while keeping a migrated profile usable.

NAVI_TEST_OLD_PACKAGE optionally supplies an earlier build. Without it, the same
binaries are resealed under another version. Synthetic data is used unless a
verified staging directory is supplied, which is copied and never opened.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile

import installer
import migrate
from migration_edit_test import contents, package, private_copy, station, synthetic


def older(root):
    source = root / "older"
    shutil.copytree(package, source)
    if supplied := os.environ.get("NAVI_TEST_OLD_PACKAGE"):
        supplied = Path(supplied).resolve(strict=True)
        # Keep the installer and optional files current. Only Station and its UI change.
        shutil.copyfile(supplied / "navid.exe", source / "navid.exe")
        shutil.copyfile(supplied / "navid.exe", source / "NaviBrowserHost.exe")
        shutil.rmtree(source / "app")
        shutil.copytree(supplied / "app", source / "app")
        assert migrate.digest(source / "navid.exe") != migrate.digest(package / "navid.exe")
    installer.seal(source, "upgrade-test.old")
    return source


def refused(action):
    try:
        action()
    except ValueError:
        return
    raise AssertionError("Installation changed while Station was running")


def exercise(stage, root):
    home, database, task, project, before = private_copy(stage, root)
    app = installer.Installer(root / "Programs" / "Navi Station")
    runs = iter(range(100))

    def session():
        return station(home, root / f"run-{next(runs)}", app.checked(app.read()))

    def titles():
        return {json.loads(row)["id"]: json.loads(row)["title"] for row in contents(database)["tasks"]}

    expected = titles()

    def edit(title):
        """Edit through the active build and check that nothing else was lost."""
        with session() as rpc:
            graph = json.dumps(rpc("graph_get", project_id=project), ensure_ascii=False)
            assert expected[task] in graph, "Active build cannot read the last edit"
            rpc("task_set", id=task, title=title)
        expected[task] = title
        assert titles() == expected

    with app.locked():
        old = app.deploy(older(root))
        edit("Edited before upgrade")
        with session():
            refused(lambda: app.deploy(package))
            assert app.read()["active"] == old
        new = app.deploy(package)
        assert new != old and app.read()["previous"] == old
        edit("Edited after upgrade")
        with session():
            refused(app.rollback)
            assert app.read()["active"] == new
        assert app.rollback() == old
        edit("Edited after rollback")
        assert app.rollback() == new
        edit("Edited after second upgrade")
        saved = contents(database)
        assert app.uninstall() == []
        assert contents(database) == saved, "Uninstall changed the profile"
    assert before == {path: migrate.fingerprint(path) for path in before}, "Source changed"
    return len(expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path, nargs="?")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="Navi upgrade ") as tmp:
        root = Path(tmp).resolve()
        stage = args.stage.resolve(strict=True) if args.stage else synthetic(root)
        count = exercise(stage, root)
    kind = "an earlier build" if os.environ.get("NAVI_TEST_OLD_PACKAGE") else "a resealed build"
    print(f"Passed upgrade from {kind}, running-app refusal, rollback, re-upgrade and uninstall "
          f"with {count} tasks retained")
