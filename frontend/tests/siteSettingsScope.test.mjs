import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { transformSync } from "esbuild";
import React from "react";
import * as jsx from "react/jsx-runtime";

const tick = () => new Promise(resolve => setImmediate(resolve));
function fixture(transport, options = {}) {
  const slots = [];
  let index, effects, lastKey, siteId, scope=1;
  function effect(run, deps) {
    const n=index++, old=slots[n];
    if (!old || deps.some((d,i)=>d!==old.deps[i])) effects.push(()=>{
      old?.cleanup?.();
      slots[n]={deps,cleanup:run()};
    });
  }
  const hooks = {
    createContext:()=>({Provider:"Provider"}), useContext:()=>null,
    useEffect:effect, useLayoutEffect:effect,
    useState(initial) {
      const n=index++;
      const state=slots[n] ??= {value:initial};
      return [state.value, v=>{state.value=typeof v==="function" ? v(state.value) : v;}];
    },
    useRef(initial) {return slots[index++] ??= {current:initial};},
  };
  const imports = {
    react:hooks, "react/jsx-runtime":jsx,
    "@mui/material":new Proxy({}, {get:(_,key)=>key}),
    "react-router-dom":{useParams:()=>({siteId}), useNavigate:()=>()=>{},
      useSearchParams:()=>[new URLSearchParams(),()=>{}]},
    "../context/AuthContext":{useReadScope:()=>scope},
    "../api/swrCache":{cacheGeneration:()=>scope},
    "./client":{apiClient:{request:transport, get:async()=>({data:options.defaults ?? {attendance:{},leave:{}}})}},
  };
  function compile(path) {
    const source=readFileSync(new URL("../src/"+path,import.meta.url),"utf8");
    const {code}=transformSync(source,{loader:"jsx",format:"cjs",jsx:"automatic"});
    const mod={};
    new Function("module","require",code)(mod, k=>imports[k]??k);
    return mod.exports;
  }
  const sites=compile("api/sites.js");
  imports["./sites"]=imports["../api/sites"]={...sites,fetchSiteOptions:options.loadSites};
  imports["../api/leaveRequestsAdmin"]=compile("api/leaveRequestsAdmin.js");
  const Page=compile("pages/SiteSettingsPage.jsx").default;
  const filters=compile("components/SiteFilterSelect.jsx");
  function run(fn) {
    index=0; effects=[];
    const result=fn();
    effects.forEach(f=>f());
    return result;
  }
  function render(id=siteId) {
    siteId=id;
    const element=Page();
    if (lastKey!==element.key) {
      slots.splice(0).forEach(s=>s.cleanup?.());
      lastKey=element.key;
    }
    const root=run(()=>element.type(element.props));
    const nodes=[];
    function collect(node) {
      if (!React.isValidElement(node)) return;
      nodes.push(node);
      React.Children.forEach(node.props.children, collect);
    }
    collect(root);
    return (name,predicate=()=>true)=>nodes.filter(n=>(n.type===name || n.type?.name===name) && predicate(n.props)).map(n=>n.props);
  }
  return {render,scope:v=>{scope=v;},sites,options:perm=>run(()=>filters.useSiteChoices(perm)),
    gate:permission=>run(()=>filters.SiteFilterScope({permission,children:"report"}))};
}

const failure = status => Object.assign(Error("fixture"),{response:{status}});
function response(url, data) {
  const id=url.split("/").at(-2);
  const section=url.startsWith("/leave-")?"leave-mapping":url.split("/").at(-1);
  if (section==="gps") data={id:Number(id),name:"site"+id};
  return {data:data?{...data,site_id:Number(id)}:null,headers:{"x-settings-revision":id+"."+section+"."+"a".repeat(64)}};
}
const field=(view,label)=>view("TextField",p=>p.label===label)[0];
const save=view=>view("Button",p=>p.onClick?.name==="handleSaveConnection")[0];
const tab=(view,key)=>view("../components/PillTabs")[0].onChange(key);

for(const status of [403,404,503]) test("site switch blocks stale saves and distinguishes "+status+" from empty",async()=>{
  let failed=true, writes=0, signal;
  const {render}=fixture(async req=>{
    if(req.method!=="get") writes++;
    if(req.url==="/sites/1/connection") {
      signal=req.signal;
      return response(req.url,{host:"A"});
    }
    if(req.url.endsWith("/connection") && failed) throw failure(status);
    return response(req.url);
  });
  render("1");await tick();
  const old=render();
  assert.equal(field(old,"Host").value,"A");
  render("2");await tick();
  const view=render();
  assert.equal(field(view,"Host"),undefined);
  assert.equal(save(view),undefined);
  const alert=view("Alert")[0];
  assert.match(alert.children,status===403?/اجازه/:status===404?/پیدا نشد/:/ناموفق/);
  await save(old).onClick();
  assert.equal(writes,0);
  failed=false;
  alert.action.props.onClick();
  await tick();
  assert.equal(field(render(),"Host").value,"");
  assert.ok(save(render()));
});

