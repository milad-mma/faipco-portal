import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { transformSync } from "esbuild";
import React from "react";
import * as jsx from "react/jsx-runtime";

const tick = () => new Promise(resolve => setImmediate(resolve));
const source = path => readFileSync(new URL("../src/" + path, import.meta.url), "utf8");
const {code} = transformSync(source("components/NoticeReportTable.jsx"), {
  loader:"jsx", format:"cjs", jsx:"automatic"
});
const data = (id, sender_id=1) => ({total:31, items:[{id, title:"N"+id, sender_id, targets:[], body:"body"}]});

// Run the actual table's keyed scope and page with isolated hook slots.
// Test transports deliberately ignore abort to exercise the late-result guard.
function mount({mobile=false, showSender=false, impact, remove=async()=>{}}={}) {
  let index, effects, scopeKey, pageKey;
  const slots = [];
  const hooks = {
    useState(initial) {
      const n=index++;
      if (!(n in slots)) slots[n]=initial;
      return [slots[n], v=>{slots[n]=typeof v==="function" ? v(slots[n]) : v;}];
    },
    useRef(initial) { return slots[index++] ??= {current:initial}; },
    useLayoutEffect(fn, deps) {
      const n=index++, old=slots[n];
      if (!old || deps.some((d,i)=>d!==old.deps[i])) effects.push(()=>{
        old?.cleanup();
        slots[n]={deps,cleanup:fn()};
      });
    }
  };
  const mod={};
  const imports = {
    react:hooks, "react/jsx-runtime":jsx,
    "@mui/material":new Proxy({useTheme:()=>({breakpoints:{down:()=>""}}),useMediaQuery:()=>mobile},
      {get:(obj,key)=>obj[key]??key}),
    "../context/AuthContext":{useAuth:()=>({user:{id:1}}),useReadScope:()=>1},
    "../api/swrCache":{cacheGeneration:()=>1}, "../api/notices":{deleteNotice:remove,payrollImpact:impact}
  };
  new Function("module","require",code)(mod, k=>imports[k]??k);
  function reset(start) { for(const slot of slots.splice(start)) slot?.cleanup?.(); }
  return (siteId,fetchPage)=>{
    index=0;
    effects=[];
    const outer=mod.exports.default({siteId,fetchPage,reloadKey:siteId,allowDelete:true,showSender});
    if (scopeKey!==outer.key) {reset(0);scopeKey=outer.key;}
    const inner=outer.type(outer.props);
    if(pageKey!==inner.key) {reset(index);pageKey=inner.key;}
    const tree=inner.type(inner.props);
    effects.forEach(run=>run());
    const nodes=[];
    function visit(node) {
      if(!React.isValidElement(node)) return;
      nodes.push(node);
      React.Children.forEach(node.props.children,visit);
    }
    visit(tree);
    return (type,filter=()=>true)=>nodes.filter(n=>(n.type===type || n.type?.name===type) && filter(n.props)).map(n=>n.props);
  };
}

test("change site from page 3: one fetch on page 1, no late success or old controls",async()=>{
  const render=mount(), calls=[];
  let finish;
  const first=async(page,size,signal)=>{
    calls.push([1,page,signal]);
    if(page===1) return data(11);
    return new Promise(resolve=>{finish=resolve;});
  };
  const second=async(page,size,signal)=>{calls.push([2,page,signal]);return data(22);};
  render(1,first); await tick();
  render(1,first)("TablePagination")[0].onPageChange(null,2);
  render(1,first); await tick();
  assert.equal(render(2,second)("TableRow").length,0);
  assert.ok(calls[1][2].aborted);
  await tick();
  finish(data(33)); await tick();
  const current=render(2,second);
  assert.equal(current("Typography",p=>p.children==="N22").length,1);
  assert.equal(current("TablePagination")[0].page,0);
  assert.deepEqual(calls.map(x=>x.slice(0,2)),[[1,1],[1,3],[2,1]]);
});

test("late error cannot stop current loading; current error, retry and empty are distinct",async()=>{
  const render=mount();
  let rejectA,rejectB;
  const a=()=>new Promise((_,fail)=>{rejectA=fail;});
  const b=()=>rejectB ? Promise.resolve({items:[],total:0}) : new Promise((_,fail)=>{rejectB=fail;});
  render(1,a); await tick(); render(2,b); await tick();
  rejectA(Error()); await tick();
  assert.equal(render(2,b)("LinearProgress").length,1);
  rejectB(Error()); await tick();
  const error=render(2,b)("Alert")[0];
  assert.equal(error.severity,"error");
  error.action.props.onClick();
  render(2,b);await tick();
  assert.equal(render(2,b)("Typography")[0].children,"هنوز اطلاعیه‌ای ثبت نشده.");
});

