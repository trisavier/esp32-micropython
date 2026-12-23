"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const context = vm.createContext({
  console,
  Date,
  JSON,
  Math,
  Number,
  Object,
  String,
  Array,
  Error,
  RegExp,
  Utilities: {
    formatDate(value) {
      const vietnamTime = new Date(new Date(value).getTime() + 7 * 60 * 60 * 1000);
      return vietnamTime.toISOString().slice(0, 10);
    }
  }
});
const root = process.cwd();
const setupSource = fs.readFileSync(
  path.join(root, "google_apps_script", "Setup.gs"),
  "utf8"
);
const codeSource = fs.readFileSync(
  path.join(root, "google_apps_script", "Code.gs"),
  "utf8"
);
vm.runInContext(`${setupSource}\n${codeSource}`, context);

const records = {
  Employees: [
    {
      employee_id: 12,
      employee_code: "NV012",
      full_name: "Stage 11 User",
      active: true
    }
  ],
  AccessEvents: [
    {
      event_id: "11111111-1111-4111-8111-111111111111",
      employee_id: 12,
      device_id: "esp32-s3-cam-01",
      uid_normalized: "FINGERPRINT:7",
      result: "GRANTED",
      reason: "AUTHORIZED_FINGERPRINT",
      event_time: "2026-11-22T09:10:00.000+07:00",
      execution_status: "AUTHORIZED_PENDING_ACTUATOR"
    },
    {
      event_id: "22222222-2222-4222-8222-222222222222",
      employee_id: "",
      device_id: "esp32-s3-cam-01",
      uid_normalized: "FINGERPRINT:99",
      result: "DENIED",
      reason: "FINGERPRINT_NOT_REGISTERED",
      event_time: "2026-11-21T10:00:00.000+07:00",
      execution_status: "NOT_EXECUTED"
    }
  ]
};

let employeeReads = 0;
context.readRecords_ = (sheetName) => {
  if (sheetName === "Employees") employeeReads += 1;
  return records[sheetName] || [];
};

const all = context.routeAction_(
  "access.list",
  { page: 1, page_size: 20 },
  "33333333-3333-4333-8333-333333333333"
);
assert.strictEqual(all.total, 2);
assert.strictEqual(all.items[0].access_result, "GRANTED");
assert.strictEqual(all.items[0].employee.full_name, "Stage 11 User");
assert.strictEqual(all.items[1].employee, null);
assert.strictEqual(all.items[1].finger_id, 99);

const denied = context.routeAction_(
  "access.list",
  { access_result: "DENIED", date_from: "2026-11-21", date_to: "2026-11-21" },
  "44444444-4444-4444-8444-444444444444"
);
assert.strictEqual(denied.total, 1);
assert.strictEqual(denied.items[0].door_action, "KEEP_LOCKED");
assert.strictEqual(employeeReads, 1);

records.AccessEvents.push({
  ...records.AccessEvents[0],
  event_id: "66666666-6666-4666-8666-666666666666"
});
records.Employees[0] = { ...records.Employees[0], full_name: "Updated name" };
employeeReads = 0;
const filtered = context.listAccessEvents_({ employee_id: 12 });
assert.strictEqual(filtered.total, 2);
assert.strictEqual(employeeReads, 1);
assert.ok(filtered.items.every(item => item.employee.full_name === "Updated name"));
assert.throws(
  () => context.listAccessEvents_({ employee_id: 13 }),
  (error) => error.code === "EMPLOYEE_NOT_FOUND"
);

assert.throws(
  () => context.routeAction_(
    "access.list",
    { access_result: "UNKNOWN" },
    "55555555-5555-4555-8555-555555555555"
  ),
  (error) => error.code === "VALIDATION_ERROR"
);

console.log("APPS_SCRIPT_STAGE11_ACCESS_LIST_TESTS_OK");
