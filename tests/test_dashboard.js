"use strict";

// Run with node --test tests/test_dashboard.js. No hardware or live Sheets needed.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const root = path.join(__dirname, "..", "backend", "static");
const template = name => fs.readFileSync(path.join(root, name), "utf8").replace(/\r\n/g, "\n");
const script = html => html.match(/<script>([\s\S]+?)<\/script>/)[1];

const enrollmentHtml = template("face_enrollment.html");
function enrollment() {
  let component;
  vm.runInNewContext(script(enrollmentHtml), {
    Vue: { createApp(options) {
      component = options;
      return { mount(selector) { assert.equal(selector, "#enrollment"); } };
    } },
    FormData, URL
  });
  const page = Object.assign(component.data(), component.methods, {
    $refs: {}, employees: [{ id: 1, full_name: "A" }, { id: 2, full_name: "B" }]
  });
  for (const [name, get] of Object.entries(component.computed)) Object.defineProperty(page, name, { get });
  return { page, watch: component.watch };
}

test("standalone enrollment compiles using the local Vue build and links back to reports", () => {
  assert.match(enrollmentHtml, /<script src="\/static\/vue\.global\.prod\.js">/);
  assert.match(enrollmentHtml, /href="\/attendance-report"/);
  assert.doesNotMatch(enrollmentHtml, /<script src="https?:|:1880|:8000/);
  const context = vm.createContext({});
  vm.runInContext(template("vue.global.prod.js"), context);
  const markup = enrollmentHtml.match(/<div id="enrollment" v-cloak>([\s\S]*)<\/div>\n<script src=/)[1];
  // Vue's default decoder requires a browser DOM.
  const render = context.Vue.compile(markup, { decodeEntities: text => text.replaceAll("&amp;", "&") });
  assert.equal(typeof render, "function");
});

test("creating an employee selects their new ID for the multipart face upload", async () => {
  const { page } = enrollment();
  const calls = [];
  page.requestJson = async (url, options) => {
    calls.push({ url, ...options });
    return url.endsWith("/employees") ? { id: 3, ...JSON.parse(options.body) } :
      { employee_id: 3, accepted_images: 3 };
  };
  page.newEmployeeCode = "NV03";
  page.newEmployeeName = "Nguyễn Văn Minh";
  await page.createEmployee();
  assert.equal(page.employeeId, "3");
  assert.equal(calls[0].url, "/api/v1/employees");
  assert.deepEqual(JSON.parse(calls[0].body), { employee_code: "NV03", full_name: "Nguyễn Văn Minh", active: true });
  const names = ["front.jpg", "left.png", "right.webp"];
  page.onFiles({ target: { files: names.map(name => new File(["test"], name)) } });
  assert.equal(page.canSubmit, true);
  await page.enroll();
  assert.equal(calls[1].url, "/api/v1/faces/enroll");
  assert.equal(calls[1].method, "POST");
  assert.equal(calls[1].body.get("employee_id"), "3");
  assert.deepEqual(calls[1].body.getAll("files").map(file => file.name), names);
  assert.equal(page.ok, true);
  assert.equal(page.previewUrls.length, 0);
});

test("photo slots accumulate separately picked and dropped images without duplicates or overflow", () => {
  const { page } = enrollment();
  page.selectEmployee(1);
  const photos = Array.from({ length: 6 }, (_, i) => new File(["test"], i + ".jpg"));
  page.onFiles({ target: { files: [photos[0]] } });
  page.onDrop({ dataTransfer: { files: [photos[0], photos[1]] } });
  assert.equal(page.files.length, 2);
  assert.equal(page.canSubmit, false);
  page.onFiles({ target: { files: photos.slice(2) } });
  assert.equal(page.files.length, 5);
  assert.equal(page.files[0], photos[0]);
  assert.equal(page.canSubmit, true);
  page.removeFile(0);
  page.onFiles({ target: { files: [photos[5]] } });
  assert.equal(page.files[4], photos[5]);
  assert.equal(page.previewUrls.length, 5);
  page.clearFiles();
  assert.equal(page.previewUrls.length, 0);
});

test("enrollment checks MQTT status, waits for the device and binds its confirmed slot", async () => {
  const { page } = enrollment();
  page.selectEmployee(2);
  page.fingerId = 6;
  const device = page.fingerprintDeviceId;
  const base = "/api/v1/devices/" + device;
  const calls = [];
  page.requestJson = async (url, opts = {}) => {
    calls.push([url, opts.body && JSON.parse(opts.body)]);
    if (url.endsWith("mqtt-status")) return { device_id: device, status: "ONLINE" };
    if (url.endsWith("enroll-fingerprint")) return { command_id: "cmd" };
    if (url.endsWith("/cmd")) return {
      device_id: device, command_id: "cmd", status: "COMPLETED", result: { finger_id: 6 }
    };
    return {};
  };
  await page.loadDeviceStatus();
  assert.equal(page.deviceOnline, true);
  await page.enrollFingerprint();
  assert.equal(page.fingerprintOk, true);
  assert.deepEqual(calls, [
    [base + "/mqtt-status", undefined],
    [base + "/commands/enroll-fingerprint", { finger_id: 6 }],
    [base + "/commands/cmd", undefined],
    ["/api/v1/fingerprints/credentials", { employee_id: 2, device_id: device, finger_id: 6 }]
  ]);
});

test("a pending fingerprint scan stays bound to the original employee and slot", async () => {
  const { page } = enrollment();
  page.selectEmployee(1);
  page.fingerId = 7;
  const binds = [];
  page.requestJson = async (url, opts) => {
    if (url.endsWith("/credentials")) binds.push(JSON.parse(opts.body));
    return { command_id: "test-command" };
  };
  page.waitForFingerprintCommand = async (device_id, command_id) => {
    page.selectEmployee(2);
    assert.equal(page.employeeId, "1");
    // Even a programmatic change during the await must not reassign this request.
    page.employeeId = "2";
    return { device_id, command_id, result: { finger_id: 7 } };
  };
  await page.enrollFingerprint();
  assert.deepEqual(binds, [{ employee_id: 1, device_id: page.fingerprintDeviceId, finger_id: 7 }]);
  page.waitForFingerprintCommand = async (device_id, command_id) =>
    ({ device_id, command_id, result: { finger_id: 8 } });
  await page.enrollFingerprint();
  assert.equal(page.fingerprintOk, false);
  assert.equal(binds.length, 1);
  assert.equal(page.employeeLocked, false);
  page.fingerId = "";
  assert.equal(page.canEnrollFingerprint, false);
});

test("employee list spans all pages and changing employee discards the previous face selection", async () => {
  const { page, watch } = enrollment();
  page.requestJson = async url => ({
    items: url.includes("page=1&") ? [{ id: 1 }] : [{ id: 2 }], total: 2
  });
  await page.loadEmployees();
  assert.equal(page.employees.length, 2);
  assert.equal(page.employeeId, "");
  page.selectEmployee(2);
  page.files = ["a", "b", "c"];
  assert.equal(page.canSubmit, true);
  page.selectEmployee(1);
  watch.employeeId.call(page, page.employeeId, "2");
  assert.equal(page.files.length, 0);
  assert.equal(page.canSubmit, false);
});

function deletionPage(configured = true) {
  const { page } = enrollment();
  const employee = { id: 1, employee_code: "NV01", full_name: "A", active: true, updated_at: "2026-12-24T08:00:00+07:00" };
  page.employees[0] = employee;
  page.selectEmployee(1);
  page.$nextTick = run => run();
  page.$refs = {
    deleteDialog: { showModal() { this.open = true; }, close() { this.open = false; } },
    deletePassword: { value: "", focus() {} }, deleteRepeat: { value: "" }
  };
  const calls = [];
  page.requestJson = async (path, options) => {
    if (path.endsWith("/admin-status")) return { configured };
    if (!options.method) return employee;
    calls.push({ path, ...options });
    return options.method === "DELETE" ? { employee_id: 1, archived: true } : { configured: true };
  };
  return { page, employee, calls };
}

test("employee removal locks selection and requires a separate confirmation after password setup", async () => {
  const { page, employee, calls } = deletionPage(false);
  page.files = ["one", "two", "three"];
  await page.openEmployeeDelete();
  assert.equal(page.deleteTarget.phase, "setup");
  page.selectEmployee(2);
  assert.equal(page.employeeId, "1");
  page.$refs.deletePassword.value = page.$refs.deleteRepeat.value = "demo password";
  await page.submitEmployeeDelete();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].path, "/api/v1/attendance/admin-setup");
  assert.equal(page.deleteTarget.phase, "confirm");
  assert.equal(page.$refs.deletePassword.value, "");
  assert.equal(page.employees.length, 2);
  page.$refs.deletePassword.value = "demo password";
  await Promise.all([page.submitEmployeeDelete(), page.submitEmployeeDelete()]);
  assert.equal(calls.length, 2);
  const command = calls[1];
  assert.equal(command.path, "/api/v1/employees/1");
  assert.equal(command.method, "DELETE");
  assert.equal(command.headers["X-Attendance-Admin"], "1");
  assert.equal(command.mode, "same-origin");
  assert.equal(command.redirect, "error");
  assert.deepEqual(JSON.parse(command.body), {
    employee_code: "NV01", updated_at: employee.updated_at, password: "demo password"
  });
  assert.equal(page.files.length, 0);
  assert.equal(page.employeeId, "");
  assert.equal(page.employees.length, 1);
  assert.equal(page.employees[0].id, 2);
  assert.equal(page.$refs.deleteDialog.open, false);
  assert.equal(page.$refs.deletePassword.value, "");
});

