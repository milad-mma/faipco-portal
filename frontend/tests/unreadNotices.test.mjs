import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = path => readFileSync(new URL("../src/" + path, import.meta.url), "utf8");

test("dashboard unread count and both gate buttons use the same filtered route", () => {
  for (const file of ["pages/PersonalDashboardPage.jsx", "components/AccessGateDialog.jsx", "components/AccessGateNotice.jsx"]) {
    assert.ok(source(file).includes('"/notices?unread=1"'), file);
  }
  assert.ok(source("pages/PersonalDashboardPage.jsx").includes('navigate("/notices")'));
});

test("inbox sends unread_only only on request, preserving pagination and archive scope", async () => {
  const calls = [];
  const api = { get: async (url, config) => { calls.push([url, config.params]); return { data: {} }; } };
  const module = source("api/notices.js").replace('import { apiClient } from "./client";', 'let apiClient; export const inject = client => { apiClient = client; };');
  const notices = await import("data:text/javascript;base64," + Buffer.from(module).toString("base64"));
  notices.inject(api);
  await notices.fetchMyNotices({page: 2, unreadOnly: true, archived: "all"});
  await notices.fetchMyNotices({noticeType: "payroll"});
  assert.deepEqual(calls[0], ["/notices/me", {page:2, page_size:10, unread_only:true, archived:"all", notice_type:undefined}]);
  assert.equal(calls[1][1].unread_only, undefined);
  assert.equal(calls[1][1].notice_type, "payroll");
});

test("direct notice fetch uses one detail request and rejects a different notice", async () => {
  const calls = [];
  const module = source("api/notices.js").replace('import { apiClient } from "./client";', 'let apiClient; export const inject = client => { apiClient = client; };');
  const notices = await import("data:text/javascript;base64," + Buffer.from(module).toString("base64"));
  const data = {id:347, title:"title", body:"body"};
  notices.inject({get:async url => { calls.push(url); return { data }; }});
  assert.equal(await notices.fetchReceivedNotice("347"), data);
  assert.deepEqual(calls, ["/notices/347"]);
  await assert.rejects(notices.fetchReceivedNotice("348"), /Invalid notice/);
});
