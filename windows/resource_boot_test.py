from pathlib import Path
import json,os,shutil,subprocess,sys,tempfile
p=Path(os.environ['NAVI_TEST_PACKAGE'])
sys.path.insert(0,str(p/'t3'))
import t3_browser as test
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp).resolve()
 for name in ['acer-render-v2.qcow2','acer-bridge-v1.qcow2']:
  shutil.copyfile(test.layer.with_name(name),root/name)
 def vm(*args, data=None):
  out=subprocess.run([p/'navid.exe','vm',*args],env=dict(os.environ,NAVI_VM_ROOT=str(root)),input=data,capture_output=True,timeout=290)
  if out.returncode:raise RuntimeError(out.stderr[-600:])
  return json.loads(out.stdout)
 if 'fixed' in sys.argv:
  pref=dict(dynamic=False,max_cpus=3,max_gib=4,gpu='NVIDIA')
  assert vm('settings','--resources','-',data=json.dumps(pref).encode())==pref
 print(vm('doctor')['t3'],flush=True)
 options=['--probe-balloon'] if 'fixed' not in sys.argv else []
 res=vm('fixture','--confirm','--graphics',*options)
 assert not res['diagnostic'] and res['graphics_verified'] and res['job']['state']=='completed'
 assert res['dynamic']==('fixed' not in sys.argv)
 if 'fixed' in sys.argv:
  assert res['memory_mib']==4096 and res['cpus']==3 and res['preference']=='NVIDIA'
 else:
  assert res['cpus']==os.cpu_count() and res['memory_mib']>=4096
 print(res['memory_mib'],res['cpus'],res['changes'],res['sha256'])
 if os.getenv('NAVI_RECEIPT'):
  shutil.copyfile(Path(res['artifact']).with_name('receipt.json'),os.environ['NAVI_RECEIPT'])
