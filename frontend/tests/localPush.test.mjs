import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

function fixture(permission="granted") {
  const calls=[], messages=[];
  const registration={active:{postMessage:m=>messages.push(m)},
    pushManager:{getSubscription:async()=>({endpoint:"https://push.test/demo"})}};
  const ctx={ AbortController, navigator:{serviceWorker:{getRegistration:async()=>registration}},
    window:{Notification:{permission}}, apiClient:{post:async (url,body,options)=>{
      calls.push({url,body,signal:options.signal});
      return { data:{items:[{notification_key:"event"+calls.length}],more:calls.length===1,cursor:10,office_cursor:14} };
    }}};
  const source=readFileSync(new URL("../src/utils/localPush.js",import.meta.url),"utf8")
    .replace(/^import .*;/m,"").replace("export function","function");
  runInNewContext(source,ctx);
  return {reader:ctx.localPushReader(),calls,messages,registration};
}
test("internal inbox pages are session-scoped, forwarded to active worker and stopped on logout",async()=>{
  const {reader,calls,messages}=fixture();
  await reader.read();
  assert.equal(calls.length,2);
  assert.equal(calls[0].url,"/push/local-inbox");
  assert.equal(calls[1].body.office_cursor,14);
  assert.equal(calls[1].body.cursor,10);
  assert.equal(messages.length,2);
  assert.equal(messages[0].type,"FAIPCO_LOCAL_PUSH");
  reader.stop();
  assert.ok(calls[0].signal.aborted);
  await reader.read();
  assert.equal(calls.length,2);
});
test("no subscription or denied notifications never prompts or fetches",async()=>{
  for (const perm of ["denied","default","granted"]){
    const f=fixture(perm);
    if(perm==="granted") f.registration.pushManager.getSubscription=async()=>null;
    await f.reader.read();
    assert.equal(f.calls.length,0);
  }
});
