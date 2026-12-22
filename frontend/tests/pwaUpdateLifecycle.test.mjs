import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
const raw = readFileSync(new URL('../src/utils/serviceWorker.js', import.meta.url), 'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));
function setup({fail=false}={}) {
  let checks=0, attempts=0, receipts=0;
  const sw = new EventTarget(), window = new EventTarget(), document = new EventTarget();
  const navigator = {serviceWorker:sw, onLine:true};
  const registration = {active:{postMessage(msg){ if(msg.type==="FLUSH_PUSH_RECEIPTS") receipts++; }},
    update:async()=>{checks++;}};
  sw.register=async(path,options)=>{
    attempts++;
    assert.equal(path,"/sw.js");assert.equal(options.updateViaCache,"none");
    if (fail && attempts===1) throw Error("offline");
    return registration;
  };
  const ctx={navigator,document,window,__APP_BUILD__:"old",CustomEvent,console:{error(){} }};
  const api=runInNewContext(raw.replace(/\bexport /g,"")+
    "\n;({registerServiceWorker,onReleasePublished,onCacheRefreshPublished,isPortalUpdateActive,setPortalUpdateActivity})",ctx);
  api.registerServiceWorker();
  return {...api,window,document,registration,navigator,get checks(){return checks;},
    get attempts(){return attempts;},get receipts(){return receipts;}};
}
test("initial check and valid release only, no polling",async()=>{
  const t=setup();await flush();assert.equal(t.checks,1);
  t.onReleasePublished("old");t.onReleasePublished("x?");t.onReleasePublished(null);
  await flush();assert.equal(t.checks,1);
  t.onReleasePublished("next");await flush();assert.equal(t.checks,2);
});
test("manual same-build checks are deduplicated",async()=>{
  const t=setup();await flush();
  t.onCacheRefreshPublished("20261111000000");t.onCacheRefreshPublished("20261111000000");
  t.onCacheRefreshPublished("123");await flush();assert.equal(t.checks,2);
});
test("no lost release when an earlier check is still pending",async()=>{
  const t=setup();await flush();let finish, count=0;
  t.registration.update=()=>new Promise(resolve=>{finish=resolve;count++;});
  t.onReleasePublished("1");t.onReleasePublished("2");t.onReleasePublished("3");
  assert.equal(count,1);finish();await flush();assert.equal(count,2);finish();
});
test("registration retries on reconnect and flushes push receipts",async()=>{
  const t=setup({fail:true});await flush();assert.equal(t.checks,0);
  t.window.dispatchEvent(new Event("online"));await flush();assert.equal(t.attempts,2);assert.equal(t.receipts,1);
  t.window.dispatchEvent(new Event("online"));await flush();assert.equal(t.receipts,2);
});
test("focus, visibility, back-forward cache and network recovery",async()=>{
  const t=setup();await flush();t.window.dispatchEvent(new Event("focus"));await flush();
  t.document.visibilityState="visible";t.document.dispatchEvent(new Event("visibilitychange"));await flush();
  t.window.dispatchEvent(Object.assign(new Event("pageshow"),{persisted:true}));await flush();
  assert.equal(t.checks,4);
  t.navigator.onLine=false;t.window.dispatchEvent(new Event("focus"));await flush();assert.equal(t.checks,4);
});
test("deployment activity remains independent of silent updates",()=>{
  const t=setup();t.setPortalUpdateActivity("server-deployment",true);assert.ok(t.isPortalUpdateActive());
  t.setPortalUpdateActivity("server-deployment",false);assert.equal(t.isPortalUpdateActive(),false);
});
function navigation(){
  const routes=[];
  const raw=readFileSync(new URL("../src/sw.js",import.meta.url),"utf8").replace(/^import .*;\s*$/gm,"");
  const ctx={self:{addEventListener(){}},AbortController,clearTimeout,setTimeout,
    registerRoute:r=>routes.push(r),precacheAndRoute:()=>routes.push("cache"),
    createHandlerBoundToURL:()=>()=>"cached",NetworkOnly:class{},
    NavigationRoute: class { constructor(f){this.run=f;} }};
  runInNewContext(raw,ctx);
  const handler=routes.find(r=>r.run);assert.ok(routes.indexOf(handler)<routes.indexOf("cache"));
  return fetch=>{ctx.fetch=fetch;return handler.run({});};
}
test("online navigations prefer live HTML to the cached shell, including root",async()=>{
  const run=navigation();
  const live=new Response("live",{headers:{"Content-Type":"text/html"}});
  assert.equal(await run(async(url,config)=>{assert.equal(url,"/index.html");assert.equal(config.cache,"no-store");return live;}),live);
});
test("offline, non-HTML or failed deployment uses the last installed shell",async()=>{
  const run=navigation();
  for(const f of [async()=>{throw Error("offline");},async()=>new Response("bad",{status:503}),async()=>new Response("json")])
    assert.equal(await run(f),"cached");
});
