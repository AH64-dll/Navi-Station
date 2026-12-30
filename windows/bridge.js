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
  group.innerHTML = `<legend>Virtual machine</legend>
    <p class="hint" id="vm-check" role="status">Checking this PC…</p>
    <details id="vm-details"><summary>Jobs</summary>
      <p class="hint">One-off scripts that agents ask to run offline. Nothing here runs until you read it and choose Run. Projects you allow under Navi OS work there without asking.</p>
      <p id="vm-state" class="hint" role="status"></p>
      <div class="connection-row"><button type="button" id="vm-pause" disabled>Pause new jobs</button>
        <button type="button" id="vm-refresh">Refresh</button></div>
      <ol id="vm-jobs"></ol>
    </details>
    <details id="vm-limits"><summary>Memory, processor and graphics</summary>
      <label><input type="checkbox" id="vm-dynamic"> Adjust memory while running</label>
      <div class="connection-row">
        <label>Memory limit (GiB) <input type="number" id="vm-ram" min="0" max="264" step="1" style="width:6em"></label>
        <label>Processors <input type="number" id="vm-cpu" min="0" max="128" step="1" style="width:5em"></label>
      </div>
      <p class="hint">0 lets Navi choose. A memory limit is 4 GiB or more. Changes apply the next time a virtual machine starts.</p>
      <div class="connection-row">
        <label>Graphics <select id="vm-gpu"><option>Auto</option><option>NVIDIA</option><option>AMD</option><option>Intel</option></select></label>
        <button type="button" id="vm-save">Save VM settings</button>
      </div>
      <p class="hint">The graphics choice applies to local AI and the graphics test. Linux programs get accelerated OpenGL, not CUDA.</p>
    </details>
    <details id="navios-details"><summary>Navi OS</summary>
      <p id="navios-effective" class="hint" role="status">Loading…</p>
      <div class="connection-row">
        <button type="button" id="navios-start" disabled>Start</button>
        <button type="button" id="navios-show" disabled>Show window</button>
        <button type="button" id="navios-stop" disabled>Save and shut down</button>
      </div>
      <p><strong>Projects</strong></p>
      <p class="hint">Agents in an allowed project can run any command, install programs and use the internet in Navi OS without asking you. That includes any account you sign in to there. They cannot open files on this PC or reach your home network. Allowed projects share one machine and can see each other's files in it.</p>
      <ol id="navios-projects"></ol>
      <details id="navios-log"><summary>Recent commands</summary><ol id="navios-history"></ol></details>
      <p><strong>Settings</strong></p>
      <div class="connection-row">
        <label>Speed <select id="navios-power"><option value="efficiency">Quiet: a third of the processors</option><option value="balanced">Balanced: two thirds</option><option value="performance">Fastest: all of them</option></select></label>
        <label>Memory kept for Windows (MiB) <input type="number" id="navios-reserve" min="0" max="65536" step="256" style="width:7em"></label>
      </div>
      <p class="hint">0 keeps an eighth of this PC's memory for Windows, between 2 and 4 GiB.</p>
      <label><input type="checkbox" id="navios-internet"> Allow internet in Navi OS</label>
      <p class="hint">Allowing your first project turns this on. It applies right away. One-off jobs always stay offline.</p>
      <div class="connection-row">
        <label>Disk type <select id="navios-bus"><option value="auto">Automatic (recommended)</option><option value="virtio-scsi">VirtIO SCSI</option><option value="virtio-blk">VirtIO Block</option><option value="ide">IDE (compatibility)</option></select></label>
        <button type="button" id="navios-save">Save Navi OS settings</button>
      </div>
      <p class="hint" id="navios-message" role="status"></p>
    </details>
    <p class="hint" id="vm-message" role="status"></p>`;
  panel.insertBefore(group,document.getElementById("connections"));
  const item = id => group.querySelector("#vm-"+id);
  const feedback = text => { item("message").textContent=text; };
  const kinds = {shell:"Bash script in Navi OS",python:"Python script in Navi Mini",fixture:"Browser test in Navi OS",text:"Local AI prompt"};
  const states = {queued:"waiting for you",claimed:"running",completed:"finished",review:"did not succeed",cancelled:"declined"};
  let paused=false, timer=0;
  function element(tag,text,parent){
    const e=document.createElement(tag);
    if(text)e.textContent=text;
    parent?.append(e);
    return e;
  }
  const running = new Set();
  function jobRow(job){
    const row=element("li");
    row.dataset.job=job.id;
    const waits=job.state==="queued"&&!running.has(job.id);
    element("p",(kinds[job.kind]||job.kind)+" · "+(running.has(job.id)&&job.state==="queued"?"starting":states[job.state]||job.state)+" · "+new Date(job.created*1000).toLocaleString(),row);
    const buttons=element("div","",row);
    buttons.className="connection-row";
    const show=element("button",job.state==="queued"?"Read script":"Show output",buttons);
    show.type="button";
    const text=element("pre","",row);
    text.hidden=true;
    text.style.cssText="max-height:18em;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;user-select:text";
    let run;
    show.onclick=async()=>{
      if(!text.hidden){text.hidden=true;return;}
      show.disabled=true;
      try{
        const d=await rpc("windows_vm_result",{task:job.id});
        text.textContent=d.state==="queued"?d.goal:[d.exit===undefined?"":"Exit code "+d.exit+(d.timed_out?" (ran out of time)":""),d.error||d.output||"No output"].filter(Boolean).join("\n\n");
        text.hidden=false;
        // Only offer Run after the script has been shown.
        if(run)run.disabled=false;
      }catch(e){feedback(e.message);}
      finally{show.disabled=false;}
    };
    if(waits){
      run=element("button","Run",buttons);
      run.type="button";run.disabled=true;run.title="Read the script first";
      run.onclick=async()=>{
        run.disabled=decline.disabled=true;
        running.add(job.id);
        try{await rpc("windows_vm_dispatch",{task:job.id});feedback("Job started.");}
        catch(e){running.delete(job.id);feedback(e.message);}
        await dashboard();
      };
      const decline=element("button","Decline",buttons);
      decline.type="button";
      decline.onclick=async()=>{
        decline.disabled=true;
        try{await rpc("windows_vm_cancel",{task:job.id});}catch(e){feedback(e.message);}
        await dashboard();
      };
    }
    return row;
  }
  async function dashboard(){
    clearTimeout(timer);
    item("pause").disabled=item("refresh").disabled=true;
    try {
      const d=await rpc("windows_vm_dashboard");
      paused=d.paused;
      const vm=d.t3, waiting=d.queue.filter(j=>j.state==="queued").length;
      item("state").textContent=[
        paused?"New jobs paused":"Accepting jobs",
        waiting?waiting+" waiting for you":"",
        vm.state==="running"?"Virtual machine running":"",
        vm.cpus&&vm.state==="running"?vm.cpus+" processors, "+(vm.memory_mib||vm.ceiling_mib)+" MiB":""
      ].filter(Boolean).join(" · ");
      item("pause").textContent=paused?"Resume new jobs":"Pause new jobs";
      for(const job of d.queue)if(job.state!=="queued")running.delete(job.id);
      const key=d.queue.map(j=>j.id+j.state+running.has(j.id)).join();
      // Keep open scripts open while nothing changed.
      if(item("jobs").dataset.key!==key){
        item("jobs").replaceChildren(...d.queue.map(jobRow));
        item("jobs").dataset.key=key;
      }
      if(!d.queue.length&&!item("jobs").children.length)element("li","No jobs yet.",item("jobs"));
      item("pause").disabled=false;
      if((running.size||d.queue.some(j=>j.state==="claimed"))&&settings.open&&item("details").open)timer=setTimeout(dashboard,3000);
    }catch(e){item("state").textContent=e.message;}
    finally{item("refresh").disabled=false;}
  }
  item("details").ontoggle=()=>{if(item("details").open)dashboard();};
  item("refresh").onclick=dashboard;
  // The tray notices open the list that needs an answer.
  window.naviJobs=os=>{
    if(!settings.open)document.getElementById("settings-button").click();
    const part=os?navios("details"):item("details");
    part.open=true;
    part.scrollIntoView();
    os?refreshMachine():dashboard();
  };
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
    const parts=group.querySelectorAll("details");
    group.disabled=true;
    try {
      const d=await rpc("windows_vm_doctor");
      apply(d.settings);
      const os=d.navi_os||{};
      item("check").textContent=[d.cpus+" logical processors",(d.available_mib/1024).toFixed(1)+" GiB available",
        d.mini.ready?"Navi Mini ready":"Navi Mini unavailable",
        os.linked?(os.capacity?"Navi OS ready":os.capacity_error||"Navi OS linked"):os.error||"Navi OS not linked"].join(" · ");
      group.disabled=false;
      for(const part of parts)part.hidden=false;
    } catch(e){
      item("check").textContent=e.message;
      for(const part of parts)part.hidden=true;
    }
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
  const navios = id => group.querySelector("#navios-"+id);
  let osSettings = null;
  function applyOs(eff) {
    osSettings = eff.settings;
    const vm = osSettings.virtual_machine;
    navios("power").value = vm.power_policy;
    navios("bus").value = vm.storage_bus;
    navios("reserve").value = vm.host_reserve_mib;
    navios("internet").checked = osSettings.security.network_policy === "internet";
  }
  async function refreshOs() {
    try { applyOs(await rpc("windows_vm_os_settings")); }
    catch(e) { navios("effective").textContent = e.message; }
  }
  let osTimer = 0;
  const answers = {allowed:"works freely",asked:"wants to work freely. Waiting for you",declined:"asks you first"};
  async function change(button, op, params) {
    button.disabled = true;
    navios("message").textContent = "";
    try { await rpc(op, params); }
    catch(e) { navios("message").textContent = e.message; }
    // Allowing the first project also turns the internet setting on.
    if (op === "windows_vm_project") await refreshOs();
    await refreshMachine();
  }
  function projectRow(project, state) {
    const row = element("li");
    row.dataset.project = project.id;
    element("p", project.name + " · " + (answers[state] || "asks you first"), row);
    const buttons = element("div", "", row);
    buttons.className = "connection-row";
    const add = (text, next) => {
      const b = element("button", text, buttons);
      b.type = "button";
      b.onclick = () => change(b, "windows_vm_project", {project:project.id, name:project.name, state:next});
    };
    if (state !== "allowed") add("Allow", "allowed");
    if (state === "asked" || state === "allowed") add("Ask me first", "declined");
    return row;
  }
  async function refreshMachine() {
    clearTimeout(osTimer);
    try {
      const [d, station] = await Promise.all([rpc("windows_vm_dashboard"), rpc("status", {sections:["projects"]})]);
      const vm = d.machine, on = vm.state === "running", off = vm.state === "stopped";
      navios("effective").textContent = !d.navi_os.linked ? d.navi_os.error || "Navi OS is not linked. Open Navi Setup to add it." :
        off ? "Off. It starts by itself when an allowed agent needs it." + (d.machine_note ? " Last time: " + d.machine_note : "") :
        on && vm.ready ? "On · " + vm.cpus + " processors, " + ((vm.memory_mib || vm.ceiling_mib) / 1024).toFixed(1) + " GB · internet " + (vm.network ? "on" : "off") :
        on || vm.state !== "stopping" ? "Starting…" : "Saving and shutting down…";
      navios("start").disabled = !off || !d.navi_os.linked;
      navios("show").disabled = navios("stop").disabled = !on;
      const names = {}, known = station.projects || [];
      for (const p of known) names[p.id] = p.name;
      const key = JSON.stringify([known.map(p => [p.id, p.name]), d.projects]);
      if (navios("projects").dataset.key !== key) {
        const rank = p => ["asked","allowed"].indexOf(d.projects[p.id]?.state);
        const order = [...known].sort((a, b) => (rank(a) < 0 ? 2 : rank(a)) - (rank(b) < 0 ? 2 : rank(b)));
        navios("projects").replaceChildren(...order.map(p => projectRow(p, d.projects[p.id]?.state)));
        navios("projects").dataset.key = key;
        if (!known.length) element("li", "Add a project in Navi first.", navios("projects"));
      }
      navios("history").replaceChildren(...d.history.map(h => {
        const row = element("li");
        const result = h.elapsed_ms === undefined ? "started" : h.stopped ? "stopped" : "exit code " + h.exit;
        element("p", (names[h.project] || h.project) + " · " + result + " · " + new Date(h.at * 1000).toLocaleString(), row);
        element("pre", h.script, row).style.cssText = "max-height:9em;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;user-select:text";
        return row;
      }));
      if (!d.history.length) element("li", "Nothing has run yet.", navios("history"));
    } catch(e) { navios("effective").textContent = e.message; }
    if (settings.open && navios("details").open) osTimer = setTimeout(refreshMachine, 3000);
  }
  for (const [name, action] of [["start","start"],["show","show"],["stop","stop"]])
    navios(name).onclick = () => change(navios(name), "windows_vm_machine", {action});
  navios("details").ontoggle = () => { if (navios("details").open) { refreshOs(); refreshMachine(); } };
  navios("save").onclick = async () => {
    if (!osSettings) return;
    navios("save").disabled = true;
    try {
      const next = JSON.parse(JSON.stringify(osSettings));
      Object.assign(next.virtual_machine, {power_policy: navios("power").value, storage_bus: navios("bus").value, host_reserve_mib: navios("reserve").valueAsNumber});
      next.security.network_policy = navios("internet").checked ? "internet" : "isolated";
      applyOs((await rpc("windows_vm_os_settings_save", next)).effective);
      navios("message").textContent = "Navi OS settings saved.";
    } catch(e) { navios("message").textContent = e.message; }
    finally { navios("save").disabled = false; }
  };
  new MutationObserver(()=>{if(settings.open){refresh();if(item("details").open)dashboard();if(navios("details").open)refreshMachine();}}).observe(settings,{attributes:true,attributeFilter:["open"]});
});
