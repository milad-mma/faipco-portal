import test from "node:test";
import assert from "node:assert/strict";
import { deviceStatus, overallStatus } from "../src/utils/trackingStatus.js";

test("verified clicks override old transport errors, receipts alone do not", () => {
  for (const source of ["dispatch", "office"]) {
    const row = { source, user_id: 5, status: source === "office" ? "sent" : "accepted", received_count: 1 };
    assert.equal(overallStatus(row), "device_received");
    assert.equal(overallStatus(row, {clicked:true, job_status:"failed"}), "clicked");
    assert.equal(overallStatus({...row,clicked:true}), "clicked");
  }
  assert.equal(deviceStatus({opened_at:"now",status:"failed"}),"clicked");
  assert.equal(deviceStatus({received_at:"now",status:"accepted"}),"device_received");
});

test("one clicked device does not confirm a group", () => {
  assert.equal(overallStatus({multiple_users:true, status:"partial",opened_count:1},
    {clicked:false,items:[{opened_at:"now"}],target_count:2}), "partial");
});
