import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { transformSync } from "esbuild";
import React from "react";
import * as jsx from "react/jsx-runtime";

const settle = () => new Promise(resolve => setImmediate(resolve));
const roles = [{id:1,name:"A"}, {id:2,name:"B"}];
const catalog = [{id:1,code:"a.read"},{id:2,code:"b.write"}];
const sites = [{id:1,name:"A"},{id:2,name:"B"}];
const base = {fetchPermissions:async()=>catalog, fetchRoles:async()=>roles, fetchSites:async()=>sites};

// Same isolated handler approach as backupQueue.test, with effect cleanup on scope changes.
function mount(file, api, isSuperuser=false) {
  const src = readFileSync(new URL("../src/"+file+".jsx", import.meta.url), "utf8");
  const {code} = transformSync(src,{loader:"jsx",format:"cjs",jsx:"automatic"});
  const hooks = [], module = {};
  let i, scheduled;
  const react = {
    Fragment:React.Fragment, useMemo:fn=>fn(), useRef:init=>hooks[i++] ??= {current:init},
    useState(init) {
      const n = i++;
      if (!(n in hooks)) hooks[n] = init;
      return [hooks[n], v=>{ hooks[n] = typeof v === "function" ? v(hooks[n]) : v; }];
    },
    useEffect(fn,deps) {
      const n=i++, previous=hooks[n];
      if (!previous || deps.some((d,k)=>d!==previous.deps[k])) scheduled.push(()=>{
        previous?.cleanup?.();
        hooks[n]={deps, cleanup:fn()};
      });
    }
  };
  const imports = {"../utils/roleLabels":{roleDisplayName:String},react,"react/jsx-runtime":jsx,"@mui/material":new Proxy({}, {get:(_,key)=>key}),
    "../context/AuthContext":{useAuth:()=>({user:{is_superuser:isSuperuser},refetchUser:async()=>{}})}};
  new Function("module","require",code)(module,k=>imports[k] ?? (k.startsWith("../api/") ? {...base,...api} : k));
  return (props={})=>{
    i=0; scheduled=[];
    const element=module.exports.default(props);
    const tree=file==="components/AssignAccessDialog" ? element.type(element.props) : element;
    scheduled.forEach(f=>f());
    const nodes=[];
    function visit(node) {
      if (!React.isValidElement(node)) return;
      nodes.push(node);
      React.Children.forEach(node.props.children,visit);
    }
    visit(tree);
    return (type,filter=()=>true)=>nodes.filter(n=>n.type===type && filter(n.props)).map(n=>n.props);
  };
}

test("role editor waits for exact revision, retries failed detail and confirms a full clear",async()=>{
  const delayed=Promise.withResolvers(), writes=[];
  let fail=true;
  const render=mount("pages/RoleManagementPage",{
    fetchRoleDetail:async id=>{
      if(id===1) return delayed.promise;
      if(fail) {fail=false;throw Error();}
      return {...roles[1],revision:"rev2",permissions:[catalog[1]]};
    },
    updateRole:async (...args)=>writes.push(args)
  });
  const edit=i=>render()("IconButton",p=>p["aria-label"]==="ویرایش")[i].onClick();
  const save=()=>render()("Button",p=>p.children==="ذخیره")[0];
  render(); await settle();
  const old=edit(0);
  assert.equal(save().disabled,true);
  render()("Dialog")[0].onClose();
  await edit(1);
  assert.equal(save().disabled,true);
  await render()("Alert")[0].action.props.onClick();
  delayed.resolve({...roles[0],revision:"rev1",permissions:[catalog[0]]});
  await old;
  assert.equal(render()("TextField")[0].value,"B");
  await save().onClick();
  assert.deepEqual(writes[0][1].permission_ids,[2]);
  assert.equal(writes[0][1].revision,"rev2");
  await edit(1);
  render()("Checkbox",p=>p.inputProps?.["aria-label"]==="b.write")[0].onChange();
  await save().onClick();
  const confirm=render()("../components/NoteDialog")[0];
  assert.ok(confirm.open);
  assert.equal(writes.length,1);
  await confirm.onConfirm();
  assert.deepEqual(writes[1][1].permission_ids,[]);
  assert.equal(writes[1][1].confirm_clear,true);
});

test("bulk ignores delayed site A count and departments, rejects stale submission",async()=>{
  const old=Promise.withResolvers(), writes=[];
  const render=mount("pages/BulkRoleAssignmentPage",{
    fetchDepartments:async id=>{if(id===1) await old.promise; return [{id,site_id:id,name:"Unit "+id}];},
    bulkAssignRole:async (args,preview)=>{
      if(!preview) {writes.push(args); throw {response:{status:409}};}
      if(args.siteId===1) await old.promise;
      return {site_id:args.siteId,role_id:1,department_id:null,total:args.siteId===1?101:2,revision:"site"+args.siteId};
    }
  });
  const choose=(n,value)=>render()("TextField")[n].onChange({target:{value}});
  const apply=()=>render()("Button")[0];
  render(); await settle(); choose(0,1); choose(1,1);
  assert.equal(apply().disabled,true);
  choose(1,2); render(); await settle();
  assert.equal(apply().disabled,false);
  old.resolve(); await settle();
  assert.deepEqual(render()("MenuItem",p=>String(p.children).startsWith("Unit")).map(p=>p.value),[2]);
  assert.equal(render()("strong")[0].children[0],2);
  await apply().onClick();
  assert.equal(writes[0].revision,"site2");
  assert.equal(apply().disabled,true);
});

