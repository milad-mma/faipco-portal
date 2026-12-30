import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { transformSync } from "esbuild";
import axios from "axios";
import * as cache from "../src/api/swrCache.js";
import * as pending from "../src/api/pendingReads.js";

const tick = () => new Promise(resolve => setImmediate(resolve));
function deferred() {
  let resolve, reject;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}
const { swr, swrAbortable, setCacheOwner, clearApiCache, peekCache } = cache;
for (const [label, change] of [
  ["A-B-A", () => { setCacheOwner("B"); setCacheOwner("A"); }],
  ["same account new session", clearApiCache],
  ["successful write", () => cache.invalidateAfterWrite("/leave-requests/1/approve")],
]) test(label + " suppresses late results and callbacks", async () => {
  setCacheOwner("A");
  clearApiCache();
  const gate = deferred(), seen = [], key = "leave:my";
  const old = swr(key, () => gate.promise, x => seen.push(x));
  await tick();
  change();
  await swr(key, () => "new", x => seen.push(x));
  gate.resolve("old");
  assert.equal(await old, undefined);
  assert.deepEqual(seen, ["new"]);
  assert.equal(peekCache(key), "new");
});

test("1000 concurrent reads across 10 keys and 1000 warm hits cost 10 fetches", async () => {
  clearApiCache();
  let calls = 0, hits = 0;
  const run = () => Promise.all(Array.from({ length: 1000 }, (_, i) =>
    swr(String(i % 10), () => ++calls, (_, hit) => { if (hit) hits++; }, { maxAgeMs: 600000 })));
  await run();
  setCacheOwner("A");
  cache.invalidateAfterWrite("/notices/9/read");
  await run();
  assert.equal(calls, 10);
  assert.equal(hits, 1000);
});

test("old errors are ignored while current errors propagate", async () => {
  const gate = deferred();
  const stale = swr("error", () => gate.promise, assert.fail);
  await tick();
  cache.invalidateCache("error");
  gate.reject(new Error("old"));
  assert.equal(await stale, undefined);
  await assert.rejects(swr("error", () => { throw Error("active"); }, assert.fail), /active/);
});

test("image subscribers detach independently and late blobs cannot repopulate cache", async () => {
  const gate = deferred(), first = new AbortController();
  let signal;
  const a = swrAbortable("photo", s => { signal = s; return gate.promise; }, assert.fail, {signal:first.signal});
  const b = swrAbortable("photo", assert.fail, assert.fail);
  await tick();
  first.abort();
  assert.equal(signal.aborted, false);
  setCacheOwner("B");
  assert.equal(signal.aborted, true);
  gate.resolve("old blob");
  assert.deepEqual(await Promise.all([a,b]), [undefined,undefined]);
  assert.equal(peekCache("photo"), undefined);
});

function compile(file, modules, globals) {
  const {code} = transformSync(readFileSync(new URL("../src/" + file, import.meta.url), "utf8"), {
    format:"cjs", loader:"jsx", jsx:"automatic", supported:{"dynamic-import":false},
    define:{"import.meta.env.VITE_API_BASE_URL":'"/api/v1"'}
  });
  const mod = {};
  new Function("module","require",...Object.keys(globals),code)(mod, name => modules[name], ...Object.values(globals));
  return mod.exports;
}

test("delayed image decode after owner change or cleanup never draws", () => {
  let draws = 0, image;
  const effects = [], canvas = {getContext:()=>({drawImage:()=>draws++})};
  const Avatar = compile("components/EmployeeAvatar.jsx", {
    "react/jsx-runtime":{jsxs:()=>null,jsx:(type, props)=>({type,props})},
    react:{useEffect:fn=>effects.push(fn),useRef:()=>({current:canvas}),useState:()=>["blob:fake"]},
    "../api/swrCache":cache, "../context/AuthContext":{useReadScope:cache.cacheGeneration},
    "@mui/material":{}
  }, {Image:class {constructor(){image=this;}}}).default;
  const el = Avatar({employeeId:7,hasPhoto:true});
  el.type(el.props);
  const cleanup = effects[1]();
  const late = image.onload;
  late();
  cleanup();
  late();
  effects[1]();
  clearApiCache();
  image.onload();
  assert.equal(draws, 1);
});