test("cancelling, changing selection or failing authentication keeps employee data", async () => {
  const { page, calls } = deletionPage();
  await page.openEmployeeDelete();
  page.$refs.deletePassword.value = "discard";
  page.closeEmployeeDelete();
  assert.equal(page.$refs.deletePassword.value, "");
  await page.openEmployeeDelete();
  page.employeeId = "2";
  await page.submitEmployeeDelete();
  assert.equal(page.deleteTarget.phase, "blocked");
  assert.equal(calls.length, 0);
  page.closeEmployeeDelete();
  page.selectEmployee(1);
  await page.openEmployeeDelete();
  page.$refs.deletePassword.value = "wrong";
  page.requestJson = async () => { throw new Error("Rejected"); };
  await page.submitEmployeeDelete();
  assert.equal(page.deleteTarget.error, "Rejected");
  assert.equal(page.$refs.deletePassword.value, "");
  assert.equal(page.employeeId, "1");
  assert.equal(page.employees.length, 2);
  assert.equal(page.deleteTarget.busy, false);
});

function report({ realPages = false } = {}) {
  const fields = {};
  const context = vm.createContext({
    AbortController, URLSearchParams,
    window: { addEventListener() {} },
    document: {
      getElementById: id => fields[id] ??= {
        value: "", style: {}, addEventListener(name, handler) { this[name] = handler; },
        classList: { add() {}, toggle() {} }, focus() {},
        showModal() { this.open = true; }, close() { this.open = false; }
      },
      querySelectorAll: () => []
    }
  });
  const code = script(template("attendance_report.html"));
  new vm.Script(code);
  vm.runInContext(code.split("    initConnectionDefaults();")[0] +
    "\nthis.reportState = state;", context);
  let count = 0;
  Object.assign(context, {
    setBanner() {}, setConnectionStatus() {}, populateEmployeeSelect() {}, applyLocalSearchAndRender() {}, renderSummaryTable() {},
    fetchDeviceStatus: async () => ({}),
    fields
  });
  if (!realPages) Object.assign(context, {
    fetchAllEmployees: async () => ++count === 1 ? [{ id: 1 }] : [{ id: 1 }, { id: 2 }],
    fetchAllAttendance: async () => [{ employee_id: 1 }],
    fetchAllAccessEvents: async () => [],
    employeeRequests: () => count
  });
  return context;
}

