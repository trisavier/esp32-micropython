/** Google Sheets schema and safe setup helpers. */

var SMART_ATTENDANCE_SCHEMA_VERSION = "1";
var SMART_ATTENDANCE_TIMEZONE = "Asia/Ho_Chi_Minh";
var SMART_ATTENDANCE_SHEETS = Object.freeze({
  Employees: [
    "employee_id",
    "employee_code",
    "full_name",
    "active",
    "active_face_enrollment_id",
    "created_at",
    "updated_at"
  ],
  FaceProfiles: [
    "profile_id",
    "enrollment_id",
    "employee_id",
    "profile_index",
    "embedding_base64",
    "model_name",
    "created_at",
    "drive_file_id"
  ],
  Devices: [
    "device_id",
    "name",
    "active",
    "last_seen_at",
    "firmware_version",
    "status"
  ],
  FingerprintCredentials: [
    "credential_id",
    "employee_id",
    "device_id",
    "finger_id",
    "active",
    "created_at"
  ],
  RfidCards: [
    "card_id",
    "employee_id",
    "uid_normalized",
    "active",
    "created_at"
  ],
  AttendanceEvents: [
    "event_id",
    "employee_id",
    "device_id",
    "source",
    "attendance_action",
    "confidence",
    "event_time",
    "attendance_date",
    "late_minutes",
    "early_leave_minutes",
    "working_minutes"
  ],
  AccessEvents: [
    "event_id",
    "employee_id",
    "device_id",
    "uid_normalized",
    "result",
    "reason",
    "event_time",
    "command_id",
    "execution_status"
  ],
  RequestLog: [
    "request_id",
    "action",
    "response_json",
    "created_at"
  ]
});

function getRequiredScriptProperty_(name) {
  var value = PropertiesService.getScriptProperties().getProperty(name);
  if (!value || !String(value).trim()) {
    throw new AppError("CONFIGURATION_ERROR", "Missing Script Property: " + name);
  }
  return String(value).trim();
}

function openSmartAttendanceSpreadsheet_() {
  return SpreadsheetApp.openById(getRequiredScriptProperty_("SPREADSHEET_ID"));
}

function setupSmartAttendance() {
  var lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    var spreadsheet = openSmartAttendanceSpreadsheet_();
    Object.keys(SMART_ATTENDANCE_SHEETS).forEach(function (sheetName) {
      ensureSheet_(spreadsheet, sheetName, SMART_ATTENDANCE_SHEETS[sheetName]);
    });
    PropertiesService.getScriptProperties().setProperty(
      "SCHEMA_VERSION",
      SMART_ATTENDANCE_SCHEMA_VERSION
    );
    SpreadsheetApp.flush();
    return verifySetup_();
  } finally {
    lock.releaseLock();
  }
}

function setupStage5DemoDevice() {
  var lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    var deviceId = scriptPropertyOrDefault_(
      "DEFAULT_DEVICE_ID",
      "esp32-s3-cam-01"
    );
    var deviceName = scriptPropertyOrDefault_(
      "DEFAULT_DEVICE_NAME",
      "Main Attendance Device"
    );
    if (!deviceId || deviceId.length > 64) {
      throw new AppError(
        "CONFIGURATION_ERROR",
        "DEFAULT_DEVICE_ID must contain 1 to 64 characters"
      );
    }
    if (!deviceName || deviceName.length > 150) {
      throw new AppError(
        "CONFIGURATION_ERROR",
        "DEFAULT_DEVICE_NAME must contain 1 to 150 characters"
      );
    }
    var existing = findDeviceRecord_(deviceId);
    if (existing) {
      return deviceRecordToApi_(existing);
    }
    var created = {
      device_id: deviceId,
      name: deviceName,
      active: true,
      last_seen_at: "",
      firmware_version: "",
      status: "UNKNOWN"
    };
    appendRecord_("Devices", created);
    SpreadsheetApp.flush();
    return deviceRecordToApi_(created);
  } finally {
    lock.releaseLock();
  }
}

