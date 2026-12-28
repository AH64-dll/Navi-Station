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
        def enqueue(code):
            return vm("enqueue","--kind","python","--project-id",pid,data=code)["id"]
        first=enqueue("print(20+22)")
        second=enqueue("print(7*9)")
        failed=enqueue("raise ValueError('review')")
        last=enqueue("print('pending')")
        prompt=vm("enqueue","--kind","text",data="Write a greeting")["id"]
        def batch(*ids,ok=True,extra=()):
            args=[arg for task in ids for arg in ("--task",task)]
            return vm("batch","--confirm",*args,*extra,ok=ok)
        vm("batch","--task",first,ok=False)
        batch(first,first,ok=False)
        batch(first,tid,ok=False)
        batch(first,prompt,ok=False)
        batch(*[f"{n:032x}" for n in range(33)],ok=False)
        vm("pause")
        batch(first,second,ok=False)
        vm("resume")
        assert vm("queue","--task",first)["state"]=="queued"
        result=batch(second,first,failed,last,extra=("--slot","2"))
        receipts=result["receipts"]
        assert [r["id"] for r in receipts]==[second,first,failed]
        assert [r["state"] for r in receipts]==["completed","completed","review"]
        assert [json.loads(Path(r["artifact"]).read_bytes())["output"].strip()
                for r in receipts[:2]]==["63","42"]
        assert all(r["station"]["task_id"]=="tsk-vm-"+r["id"] for r in receipts)
        assert result["remaining"]==1 and vm("queue","--task",last)["state"]=="queued"
        batch(last,first,ok=False)
        assert vm("queue","--task",last)["state"]=="queued"
        print("Batch preflight, ordering, review stop and replay refusal passed",flush=True)
        if os.getenv("NAVI_TEST_MODEL"):
            result=batch(prompt,extra=("--model",os.environ["NAVI_TEST_MODEL"]))
            receipt=result["receipts"][0]
            assert receipt["state"]=="completed"
            artifact=json.loads(Path(receipt["artifact"]).read_bytes())
            assert artifact["id"]==prompt and artifact["text"].strip()
            print("Queued local inference passed",flush=True)
        if "--t3" in sys.argv:
            shutil.copyfile(t3_browser.layer,root/t3_browser.layer.name)
            tid=vm("enqueue","--kind","fixture","--project-id",pid)["id"]
            mixed=batch(tid,last,extra=("--diagnostic",))
            assert [r["state"] for r in mixed["receipts"]]==["completed","completed"]
            first_result=mixed["receipts"][0]
            receipt=json.loads(Path(first_result["artifact"]).with_name("receipt.json").read_bytes())
            assert receipt["job"]["id"]==tid and first_result["id"]==tid
            assert first_result["station"]["task_id"]=="tsk-vm-"+tid
            assert vm("queue","--task",tid)["generation"]==receipt["generation"]
            vm("dispatch","--task",tid,"--confirm","--diagnostic",ok=False)
            print("T3 assignment, authenticated result and project acknowledgement passed")
    finally:
        try:rpc("station_exit",confirm=True);daemon.wait(8)
        finally:
            if daemon.poll() is None:daemon.kill();daemon.wait()
