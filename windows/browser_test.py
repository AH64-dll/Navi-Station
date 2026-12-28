"""Windows native messaging integration with a real disposable Station."""

import os, json, struct, subprocess, tempfile, time, base64, hashlib
from pathlib import Path

pkg = Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
exe = pkg / "navid.exe"
host = pkg / "NaviBrowserHost.exe"
key = json.loads((pkg / "app/chromium/manifest.json").read_bytes())["key"]
ext = "".join(
    chr(97 + int(c, 16)) for c in hashlib.sha256(base64.b64decode(key)).hexdigest()[:32]
)
origin = f"chrome-extension://{ext}/"
assert json.loads((pkg / "host-chromium.json").read_bytes())["allowed_origins"] == [
    origin
]


def frame(data):
    return struct.pack("<I", len(data)) + data


with tempfile.TemporaryDirectory() as td:
    env = dict(os.environ, NAVI_WINDOWS_HOME=td, NAVI_APP_DIR=str(pkg / "app"))
    for k in ("NAVI_RUNTIME_DIR", "NAVI_DATA_DIR"):
        env.pop(k, None)
    proc = subprocess.Popen(
        [exe, "serve"], env=env, creationflags=subprocess.CREATE_NO_WINDOW
    )

    def rpc(op):
        return json.loads(
            subprocess.check_output(
                [exe, "rpc", json.dumps(dict(op=op, params=dict(confirm=True)))],
                env=env,
                timeout=6,
                stderr=subprocess.DEVNULL,
            )
        )

    def invoke(args, body, ok):
        reply = subprocess.run(
            [host, *args], env=env, input=body, capture_output=True, timeout=10
        )
        assert (reply.returncode == 0) == ok, (reply.returncode, reply.stderr[:120])
        if ok:
            size = struct.unpack("<I", reply.stdout[:4])[0]
            assert size == len(reply.stdout) - 4
            assert json.loads(reply.stdout[4:])["ok"] is True

    try:
        for _ in range(70):
            if (Path(td) / "runtime/station.sock").exists():
                break
            time.sleep(0.1)
        assert rpc("ping")["ok"]
        snapshot = {
            "tabs": [
                {
                    "id": 17,
                    "title": "Navi integration fixture",
                    "url": "https://example.invalid/",
                    "active": True,
                }
            ],
            "attached": 17,
        }
        msg = frame(
            json.dumps(
                dict(op="browser_sync", params=dict(snapshot=snapshot, wait_ms=0))
            ).encode()
        )
        invoke([origin, "--parent-window=0"], msg, True)
        assert "Navi integration fixture" in json.dumps(rpc("status"))
        invoke([str(pkg / "host-firefox.json"), "station@navi.local"], msg, True)
        invoke(["chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/"], msg, False)
        invoke([origin], frame(b'{"op":"station_exit"}'), False)
        invoke([origin], struct.pack("<I", 262145), False)
        invoke([origin], b"\x01\x00", False)
        assert rpc("ping")["ok"]
        print(
            "Passed Chrome and Firefox framing, UI state, bad origin, forbidden action and length checks"
        )
    finally:
        try:
            rpc("station_exit")
            proc.wait(6)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
