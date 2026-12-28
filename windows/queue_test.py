"""Exercise queue routing, events and Station acknowledgements on fresh profiles."""
import json,os,subprocess,tempfile,time,sys,shutil
from pathlib import Path
pkg=Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
sys.path.insert(0,str(pkg/"t3"))
import t3_browser
exe=pkg/"navid.exe"
with tempfile.TemporaryDirectory() as tmp:
    home=Path(tmp).resolve()
    root=home/"vm"
    root.mkdir()
    env=dict(os.environ,NAVI_VM_ROOT=str(root),NAVI_WINDOWS_HOME=str(home),NAVI_APP_DIR=str(pkg/"app"))
    for k in ("NAVI_RUNTIME_DIR","NAVI_DATA_DIR"):env.pop(k,None)
    def vm(*args,data="",ok=True):
        p=subprocess.run([exe,"vm",*args],input=data.encode(),env=env,capture_output=True,timeout=300)
        assert (p.returncode==0)==ok,(args,p.stderr[:450])
        if ok:return json.loads(p.stdout)
    def rpc(op,**params):
        result=json.loads(subprocess.check_output([exe,"rpc",json.dumps(dict(op=op,params=params))],env=env,timeout=12))
        assert result["ok"],result.get("error")
        return result["result"]
    daemon=subprocess.Popen([exe,"serve"],env=env,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(80):
            if (home/"runtime/station.sock").exists():break
            time.sleep(.1)
        project=home/"sample"
        project.mkdir()
        pid=rpc("project_add",name="Sample",path=str(project))["project"]["id"]
        assert vm("budget","--daily-limit","0")["limit"]==0
        event=json.dumps(dict(id="review1",job="test",kind="approval",reason="offline check"))
        assert vm("event",data=event)["action"]=="human_review"
        assert vm("event",data=event)["action"]=="duplicate"
        assert len(vm("inbox"))==1
        tid=vm("enqueue","--kind","fixture")["id"]
        vm("dispatch","--task",tid,"--slot","1","--confirm",ok=False)
        assert vm("cancel","--task",tid,"--confirm")["state"]=="cancelled"
        tid=vm("enqueue","--kind","python","--project-id",pid,data="print(91+11)")["id"]
        vm("dispatch","--task",tid,"--confirm",ok=False)
        vm("pause")
        vm("dispatch","--task",tid,"--slot","1","--confirm",ok=False)
        vm("resume")
        result=vm("dispatch","--task",tid,"--slot","1","--confirm")
        assert json.loads(Path(result["artifact"]).read_bytes())["output"].strip()=="102"
        assert result["station"]["task_id"]=="tsk-vm-"+tid
        assert vm("sync","--task",tid)["task_id"]=="tsk-vm-"+tid
        assert not vm("sync-pending")["delivered"]
        vm("dispatch","--task",tid,"--slot","1","--confirm",ok=False)
        assert vm("queue","--task",tid)["goal"] is None
        print("Mini assignment, Station project sync, deduplication, budget and inbox passed",flush=True)
        if "--t3" in sys.argv:
            shutil.copyfile(t3_browser.layer,root/t3_browser.layer.name)
            tid=vm("enqueue","--kind","fixture","--project-id",pid)["id"]
            result=vm("dispatch","--task",tid,"--confirm","--diagnostic")
            assert result["job"]["id"]==tid and result["assignment"]["state"]=="completed"
            assert result["station"]["task_id"]=="tsk-vm-"+tid
            assert vm("queue","--task",tid)["generation"]==result["generation"]
            vm("dispatch","--task",tid,"--confirm","--diagnostic",ok=False)
            print("T3 assignment, authenticated result and project acknowledgement passed")
    finally:
        try:rpc("station_exit",confirm=True);daemon.wait(8)
        finally:
            if daemon.poll() is None:daemon.kill();daemon.wait()