test("direct grant editor ignores previous employee, fails closed after a 409",async()=>{
  const old=Promise.withResolvers(), writes=[];
  const render=mount("components/DirectPermissionsTab",{
    fetchEmployeePermissions:async id=>{
      if(id===1) await old.promise;
      return {employee_id:id,employee_site_id:id,revision:"user"+id,direct:[{permission_id:id,site_ids:[id]}],
        inherited:[],allowed_site_ids:[1,2]};
    },
    replaceEmployeePermissions:async (...args)=>{writes.push(args);throw {response:{status:409}};}
  });
  const view=id=>render({employee:{id,site_id:id},sites,allSites:sites});
  view(1); view(2); await settle(); old.resolve(); await settle();
  const box=view(2)("Checkbox",p=>p.inputProps?.["aria-label"]==="b.write — B")[0];
  assert.ok(box.checked); box.onChange();
  await view(2)("Button",p=>p.children==="ذخیره‌ی مجوزهای مستقیم")[0].onClick();
  assert.deepEqual(writes,[[2,[],"user2"]]);
  assert.equal(view(2)("Checkbox").length,0);
  assert.ok(view(2)("Alert")[0].action);
});

test("failed permission catalog and 409 each prevent an unreviewed role write",async()=>{
  let failed=true, writes=0;
  const render=mount("pages/RoleManagementPage",{
    fetchPermissions:async()=>{if(failed) throw Error();return catalog;},
    fetchRoleDetail:async()=>({...roles[0],revision:"rev",permissions:catalog}),
    updateRole:async()=>{writes++;throw {response:{status:409}};}
  });
  const save=()=>render()("Button",p=>p.children==="ذخیره")[0];
  render(); await settle();
  await render()("IconButton",p=>p["aria-label"]==="ویرایش")[0].onClick();
  assert.ok(save().disabled);
  failed=false;
  await render()("Alert")[0].action.props.onClick();
  await save().onClick();
  assert.equal(writes,1);
  assert.ok(save().disabled);
  await save().onClick();
  assert.equal(writes,1);
});

for (const admin of [false,true]) {
  test("I10 role scope with superuser="+admin, async()=>{
    const calls=[];
    const render=mount("components/AssignAccessDialog",{
      fetchEmployeeRoles:async()=>[], fetchDepartments:async()=>[],fetchSupervisedDepartments:async()=>[],
      assignRoleToEmployee:async(...args)=>{calls.push(args);return [{}];}
    },admin);
    const view=()=>render({employee:{id:5,site_id:1},sites,allSites:sites});
    view(); await settle();
    const choose=()=>view()("TextField")[0].onChange({target:{value:1}});
    const submit=()=>view()("Button",p=>p.children==="اختصاص این نقش")[0].onClick();
    const option=()=>view()("FormControlLabel",p=>p.label==="همهٔ سایت‌های فعلی و آینده")[0];
    choose();
    assert.equal(Boolean(option()),admin);
    view()("TextField")[1].onChange({target:{value:["__all__"]}});
    await submit();
    assert.deepEqual(calls[0],[5,1,[1,2],false]);
    if(admin){
      choose();
      option().control.props.onChange({target:{checked:true}});
      await submit();
      assert.deepEqual(calls[1],[5,1,[],true]);
      choose();
      assert.equal(option().control.props.checked,false);
    }
  });

  test("I10 direct scope with all current sites, previous global and superuser="+admin,async()=>{
    const calls=[];
    const render=mount("components/DirectPermissionsTab",{
      fetchEmployeePermissions:async()=>({employee_id:5,employee_site_id:1,revision:"r",
        direct:[{permission_id:2,site_ids:null}],inherited:[],allowed_site_ids:null}),
      replaceEmployeePermissions:async(id,grants)=>{
        calls.push(grants);
        return {employee_id:id,revision:"s",direct:grants,inherited:[],allowed_site_ids:null};
      }
    },admin);
    const view=()=>render({employee:{id:5,site_id:1},sites,allSites:sites});
    view(); await settle();
    const box=label=>view()("Checkbox",p=>p.inputProps?.["aria-label"]===label)[0];
    const save=()=>view()("Button",p=>p.children==="ذخیره‌ی مجوزهای مستقیم")[0].onClick();
    const future=()=>box("a.read — همهٔ سایت‌های فعلی و آینده");
    assert.equal(Boolean(future()),admin);
    assert.equal(box("b.write — A").disabled,!admin);
    box("a.read — همهٔ سایت‌های فعلی").onChange();
    if(admin) assert.equal(future().checked,false);
    await save();
    assert.deepEqual(calls[0][0],{permission_id:1,site_ids:[1,2]});
    assert.equal(calls[0][1].site_ids,null);
    if(admin) {
      future().onChange();
      await save();
      assert.deepEqual(calls[1][0],{permission_id:1,site_ids:null,include_future_sites:true});
      future().onChange();
      await save();
      assert.deepEqual(calls[2][0],{permission_id:1,site_ids:[1,2]});
    }
  });
}
