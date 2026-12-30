from pathlib import Path
import tempfile,os,subprocess
pkg=Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
home=Path(tempfile.mkdtemp(prefix="navi-host-test-")).resolve()
home.mkdir(exist_ok=True)
(home/"local").mkdir()
env=dict(os.environ,NAVI_HOST_TEST="1",LOCALAPPDATA=str(home/"local"),NAVI_VM_ROOT=str(home/"vm"),NAVI_WINDOWS_HOME=str(home),NAVI_APP_DIR=str(pkg/"app"),NAVI_RUNTIME_DIR=str(home/"runtime"),NAVI_DATA_DIR=str(home/"data"))
import json,re
# An agent's request waits in the Jobs list until someone reads it and chooses Run.
job=re.search(r"[0-9a-f]{32}",subprocess.run([pkg/"navid.exe","vm","enqueue","--kind","python"],input=b"print('ran after approval')",env=env,check=True,capture_output=True).stdout.decode()).group()
env["NAVI_TEST_JOB"]=job
(home/"Demo").mkdir()
p=subprocess.Popen([pkg/"navid.exe","serve"],cwd=pkg,env=env,creationflags=subprocess.CREATE_NO_WINDOW)
def vm(*args):
    return json.loads(subprocess.check_output([pkg/"navid.exe","vm",*args],env=env))
try:
    import threading,time
    for _ in range(80):
        if (home/"runtime"/"station.sock").exists(): break
        time.sleep(.1)
    added=json.loads(subprocess.check_output([pkg/"navid.exe","rpc",json.dumps({"op":"project_add","params":{"name":'Demo & "Co"',"path":str(home/"Demo")}})],env=env))
    project=env["NAVI_TEST_PROJECT"]=added["result"]["project"]["id"]
    # An agent asks while Navi is open. It must raise a notice and wait for an answer.
    def ask():
        time.sleep(6)
        vm("os","decide","--confirm","--project-id",project,"--state","asked","--name","Demo")
    threading.Thread(target=ask,daemon=True).start()
    r=subprocess.run([pkg/"Navi.exe"],env=env,cwd=pkg,timeout=90)
    print("host",r.returncode)
    for name in ["check.json"]+([] if not r.returncode else ["host-error.log"]):
        if (home/name).exists(): print((home/name).read_text()[:450])
    assert r.returncode==0
    stored=json.loads(subprocess.check_output([pkg/"navid.exe","vm","settings"],env=env))
    assert stored==dict(dynamic=False,max_gib=4,max_cpus=7,gpu="AMD"),stored
    print("WebView2 settings confirmed by CLI",stored)
    ran=json.loads(subprocess.check_output([pkg/"navid.exe","vm","result","--task",job],env=env))
    assert ran["state"]=="completed" and "ran after approval" in ran["output"],ran
    print("Job was read, approved and run from the Jobs list")
    assert json.loads((home/"allowed.json").read_text())[project]["state"]=="allowed" and vm("os","projects")[project]["state"]=="declined"
    assert vm("os-settings")["settings"]["security"]["network_policy"]=="internet"
    print("Project was allowed and refused again from the Navi OS list")
    reply=json.loads(subprocess.check_output([pkg/"navid.exe","rpc",json.dumps({"op":"status","params":{"sections":["settings"]}})],env=env,timeout=8))
    links={p["id"]:p.get("link") for p in reply["result"]["settings"]["profiles"]}
    assert links["codex"] is True and links["claude"] is False and links["opencode"] is True,links
    print("WebView2 project link toggles confirmed by Station RPC")
    subprocess.run([pkg/"navid.exe","rpc",json.dumps({"op":"station_exit","params":{"confirm":True}})],env=env,timeout=8,check=True)
    assert p.wait(timeout=8)==0
finally:
    if p.poll() is None: subprocess.run(["taskkill.exe","/PID",str(p.pid),"/T","/F"],capture_output=True)
    p.wait(timeout=5)
