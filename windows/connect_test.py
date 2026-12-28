"""Verify Navi Connect against an empty profile and local connections only."""
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

pkg=Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
with tempfile.TemporaryDirectory() as td:
    home=Path(td)
    env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","PATH","WINDIR") if k in os.environ}
    env.update(ANU_BOT_DATA_DIR=td,HOME=td,USERPROFILE=td,LOCALAPPDATA=td,APPDATA=td)
    args=[pkg/"navid.exe","connect","--no-open","--port","0"]
    state=home/"runtime.state"
    p=subprocess.Popen(args,env=env,cwd=home,creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            if state.exists():break
            if p.poll() is not None:raise RuntimeError("Connect exited before binding loopback")
            time.sleep(.1)
        conf=json.loads(state.read_bytes())
        port=conf["port"]
        def get(path):
            conn=http.client.HTTPConnection("127.0.0.1",port,timeout=8)
            try:
                conn.request("GET",path)
                r=conn.getresponse()
                assert r.status==200,(path,r.status)
                return r.read()
            finally:conn.close()
        html=get("/").decode()
        assert "<title>Navi Connect</title>" in html
        assets=re.findall(r'"/assets/[^"]+"',html)
        assert assets and all(len(get(a[1:-1]))>100 for a in assets)
        boot=json.loads(get("/api/bootstrap"))
        assert boot["active_port"]==port and boot["setup_complete"] is False
        assert boot["csrf_token"]==conf["csrf_token"]
        second=subprocess.run(args,env=env,cwd=home,timeout=8,capture_output=True)
        assert second.returncode==0 and str(port).encode() in second.stdout
        assert json.loads(state.read_bytes())==conf
        print("Connect passed loopback, embedded UI, assets, fresh setup, session token and single-instance checks")
    finally:
        if p.poll() is None:
            subprocess.run(["taskkill.exe","/PID",str(p.pid),"/T","/F"],capture_output=True,timeout=8)
            p.wait(timeout=5)
        # The companion owns the SQLite mappings. Wait for Windows to release
        # those handles after the wrapper exits before TemporaryDirectory cleanup.
        for attempt in range(60):
            try:
                with (home/"anu.db-shm").open("a+b") as db:
                    pass
                (home/"anu.db-shm").rename(home/"closed-shm")
                break
            except PermissionError:
                time.sleep(.1)
