import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { transformSync } from "esbuild";
import React from "react";
import * as jsx from "react/jsx-runtime";

const tick = () => new Promise(resolve => setImmediate(resolve));
function fixture(sms=true, mobile="09120000000") {
  const calls=[], user={id:1,employee_id:1,mobile};
  const slots=[];
  let index,effects;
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
    "../context/AuthContext":{useAuth:()=>({user,refetchUser:async()=>user})},
    "./client":{apiClient:{
      get:async()=>({data:{sms_enabled:sms}}),
      post:async(path,data)=>{calls.push([path,data]);return {data:{masked_contact:"0912***0000",resend_cooldown_seconds:60}}},
      put:async(path,data)=>{calls.push([path,data]);return {data:{}}},
    }},
  };
  function compile(path) {
    const source=readFileSync(new URL("../src/"+path,import.meta.url),"utf8");
    const {code}=transformSync(source,{loader:"jsx",format:"cjs",jsx:"automatic"});
    const mod={};
    new Function("module","require",code)(mod, k=>imports[k]??k);
    return mod.exports;
  }
  imports["../api/auth"]=compile("api/auth.js");
  imports["../utils/searchText"]=compile("utils/searchText.js");
  const dialog=compile("components/EditContactInfoDialog.jsx").default;
  function find(type, match=()=>true) {
    index=0; effects=[];
    const outer=dialog({open:true,onClose(){}});
    const tree=outer.type(outer.props);
    effects.forEach(run=>run());
    const results=[];
    function walk(node) {
      if(Array.isArray(node)) return node.forEach(walk);
      if(!React.isValidElement(node)) return;
      if(node.type===type && match(node.props)) results.push(node.props);
      walk(node.props.children);
    }
    walk(tree);
    return results[0];
  }
  async function edit(name) {
    find("Button",p=>p["aria-label"]===name).onClick();
    find("Stack"); await tick();
  }
  return {calls,find,edit,submit:()=>find("Stack",p=>p.component==="form").onSubmit({preventDefault(){}}),
    enter:value=>find("TextField").onChange({target:{value}})};
}

test("email sends address alone then submits only email and SMS code",async()=>{
  const f=fixture();
  await f.edit("افزودن ایمیل");
  f.enter("new@example.com");
  await Promise.all([f.submit(),f.submit()]);
  assert.deepEqual(f.calls,[["/auth/me/email/otp",{email:"new@example.com"}]]);
  const otp=f.find("./OtpCodeField");
  assert.equal(otp.initialDelivery.resend_cooldown_seconds,60);
  otp.onChange("123456");
  await f.submit();
  assert.deepEqual(f.calls[1],["/auth/me/contact-info",{email:"new@example.com",email_otp_code:"123456"}]);
  assert.equal(f.find("Alert").severity,"success");
});

test("mobile uses new digits only and clears old code on correction",async()=>{
  const f=fixture();
  await f.edit("ویرایش شماره موبایل");
  f.enter("۰۹۱۲۳۳۳۴۴۴۴");
  await f.submit();
  assert.deepEqual(f.calls[0],["/auth/me/mobile/otp",{mobile:"09123334444"}]);
  f.find("./OtpCodeField").onChange("123456");
  f.find("Button",p=>p.children==="اصلاح شماره موبایل").onClick();
  f.enter("09123334445");
  await f.submit();
  assert.equal(f.find("./OtpCodeField").value,"");
  f.find("./OtpCodeField").onChange("234567");
  await f.submit();
  assert.deepEqual(f.calls[2],["/auth/me/contact-info",{mobile:"09123334445",mobile_otp_code:"234567"}]);
});

test("missing mobile or disabled SMS prevents email submission",async()=>{
  for(const f of [fixture(false),fixture(true,"")]){
    await f.edit("افزودن ایمیل");
    assert.equal(f.find("Button",p=>p.type==="submit"),undefined);
    await f.submit();
    assert.deepEqual(f.calls,[]);
  }
});
