"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

class MockRange {
  constructor(sheet, row, column, rowCount, columnCount) {
    Object.assign(this, { sheet, row, column, rowCount, columnCount });
  }

  getValues() {
    return Array.from({ length: this.rowCount }, (_unused, rowOffset) =>
      Array.from({ length: this.columnCount }, (_empty, columnOffset) => {
        const row = this.sheet.rows[this.row - 1 + rowOffset] || [];
        const absoluteColumn = this.column - 1 + columnOffset;
        const value = row[absoluteColumn];
        const header = this.sheet.rows[0]?.[absoluteColumn];
        if (
          this.sheet.name === "AttendanceEvents" &&
          this.row > 1 &&
          typeof value === "string" &&
          header === "attendance_date" &&
          /^\d{4}-\d{2}-\d{2}$/.test(value)
        ) {
          return new Date(`${value}T00:00:00+07:00`);
        }
        return value === undefined ? "" : value;
      })
    );
  }

  setValues(values) {
    for (let rowOffset = 0; rowOffset < this.rowCount; rowOffset += 1) {
      const rowIndex = this.row - 1 + rowOffset;
      while (this.sheet.rows.length <= rowIndex) this.sheet.rows.push([]);
      for (let columnOffset = 0; columnOffset < this.columnCount; columnOffset += 1) {
        this.sheet.rows[rowIndex][this.column - 1 + columnOffset] =
          values[rowOffset][columnOffset];
      }
    }
    return this;
  }

  setFontWeight() { return this; }
}

class MockSheet {
  constructor(name) { this.name = name; this.rows = []; }
  getLastRow() { return this.rows.length; }
  getRange(row, column, rowCount, columnCount) {
    return new MockRange(this, row, column, rowCount, columnCount);
  }
  setFrozenRows() {}
}

class MockSpreadsheet {
  constructor() { this.sheets = {}; }
  getSheetByName(name) { return this.sheets[name] || null; }
  insertSheet(name) {
    const sheet = new MockSheet(name);
    this.sheets[name] = sheet;
    return sheet;
  }
}

function pad(value, width = 2) { return String(value).padStart(width, "0"); }

function formatVietnam(date, _timezone, pattern) {
  const local = new Date(date.getTime() + 7 * 60 * 60 * 1000);
  const year = local.getUTCFullYear();
  const month = pad(local.getUTCMonth() + 1);
  const day = pad(local.getUTCDate());
  const hour = pad(local.getUTCHours());
  const minute = pad(local.getUTCMinutes());
  const second = pad(local.getUTCSeconds());
  const millisecond = pad(local.getUTCMilliseconds(), 3);
  if (pattern === "yyyy-MM-dd") return `${year}-${month}-${day}`;
  if (pattern === "HH") return hour;
  if (pattern === "mm") return minute;
  if (pattern === "yyyy-MM-dd'T'HH:mm:ss.SSSXXX") {
    return `${year}-${month}-${day}T${hour}:${minute}:${second}.${millisecond}+07:00`;
  }
  throw new Error(`Unsupported date format ${pattern}`);
}

const spreadsheet = new MockSpreadsheet();
const properties = {
  SPREADSHEET_ID: "test-spreadsheet",
  API_TOKEN: "test-secret-token-with-at-least-24-characters",
  SHIFT_START: "08:00",
  SHIFT_END: "17:00",
  DUPLICATE_WINDOW_SECONDS: "30"
};
let lockDepth = 0;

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
  PropertiesService: {
    getScriptProperties() {
      return {
        getProperty(name) { return properties[name] || null; },
        setProperty(name, value) { properties[name] = String(value); }
      };
    }
  },
  SpreadsheetApp: {
    openById(id) { assert.strictEqual(id, "test-spreadsheet"); return spreadsheet; },
    flush() {}
  },
  LockService: {
    getScriptLock() {
      return {
        waitLock() { lockDepth += 1; },
        releaseLock() { lockDepth -= 1; }
      };
    }
  },
  Utilities: { formatDate: formatVietnam },
  ContentService: {
    MimeType: { JSON: "application/json" },
    createTextOutput(text) {
      return { text, setMimeType() { return this; } };
    }
  }
});

const root = process.cwd();
const setupSource = fs.readFileSync(path.join(root, "google_apps_script", "Setup.gs"), "utf8");
const codeSource = fs.readFileSync(path.join(root, "google_apps_script", "Code.gs"), "utf8");
vm.runInContext(`${setupSource}\n${codeSource}`, context);

function post(action, payload, requestId) {
  const output = context.doPost({
    postData: {
      contents: JSON.stringify({
        action,
        api_token: properties.API_TOKEN,
        request_id: requestId,
        payload
      })
    }
  });
  return JSON.parse(output.text);
}

context.setupSmartAttendance();
const device = context.setupStage5DemoDevice();
assert.strictEqual(device.device_id, "esp32-s3-cam-01");
assert.strictEqual(device.active, true);

const employee = post(
  "employees.create",
  { employee_code: "S5NV001", full_name: "Stage 5 User", active: true },
  "11111111-1111-4111-8111-111111111111"
);
assert.strictEqual(employee.success, true);

