import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { transformSync } from "esbuild";

const source = path => readFileSync(new URL("../src/" + path, import.meta.url), "utf8");
const {code} = transformSync(source("api/loans.js"), {format:"cjs"});
function transport() {
  const calls = [];
  const apiClient = { post: async (...args) => { calls.push(args);return {data:{paid:2}}; } };
  const mod={};
  new Function("module","require",code)(mod,()=>({apiClient}));
  return {api:mod.exports,calls};
}

test("multiple notice files remain paired with their notice IDs, no unrelated file", async () => {
  const {api,calls}=transport();
  await api.previewInstallments(7,{code:"",month:"",notices:"9,3,7"},
    {3:new Blob(["A"]),9:new Blob(["B"]),8:new Blob(["ignored"])});
  const [url,form]=calls[0];
  assert.equal(url,"/loans/admin/sites/7/payroll-review/batch/preview");
  assert.equal(form.get("file_ids"),"9,3");
  assert.deepEqual(await Promise.all(form.getAll("originals").map(x=>x.text())),["B","A"]);
  assert.equal(form.get("notices"),"9,3,7");
});

test("approval submits only the signed preview, no re-upload, no resend",async()=>{
  const {api,calls}=transport();
  const proof={actions:[{receipt:7},{receipt:9}],stamp:123,proof:"example"};
  assert.equal((await api.confirmInstallments(8,{...proof,items:[{name:"test"}]})).paid,2);
  assert.equal(calls.length,1);
  assert.equal(calls[0][0],"/loans/admin/sites/8/payroll-review/batch/confirm");
  assert.deepEqual(calls[0][1],proof);
});
