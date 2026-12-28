import os,json,tempfile,subprocess,time
from pathlib import Path
pkg=Path(os.environ["NAVI_TEST_PACKAGE"]).resolve()
with tempfile.TemporaryDirectory(prefix="navi-test-") as tmp:
    home=Path(tmp).resolve()
    env=dict(os.environ,LOCALAPPDATA=str(home))
    def vm(*args,data='',ok=True):
        p=subprocess.run([pkg/'navid.exe','vm',*args],input=data.encode(),capture_output=True,env=env,cwd=pkg,timeout=85)
        assert (p.returncode==0)==ok,(p.returncode,p.stderr[:320])
        if ok:return json.loads(p.stdout)
    assert vm("settings")["dynamic"]
    choice=dict(dynamic=True,max_cpus=7,max_gib=14,gpu="AMD")
    assert vm("settings","--resources","-",data=json.dumps(choice))==choice
    assert vm("doctor")["settings"]==choice
    vm("settings","--resources","-",data=json.dumps(dict(choice,max_gib=2)),ok=False)
    assert vm("settings")==choice
    vm("start",ok=False)
    vm("mini",data="print(5)",ok=False)
    vm("pause")
    vm("mini","--confirm",data="print(5)",ok=False)
    vm("resume")
    print("Settings, rejection, no fallback, approval and pause tests passed")
    # Only old, single-file boot scratch from an interrupted Mini may be removed.
    scratch=home/"Navi/mini"
    old=time.time()-7200
    for name,files in dict(tmpstale=["boot"],tmpfresh=["boot"],tmpother=["boot","notes"],keep=["boot"]).items():
        (scratch/name).mkdir(parents=True)
        for file in files:(scratch/name/file).write_text("example")
        if name!="tmpfresh":os.utime(scratch/name,(old,old))
    for slot in [1,2]:
        receipt=vm("mini","--slot",str(slot),"--confirm",data="print(17*19)")
        result=json.loads(Path(receipt["artifact"]).read_text())
        assert result["output"].strip()=="323" and result["exit"]==0 and slot==receipt['slot']
        print("Mini",slot,result["kernel"],result["elapsed_ms"])
    assert {p.name for p in scratch.iterdir() if p.is_dir()}=={"tmpfresh","tmpother","keep"}
    print("Stale Mini scratch cleanup passed")