test("the dashboard always starts on FastAPI, keeping an older sheet available only on request", async () => {
  const r = report({ realPages: true });
  const saved = {
    saReportMode: "apps_script", saReportEndpoint: "https://script.google.com/macros/s/test/exec",
    saReportToken: "test", saMinWorkMinutes: "42"
  };
  r.localStorage = { getItem: key => saved[key] ?? null, setItem(key, value) { saved[key] = value; } };
  r.window.location = { protocol: "http:", hostname: "127.0.0.1", origin: "http://127.0.0.1:8000" };
  let directReads = 0, backendReads = 0;
  r.callFastApi = async () => { backendReads++; return reportPage(1, 1); };
  r.callAppsScript = async () => { directReads++; return reportPage(1, 1); };
  r.initConnectionDefaults();
  assert.equal(r.reportState.minWorkMinutes, 42);
  assert.equal(r.normalizedFastApiBase(), "http://127.0.0.1:8000");
  assert.equal(await r.runQuery(), true);
  assert.equal(backendReads, 3);
  assert.equal(directReads, 0);
  r.fields["source-mode"].value = "apps_script";
  r.fields["source-mode"].change();
  assert.equal(r.fields["gas-url"].value, saved.saReportEndpoint);
  r.fields["apply-source-btn"].click();
  assert.equal(await r.reportState.queryPromise, true);
  assert.equal(directReads, 3);
  assert.equal(r.reportState.mode, "apps_script");
  r.initConnectionDefaults();
  assert.equal(r.reportState.mode, "fastapi");
  assert.equal(r.normalizedFastApiBase(), "http://127.0.0.1:8000");
  assert.equal(r.reportState.apiToken, "");
});

