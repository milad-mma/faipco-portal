import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { transformSync } from "esbuild";
import React from "react";

// Exercise the component's handlers with deferred responses. No DOM or network.
test("backup queue handles 503, stale response, cancellation, versioned discard and 403", async () => {
  const source = readFileSync(new URL("../src/components/BackupRetryQueue.jsx", import.meta.url), "utf8");
  const {code} = transformSync(source, {loader:"jsx", format:"cjs", jsx:"automatic"});
  const calls = [], discarded = [], hooks = [], effects = [];
  let cursor, timer;
  const api = {
    runRetryQueueNow: async () => ({started:true}),
    fetchRetryQueue() {
      const d = Promise.withResolvers();
      calls.push(d);
      return d.promise;
    },
    discardRetryItem: async (...args) => discarded.push(args),
  };
  const react = {
    useCallback: fn => fn,
    useEffect: fn => effects.push(fn),
    useState(initial) {
      const n = cursor++;
      if (!(n in hooks)) hooks[n] = initial;
      return [hooks[n], v => { hooks[n] = v; }];
    },
    useRef(initial) { return hooks[cursor++] ??= {current:initial}; },
  };
  const imports = {
    "./NoteDialog":"NoteDialog", react, "react/jsx-runtime": await import("react/jsx-runtime"),
    "@mui/material": new Proxy({}, {get: (_, key) => key}),
    "@mui/icons-material/ReplayOutlined": "icon",
    "../utils/searchText": {toPersianDigits:String}, "../api/backup":api,
  };
  const mod = {};
  new Function("module","require","setTimeout",code)(mod, k => imports[k], fn => { timer = fn; });
  const render = () => {
    cursor = effects.length = 0;
    return mod.exports.default({});
  };
  function find(node, type, label) {
    if (!React.isValidElement(node)) return;
    if (node.type === type && (!label || node.props.children === label)) return node;
    return React.Children.toArray(node.props.children).map(n => find(n,type,label)).find(Boolean);
  }
  function text(node) {
    if (React.isValidElement(node)) return text(node.props.children);
    return Array.isArray(node) ? node.map(text).join("") : String(node ?? "");
  }
  render();
  effects[0]();
  calls[0].reject({response:{status:503}});
  await Promise.resolve();
  const reload = render().props.action.props.onClick;
  const old = reload(), recent = reload();
  calls[2].resolve({max_attempts:6, items:[{filename:"pair-storage.zip", version:"v2",
    destinations:[{kind:"smb", label:"SMB", attempts:1, next_at:Date.now()}]}]});
  await recent;
  calls[1].resolve({items:[]});
  await old;
  await find(render(),"Button","تلاش دوباره همین الان").props.onClick();
  const poll = timer();
  assert.match(text(render()),/ارسال‌های منتظر/);
  calls[3].reject({response:{status:503}});
  await poll;
  assert.match(text(render()),/pair-storage.zip/);
  const retry = find(render(),"Alert").props.children.find(n => n?.props?.action).props.action.props.onClick();
  calls[4].resolve({max_attempts:6, items:[{filename:"pair-storage.zip", version:"v3",
    destinations:[{kind:"smb", label:"SMB", attempts:7, paused:true, next_at:null,last_error:"offline"}]}]});
  await retry;
  assert.match(text(render()),/تلاش خودکار متوقف شده است/);
  assert.match(text(render()),/offline/);
  const click = find(render(),"Button","حذف از صف").props.onClick;
  click();
  const dialog = find(render(),"NoteDialog").props;
  assert.ok(dialog.open && dialog.hideNote);
  assert.match(text(dialog.warning),/pair-storage.zip/);
  assert.match(text(dialog.warning),/SMB/);
  assert.match(text(dialog.warning),/بازگشت/);
  dialog.onClose();
  assert.equal(find(render(),"NoteDialog").props.open,false);
  assert.equal(discarded.length,0);
  click();
  const pending = find(render(),"NoteDialog").props.onConfirm();
  await Promise.resolve();
  calls[5].reject({response:{status:403}});
  await pending;
  assert.deepEqual(discarded,[["pair-storage.zip","v3"]]);
  assert.match(render().props.children,/مجاز نیست/);
});
