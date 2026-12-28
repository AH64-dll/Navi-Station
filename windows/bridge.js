(() => {
  if (location.origin !== "https://station.navi.invalid" || top !== self) return;
  const transport = window.chrome.webview;
  let session, offset = 0, serial = 0, chain = Promise.resolve();
  const waiting = new Map();
  function request(op, params) {
    const ticket = --serial;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { waiting.delete(ticket); reject(Error("Terminal request timed out")); }, 15000);
      waiting.set(ticket, reply => {
        clearTimeout(timer);
        reply.ok ? resolve(reply.result) : reject(Error(reply.error));
      });
      transport.postMessage({type:"rpc", ticket, request:{op,params}});
    });
  }
  transport.addEventListener("message", ({data}) => {
    if (data.type==="dictation") {
      window.dispatchEvent(new CustomEvent("navi-dictation",{detail:data}));
      return;
    }
    const {ticket,payload}=data;
    if (ticket < 0) {
      const fn = waiting.get(ticket); waiting.delete(ticket); fn?.(payload);
    } else window.navi?.reply(ticket,payload);
  });
  let generation = 0;
  async function stream(id, turn) {
    try {
      while (turn === generation) {
        const result = await request("session_poll_output",{id,since:offset});
        if (turn !== generation) return;
        offset = result.offset;
        if (result.data) window.navi.receive(result.data);
        if (!result.alive) { window.navi.terminalFailed(id,""); return; }
        await new Promise(resolve => setTimeout(resolve,result.data ? 20 : 100));
      }
    } catch(e) { if (turn === generation) window.navi.terminalFailed(id,e.message); }
  }
  function postMessage(raw) {
    const m = JSON.parse(raw);
    if (m.type === "attach") {
      generation++; session=m.id; offset=0;
      if (session) { window.navi.terminalReady(session); stream(session,generation); }
    } else if (["resize","input","binary"].includes(m.type)) {
      const id=session, turn=generation;
      if (!id) return;
      chain=chain.then(() => {
        if(turn!==generation)return;
        return m.type==="resize" ? request("session_resize",{id,cols:m.cols,rows:m.rows}) :
          request("session_raw_input",m.type==="binary"?{id,b64:m.data}:{id,data:m.data});
      }).catch(e => window.navi.notice(e.message));
    } else transport.postMessage(m);
  }
  window.naviHost = {platform:"windows"};
  window.webkit = {messageHandlers:{navi:{postMessage}}};
})();
document.addEventListener("DOMContentLoaded", () => {
  const panel = document.getElementById("settings-panel-general");
  const settings = document.getElementById("settings-dialog");
  const group = document.createElement("fieldset");
  group.className = "connections";
  group.innerHTML = `<legend>Virtual machine resources</legend>
    <p class="hint" id="vm-check" role="status">Checking host…</p>
    <label><input type="checkbox" id="vm-dynamic"> Dynamic balancing</label>
    <div class="connection-row">
      <label>RAM limit (GiB) <input type="number" id="vm-ram" min="0" max="264" step="1" style="width:6em"></label>
      <label>vCPUs <input type="number" id="vm-cpu" min="0" max="128" step="1" style="width:5em"></label>
    </div>
    <p class="hint">T3 browser RAM accepts 4–264 GiB. With balancing on, 0 uses available capacity. With balancing off, 0 fixes RAM at 8 GiB. Zero vCPUs uses all logical processors. Changes apply at the next boot.</p>
    <div class="connection-row">
      <label>Graphics preference <select id="vm-gpu"><option>Auto</option><option>NVIDIA</option><option>AMD</option></select></label>
      <button type="button" id="vm-save">Save VM settings</button>
    </div>
    <p class="hint">Applies to local inference and the T3 graphics test in the tray menu. T3 uses virtual OpenGL graphics. CUDA is unverified.</p>
    <p class="hint" id="vm-message" role="status"></p>
    <details id="vm-details"><summary>VM activity and queue</summary>
      <p id="vm-state" class="hint" role="status"></p>
      <div class="connection-row"><button type="button" id="vm-pause" disabled>Pause new jobs</button>
        <button type="button" id="vm-refresh">Refresh</button></div>
      <p class="hint">Pausing blocks new local, Mini and T3 jobs. Running work continues.</p>
      <ol id="vm-jobs"></ol>
    </details>`;
  panel.insertBefore(group,document.getElementById("connections"));
  const item = id => group.querySelector("#vm-"+id);
  const feedback = text => { item("message").textContent=text; };
  let paused=false;
  async function dashboard(){
    item("pause").disabled=item("refresh").disabled=true;
    try {
      const d=await rpc("windows_vm_dashboard");
      paused=d.paused;
      const vm=d.t3;
      item("state").textContent=[
        paused?"New jobs paused":"Accepting jobs","T3 "+vm.state,
        vm.cpus?vm.cpus+" vCPUs · "+(vm.memory_mib||vm.ceiling_mib)+" MiB":"",
        d.inbox.length+" recent inbox items",d.unresolved+" unresolved usage records"
      ].filter(Boolean).join(" · ");
      item("pause").textContent=paused?"Resume new jobs":"Pause new jobs";
      item("jobs").replaceChildren(...d.queue.map(job=>{
        const row=document.createElement("li");
        row.textContent=(job.kind==="python"?"Mini Python":"T3 browser")+" · "+job.state+" · "+job.id.slice(0,8);
        return row;
      }));
      item("pause").disabled=false;
    }catch(e){item("state").textContent=e.message;}
    finally{item("refresh").disabled=false;}
  }
  item("details").ontoggle=()=>{if(item("details").open)dashboard();};
  item("refresh").onclick=dashboard;
  item("pause").onclick=async()=>{
    item("pause").disabled=true;
    try{await rpc(paused?"windows_vm_resume":"windows_vm_pause");}
    catch(e){feedback(e.message);}
    await dashboard();
  };
  function apply(v) {
    item("dynamic").checked=v.dynamic;
    item("ram").value=v.max_gib;
    item("cpu").value=v.max_cpus;
    item("gpu").value=v.gpu;
  }
  async function refresh(){
    group.disabled=true;
    try {
      const d=await rpc("windows_vm_doctor");
      apply(d.settings);
      item("check").textContent=[d.cpus+" logical processors",(d.available_mib/1024).toFixed(1)+" GiB available",
        d.mini.ready?"Mini ready":"Mini unavailable",d.t3.browser_capacity?"T3 browser estimate "+d.t3.browser_capacity.cpus+" vCPUs, "+(d.t3.browser_capacity.ceiling_mib/1024)+" GiB":d.t3.browser_capacity_error||"T3 diagnostics only"].join(" · ");
      group.disabled=false;
    } catch(e){item("check").textContent=e.message;}
  }
  item("save").onclick=async()=>{
    group.disabled=true;
    try{
      const saved=await rpc("windows_vm_save",{dynamic:item("dynamic").checked,
        max_gib:item("ram").valueAsNumber,max_cpus:item("cpu").valueAsNumber,gpu:item("gpu").value});
      apply(saved);feedback("VM settings saved.");await refresh();
    }catch(e){feedback(e.message);}
    finally{group.disabled=false;}
  };
  new MutationObserver(()=>{if(settings.open)refresh();}).observe(settings,{attributes:true,attributeFilter:["open"]});
});
