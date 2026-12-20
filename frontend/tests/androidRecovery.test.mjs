import test from "node:test";
import assert from "node:assert/strict";
import { recoverMissingSession, blockRecovery, allowRecovery } from "../src/utils/androidSessionRecovery.js";
import { takeLaunchRecovery, detectAndroidApp } from "../src/utils/androidApp.js";

const proof = "12.1800000000000." + "a".repeat(96);
const link = "b".repeat(43);
const installation = "i".repeat(36);
const request = { proof, link, installation };
function memory() {
  const values = new Map();
  return {setItem: (k,v) => values.set(k,v), getItem: k => values.get(k) ?? null, removeItem: k => values.delete(k)};
}
globalThis.localStorage = memory();
globalThis.sessionStorage = memory();

test("native recovery belongs to this launch only and is removed from the URL", () => {
  for (const origin of ["", "android-app://ir.faipco.portal.test", "android-app://ir.faipco.portal"]) {
    globalThis.document = {referrer:origin};
    const url = new URL("https://portal.faipco.ir/notices/5?source=android-app#tab=a&" + new URLSearchParams({recover:proof,link,installation}));
    globalThis.window = {location:url, history:{replaceState:(_,__,path) => {url.href = new URL(path,url).href;}}};
    detectAndroidApp();
    assert.equal(url.hash, "#tab=a");
    assert.deepEqual(takeLaunchRecovery(),origin==="android-app://ir.faipco.portal"?request:null);
    assert.equal(takeLaunchRecovery(),null);
  }
});

test("do not disturb existing tokens, explicit logout, or a concurrent login", async () => {
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return {ok:true,json:async()=>({restored:true,access_token:"new",refresh_token:"second"})};
  };
  for (const key of ["access_token","refresh_token"]) {
    localStorage.setItem(key,"old");
    assert.equal(await recoverMissingSession(request,()=>true),false);
    assert.equal(localStorage.getItem(key),"old");
    localStorage.removeItem(key);
  }
  blockRecovery();
  assert.equal(await recoverMissingSession(request,()=>true),false);
  assert.equal(calls,0);
  allowRecovery();
  let active=true;
  const pending=recoverMissingSession(request,()=>active);
  active=false;
  assert.equal(await pending,false);
  assert.equal(localStorage.getItem("access_token"),null);
  assert.equal(await recoverMissingSession(request,()=>true),true);
  assert.equal(localStorage.getItem("access_token"),"new");
  assert.equal(localStorage.getItem("refresh_token"),"second");
});

test("unavailable server or old portal leaves manual login available", async () => {
  globalThis.localStorage=memory();
  for (const fetcher of [async()=>{throw Error("offline")},async()=>({ok:false}),async()=>({ok:true,json:async()=>({restored:false})})]) {
    globalThis.fetch=fetcher;
    assert.equal(await recoverMissingSession(request,()=>true),false);
    assert.equal(localStorage.getItem("access_token"),null);
  }
});