function ensureSheet_(spreadsheet, sheetName, headers) {
  var sheet = spreadsheet.getSheetByName(sheetName);
  if (!sheet) {
    sheet = spreadsheet.insertSheet(sheetName);
  }

  if (sheet.getLastRow() === 0) {
    sheet.getRange(1, 1, 1, headers.length).setValues([headers]);
    sheet.getRange(1, 1, 1, headers.length).setFontWeight("bold");
    sheet.setFrozenRows(1);
    return sheet;
  }

  var actual = sheet.getRange(1, 1, 1, headers.length).getValues()[0];
  if (!sameArray_(actual, headers)) {
    throw new AppError(
      "SCHEMA_MISMATCH",
      "Sheet " + sheetName + " has unexpected headers; no data was overwritten"
    );
  }
  sheet.setFrozenRows(1);
  return sheet;
}

function verifySetup_() {
  var spreadsheet = openSmartAttendanceSpreadsheet_();
  var sheetStatus = {};
  var ready = true;

  Object.keys(SMART_ATTENDANCE_SHEETS).forEach(function (sheetName) {
    var sheet = spreadsheet.getSheetByName(sheetName);
    var expected = SMART_ATTENDANCE_SHEETS[sheetName];
    var valid = false;
    if (sheet && sheet.getLastRow() >= 1) {
      var actual = sheet.getRange(1, 1, 1, expected.length).getValues()[0];
      valid = sameArray_(actual, expected);
    }
    sheetStatus[sheetName] = valid;
    ready = ready && valid;
  });

  return {
    ready: ready,
    schema_version: SMART_ATTENDANCE_SCHEMA_VERSION,
    sheets: sheetStatus
  };
}

function requireSheet_(sheetName) {
  var spreadsheet = openSmartAttendanceSpreadsheet_();
  var sheet = spreadsheet.getSheetByName(sheetName);
  var headers = SMART_ATTENDANCE_SHEETS[sheetName];
  if (!sheet || !headers || sheet.getLastRow() < 1) {
    throw new AppError("SETUP_REQUIRED", "Run setupSmartAttendance first");
  }
  var actual = sheet.getRange(1, 1, 1, headers.length).getValues()[0];
  if (!sameArray_(actual, headers)) {
    throw new AppError("SCHEMA_MISMATCH", "Unexpected headers in " + sheetName);
  }
  return sheet;
}

function readRecords_(sheetName) {
  var sheet = requireSheet_(sheetName);
  var headers = SMART_ATTENDANCE_SHEETS[sheetName];
  var lastRow = sheet.getLastRow();
  if (lastRow < 2) {
    return [];
  }
  var rows = sheet.getRange(2, 1, lastRow - 1, headers.length).getValues();
  return rows.map(function (row, index) {
    var record = { _row_number: index + 2 };
    headers.forEach(function (header, columnIndex) {
      record[header] = row[columnIndex];
    });
    return record;
  });
}

function appendRecord_(sheetName, record) {
  var sheet = requireSheet_(sheetName);
  var headers = SMART_ATTENDANCE_SHEETS[sheetName];
  var row = headers.map(function (header) {
    return Object.prototype.hasOwnProperty.call(record, header) ? record[header] : "";
  });
  sheet.getRange(sheet.getLastRow() + 1, 1, 1, headers.length).setValues([row]);
}

function writeRecord_(sheetName, record) {
  var rowNumber = Number(record._row_number);
  if (!Number.isInteger(rowNumber) || rowNumber < 2) {
    throw new AppError("INTERNAL_ERROR", "Stored row reference is invalid");
  }
  var headers = SMART_ATTENDANCE_SHEETS[sheetName];
  var row = headers.map(function (header) {
    return Object.prototype.hasOwnProperty.call(record, header) ? record[header] : "";
  });
  requireSheet_(sheetName).getRange(rowNumber, 1, 1, headers.length).setValues([row]);
}

function sameArray_(left, right) {
  if (left.length !== right.length) {
    return false;
  }
  for (var index = 0; index < left.length; index += 1) {
    if (String(left[index]) !== String(right[index])) {
      return false;
    }
  }
  return true;
}

function isoNow_() {
  return Utilities.formatDate(
    new Date(),
    SMART_ATTENDANCE_TIMEZONE,
    "yyyy-MM-dd'T'HH:mm:ss.SSSXXX"
  );
}
