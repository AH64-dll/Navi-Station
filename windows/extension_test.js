// Run the packaged worker against a simulated browser API, with no live tabs.
const vm=require("node:vm"), fs=require("node:fs"), path=require("node:path");
const assert=require("node:assert/strict");
const pkg=process.env.NAVI_TEST_PACKAGE;
const read=name=>fs.readFileSync(path.join(pkg,"app/chromium",name),"utf8");
const manifest=JSON.parse(read("manifest.json"));
assert(!manifest.permissions.includes("tabs"));
const on=()=>({addListener(fn){this.fn=fn}});
const url="https://sample.invalid/story?q=hidden#section";
let tab={id:7,url,active:true,status:"complete",title:"Example"};
const sent=[],changes=[],clicks=[];
const link={onDisconnect:on(),onMessage:on(),postMessage(x){sent.push(x)},disconnect(){}};
const runtime={id:"demo",getURL:x=>"chrome-extension://demo/"+x,onMessage:on(),connectNative(n){assert.equal(n,"dev.navi.station");return link}};
const chrome={runtime,tabs:{onRemoved:on(),onUpdated:on(),
    async query(){throw Error("No listing of unattached tabs allowed")},
    async get(id){assert.equal(id,tab.id);return tab},
    async sendMessage(id,action){if(action.type==="observe")return {document:"fixture",elements:[]};clicks.push(id);return {ok:true}}},
    permissions:{async contains(){return true},async remove(x){changes.push(x.origins[0])}},
    scripting:{async executeScript(x){assert.equal(x.target.tabId,7)}}};
const context={chrome,URL,TextEncoder,performance,setTimeout,clearTimeout};
vm.runInNewContext(read("background.js"),context);
const popup={id:"demo",url:runtime.getURL("popup.html")};
const message=(type,sender=popup)=>runtime.onMessage.fn({type,tabId:7,url},sender);
const wait=async()=>{for(let i=0;i<70&&!sent.length;i++)await new Promise(r=>setTimeout(r,25));assert(sent.length);return sent.shift().params};
(async()=>{
    const first=await wait();
    assert.deepEqual(Array.from(first.snapshot.tabs),[]);
    await link.onMessage.fn({ok:true});
    assert.equal(await message("attach",{...popup,tab:{id:99}}),undefined);
    assert.equal((await message("attach")).attached,7);
    const linked=await wait();
    assert.equal(linked.snapshot.attached,7);
    assert.equal(linked.snapshot.tabs[0].url,"https://sample.invalid/story");
    assert(!JSON.stringify(linked).includes("hidden"));
    const action={type:"click",tab:7,document:"fixture",ref:"control"};
    await link.onMessage.fn({ok:true,result:{action,ticket:"item",expires:Date.now()+2000}});
    assert.equal((await wait()).result.ok,true);
    chrome.tabs.onUpdated.fn(7,{status:"loading"});
    assert.equal((await message("status")).attached,null);
    await link.onMessage.fn({ok:true,result:{action,ticket:"after",expires:Date.now()+2000}});
    assert.equal((await wait()).result.ok,false);
    assert.deepEqual(clicks,[7]);assert(changes.includes("https://sample.invalid/*"));
    await message("attach");
    link.onDisconnect.fn();
    assert.equal((await message("status")).attached,null);
    console.log("Passed explicit attach, sanitized URL, click, navigation revocation and disconnect checks");
    process.exit(0);
})().catch(e=>{console.error(e);process.exit(1)});
