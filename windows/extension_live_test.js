// Load the packaged extension in a disposable Chromium-family profile and exercise it
// against a disposable Station. Usage: node windows/extension_live_test.js Edge|Chrome|Brave
// The site grant is preset in a private copy because its permission dialog needs a person.
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),http=require('node:http'),
  os=require('node:os'),path=require('node:path'),{spawn,spawnSync}=require('node:child_process');
const pkg=path.resolve(process.env.NAVI_TEST_PACKAGE),name=process.argv[2]||'Edge';
const exe=path.join(...{
  Edge:[process.env['ProgramFiles(x86)'],'Microsoft/Edge/Application/msedge.exe'],
  Chrome:[process.env.ProgramFiles,'Google/Chrome/Application/chrome.exe'],
  Brave:[process.env.ProgramFiles,'BraveSoftware/Brave-Browser/Application/brave.exe']}[name]);
const ID='glbaonghkoakjanjkmmendlemffabkfm',sleep=ms=>new Promise(r=>setTimeout(r,ms));
const home=fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(),'navi-extension-')));
const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>!k.startsWith('NAVI_')));
Object.assign(env,{NAVI_WINDOWS_HOME:home,NAVI_APP_DIR:path.join(pkg,'app')});

function rpc(op,params={}){
  const out=spawnSync(path.join(pkg,'navid.exe'),['rpc',JSON.stringify({op,params})],{env,timeout:20000});
  const reply=JSON.parse(out.stdout.toString()||'{}');
  if(!reply.ok)throw new Error(op+': '+(reply.error||out.stderr));
  return reply.result;
}
async function until(what,check,ms=20000){
  for(const end=Date.now()+ms;Date.now()<end;await sleep(200)){
    try{const value=await check();if(value)return value;}catch(error){what.last=error.message;}
  }
  throw new Error('Timed out: '+what.label+' '+(what.last||''));
}
const registration=action=>{
  const out=spawnSync('powershell.exe',['-NoProfile','-ExecutionPolicy','Bypass','-File',
    path.join(pkg,'browser-host.ps1'),'-Browser',name,'-Action',action]);
  assert.equal(out.status,0,out.stderr.toString());
  return out.stdout.toString();
};
class Devtools{
  static async open(url){
    const tools=new Devtools();tools.next=1;tools.waiting=new Map();
    tools.socket=new WebSocket(url);
    await new Promise((ok,bad)=>{tools.socket.onopen=ok;tools.socket.onerror=()=>bad(new Error('No DevTools'));});
    tools.socket.onmessage=event=>{
      const message=JSON.parse(event.data),wait=tools.waiting.get(message.id);
      if(!wait)return;
      tools.waiting.delete(message.id);
      message.error?wait.bad(new Error(message.error.message)):wait.ok(message.result);
    };
    return tools;
  }
  send(method,params={},sessionId){
    const id=this.next++;
    return new Promise((ok,bad)=>{
      this.waiting.set(id,{ok,bad});
      this.socket.send(JSON.stringify({id,method,params,sessionId}));
    });
  }
  async attach(match){
    const {targetInfos}=await this.send('Target.getTargets',{filter:[{}]});
    const target=targetInfos.find(match);
    return target&&(await this.send('Target.attachToTarget',{targetId:target.targetId,flatten:true})).sessionId;
  }
  async evaluate(session,expression){
    const out=await this.send('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true,userGesture:true},session);
    if(out.exceptionDetails)throw new Error(out.exceptionDetails.exception?.description||out.exceptionDetails.text);
    return out.result.value;
  }
}

(async()=>{
  assert.match(registration('Status'),/False/,'Native host already registered. Nothing was changed.');
  const page=http.createServer((_,res)=>res.setHeader('Content-Type','text/html').end(
    '<title>Navi check</title><button onclick="document.title=\'Clicked\'">Confirm choice</button>'));
  await new Promise(r=>page.listen(0,'127.0.0.1',r));
  const url=`http://127.0.0.1:${page.address().port}/`;
  const extension=path.join(home,'extension');
  fs.cpSync(path.join(pkg,'app/chromium'),extension,{recursive:true});
  const file=path.join(extension,'manifest.json'),manifest=JSON.parse(fs.readFileSync(file));
  manifest.host_permissions=['http://127.0.0.1/*'];
  fs.writeFileSync(file,JSON.stringify(manifest));
  let daemon,browser,tools;
  try{
    registration('Register');
    daemon=spawn(path.join(pkg,'navid.exe'),['serve'],{env,stdio:'ignore',windowsHide:true});
    await until({label:'Station'},()=>rpc('ping').pid===daemon.pid);
    const profile=path.join(home,'browser');
    browser=spawn(exe,['--headless=new','--no-first-run','--no-default-browser-check','--disable-sync',
      '--remote-debugging-port=0','--enable-unsafe-extension-debugging','--user-data-dir='+profile,url],{env,stdio:'ignore'});
    const endpoint=await until({label:'browser'},()=>{
      const [port,route]=fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').trim().split('\n');
      return `ws://127.0.0.1:${port}${route}`;
    });
    tools=await Devtools.open(endpoint);
    // Unpacked extensions stay disabled until Developer mode is on. Load through
    // DevTools because current Chrome rejects the command-line switches.
    const {targetId}=await tools.send('Target.createTarget',{url:'chrome://extensions/'});
    const manager=await until({label:'extensions page'},()=>tools.attach(t=>t.targetId===targetId));
    await until({label:'Developer mode'},()=>tools.evaluate(manager,`(async()=>{
      await chrome.developerPrivate.updateProfileConfiguration({inDeveloperMode:true});
      return (await chrome.developerPrivate.getProfileConfiguration()).inDeveloperMode;})()`));
    assert.equal((await tools.send('Extensions.loadUnpacked',{path:extension})).id,ID);
    await tools.send('Target.closeTarget',{targetId});
    await until({label:'native connection'},()=>rpc('status').browser_connected);
    console.log(name,'extension loaded and reached Station through the registered native host');
    assert.equal(rpc('status').browser.attached??null,null);

    rpc('browser_popup');
    const popup=await until({label:'popup'},()=>tools.attach(t=>t.url===`chrome-extension://${ID}/popup.html`));
    const attach='document.getElementById("attach")';
    await until({label:'popup target'},()=>tools.evaluate(popup,`!${attach}.disabled`));
    assert.equal(await tools.evaluate(popup,attach+'.textContent'),'Attach 127.0.0.1');
    await tools.evaluate(popup,attach+'.click()');
    const shared=await until({label:'shared page'},()=>{
      const {browser}=rpc('status');
      return browser.attached&&browser.elements?.some(e=>e.name==='Confirm choice')&&browser;
    });
    assert.equal(shared.tabs.length,1);
    console.log('Popup attached the page and shared only that tab');

    const tab=await tools.attach(t=>t.type==='page'&&t.url===url);
    // Station sends clicks only through its assistant, so deliver this one from the extension worker.
    const worker=await tools.attach(t=>t.type==='service_worker'&&t.url.includes(ID));
    const button=shared.elements.find(e=>e.name==='Confirm choice');
    const click=message=>tools.evaluate(worker,
      `chrome.tabs.sendMessage(${shared.attached},${JSON.stringify({type:'click',expires:Date.now()+4000,...message})})`);
    assert.equal((await click({ref:button.ref,document:'stale:0'})).ok,false);
    assert.notEqual(await tools.evaluate(tab,'document.title'),'Clicked');
    const {document:current}=rpc('status').browser;
    assert.equal((await click({ref:button.ref,document:current})).ok,true);
    await until({label:'page click'},async()=>await tools.evaluate(tab,'document.title')==='Clicked');
    console.log('Page script refused a stale click and performed a current one');
    await tools.evaluate(tab,'location.reload()');
    await until({label:'revocation'},()=>(rpc('status').browser.attached??null)===null);
    console.log('Navigation ended page access');
  }finally{
    try{await tools?.send('Browser.close');}catch{}
    browser?.kill();
    if(daemon){try{rpc('station_exit',{confirm:true});}catch{}await sleep(700);daemon.kill();}
    registration('Remove');
    assert.match(registration('Status'),/False/);
    page.close();page.closeAllConnections();
    await sleep(1500);
    try{fs.rmSync(home,{recursive:true,force:true,maxRetries:8,retryDelay:400});}catch{}
  }
})().then(()=>process.exit(0),error=>{console.error(error);process.exit(1);});
