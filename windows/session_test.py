import os,sys,tempfile,subprocess,time,json,base64
from pathlib import Path
repo=Path(__file__).resolve().parents[1]
bin=repo/'target/debug/navid.exe'
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    tmp=Path(td).resolve()
    env=dict(os.environ,NAVI_APP_DIR=str(repo/'apps/navi'),NAVI_DATA_DIR=str(tmp/'data'),NAVI_RUNTIME_DIR=str(tmp/'runtime'))
    def rpc(op,**params):
        out=subprocess.run([bin,'rpc',json.dumps(dict(op=op,params=params))],env=env,capture_output=True,timeout=10)
        if out.returncode:raise RuntimeError(out.stderr.decode()[:250])
        reply=json.loads(out.stdout)
        if not reply.get('ok'):raise ValueError(str(reply)[:300])
        return reply.get('result',reply.get('data',reply))
    with open(tmp/'serve.log','w') as log:
        proc=subprocess.Popen([bin,'serve'],env=env,creationflags=subprocess.CREATE_NO_WINDOW)
        sid=None
        try:
            for i in range(40):
                if proc.poll() is not None:raise RuntimeError('daemon exited')
                try: print('ping',rpc('ping')['pid']);break
                except RuntimeError:time.sleep(.1)
            res=rpc('create',profile='terminal',cwd=str(tmp),allow_unregistered=True)
            print('create',str(res)[:220])
            sid=res['id']
            print(base64.b64decode(rpc('session_poll_output',id=sid,since=0)['data'])[-450:])
            rpc('session_resize',id=sid,cols=96,rows=26)
            rpc('session_raw_input',id=sid,data="Write-Output (617*11)\r")
            for _ in range(50):
                time.sleep(.12)
                b=base64.b64decode(rpc('session_poll_output',id=sid,since=0)['data'])
                if b'6787' in b:break
            print('terminal',b[-130:])
            assert b'6787' in b
        finally:
            if sid and proc.poll() is None:
                try:print('kill',str(rpc('session_kill',id=sid))[:100])
                except Exception as e:print(e)
            if proc.poll() is None:
                subprocess.run(['taskkill.exe','/PID',str(proc.pid),'/T','/F'],capture_output=True)
            proc.wait(timeout=5)