for(const mobile of [false,true]) test("portal delete dialog, stale confirmation and single write, mobile="+mobile,async()=>{
  const writes=[];
  const render=mount({mobile,remove:async (...args)=>writes.push(args)});
  const fetch=async()=>data(7);
  const open=site=>{
    const nodes=render(site,fetch);
    if(mobile) {
      const card=nodes("SentNoticeCard")[0];
      card.onDelete(card.notice);
    } else nodes("IconButton",p=>p.color==="error")[0].onClick();
    return render(site,fetch)("./NoteDialog")[0];
  };
  render(1,fetch);await tick();
  const old=open(1);
  assert.match(old.warning,/N7/);
  render(2,fetch);await tick();
  await old.onConfirm();
  assert.deepEqual(writes,[]);
  open(2).onClose();
  assert.equal(render(2,fetch)("./NoteDialog").length,0);
  const active=open(2);
  await Promise.all([active.onConfirm(),active.onConfirm()]);
  assert.deepEqual(writes,[[7,2]]);
});

test("other sender's report permits readers but no delete or resend",async()=>{
  const render=mount(), fetch=async()=>data(5,2);
  render(1,fetch);await tick();
  const current=render(1,fetch);
  assert.equal(current("IconButton",p=>p.color==="error").length,0);
  current("Button",p=>p.children==="چه کسانی دیدند")[0].onClick();
  assert.equal(render(1,fetch)("./NoticeReadersDialog")[0].canResend,false);
  assert.equal(render(2,fetch)("./NoticeReadersDialog").length,0);
});

test("report reads forward abort signal, filtered actions carry the selected site",async()=>{
  const calls=[];
  const client=new Proxy({}, {get:()=>async(...args)=>{calls.push(args);return {data:{}};}});
  const module=source("api/notices.js").replace('import { apiClient } from "./client";','let apiClient; export const inject = c=>{apiClient=c;};');
  const api=await import("data:text/javascript;base64,"+Buffer.from(module).toString("base64"));
  api.inject(client);
  const {signal}=new AbortController();
  await api.fetchSiteReport(1,10,3,signal);
  await api.fetchAdminReport(1,10,3,signal);
  await api.fetchSentByMe(1,10,signal);
  await api.fetchNoticeReaders(9,true,signal);
  assert.ok(calls.every(c=>c[1].signal===signal));
  await api.deleteNotice(9,3);
  await api.resendNoticePush(9,3);
  assert.deepEqual(calls.slice(4).map(c=>c.at(-1).params.site_id),[3,3]);
});

test("desktop has stable columns, a full title tooltip and access to every target",async()=>{
  const render=mount({showSender:true});
  const short=async()=>data(1);
  const title="اطلاعیه بلند ".repeat(18);
  const targets=Array.from({length:12},(_,i)=>({label:"سایت "+i}));
  const long=async()=>({total:1,items:[{...data(2).items[0],title,targets,sender_name:"فرستنده ".repeat(15)}]});
  render(1,short);await tick();
  const widths=view=>view("col").map(c=>c.style?.width);
  const first=widths(render(1,short));
  assert.equal(first.length,11);
  render(2,long);await tick();
  const view=render(2,long);
  assert.equal(view("Table")[0].sx.tableLayout,"fixed");
  assert.deepEqual(widths(view),first);
  assert.equal(view("Tooltip",p=>p.title===title)[0].children.props.noWrap,true);
  view("Chip",p=>p["aria-label"]==="نمایش همهٔ مقصدها")[0].onClick();
  assert.ok(render(2,long)("Chip",p=>p.label==="سایت 11").length);
});

test("mobile retains cards without desktop column constraints",async()=>{
  const render=mount({mobile:true,showSender:true});
  const read=async()=>data(1);
  render(1,read);await tick();
  const view=render(1,read);
  assert.equal(view("SentNoticeCard").length,1);
  assert.equal(view("colgroup").length,0);
});

for (const mobile of [false,true]) test("payroll reversal shows counts before confirmation, mobile="+mobile,async()=>{
  const writes=[];
  const render=mount({mobile,impact:async()=>({count:62,reopen:3,manual:2}),remove:async(...a)=>writes.push(a)});
  const fetch=async()=>({total:1,items:[{...data(7).items[0],notice_type:"payroll"}]});
  render(1,fetch);await tick();
  const nodes=render(1,fetch);
  if(mobile){
    const card=nodes("SentNoticeCard")[0];
    card.onDelete(card.notice);
  }else nodes("IconButton",p=>p.color==="error")[0].onClick();
  const pending=render(1,fetch)("./NoteDialog")[0];
  assert.equal(pending.confirmDisabled,true);
  await pending.onConfirm();
  assert.equal(writes.length,0);
  await tick();
  const dialog=render(1,fetch)("./NoteDialog")[0];
  assert.equal(dialog.confirmDisabled,false);
  assert.match(dialog.warning,/62.*3.*2/);
  await dialog.onConfirm();
  assert.deepEqual(writes,[[7,1]]);
});