const checkInEvent = "22222222-2222-4222-8222-222222222222";
const readCounts = {};
const readRecords = context.readRecords_;
context.readRecords_ = (sheet) => {
  readCounts[sheet] = (readCounts[sheet] || 0) + 1;
  return readRecords(sheet);
};
context.nowDate_ = () => new Date("2026-11-13T01:05:00.000Z");
const checkIn = post(
  "attendance.process",
  {
    event_id: checkInEvent,
    employee_id: employee.data.id,
    device_id: device.device_id,
    source: "face",
    confidence: 0.91
  },
  checkInEvent
);
assert.strictEqual(checkIn.success, true);
assert.strictEqual(readCounts.AttendanceEvents, 1);
assert.strictEqual(readCounts.Employees, 1);
assert.strictEqual(readCounts.Devices, 1);
context.readRecords_ = readRecords;
assert.strictEqual(checkIn.data.attendance_action, "CHECK_IN");
assert.strictEqual(checkIn.data.late_minutes, 5);
assert.strictEqual(checkIn.data.working_minutes, null);

context.nowDate_ = () => new Date("2026-11-13T05:00:00.000Z");
const replay = post(
  "attendance.process",
  {
    event_id: checkInEvent,
    employee_id: employee.data.id,
    device_id: device.device_id,
    source: "face",
    confidence: 0.91
  },
  checkInEvent
);
assert.deepStrictEqual(replay, checkIn);

context.nowDate_ = () => new Date("2026-11-13T01:05:29.000Z");
const duplicate = post(
  "attendance.process",
  {
    event_id: "33333333-3333-4333-8333-333333333333",
    employee_id: employee.data.id,
    device_id: device.device_id,
    source: "fingerprint",
    confidence: null
  },
  "33333333-3333-4333-8333-333333333333"
);
assert.strictEqual(duplicate.success, false);
assert.strictEqual(duplicate.error.code, "DUPLICATE_ATTENDANCE");

const checkOutEvent = "44444444-4444-4444-8444-444444444444";
context.nowDate_ = () => new Date("2026-11-13T09:45:00.000Z");
const checkOut = post(
  "attendance.process",
  {
    event_id: checkOutEvent,
    employee_id: employee.data.id,
    device_id: device.device_id,
    source: "fingerprint",
    confidence: null
  },
  checkOutEvent
);
assert.strictEqual(checkOut.success, true);
assert.strictEqual(checkOut.data.attendance_action, "CHECK_OUT");
assert.strictEqual(checkOut.data.early_leave_minutes, 15);
assert.strictEqual(checkOut.data.working_minutes, 520);

context.nowDate_ = () => new Date("2026-11-13T10:30:00.000Z");
const third = post(
  "attendance.process",
  {
    event_id: "55555555-5555-4555-8555-555555555555",
    employee_id: employee.data.id,
    device_id: device.device_id,
    source: "face",
    confidence: 0.88
  },
  "55555555-5555-4555-8555-555555555555"
);
assert.strictEqual(third.success, false);
assert.strictEqual(third.error.code, "ATTENDANCE_ALREADY_COMPLETED");

const history = post(
  "attendance.list",
  { employee_id: employee.data.id, date_from: "2026-11-13", date_to: "2026-11-13" },
  "66666666-6666-4666-8666-666666666666"
);
assert.strictEqual(history.success, true);
assert.strictEqual(history.data.total, 2);
assert.strictEqual(history.data.items[0].attendance_action, "CHECK_OUT");

const faceBase64 = `${"A".repeat(682)}==`;
const faceProfiles = [
  ["81111111-1111-4111-8111-111111111111", 1],
  ["82222222-2222-4222-8222-222222222222", 2],
  ["83333333-3333-4333-8333-333333333333", 3]
].map(([profileId, profileIndex]) => ({
  profile_id: profileId,
  profile_index: profileIndex,
  embedding_base64: faceBase64
}));
const faceEnrollment = post(
  "faces.replace",
  {
    employee_id: employee.data.id,
    enrollment_id: "88888888-8888-4888-8888-888888888888",
    model_name: "opencv-sface-2021dec",
    profiles: faceProfiles
  },
  "89999999-9999-4999-8999-999999999999"
);
assert.strictEqual(faceEnrollment.success, true);
assert.strictEqual(faceEnrollment.data.accepted_images, 3);

const activeFaces = post(
  "faces.list_active",
  { model_name: "opencv-sface-2021dec" },
  "8aaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
);
assert.strictEqual(activeFaces.success, true);
assert.strictEqual(activeFaces.data.total, 3);
assert.strictEqual(activeFaces.data.items[0].employee_id, employee.data.id);

const faceDelete = post(
  "faces.delete",
  { employee_id: employee.data.id },
  "8bbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
);
assert.strictEqual(faceDelete.success, true);
assert.strictEqual(faceDelete.data.deleted_profiles, 3);
const faceDeleteAgain = post(
  "faces.delete",
  { employee_id: employee.data.id },
  "8ccccccc-cccc-4ccc-8ccc-cccccccccccc"
);
assert.strictEqual(faceDeleteAgain.data.deleted_profiles, 0);
assert.strictEqual(spreadsheet.sheets.FaceProfiles.rows.length, 4);
assert.strictEqual(
  post(
    "faces.list_active",
    { model_name: "opencv-sface-2021dec" },
    "8ddddddd-dddd-4ddd-8ddd-dddddddddddd"
  ).data.total,
  0
);

const devices = post(
  "devices.list",
  { active: true },
  "77777777-7777-4777-8777-777777777777"
);
assert.strictEqual(devices.success, true);
assert.strictEqual(devices.data.total, 1);
assert.strictEqual(lockDepth, 0);
console.log("APPS_SCRIPT_STAGE5_TESTS_OK");
console.log("APPS_SCRIPT_STAGE6_FACE_STORAGE_TESTS_OK");