test("in-flight old reads are aborted and a delayed response cannot replace the next form",async()=>{
  let finish,signal;
  const {render}=fixture(req=>{
    if(req.url==="/sites/1/connection") {
      signal=req.signal;
      return new Promise(resolve=>{finish=()=>resolve(response(req.url,{host:"late"}));});
    }
    return response(req.url,{host:"current"});
  });
  render("1");render("2");await tick();
  assert.equal(signal.aborted,true);
  finish();await tick();
  assert.equal(field(render(),"Host").value,"current");
});

test("empty password and current revision sent only on save, conflict blocks second save",async()=>{
  const writes=[];
  const {render}=fixture(async req=>{
    if(req.method==="put"){writes.push(req);throw failure(409);}
    return response(req.url,{host:"fixture"});
  });
  render("3");await tick();
  assert.equal(writes.length,0);
  const btn=save(render());
  await btn.onClick();
  await btn.onClick();
  assert.equal(writes.length,1);
  assert.equal(writes[0].data.password,"");
  assert.match(writes[0].headers["X-Settings-Revision"],/^3\.connection\./);
  assert.equal(save(render()),undefined);
  assert.match(render()("Alert")[0].children,/تغییر/);
});

test("KaraWeb filling keeps custom columns, discovery, defaults, branch and hidden schema",async()=>{
  const writes=[];
  const {render}=fixture(async req=>{
    if(req.method!=="get") writes.push(req);
    return response(req.url,req.url.startsWith("/leave-") ?
      {table_name:"CustomRequests",card_lookup_table_name:"WF_Cards",branch_code_value:7,
       kara_schema:{custom:"Keep"}} : req.url.endsWith("/connection")?{host:"fixture"}:null);
  },{defaults:{attendance:{clock:"Time"},leave:{custom:"Overwrite",extra:"Default"}}});
  render("1");await tick();
  render()("../components/SchemaDiscoveryDialog")[0].onApplySuggestion("employee","Employees",{});
  assert.equal(field(render(),"نام جدول").value,"Employees");
  tab(render(),"attendance-mapping");
  render()("Button",p=>p.onClick?.name==="fillAttendanceWithKara")[0].onClick();
  assert.equal(field(render(),"نام جدول").value,"DataFile");
  assert.equal(render()("KaraSchemaAccordion")[0].values.clock,"Time");
  tab(render(),"leave-mapping");
  render()("Button",p=>p.onClick?.name==="fillLeaveWithKara")[0].onClick();
  assert.equal(field(render(),"نام جدول").value,"CustomRequests");
  assert.equal(field(render(),"ستون شناسه درخواست").value,"RequestId");
  assert.deepEqual(render()("KaraSchemaAccordion")[0].values,{custom:"Keep",extra:"Default"});
  assert.equal(writes.length,0);
  await render()("Button",p=>p.onClick?.name==="handleSaveLeaveMapping")[0].onClick();
  assert.equal(writes[0].data.branch_code_value,7);
  assert.equal(writes[0].data.card_lookup_table_name,"WF_Cards");
});

test("wrong owner and missing metadata are not fresh settings",async()=>{
  for(const item of [{data:null,headers:{}},response("/sites/3/connection",{host:"A"})]){
    const {sites}=fixture(async()=>item);
    await assert.rejects(sites.fetchSiteConnection("4",{}),{invalidSnapshot:true});
  }
});

test("site list 403, 503, empty, retry and permission switch never fall back to all",async()=>{
  let finish;
  const requests=[403,503,[],[{id:2}]];
  const f=fixture(null,{loadSites:async key=>{
    if(key==="slow")return new Promise(resolve=>{finish=resolve;});
    const result=requests.shift();
    if(typeof result==="number")throw failure(result);
    return result;
  }});
  f.options("slow");
  f.options("active");await tick();
  for(const text of [/اجازه/,/ناموفق/,/دسترس نیست/]){
    const state=f.options("active");
    assert.equal(state.accepts(null),false);
    assert.match(state.status.props.children,text);
    state.status.props.action.props.onClick();
    f.options("active"); await tick();
  }
  finish([{id:1}]);await tick();
  const state=f.options("active");
  assert.ok(state.accepts(2));
  assert.equal(state.accepts(1),false);
});

test("a removed selection requires explicit reselection before showing a report",async()=>{
  const f=fixture(null,{loadSites:async p=>[{id:p==="A"?1:2}]});
  f.gate("A");await tick();
  f.gate("A").props.value.selection[1](1);
  assert.equal(f.gate("B").type,"LinearProgress");
  await tick();
  const gate=f.gate("B");
  assert.equal(gate.props.value,1);
  gate.props.onChange(2);
  assert.equal(f.gate("B").props.value.selection[0],2);
});
