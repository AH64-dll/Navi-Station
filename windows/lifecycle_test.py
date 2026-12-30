"""Exercise the shipped CLI against a disposable isolated T3 session."""

import os, sys, json, uuid, time, tempfile, subprocess, shutil
from pathlib import Path

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
sys.path.insert(0, str(pkg / "t3"))
import t3_browser as t3

cmd = [pkg / "navid.exe", "vm"]
with tempfile.TemporaryDirectory() as d:
    home = Path(d).resolve()
    env = dict(os.environ, NAVI_VM_ROOT=str(home))
    if not os.environ.get("NAVI_OS_BASE") and t3.layer.is_file():
        shutil.copyfile(t3.layer, home / t3.layer.name)

    def call(*args, ok=True):
        r = subprocess.run(cmd + list(args), env=env, capture_output=True, timeout=15)
        assert (r.returncode == 0) == ok, (args, r.stderr[:300])
        if ok:
            return json.loads(r.stdout)

    assert call("status")["state"] == "stopped"
    call("fixture", "--diagnostic", ok=False)
    call("pause")
    call("fixture", "--diagnostic", "--confirm", ok=False)
    call("resume")
    child = subprocess.Popen(
        [*cmd, "fixture", "--diagnostic", "--confirm"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        for _ in range(28):
            status = call("status")
            if status["state"] == "running":
                break
            if child.poll() is not None:
                raise RuntimeError(child.stderr.read())
            time.sleep(0.4)
        assert status["state"] == "running", status
        gen = status["generation"]
        call("stop", "--confirm", "--generation", uuid.uuid4().hex, ok=False)
        assert call("telemetry")["t3"]["generation"] == gen
        assert call("stop", "--confirm", "--generation", gen)["stop_requested"] == gen
        out, err = child.communicate(timeout=45)
        assert child.returncode and b"stop requested" in err, (out, err)
        assert call("status")["state"] == "stopped"
        assert not list(home.rglob("*.pem")) and not list(home.rglob("*.iso"))
        assert call("list") == []
        print(
            "Pause, confirmation, live telemetry, stale stop, cancellation and cleanup passed"
        )
    finally:
        if child.poll() is None:
            child.wait(260)
