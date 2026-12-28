// Measure the packaged WebView2 interface: time until ready and time between drawn frames.
// Usage: node windows/interface_benchmark.js [report.json]. Uses a disposable profile.
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),net=require('node:net'),
  os=require('node:os'),path=require('node:path'),{spawn,spawnSync}=require('node:child_process');
const pkg=path.resolve(process.env.NAVI_TEST_PACKAGE),sleep=ms=>new Promise(r=>setTimeout(r,ms));
const home=fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(),'navi-interface-')));
const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>!k.startsWith('NAVI_')));
Object.assign(env,{NAVI_WINDOWS_HOME:home,NAVI_APP_DIR:path.join(pkg,'app'),NAVI_VM_ROOT:path.join(home,'vm')});
const rpc=(op,params={})=>JSON.parse(spawnSync(path.join(pkg,'navid.exe'),['rpc',JSON.stringify({op,params})],
  {env,timeout:15000}).stdout.toString()||'{}');
const spread=values=>{
  const v=[...values].sort((a,b)=>a-b),at=p=>+v[Math.min(v.length-1,Math.floor(v.length*p))].toFixed(1);
  return {median:at(.5),p95:at(.95),p99:at(.99),slowest:at(1),samples:v.length};
};
async function sample(port,launched){
  let page;
  for(const end=Date.now()+20000;!page&&Date.now()<end;await sleep(50))
    page=await fetch(`http://127.0.0.1:${port}/json`).then(r=>r.json())
      .then(l=>l.find(t=>t.type==='page'&&t.url.includes('station.navi.invalid'))).catch(()=>{});
  assert(page,'Interface did not open');
  const socket=new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((ok,bad)=>{socket.onopen=ok;socket.onerror=bad;});
  let id=0;const waiting=new Map();
  socket.onmessage=e=>{const m=JSON.parse(e.data);waiting.get(m.id)?.(m);};
  const evaluate=async expression=>{
    const reply=await new Promise(ok=>{waiting.set(++id,ok);socket.send(JSON.stringify({id,method:'Runtime.evaluate',
      params:{expression,awaitPromise:true,returnByValue:true}}));});
    assert(!reply.error&&!reply.result.exceptionDetails,JSON.stringify(reply).slice(0,300));
    return reply.result.result.value;
  };
  while(!await evaluate("!!window.naviScene&&!document.body.classList.contains('booting')&&!!snapshot")){
    assert(Date.now()-launched<25000,'Interface was not ready');await sleep(25);
  }
  const ready=Date.now()-launched;
  const result=await evaluate(`new Promise(done=>{const t=[];const f=now=>{t.push(now);
    t[t.length-1]-t[0]<4000?requestAnimationFrame(f):done({visible:document.visibilityState,
    size:innerWidth+'x'+innerHeight+'@'+devicePixelRatio,frames:t.slice(1).map((v,i)=>v-t[i])});};
    requestAnimationFrame(f);setTimeout(()=>done({visible:document.visibilityState,frames:[]}),6000);})`);
  socket.close();
  return {ready,...result};
}
(async()=>{
  const daemon=spawn(path.join(pkg,'navid.exe'),['serve'],{env,stdio:'ignore',windowsHide:true});
  const ready=[],frames=[];let shape;
  try{
    for(let i=0;i<50&&rpc('ping').result?.pid!==daemon.pid;i++)await sleep(100);
    for(let run=0;run<5;run++){
      const probe=net.createServer();await new Promise(r=>probe.listen(0,'127.0.0.1',r));
      const {port}=probe.address();await new Promise(r=>probe.close(r));
      // The reconnect check keeps the hidden test window open long enough to sample it.
      const launched=Date.now(),host=spawn(path.join(pkg,'Navi.exe'),{cwd:pkg,stdio:'ignore',env:{...env,
        NAVI_HOST_TEST:'1',NAVI_TEST_RECONNECT:'none',WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS:`--remote-debugging-port=${port}`}});
      const closed=new Promise(r=>host.on('exit',r));
      const got=await sample(port,launched);
      ready.push(got.ready);frames.push(...got.frames);shape=[got.visible,got.size];
      await Promise.race([closed,sleep(20000)]);host.kill();
    }
  }finally{
    rpc('station_exit',{confirm:true});await sleep(800);daemon.kill();
    try{fs.rmSync(home,{recursive:true,force:true,maxRetries:8,retryDelay:400});}catch{}
  }
  assert(frames.length,'The interface drew no frames: '+shape);
  const report={window:shape[1],visibility:shape[0],ready_ms:spread(ready),frame_ms:spread(frames),
    frames_over_33_ms_percent:+(frames.filter(f=>f>33.4).length/frames.length*100).toFixed(2)};
  if(process.argv[2])fs.writeFileSync(process.argv[2],JSON.stringify(report,null,2)+'\n');
  console.log(JSON.stringify(report));
})().catch(error=>{console.error(error);process.exit(1);});
