from pathlib import Path
import tempfile,os,subprocess
pkg=Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
home=Path(tempfile.mkdtemp(prefix="navi-host-test-")).resolve()
home.mkdir(exist_ok=True)
env=dict(os.environ,NAVI_HOST_TEST="1",NAVI_VM_ROOT=str(home/"vm"),NAVI_WINDOWS_HOME=str(home),NAVI_APP_DIR=str(pkg/"app"),NAVI_RUNTIME_DIR=str(home/"runtime"),NAVI_DATA_DIR=str(home/"data"))
p=subprocess.Popen([pkg/"navid.exe","serve"],cwd=pkg,env=env,creationflags=subprocess.CREATE_NO_WINDOW)
try:
    r=subprocess.run([pkg/"Navi.exe"],env=env,cwd=pkg,timeout=38)
    print("host",r.returncode)
    for name in ["check.json"]+([] if not r.returncode else ["host-error.log"]):
        if (home/name).exists(): print((home/name).read_text()[:450])
    assert r.returncode==0
    import json
    stored=json.loads(subprocess.check_output([pkg/"navid.exe","vm","settings"],env=env))
    assert stored==dict(dynamic=False,max_gib=4,max_cpus=7,gpu="AMD"),stored
    print("WebView2 settings confirmed by CLI",stored)
    reply=json.loads(subprocess.check_output([pkg/"navid.exe","rpc",json.dumps({"op":"status","params":{"sections":["settings"]}})],env=env,timeout=8))
    links={p["id"]:p.get("link") for p in reply["result"]["settings"]["profiles"]}
    assert links["codex"] is True and links["claude"] is False and links["opencode"] is True,links
    print("WebView2 project link toggles confirmed by Station RPC")
    subprocess.run([pkg/"navid.exe","rpc",json.dumps({"op":"station_exit","params":{"confirm":True}})],env=env,timeout=8,check=True)
    assert p.wait(timeout=8)==0
finally:
    if p.poll() is None: subprocess.run(["taskkill.exe","/PID",str(p.pid),"/T","/F"],capture_output=True)
    p.wait(timeout=5)