const failure = (status, config) => Object.assign(Error(String(status)), {config,response:{status,config,data:{}}});
function fixture({loginDuringSignOut=false, gateUnavailable=false}={}) {
  const state = new Map([["access_token","a"],["refresh_token","r"]]);
  const gate = deferred(), location = {href:"/notices/7",pathname:"/notices/7"};
  let refreshes = 0, disabled = 0;
  const transport = async config => {
    if (config.headers.Authorization !== "Bearer fresh") throw failure(401, config);
    return {config, status:200, data:"ok"};
  };
  const client = compile("api/client.js", {
    axios:{...axios, create:options=>axios.create({...options,adapter:transport}),
      post:()=>{refreshes++; return gate.promise;}},
    "./swrCache":cache, "./pendingReads":pending, "../utils/androidApp":{isAndroidApp:()=>false},
    "../utils/forcedRefresh":{beginPortalWrite:()=>()=>{}},
    "../utils/pushSession":{setDevicePushEnabled:()=>{disabled++; if(gateUnavailable) throw Error("IndexedDB unavailable");}}
  }, {localStorage:{getItem:k=>state.get(k),setItem:(k,v)=>state.set(k,v),removeItem:k=>{
      state.delete(k);
      if (loginDuringSignOut && k==="refresh_token") {
        queueMicrotask(()=>{state.set("access_token","next");state.set("refresh_token","next-refresh");});
      }
    }},
    window:{location}, navigator:{onLine:true}, document:{visibilityState:"hidden"}});
  return {...client, state, gate, location, counts:()=>[refreshes,disabled]};
}

for (const status of [200,401]) test("late refresh " + status + " leaves next login and push untouched", async () => {
  const f = fixture();
  const done = assert.rejects(f.apiClient.get("/auth/me"), {code:"ERR_CANCELED"});
  await tick();
  assert.deepEqual(f.counts(), [1,0]);
  f.resetSessionReads();
  assert.deepEqual([...f.state.values()], ["a","r"]);
  f.state.set("access_token","b");
  f.state.set("refresh_token","s");
  if (status===401) f.gate.reject(failure(401));
  else f.gate.resolve({data:{access_token:"fresh", refresh_token:"new"}});
  await done;
  await tick();
  assert.deepEqual([...f.state.values()], ["b","s"]);
  assert.equal(f.location.href,"/notices/7");
  assert.deepEqual(f.counts(), [1,0]);
});

test("concurrent automatic session recovery shares refresh and keeps cache and push", async () => {
  const f = fixture(), generation = cache.cacheGeneration();
  const requests = Promise.all(["/auth/me","/notices"].map(url=>f.apiClient.get(url)));
  await tick();
  f.gate.resolve({data:{access_token:"fresh",refresh_token:"new"}});
  assert.deepEqual((await requests).map(x=>x.data), ["ok","ok"]);
  assert.equal(cache.cacheGeneration(),generation);
  assert.deepEqual(f.counts(),[1,0]);
});
for (const status of [503,401]) test("current session refresh " + status, async () => {
  const f = fixture();
  const done = assert.rejects(f.apiClient.get("/auth/me"), new RegExp(String(status)));
  await tick();
  f.gate.reject(failure(status));
  await done;
  await tick();
  assert.deepEqual([...f.state.values()], status===401 ? [] : ["a","r"]);
  assert.deepEqual(f.counts(), [1,Number(status===401)]);
  assert.equal(f.location.href,status===401 ? "/login?reason=signed_out&notice=7" : "/notices/7");
});

test("site type changes drop leave types without evicting other subjects", async () => {
  for (const url of ["/leave-requests/sites/4/types", "/leave-requests/types/7"]) {
    await swr("leave:types", () => 1, () => {});
    await swr("leave:my", () => 2, () => {});
    cache.invalidateAfterWrite(url);
    assert.equal(peekCache("leave:types"), undefined);
    assert.equal(peekCache("leave:my"), 2);
  }
});

test("after a write only replaced pending queries lose their results", async () => {
  const reads = pending.createPendingReads();
  const old = reads.run("session", "/a", async () => 1);
  const other = reads.run("session", "/b", async () => 2);
  reads.detach();
  const next = reads.run("session", "/a", async () => 3);
  await assert.rejects(old, {code:"ERR_CANCELED"});
  assert.deepEqual(await Promise.all([other,next]), [2,3]);
});

test("a pinned previous credential is never retried with another login", async () => {
  const f = fixture();
  await assert.rejects(f.apiClient.get("/auth/me", {headers:{Authorization:"Bearer previous"}}),
    {code:"ERR_CANCELED"});
  assert.deepEqual(f.counts(), [0,0]);
});

test("a new login between revocation and the push microtask keeps the new push gate",async()=>{
  const f=fixture({loginDuringSignOut:true});
  const done=assert.rejects(f.apiClient.get("/auth/me"),/401/);
  await tick();
  f.gate.reject(failure(401));
  await done;
  await tick();
  assert.equal(f.state.get("access_token"),"next");
  assert.deepEqual(f.counts(),[1,0]);
});

test("push storage failure does not replace a confirmed session rejection",async()=>{
  const f=fixture({gateUnavailable:true});
  const done=assert.rejects(f.apiClient.get("/auth/me"),/401/);
  await tick();
  f.gate.reject(failure(401));
  await done;
  await tick();
  assert.equal(f.state.size,0);
  assert.deepEqual(f.counts(),[1,1]);
  assert.equal(f.location.href,"/login?reason=signed_out&notice=7");
});
