"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

class MockRange {
  constructor(sheet, row, column, rowCount, columnCount) {
    this.sheet = sheet;
    this.row = row;
    this.column = column;
    this.rowCount = rowCount;
    this.columnCount = columnCount;
  }

  getValues() {
    const result = [];
    for (let rowOffset = 0; rowOffset < this.rowCount; rowOffset += 1) {
      const values = [];
      for (let columnOffset = 0; columnOffset < this.columnCount; columnOffset += 1) {
        const row = this.sheet.rows[this.row - 1 + rowOffset] || [];
        const value = row[this.column - 1 + columnOffset];
        values.push(value === undefined ? "" : value);
      }
      result.push(values);
    }
    return result;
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

  setFontWeight() {
    return this;
  }
}

class MockSheet {
  constructor(name) {
    this.name = name;
    this.rows = [];
  }

  getLastRow() {
    return this.rows.length;
  }

  getRange(row, column, rowCount, columnCount) {
    return new MockRange(this, row, column, rowCount, columnCount);
  }

  setFrozenRows() {}
}

class MockSpreadsheet {
  constructor() {
    this.sheets = {};
  }

  getSheetByName(name) {
    return this.sheets[name] || null;
  }

  insertSheet(name) {
    const sheet = new MockSheet(name);
    this.sheets[name] = sheet;
    return sheet;
  }
}

const spreadsheet = new MockSpreadsheet();
const properties = {
  SPREADSHEET_ID: "test-spreadsheet",
  API_TOKEN: "test-secret-token-with-at-least-24-characters"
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
        getProperty(name) {
          return properties[name] || null;
        },
        setProperty(name, value) {
          properties[name] = String(value);
        }
      };
    }
  },
  SpreadsheetApp: {
    openById(id) {
      assert.strictEqual(id, "test-spreadsheet");
      return spreadsheet;
    },
    flush() {}
  },
  LockService: {
    getScriptLock() {
      return {
        waitLock() {
          lockDepth += 1;
        },
        releaseLock() {
          lockDepth -= 1;
        }
      };
    }
  },
  Utilities: {
    formatDate() {
      return "2026-11-12T20:00:00.000+07:00";
    }
  },
  ContentService: {
    MimeType: { JSON: "application/json" },
    createTextOutput(text) {
      return {
        text,
        setMimeType() {
          return this;
        }
      };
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

function post(action, payload, requestId, token = properties.API_TOKEN) {
  const output = context.doPost({
    postData: {
      contents: JSON.stringify({
        action,
        api_token: token,
        request_id: requestId,
        payload
      })
    }
  });
  return JSON.parse(output.text);
}

const setup = context.setupSmartAttendance();
assert.strictEqual(setup.ready, true);
assert.strictEqual(lockDepth, 0);
assert.strictEqual(Object.keys(setup.sheets).length, 8);

const createRequest = "9feaf388-0c82-4b12-9d8f-a0da16467b81";
const created = post(
  "employees.create",
  { employee_code: "NV001", full_name: "Demo User", active: true },
  createRequest
);
assert.strictEqual(created.success, true);
assert.strictEqual(created.data.id, 1);
assert.strictEqual(created.data.employee_code, "NV001");
assert.strictEqual(lockDepth, 0);

const replay = post(
  "employees.create",
  { employee_code: "CHANGED", full_name: "Ignored" },
  createRequest
);
assert.deepStrictEqual(replay, created);
assert.strictEqual(spreadsheet.sheets.Employees.rows.length, 2);

const duplicate = post(
  "employees.create",
  { employee_code: "nv001", full_name: "Duplicate" },
  "84b173f2-67d2-4bb6-89ae-ec56b0e19ca8"
);
assert.strictEqual(duplicate.success, false);
assert.strictEqual(duplicate.error.code, "EMPLOYEE_CODE_EXISTS");

const listed = post(
  "employees.list",
  { page: 1, page_size: 20 },
  "e693686c-8c8b-4d1d-a8fb-b52bd32e31df"
);
assert.strictEqual(listed.success, true);
assert.strictEqual(listed.data.total, 1);

const updated = post(
  "employees.update",
  { employee_id: 1, full_name: "Updated User", active: false },
  "c9e52edf-2474-4112-a4b1-bc112aeaf264"
);
assert.strictEqual(updated.success, true);
assert.strictEqual(updated.data.full_name, "Updated User");
assert.strictEqual(updated.data.active, false);

const unauthorized = post(
  "employees.list",
  {},
  "f717d344-57c6-452c-bd88-af0a9a2f7a37",
  "wrong-token"
);
assert.strictEqual(unauthorized.success, false);
assert.strictEqual(unauthorized.error.code, "UNAUTHORIZED");

const publicHealth = JSON.parse(context.doGet({ parameter: { action: "health" } }).text);
assert.strictEqual(publicHealth.success, true);
assert.strictEqual(publicHealth.data.setup_ready, true);
assert.strictEqual(lockDepth, 0);

console.log("APPS_SCRIPT_STAGE4_TESTS_OK");
