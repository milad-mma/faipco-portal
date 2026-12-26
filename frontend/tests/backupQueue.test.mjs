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
  let cursor, accepted = false, prompt;
  const api = {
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
    react, "react/jsx-runtime": await import("react/jsx-runtime"),
    "@mui/material": new Proxy({}, {get: (_, key) => key}),
    "@mui/icons-material/ReplayOutlined": "icon",
    "../utils/searchText": {toPersianDigits:String}, "../api/backup":api,
  };
  const mod = {};
  new Function("module","require","window",code)(mod, k => imports[k], {
    confirm(message) { prompt = message; return accepted; },
  });
  const render = () => {
    cursor = effects.length = 0;
    return mod.exports.default({});
  };
  function button(node) {
    if (!React.isValidElement(node)) return;
    if (node.type === "Button" && node.props.children === "حذف از صف") return node;
    return React.Children.toArray(node.props.children).map(button).find(Boolean);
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
  const click = button(render()).props.onClick;
  await click();
  assert.match(prompt,/pair-storage.zip/);
  assert.match(prompt,/SMB/);
  assert.match(prompt,/بازگشت/);
  assert.equal(discarded.length,0);
  accepted = true;
  const pending = click();
  await Promise.resolve();
  calls[3].reject({response:{status:403}});
  await pending;
  assert.deepEqual(discarded,[["pair-storage.zip","v2"]]);
  assert.match(render().props.children,/مجاز نیست/);
});
