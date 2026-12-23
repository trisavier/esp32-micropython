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
  RegExp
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
      full_name: "Stage 8 User",
      active: true
    },
    {
      employee_id: 13,
      employee_code: "NV013",
      full_name: "Other User",
      active: true
    }
  ],
  Devices: [
    {
      device_id: "esp32-s3-cam-01",
      name: "Main Device",
      active: true,
      status: "UNKNOWN"
    }
  ],
  FingerprintCredentials: [],
  AccessEvents: []
};

let employeeReads = 0;
context.readRecords_ = (sheetName) => {
  if (sheetName === "Employees") employeeReads += 1;
  return records[sheetName] || [];
};
context.appendRecord_ = (sheetName, record) => {
  records[sheetName].push({ ...record, _row_number: records[sheetName].length + 2 });
};
context.writeRecord_ = () => {};
context.isoNow_ = () => "2026-11-15T08:00:00.000+07:00";
context.SpreadsheetApp = { flush() {} };
context.runIdempotentWrite_ = (_requestId, _action, callback) => callback();

const credentialId = "11111111-1111-4111-8111-111111111111";
const bound = context.routeAction_(
  "fingerprints.bind",
  { employee_id: 12, device_id: "esp32-s3-cam-01", finger_id: 7 },
  credentialId
);
assert.strictEqual(bound.credential_id, credentialId);
assert.strictEqual(bound.employee_id, 12);
assert.strictEqual(bound.finger_id, 7);
assert.strictEqual(bound.active, true);
assert.strictEqual(records.FingerprintCredentials.length, 1);

const replayWithNewRequest = context.routeAction_(
  "fingerprints.bind",
  { employee_id: 12, device_id: "esp32-s3-cam-01", finger_id: 7 },
  "22222222-2222-4222-8222-222222222222"
);
assert.strictEqual(replayWithNewRequest.credential_id, credentialId);
assert.strictEqual(records.FingerprintCredentials.length, 1);

const resolved = context.routeAction_(
  "fingerprints.resolve",
  { device_id: "esp32-s3-cam-01", finger_id: 7 },
  "33333333-3333-4333-8333-333333333333"
);
assert.strictEqual(resolved.employee.id, 12);
assert.strictEqual(resolved.employee.employee_code, "NV012");

const grantedEventId = "66666666-6666-4666-8666-666666666666";
employeeReads = 0;
const granted = context.routeAction_(
  "access.process_fingerprint",
  {
    event_id: grantedEventId,
    device_id: "esp32-s3-cam-01",
    finger_id: 7
  },
  grantedEventId
);
assert.strictEqual(granted.access_result, "GRANTED");
assert.strictEqual(employeeReads, 1);
assert.strictEqual(granted.door_action, "UNLOCK");
assert.strictEqual(granted.employee.id, 12);
assert.strictEqual(records.AccessEvents.length, 1);
assert.strictEqual(records.AccessEvents[0].result, "GRANTED");
assert.strictEqual(records.AccessEvents[0].uid_normalized, "FINGERPRINT:7");

const grantedReplay = context.routeAction_(
  "access.process_fingerprint",
  {
    event_id: grantedEventId,
    device_id: "esp32-s3-cam-01",
    finger_id: 7
  },
  grantedEventId
);
assert.strictEqual(grantedReplay.access_result, "GRANTED");
assert.strictEqual(records.AccessEvents.length, 1);

assert.throws(
  () => context.routeAction_(
    "fingerprints.bind",
    { employee_id: 13, device_id: "esp32-s3-cam-01", finger_id: 7 },
    "44444444-4444-4444-8444-444444444444"
  ),
  (error) => error.code === "FINGERPRINT_SLOT_CONFLICT"
);

records.FingerprintCredentials[0].active = false;
const deniedEventId = "77777777-7777-4777-8777-777777777777";
const denied = context.routeAction_(
  "access.process_fingerprint",
  {
    event_id: deniedEventId,
    device_id: "esp32-s3-cam-01",
    finger_id: 7
  },
  deniedEventId
);
assert.strictEqual(denied.access_result, "DENIED");
assert.strictEqual(denied.reason, "FINGERPRINT_INACTIVE");
assert.strictEqual(denied.door_action, "KEEP_LOCKED");
assert.strictEqual(records.AccessEvents.length, 2);

assert.throws(
  () => context.routeAction_(
    "fingerprints.resolve",
    { device_id: "esp32-s3-cam-01", finger_id: 7 },
    "55555555-5555-4555-8555-555555555555"
  ),
  (error) => error.code === "FINGERPRINT_INACTIVE"
);

console.log("APPS_SCRIPT_STAGE9_FINGERPRINT_ACCESS_TESTS_OK");