function reportPage(page, total) {
  const offset = (page - 1) * 100;
  return { page, total, page_size: 100, items: Array.from(
    { length: Math.min(100, total - offset) },
    (_, index) => ({ id: offset + index + 1, event_id: "event-" + (offset + index + 1) })
  ) };
}

function adminReport({ configured = true, out = true } = {}) {
  const r = report();
  r.window.location = { protocol: "http:", hostname: "127.0.0.1", origin: "http://127.0.0.1:8000" };
  r.reportState.localReport = true;
  r.reportState.employeeMap.set(1, { employee_code: "NV01", full_name: "Test" });
  const today = r.vietnamDateParts();
  const events = [
    { event_id: "in", employee_id: 1, event_time: today + "T08:00:00+07:00", attendance_action: "CHECK_IN" },
    { event_id: "out", employee_id: 1, event_time: today + "T17:00:00+07:00", attendance_action: "CHECK_OUT" }
  ];
  r.row = r.buildDailySummary(out ? events : events.slice(0, 1), today, today)[0];
  r.calls = [];
  r.fetchWithTimeout = async (url, options) => {
    assert.equal(options.headers["X-Attendance-Admin"], "1");
    assert.equal(options.mode, "same-origin");
    assert.equal(options.redirect, "error");
    assert.match(url, /^\/api\/v1\/attendance\//);
    const action = url.split("/").at(-1);
    r.calls.push({ action, body: options.body && JSON.parse(options.body) });
    if (r.failure) return { ok: false, json: async () => ({ success: false, error: r.failure }) };
    const data = action === "admin-status" ? { configured, today } :
      action === "admin-setup" ? { configured: true } : { deleted_count: 1, backup_file: "backup.db" };
    return { ok: true, json: async () => ({ success: true, data }) };
  };
  r.confirm = password => {
    r.fields["reset-password"].value = password;
    return r.submitReset({ preventDefault() {} });
  };
  return r;
}

test("first use requires password setup then separate confirmation, snapshotting both IDs for checkout", async () => {
  const r = adminReport({ configured: false });
  await r.openReset(r.row);
  for (const invalid of ["short", " ".repeat(12), "a".repeat(129)]) {
    r.fields["reset-repeat"].value = invalid;
    await r.confirm(invalid);
  }
  const password = "  test pass  ";
  await r.confirm(password);
  assert.equal(r.calls.length, 1);
  r.fields["reset-repeat"].value = password;
  await r.confirm(password);
  assert.deepEqual(r.calls.map(c => c.action), ["admin-status", "admin-setup"]);
  assert.deepEqual(r.calls[1].body, { password });
  assert.equal(r.fields["reset-password"].value, "");
  assert.equal(r.fields["reset-repeat"].value, "");
  r.row.event_ids.push("extra");
  r.fields["employee-filter"].value = "1";
  await r.confirm(password);
  assert.equal(r.calls[2].action, "reset-today");
  assert.deepEqual(r.calls[2].body, {
    password, employee_id: 1, scope: "CHECK_OUT", attendance_date: r.row.attendance_date,
    event_ids: ["in", "out"]
  });
  assert.equal(r.fields["employee-filter"].value, "1");
  assert.equal(r.reportState.rawEvents.length, 1);
  assert.equal(r.fields["reset-dialog"].open, false);
  assert.match(r.fields["reset-notice"].textContent, /backup\.db/);
});

test("a stale check-in cannot be resubmitted, and cancel clears the password", async () => {
  const r = adminReport({ out: false });
  await r.openReset(r.row);
  assert.equal(r.fields["reset-out-label"].hidden, true);
  r.failure = { code: "INVALID_ADMIN_PASSWORD", message: "Sai mật khẩu" };
  await r.confirm("invalid");
  assert.equal(r.fields["reset-error"].textContent, "Sai mật khẩu");
  assert.equal(r.fields["reset-password"].value, "");
  r.failure = { code: "ATTENDANCE_CHANGED", message: "Đã thay đổi" };
  await r.confirm("test password");
  assert.equal(r.calls.at(-1).body.scope, "ALL");
  assert.deepEqual(r.calls.at(-1).body.event_ids, ["in"]);
  assert.equal(r.fields["reset-submit"].hidden, true);
  await r.confirm("test password");
  assert.equal(r.calls.length, 3);
  r.fields["reset-dialog"].cancel({ preventDefault() {} });
  assert.equal(r.fields["reset-password"].value, "");
  assert.equal(r.fields["reset-dialog"].open, false);
});

test("choosing both events and submitting twice sends one deletion", async () => {
  const r = adminReport();
  await r.openReset(r.row);
  r.fields["reset-out"].checked = false;
  r.fields["reset-all"].checked = true;
  await Promise.all([r.confirm("test password"), r.submitReset({ preventDefault() {} })]);
  assert.equal(r.calls.length, 2);
  assert.equal(r.calls[1].body.scope, "ALL");
  assert.deepEqual(r.calls[1].body.event_ids, ["in", "out"]);
});

test("a LAN report explains how to manage today's records without enabling remote resets", () => {
  const r = adminReport();
  const today = r.vietnamDateParts();
  r.reportState.summaryRows = [r.row];
  assert.equal(r.showLocalResetHint(today), false);
  r.window.location = { origin: "http://192.168.137.1:8000" };
  r.reportState.localReport = false;
  assert.equal(r.showLocalResetHint(today), true);
  assert.equal(r.canResetToday(r.row), false);
  assert.equal(r.showLocalResetHint("2000-01-01"), false);
  r.reportState.mode = "demo";
  assert.equal(r.showLocalResetHint(today), false);
});

test("reset is unavailable for old dates, demo, remote hosts and configurable API destinations", async () => {
  const r = adminReport();
  await r.openReset({ ...r.row, attendance_date: "2001-01-01" });
  r.reportState.mode = "demo";
  await r.openReset(r.row);
  r.reportState.mode = "fastapi";
  r.reportState.endpointUrl = "http://localhost:8000";
  await r.openReset(r.row);
  r.reportState.endpointUrl = "";
  r.window.location = { origin: "http://192.168.1.2:8000", hostname: "192.168.1.2", protocol: "http:" };
  await r.openReset(r.row);
  assert.equal(r.calls.length, 0);
  r.window.location = { origin: "http://localhost:8000", hostname: "localhost", protocol: "http:" };
  await r.openReset(r.row);
  r.reportState.endpointUrl = "https://example.invalid";
  await r.confirm("test password");
  assert.equal(r.calls.length, 1);
});

test("large reports include employees past 5,000 and attendance/access past 10,000", async () => {
  const r = report({ realPages: true });
  r.callFastApi = async url => reportPage(Number(new URLSearchParams(url.split("?")[1]).get("page")),
    url.includes("/employees") ? 5001 : 10001);
  assert.equal(await r.refreshBeforeExport(), true);
  assert.equal(r.reportState.employees.at(-1).id, 5001);
  assert.equal(r.reportState.rawEvents.at(-1).event_id, "event-10001");
  assert.equal(r.reportState.rawAccessEvents.at(-1).event_id, "event-10001");
});

test("partial, changing or repeated pages prevent Excel export and preserve the complete report", async () => {
  const r = report({ realPages: true });
  r.reportState.mode = "apps_script";
  r.callAppsScript = async () => reportPage(1, 1);
  assert.equal(await r.runQuery(), true);
  const previous = r.reportState.rawEvents;
  let downloads = 0;
  r.triggerDownload = () => downloads++;
  for (const last of [
    { ...reportPage(2, 101), items: [] },
    reportPage(2, 102),
    { ...reportPage(2, 101), items: [{ event_id: "event-1" }] }
  ]) {
    r.callAppsScript = async (action, { page }) => action !== "attendance.list" ?
      reportPage(1, 1) : (page === 1 ? reportPage(1, 101) : last);
    let banner;
    r.setBanner = (message, kind) => { banner = { message, kind }; };
    await r.exportExcelXlsx();
    assert.equal(downloads, 0);
    assert.equal(banner.kind, "error");
    assert.match(banner.message, /trang 2/);
    assert.equal(r.reportState.rawEvents, previous);
    assert.equal(r.reportState.loading, false);
  }
});

test("an export during a poll waits for checkout, refreshing unknown employees only when needed", async () => {
  const r = report();
  assert.equal(await r.runQuery(), true);
  let finish;
  r.fetchAllAttendance = () => new Promise(resolve => { finish = resolve; });
  const pending = r.runQuery({ silent: true });
  const exporting = r.refreshBeforeExport();
  finish([{ employee_id: 1, attendance_action: "CHECK_OUT" }]);
  assert.equal(await pending, true);
  assert.equal(await exporting, true);
  assert.equal(r.reportState.rawEvents[0].attendance_action, "CHECK_OUT");
  assert.equal(r.employeeRequests(), 1);
  r.fetchAllAttendance = async () => [{ employee_id: 2 }];
  await r.runQuery({ silent: true });
  assert.equal(r.employeeRequests(), 2);
  assert.equal(r.reportState.employeeMap.has(2), true);
});

test("today rolls forward at Vietnamese midnight while custom dates remain fixed", async () => {
  const r = report();
  assert.equal(r.vietnamDateParts(new Date("2026-12-23T17:00:00Z")), "2026-12-24");
  r.vietnamDateParts = () => "2026-12-23";
  await r.runQuery();
  assert.equal(r.fields["date-from"].value, "2026-12-23");
  r.vietnamDateParts = () => "2026-12-24";
  await r.runQuery({ silent: true });
  assert.equal(r.fields["date-from"].value, "2026-12-24");
  r.reportState.activePreset = "";
  r.vietnamDateParts = () => "2026-12-25";
  await r.runQuery({ silent: true });
  assert.equal(r.fields["date-from"].value, "2026-12-24");
});

function staffingDashboard() {
  const fields = {};
  const listeners = {};
  const context = vm.createContext({
    AbortController, URLSearchParams,
    window: { addEventListener(name, handler) { listeners[name] = handler; } },
    Option: class { constructor(text, value) { Object.assign(this, { text, value }); } },
    document: {
      getElementById: id => fields[id] ??= {
        value: "", style: {}, addEventListener() {}, setAttribute() {}, append() {},
        replaceChildren(...items) { this.items = items; }, add(item) { this.items.push(item); },
        classList: { add() {}, toggle() {} }
      },
      querySelectorAll: () => []
    }
  });
  vm.runInContext(script(template("attendance_report.html")).split("    initConnectionDefaults();")[0] +
    "\nthis.reportState = state;", context);
  const today = context.vietnamDateParts();
  const employees = [1, 2, 3, 4, 5].map(id => ({
    id, active: id <= 3, employee_code: "NV" + id, full_name: "Test " + id
  }));
  const events = [1, 2, 4, 5].flatMap(id => {
    const record = { employee_id: id, device_id: "camera", source: "face" };
    const items = [{ ...record, event_id: "in" + id, attendance_action: "CHECK_IN", event_time: today + "T08:00:00+07:00" }];
    if (id % 2 === 0) items.push({ ...record, event_id: "out" + id, attendance_action: "CHECK_OUT", event_time: today + "T17:00:00+07:00" });
    return items;
  });
  Object.assign(context, {
    fields, listeners, employees, events, el() {}, setConnectionStatus() {}, setBanner() {},
    renderSummaryTable() {}, renderWorkdaysTable() {}, renderEventsTable() {}, renderAccessTable() {},
    fetchAllEmployees: async () => employees.map(employee => ({ ...employee })),
    fetchAllAttendance: async ({ employeeId }) => events.filter(event => !employeeId || event.employee_id === Number(employeeId)),
    fetchDeviceStatus: async () => null, fetchAllAccessEvents: async () => []
  });
  context.document.getElementById("show-absent").checked = true;
  return context;
}

test("headcounts exclude former employees while their attendance remains filterable and exportable", async () => {
  const r = staffingDashboard();
  const value = id => r.fields[id].textContent;
  assert.equal(await r.runQuery(), true);
  assert.equal(value("kpi-present"), "2/3");
  assert.equal(value("attendance-donut-ratio"), "2/3");
  assert.equal(value("attendance-donut-percent"), "67% đi làm");
  assert.equal(value("dash-kpi-total"), "3");
  assert.equal(value("dash-kpi-working"), "1");
  assert.equal(value("dash-kpi-left"), "1");
  assert.equal(value("dash-kpi-absent"), "1");
  assert.equal(value("kpi-events"), "6");
  assert.equal(r.reportState.summaryRows.length, 5);
  const filter = r.fields["employee-filter"];
  assert.match(filter.items.find(item => item.value === "4").text, /Ngừng HĐ/);
  filter.value = "4";
  let sheets;
  r.buildWorkbookBytes = workbook => { sheets = workbook; };
  r.triggerDownload = () => {};
  await r.exportExcelXlsx();
  assert.equal(filter.value, "4");
  assert.equal(value("kpi-present"), "0/0");
  assert.equal(value("attendance-donut-ratio"), "0/0");
  assert.equal(value("dash-kpi-absent"), "0");
  assert.equal(sheets.summarySheet.rows[0][2], "Test 4");
  assert.equal(sheets.workdaysSheet.rows[0][0], "NV4");
  assert.equal(sheets.detailSheet.rows.length, 2);
  filter.value = "2";
  assert.equal(await r.runQuery(), true);
  assert.equal(value("kpi-present"), "1/1");
  assert.equal(value("dash-kpi-left"), "1");
  assert.equal(value("dash-kpi-absent"), "0");
});

test("employee updates in another tab and restoration from browser cache bypass the employee cache", async () => {
  const r = staffingDashboard();
  assert.equal(await r.runQuery(), true);
  const original = r.reportState.queryPromise;
  r.listeners.storage({ key: "unrelated" });
  r.listeners.pageshow({ persisted: false });
  assert.equal(r.reportState.queryPromise, original);
  r.employees[0].active = false;
  r.listeners.storage({ key: "sa-employees-changed" });
  assert.equal(await r.reportState.queryPromise, true);
  assert.equal(r.fields["attendance-donut-ratio"].textContent, "1/2");
  assert.equal(r.fields["dash-kpi-working"].textContent, "0");
  r.employees[1].active = false;
  r.listeners.pageshow({ persisted: true });
  assert.equal(await r.reportState.queryPromise, true);
  assert.equal(r.fields["attendance-donut-ratio"].textContent, "0/1");
  assert.equal(r.fields["dash-kpi-left"].textContent, "0");
  assert.equal(r.reportState.filteredEvents.length, 6);
});

test("a removed employee filter is cleared without exporting other employees", async () => {
  const r = staffingDashboard();
  assert.equal(await r.runQuery(), true);
  r.fields["employee-filter"].value = "3";
  r.employees.splice(2, 1);
  r.triggerDownload = () => assert.fail("unfiltered export");
  const calls = [];
  r.fetchAllAttendance = async ({ employeeId }) => { calls.push(employeeId); return r.events; };
  await r.exportExcelXlsx();
  assert.equal(r.fields["employee-filter"].value, "");
  assert.deepEqual(calls, [""]);
  assert.equal(r.reportState.employeeMap.has(3), false);
});

test("a multi-day history counts staff only once on the displayed dashboard date", async () => {
  const r = staffingDashboard();
  r.reportState.activePreset = "";
  r.document.getElementById("date-from").value = "2020-01-01";
  r.document.getElementById("date-to").value = r.vietnamDateParts();
  r.events.push({ ...r.events[0], event_id: "prior", event_time: "2020-01-01T08:00:00+07:00" });
  assert.equal(await r.runQuery(), true);
  assert.equal(r.fields["dash-kpi-working"].textContent, "1");
  assert.equal(r.fields["attendance-donut-ratio"].textContent, "2/3");
  assert.equal(r.reportState.filteredEvents.length, 7);
});
