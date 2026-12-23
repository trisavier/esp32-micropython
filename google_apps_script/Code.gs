/** Smart Attendance persistence API for face attendance and fingerprint access. */

var SMART_ATTENDANCE_API_VERSION = "stage11-access-history-v1";

function AppError(code, message) {
  this.name = "AppError";
  this.code = code;
  this.message = message;
  this.stack = new Error(message).stack;
}
AppError.prototype = Object.create(Error.prototype);
AppError.prototype.constructor = AppError;

function doGet(e) {
  var action = e && e.parameter ? String(e.parameter.action || "health") : "health";
  if (action !== "health") {
    return jsonOutput_(failure_("ACTION_NOT_FOUND", "Unknown public action"));
  }
  return jsonOutput_(success_(healthData_()));
}

function doPost(e) {
  try {
    if (!e || !e.postData || !e.postData.contents) {
      throw new AppError("VALIDATION_ERROR", "JSON request body is required");
    }
    var request;
    try {
      request = JSON.parse(e.postData.contents);
    } catch (parseError) {
      throw new AppError("VALIDATION_ERROR", "Request body must be valid JSON");
    }

    if (!request || typeof request !== "object" || Array.isArray(request)) {
      throw new AppError("VALIDATION_ERROR", "Request body must be a JSON object");
    }
    validateApiToken_(request.api_token);
    var requestId = validateUuidV4_(request.request_id, "request_id");
    var action = requireString_(request.action, "action", 80);
    var payload = request.payload || {};
    if (typeof payload !== "object" || Array.isArray(payload)) {
      throw new AppError("VALIDATION_ERROR", "payload must be a JSON object");
    }

    return jsonOutput_(success_(routeAction_(action, payload, requestId)));
  } catch (error) {
    return jsonOutput_(handleError_(error));
  }
}

function routeAction_(action, payload, requestId) {
  if (action === "health") {
    return healthData_();
  }
  if (action === "setup.verify") {
    return verifySetup_();
  }
  if (action === "employees.list") {
    return listEmployees_(payload);
  }
  if (action === "employees.get") {
    return getEmployee_(payload);
  }
  if (action === "employees.create") {
    return runIdempotentWrite_(requestId, action, function () {
      return createEmployee_(payload);
    });
  }
  if (action === "employees.update") {
    return runIdempotentWrite_(requestId, action, function () {
      return updateEmployee_(payload);
    });
  }
  if (action === "faces.replace") {
    return runIdempotentWrite_(requestId, action, function () {
      return replaceFaceProfiles_(payload);
    });
  }
  if (action === "faces.list_active") {
    return listActiveFaceProfiles_(payload);
  }
  if (action === "faces.delete") {
    return runIdempotentWrite_(requestId, action, function () {
      return deleteFaceProfiles_(payload);
    });
  }
  if (action === "devices.list") {
    return listDevices_(payload);
  }
  if (action === "devices.get") {
    return getDevice_(payload);
  }
  if (action === "fingerprints.bind") {
    return runIdempotentWrite_(requestId, action, function () {
      return bindFingerprintCredential_(payload, requestId);
    });
  }
  if (action === "fingerprints.resolve") {
    return resolveFingerprintCredential_(payload);
  }
  if (action === "access.process_fingerprint") {
    return runIdempotentWrite_(requestId, action, function () {
      return processFingerprintAccess_(payload, requestId);
    });
  }
  if (action === "access.list") {
    return listAccessEvents_(payload);
  }
  if (action === "attendance.find_by_event_id") {
    return findAttendanceByEventId_(payload);
  }
  if (action === "attendance.list") {
    return listAttendance_(payload);
  }
  if (action === "attendance.process") {
    return processAttendance_(payload);
  }
  throw new AppError("ACTION_NOT_FOUND", "Unknown action: " + action);
}

function healthData_() {
  var setupReady = false;
  try {
    setupReady = verifySetup_().ready;
  } catch (error) {
    setupReady = false;
  }
  return {
    status: setupReady ? "ok" : "degraded",
    service: "smart-attendance-apps-script",
    api_version: SMART_ATTENDANCE_API_VERSION,
    schema_version: SMART_ATTENDANCE_SCHEMA_VERSION,
    setup_ready: setupReady
  };
}

function listEmployees_(payload) {
  var page = optionalInteger_(payload.page, 1, 1, 100000, "page");
  var pageSize = optionalInteger_(payload.page_size, 20, 1, 100, "page_size");
  var search = String(payload.search || "").trim().toLowerCase();
  var activeFilter = null;
  if (payload.active !== undefined && payload.active !== null) {
    activeFilter = requireBoolean_(payload.active, "active");
  }

  var employees = readRecords_("Employees")
    .map(employeeRecordToApi_)
    .filter(function (employee) {
      if (activeFilter !== null && employee.active !== activeFilter) {
        return false;
      }
      if (!search) {
        return true;
      }
      return (
        employee.employee_code.toLowerCase().indexOf(search) !== -1 ||
        employee.full_name.toLowerCase().indexOf(search) !== -1
      );
    })
    .sort(function (left, right) {
      return left.employee_code.localeCompare(right.employee_code);
    });

  var offset = (page - 1) * pageSize;
  return {
    items: employees.slice(offset, offset + pageSize),
    page: page,
    page_size: pageSize,
    total: employees.length
  };
}

function getEmployee_(payload) {
  var employeeId = requirePositiveInteger_(payload.employee_id, "employee_id");
  var record = findEmployeeRecord_(employeeId);
  if (!record) {
    throw new AppError("EMPLOYEE_NOT_FOUND", "Employee does not exist");
  }
  return employeeRecordToApi_(record);
}

function createEmployee_(payload) {
  var employeeCode = requireString_(payload.employee_code, "employee_code", 32);
  var fullName = requireString_(payload.full_name, "full_name", 150);
  var active = payload.active === undefined
    ? true
    : requireBoolean_(payload.active, "active");
  var records = readRecords_("Employees");
  var normalizedCode = employeeCode.toLowerCase();
  var duplicate = records.some(function (record) {
    return String(record.employee_code).trim().toLowerCase() === normalizedCode;
  });
  if (duplicate) {
    throw new AppError(
      "EMPLOYEE_CODE_EXISTS",
      "Employee code '" + employeeCode + "' already exists"
    );
  }

  var nextId = records.reduce(function (maximum, record) {
    var candidate = Number(record.employee_id);
    return Number.isInteger(candidate) && candidate > maximum ? candidate : maximum;
  }, 0) + 1;
  var now = isoNow_();
  var created = {
    employee_id: nextId,
    employee_code: employeeCode,
    full_name: fullName,
    active: active,
    active_face_enrollment_id: "",
    created_at: now,
    updated_at: now
  };
  appendRecord_("Employees", created);
  SpreadsheetApp.flush();
  return employeeRecordToApi_(created);
}

function updateEmployee_(payload) {
  var employeeId = requirePositiveInteger_(payload.employee_id, "employee_id");
  var hasName = Object.prototype.hasOwnProperty.call(payload, "full_name");
  var hasActive = Object.prototype.hasOwnProperty.call(payload, "active");
  if (!hasName && !hasActive) {
    throw new AppError(
      "VALIDATION_ERROR",
      "At least one of full_name or active is required"
    );
  }

  var record = findEmployeeRecord_(employeeId);
  if (!record) {
    throw new AppError("EMPLOYEE_NOT_FOUND", "Employee does not exist");
  }
  if (hasName) {
    record.full_name = requireString_(payload.full_name, "full_name", 150);
  }
  if (hasActive) {
    record.active = requireBoolean_(payload.active, "active");
  }
  record.updated_at = isoNow_();

  var headers = SMART_ATTENDANCE_SHEETS.Employees;
  var row = headers.map(function (header) {
    return record[header] === undefined ? "" : record[header];
  });
  requireSheet_("Employees")
    .getRange(record._row_number, 1, 1, headers.length)
    .setValues([row]);
  SpreadsheetApp.flush();
  return employeeRecordToApi_(record);
}

function findEmployeeRecord_(employeeId) {
  var records = readRecords_("Employees");
  for (var index = 0; index < records.length; index += 1) {
    if (Number(records[index].employee_id) === employeeId) {
      return records[index];
    }
  }
  return null;
}

function employeeRecordToApi_(record) {
  return {
    id: Number(record.employee_id),
    employee_code: String(record.employee_code).trim(),
    full_name: String(record.full_name).trim(),
    active: toBoolean_(record.active),
    created_at: normalizeTimestamp_(record.created_at),
    updated_at: normalizeTimestamp_(record.updated_at)
  };
}

function replaceFaceProfiles_(payload) {
  var employeeId = requirePositiveInteger_(payload.employee_id, "employee_id");
  var enrollmentId = validateUuidV4_(payload.enrollment_id, "enrollment_id");
  var modelName = requireString_(payload.model_name, "model_name", 80);
  if (!Array.isArray(payload.profiles)) {
    throw new AppError("VALIDATION_ERROR", "profiles must be an array");
  }
  if (payload.profiles.length < 3 || payload.profiles.length > 5) {
    throw new AppError(
      "VALIDATION_ERROR",
      "profiles must contain between 3 and 5 embeddings"
    );
  }

  var employee = findEmployeeRecord_(employeeId);
  if (!employee) {
    throw new AppError("EMPLOYEE_NOT_FOUND", "Employee does not exist");
  }
  if (!toBoolean_(employee.active)) {
    throw new AppError("EMPLOYEE_INACTIVE", "Employee is inactive");
  }

  var existingProfiles = readRecords_("FaceProfiles");
  if (existingProfiles.some(function (record) {
    return String(record.enrollment_id).trim().toLowerCase() === enrollmentId;
  })) {
    throw new AppError("ENROLLMENT_ID_EXISTS", "enrollment_id already exists");
  }
  var existingProfileIds = {};
  existingProfiles.forEach(function (record) {
    existingProfileIds[String(record.profile_id).trim().toLowerCase()] = true;
  });

  var seenIndexes = {};
  var seenProfileIds = {};
  var now = isoNow_();
  var rows = payload.profiles.map(function (profile) {
    if (!profile || typeof profile !== "object" || Array.isArray(profile)) {
      throw new AppError("VALIDATION_ERROR", "profile must be an object");
    }
    var profileId = validateUuidV4_(profile.profile_id, "profile_id");
    var profileIndex = requirePositiveInteger_(profile.profile_index, "profile_index");
    if (profileIndex > payload.profiles.length || seenIndexes[profileIndex]) {
      throw new AppError(
        "VALIDATION_ERROR",
        "profile_index values must uniquely cover the enrollment batch"
      );
    }
    if (existingProfileIds[profileId] || seenProfileIds[profileId]) {
      throw new AppError("PROFILE_ID_EXISTS", "profile_id already exists");
    }
    seenIndexes[profileIndex] = true;
    seenProfileIds[profileId] = true;
    return {
      profile_id: profileId,
      enrollment_id: enrollmentId,
      employee_id: employeeId,
      profile_index: profileIndex,
      embedding_base64: requireFaceEmbeddingBase64_(profile.embedding_base64),
      model_name: modelName,
      created_at: now,
      drive_file_id: ""
    };
  });

  var headers = SMART_ATTENDANCE_SHEETS.FaceProfiles;
  var values = rows.map(function (record) {
    return headers.map(function (header) { return record[header]; });
  });
  var faceSheet = requireSheet_("FaceProfiles");
  faceSheet
    .getRange(faceSheet.getLastRow() + 1, 1, values.length, headers.length)
    .setValues(values);

  employee.active_face_enrollment_id = enrollmentId;
  employee.updated_at = now;
  writeRecord_("Employees", employee);
  SpreadsheetApp.flush();
  return {
    employee_id: employeeId,
    enrollment_id: enrollmentId,
    model_name: modelName,
    accepted_images: rows.length,
    profile_active: true
  };
}

function listActiveFaceProfiles_(payload) {
  var modelName = requireString_(payload.model_name, "model_name", 80);
  var activeEnrollments = {};
  readRecords_("Employees").forEach(function (employee) {
    var enrollmentId = String(employee.active_face_enrollment_id || "")
      .trim()
      .toLowerCase();
    if (toBoolean_(employee.active) && enrollmentId) {
      activeEnrollments[Number(employee.employee_id) + ":" + enrollmentId] = true;
    }
  });
  var items = readRecords_("FaceProfiles")
    .filter(function (profile) {
      var key = Number(profile.employee_id) + ":" +
        String(profile.enrollment_id).trim().toLowerCase();
      return activeEnrollments[key] && String(profile.model_name).trim() === modelName;
    })
    .map(function (profile) {
      return {
        profile_id: String(profile.profile_id).trim().toLowerCase(),
        enrollment_id: String(profile.enrollment_id).trim().toLowerCase(),
        employee_id: Number(profile.employee_id),
        profile_index: Number(profile.profile_index),
        embedding_base64: String(profile.embedding_base64),
        model_name: String(profile.model_name).trim()
      };
    });
  return { items: items, total: items.length };
}

function deleteFaceProfiles_(payload) {
  var employeeId = requirePositiveInteger_(payload.employee_id, "employee_id");
  var employee = findEmployeeRecord_(employeeId);
  if (!employee) {
    throw new AppError("EMPLOYEE_NOT_FOUND", "Employee does not exist");
  }
  var activeEnrollmentId = String(employee.active_face_enrollment_id || "")
    .trim()
    .toLowerCase();
  var deletedProfiles = activeEnrollmentId
    ? readRecords_("FaceProfiles").filter(function (profile) {
        return Number(profile.employee_id) === employeeId &&
          String(profile.enrollment_id).trim().toLowerCase() === activeEnrollmentId;
      }).length
    : 0;
  if (activeEnrollmentId) {
    employee.active_face_enrollment_id = "";
    employee.updated_at = isoNow_();
    writeRecord_("Employees", employee);
    SpreadsheetApp.flush();
  }
  return { employee_id: employeeId, deleted_profiles: deletedProfiles };
}

function requireFaceEmbeddingBase64_(value) {
  if (typeof value !== "string") {
    throw new AppError("VALIDATION_ERROR", "embedding_base64 must be a string");
  }
  var normalized = value.trim();
  if (
    (normalized.length !== 684 && normalized.length !== 2732) ||
    normalized.length % 4 !== 0 ||
    !/^[A-Za-z0-9+/]+={0,2}$/.test(normalized)
  ) {
    throw new AppError(
      "VALIDATION_ERROR",
      "embedding_base64 has an invalid encoded length or format"
    );
  }
  return normalized;
}

function listDevices_(payload) {
  var page = optionalInteger_(payload.page, 1, 1, 100000, "page");
  var pageSize = optionalInteger_(payload.page_size, 20, 1, 100, "page_size");
  var activeFilter = null;
  if (payload.active !== undefined && payload.active !== null) {
    activeFilter = requireBoolean_(payload.active, "active");
  }
  var statusFilter = null;
  if (payload.status !== undefined && payload.status !== null && payload.status !== "") {
    statusFilter = requireDeviceStatus_(payload.status);
  }

  var devices = readRecords_("Devices")
    .map(deviceRecordToApi_)
    .filter(function (device) {
      if (activeFilter !== null && device.active !== activeFilter) {
        return false;
      }
      return statusFilter === null || device.status === statusFilter;
    })
    .sort(function (left, right) {
      return left.device_id.localeCompare(right.device_id);
    });
  var offset = (page - 1) * pageSize;
  return {
    items: devices.slice(offset, offset + pageSize),
    page: page,
    page_size: pageSize,
    total: devices.length
  };
}

function getDevice_(payload) {
  var deviceId = requireString_(payload.device_id, "device_id", 64);
  var record = findDeviceRecord_(deviceId);
  if (!record) {
    throw new AppError("DEVICE_NOT_FOUND", "Device does not exist");
  }
  return deviceRecordToApi_(record);
}

function findDeviceRecord_(deviceId) {
  var records = readRecords_("Devices");
  for (var index = 0; index < records.length; index += 1) {
    if (String(records[index].device_id).trim() === deviceId) {
      return records[index];
    }
  }
  return null;
}

function deviceRecordToApi_(record) {
  return {
    device_id: String(record.device_id).trim(),
    name: String(record.name).trim(),
    active: toBoolean_(record.active),
    last_seen_at: normalizeNullableTimestamp_(record.last_seen_at),
    firmware_version: String(record.firmware_version || "").trim() || null,
    status: requireDeviceStatus_(record.status)
  };
}

function bindFingerprintCredential_(payload, credentialId) {
  var employeeId = requirePositiveInteger_(payload.employee_id, "employee_id");
  var deviceId = requireString_(payload.device_id, "device_id", 64);
  var fingerId = requireFingerId_(payload.finger_id);
  var employee = findEmployeeRecord_(employeeId);
  if (!employee) {
    throw new AppError("EMPLOYEE_NOT_FOUND", "Employee does not exist");
  }
  if (!toBoolean_(employee.active)) {
    throw new AppError("EMPLOYEE_INACTIVE", "Employee is inactive");
  }
  var device = findDeviceRecord_(deviceId);
  if (!device) {
    throw new AppError("DEVICE_NOT_FOUND", "Device does not exist");
  }
  if (!toBoolean_(device.active)) {
    throw new AppError("DEVICE_INACTIVE", "Device is inactive");
  }

  var existing = findFingerprintCredential_(deviceId, fingerId);
  if (existing) {
    if (Number(existing.employee_id) !== employeeId) {
      throw new AppError(
        "FINGERPRINT_SLOT_CONFLICT",
        "This device fingerprint slot is already bound to another employee"
      );
    }
    if (!toBoolean_(existing.active)) {
      existing.active = true;
      writeRecord_("FingerprintCredentials", existing);
      SpreadsheetApp.flush();
    }
    return fingerprintCredentialToApi_(existing);
  }

  var created = {
    credential_id: credentialId,
    employee_id: employeeId,
    device_id: deviceId,
    finger_id: fingerId,
    active: true,
    created_at: isoNow_()
  };
  appendRecord_("FingerprintCredentials", created);
  SpreadsheetApp.flush();
  return fingerprintCredentialToApi_(created);
}

function resolveFingerprintCredential_(payload) {
  var deviceId = requireString_(payload.device_id, "device_id", 64);
  var fingerId = requireFingerId_(payload.finger_id);
  var credential = findFingerprintCredential_(deviceId, fingerId);
  if (!credential) {
    throw new AppError(
      "FINGERPRINT_NOT_REGISTERED",
      "Fingerprint ID is not registered for this device"
    );
  }
  if (!toBoolean_(credential.active)) {
    throw new AppError("FINGERPRINT_INACTIVE", "Fingerprint credential is inactive");
  }
  var employee = findEmployeeRecord_(Number(credential.employee_id));
  if (!employee) {
    throw new AppError("EMPLOYEE_NOT_FOUND", "Employee does not exist");
  }
  if (!toBoolean_(employee.active)) {
    throw new AppError("EMPLOYEE_INACTIVE", "Employee is inactive");
  }
  var device = findDeviceRecord_(deviceId);
  if (!device) {
    throw new AppError("DEVICE_NOT_FOUND", "Device does not exist");
  }
  if (!toBoolean_(device.active)) {
    throw new AppError("DEVICE_INACTIVE", "Device is inactive");
  }
  var result = fingerprintCredentialToApi_(credential);
  result.employee = {
    id: Number(employee.employee_id),
    employee_code: String(employee.employee_code).trim(),
    full_name: String(employee.full_name).trim()
  };
  return result;
}

function findFingerprintCredential_(deviceId, fingerId) {
  var records = readRecords_("FingerprintCredentials");
  for (var index = 0; index < records.length; index += 1) {
    if (
      String(records[index].device_id).trim() === deviceId &&
      Number(records[index].finger_id) === fingerId
    ) {
      return records[index];
    }
  }
  return null;
}

function fingerprintCredentialToApi_(record) {
  return {
    credential_id: validateUuidV4_(record.credential_id, "credential_id"),
    employee_id: requirePositiveInteger_(record.employee_id, "employee_id"),
    device_id: requireString_(record.device_id, "device_id", 64),
    finger_id: requireFingerId_(record.finger_id),
    active: toBoolean_(record.active),
    created_at: normalizeTimestamp_(record.created_at)
  };
}

function processFingerprintAccess_(payload, requestId) {
  var eventId = validateUuidV4_(payload.event_id, "event_id");
  if (eventId !== requestId) {
    throw new AppError("VALIDATION_ERROR", "event_id must equal request_id");
  }
  var deviceId = requireString_(payload.device_id, "device_id", 64);
  var fingerId = requireFingerId_(payload.finger_id);
  var uidNormalized = "FINGERPRINT:" + fingerId;
  var existing = findAccessEvent_(eventId);
  if (existing) {
    if (
      String(existing.device_id) !== deviceId ||
      String(existing.uid_normalized) !== uidNormalized
    ) {
      throw new AppError(
        "EVENT_ID_CONFLICT",
        "event_id is already associated with another access request"
      );
    }
    return fingerprintAccessRecordToApi_(existing, fingerId);
  }
  var credential = findFingerprintCredential_(deviceId, fingerId);
  var employee = credential
    ? findEmployeeRecord_(Number(credential.employee_id))
    : null;
  var device = findDeviceRecord_(deviceId);
  var result = "GRANTED";
  var reason = "AUTHORIZED_FINGERPRINT";

  if (!device) {
    result = "DENIED";
    reason = "DEVICE_NOT_FOUND";
  } else if (!toBoolean_(device.active)) {
    result = "DENIED";
    reason = "DEVICE_INACTIVE";
  } else if (!credential) {
    result = "DENIED";
    reason = "FINGERPRINT_NOT_REGISTERED";
  } else if (!toBoolean_(credential.active)) {
    result = "DENIED";
    reason = "FINGERPRINT_INACTIVE";
  } else if (!employee) {
    result = "DENIED";
    reason = "EMPLOYEE_NOT_FOUND";
  } else if (!toBoolean_(employee.active)) {
    result = "DENIED";
    reason = "EMPLOYEE_INACTIVE";
  }

  var eventTime = isoNow_();
  var executionStatus = result === "GRANTED"
    ? "AUTHORIZED_PENDING_ACTUATOR"
    : "NOT_EXECUTED";
  var created = {
    event_id: eventId,
    employee_id: employee ? Number(employee.employee_id) : "",
    device_id: deviceId,
    uid_normalized: uidNormalized,
    result: result,
    reason: reason,
    event_time: eventTime,
    command_id: "",
    execution_status: executionStatus
  };
  appendRecord_("AccessEvents", created);
  SpreadsheetApp.flush();
  return fingerprintAccessRecordToApi_(created, fingerId, employee);
}

function findAccessEvent_(eventId) {
  var records = readRecords_("AccessEvents");
  for (var index = 0; index < records.length; index += 1) {
    if (String(records[index].event_id).trim().toLowerCase() === eventId) {
      return records[index];
    }
  }
  return null;
}

function fingerprintAccessRecordToApi_(record, fingerId, checkedEmployee) {
  var employeeId = record.employee_id === "" || record.employee_id === null
    ? null
    : Number(record.employee_id);
  var employee = employeeId === null ? null : checkedEmployee || findEmployeeRecord_(employeeId);
  var result = String(record.result).trim().toUpperCase();
  return {
    event_id: String(record.event_id).trim().toLowerCase(),
    device_id: String(record.device_id).trim(),
    finger_id: fingerId,
    employee: employee ? {
      id: Number(employee.employee_id),
      employee_code: String(employee.employee_code).trim(),
      full_name: String(employee.full_name).trim()
    } : null,
    access_result: result,
    reason: String(record.reason).trim(),
    event_time: normalizeTimestamp_(record.event_time),
    door_action: result === "GRANTED" ? "UNLOCK" : "KEEP_LOCKED",
    execution_status: String(record.execution_status || "NOT_EXECUTED").trim()
  };
}

function listAccessEvents_(payload) {
  // Keep this index local to one report. Never reuse it for access decisions.
  var employeesById = null;
  function reportEmployee(id) {
    if (employeesById === null) {
      employeesById = Object.create(null);
      readRecords_("Employees").forEach(function (employee) {
        var key = Number(employee.employee_id);
        if (!employeesById[key]) employeesById[key] = employee;
      });
    }
    return employeesById[id] || null;
  }

  var page = optionalInteger_(payload.page, 1, 1, 100000, "page");
  var pageSize = optionalInteger_(payload.page_size, 20, 1, 100, "page_size");
  var dateFrom = optionalIsoDate_(payload.date_from, "date_from");
  var dateTo = optionalIsoDate_(payload.date_to, "date_to");
  if (dateFrom && dateTo && dateFrom > dateTo) {
    throw new AppError("VALIDATION_ERROR", "date_from must be on or before date_to");
  }
  var employeeId = null;
  if (payload.employee_id !== undefined && payload.employee_id !== null) {
    employeeId = requirePositiveInteger_(payload.employee_id, "employee_id");
    if (!reportEmployee(employeeId)) {
      throw new AppError("EMPLOYEE_NOT_FOUND", "Employee does not exist");
    }
  }
  var deviceId = null;
  if (payload.device_id !== undefined && payload.device_id !== null && payload.device_id !== "") {
    deviceId = requireString_(payload.device_id, "device_id", 64);
  }
  var accessResult = null;
  if (
    payload.access_result !== undefined &&
    payload.access_result !== null &&
    payload.access_result !== ""
  ) {
    accessResult = String(payload.access_result).trim().toUpperCase();
    if (accessResult !== "GRANTED" && accessResult !== "DENIED") {
      throw new AppError(
        "VALIDATION_ERROR",
        "access_result must be GRANTED or DENIED"
      );
    }
  }

  var records = readRecords_("AccessEvents")
    .filter(function (record) {
      var eventDate = localDateAt_(new Date(timestampMillis_(record.event_time)));
      if (dateFrom && eventDate < dateFrom) return false;
      if (dateTo && eventDate > dateTo) return false;
      if (employeeId !== null && Number(record.employee_id) !== employeeId) return false;
      if (deviceId !== null && String(record.device_id).trim() !== deviceId) return false;
      if (accessResult !== null && String(record.result).trim().toUpperCase() !== accessResult) {
        return false;
      }
      return true;
    })
    .sort(function (left, right) {
      return timestampMillis_(right.event_time) - timestampMillis_(left.event_time);
    });
  var offset = (page - 1) * pageSize;
  return {
    items: records.slice(offset, offset + pageSize).map(function (record) {
      return accessRecordToListApi_(record, reportEmployee);
    }),
    page: page,
    page_size: pageSize,
    total: records.length
  };
}

function accessRecordToListApi_(record, reportEmployee) {
  var uid = String(record.uid_normalized || "").trim();
  var fingerMatch = /^FINGERPRINT:(\d+)$/.exec(uid);
  if (!fingerMatch) {
    throw new AppError("INTERNAL_ERROR", "Stored fingerprint access UID is invalid");
  }
  var employeeId = record.employee_id === "" || record.employee_id === null
    ? null
    : Number(record.employee_id);
  var employee = employeeId === null ? null : reportEmployee(employeeId);
  var accessResult = String(record.result).trim().toUpperCase();
  if (accessResult !== "GRANTED" && accessResult !== "DENIED") {
    throw new AppError("INTERNAL_ERROR", "Stored access result is invalid");
  }
  return {
    event_id: validateUuidV4_(record.event_id, "event_id"),
    employee_id: employeeId,
    employee: employee ? {
      id: Number(employee.employee_id),
      employee_code: String(employee.employee_code).trim(),
      full_name: String(employee.full_name).trim()
    } : null,
    device_id: requireString_(record.device_id, "device_id", 64),
    finger_id: requireFingerId_(Number(fingerMatch[1])),
    access_result: accessResult,
    reason: String(record.reason || "").trim(),
    event_time: normalizeTimestamp_(record.event_time),
    door_action: accessResult === "GRANTED" ? "UNLOCK" : "KEEP_LOCKED",
    execution_status: String(record.execution_status || "NOT_EXECUTED").trim()
  };
}

function findAttendanceByEventId_(payload) {
  var eventId = validateUuidV4_(payload.event_id, "event_id");
  var record = findAttendanceRecord_(eventId);
  return record ? attendanceRecordToProcessApi_(record) : null;
}

function processAttendance_(payload) {
  var eventId = validateUuidV4_(payload.event_id, "event_id");
  var employeeId = requirePositiveInteger_(payload.employee_id, "employee_id");
  var deviceId = requireString_(payload.device_id, "device_id", 64);
  var source = requireAttendanceSource_(payload.source);
  var confidence = requireAttendanceConfidence_(source, payload.confidence);
  var lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    // Replay and daily rules must use the same snapshot under the script lock.
    var records = readRecords_("AttendanceEvents");
    var existing = findAttendanceRecord_(eventId, records);
    if (existing) {
      if (
        Number(existing.employee_id) !== employeeId ||
        String(existing.device_id) !== deviceId ||
        String(existing.source) !== source
      ) {
        throw new AppError(
          "EVENT_ID_CONFLICT",
          "event_id is already associated with another attendance request"
        );
      }
      return attendanceRecordToProcessApi_(existing);
    }

    var employee = findEmployeeRecord_(employeeId);
    if (!employee) {
      throw new AppError("EMPLOYEE_NOT_FOUND", "Employee does not exist");
    }
    if (!toBoolean_(employee.active)) {
      throw new AppError("EMPLOYEE_INACTIVE", "Employee is inactive");
    }
    var device = findDeviceRecord_(deviceId);
    if (!device) {
      throw new AppError("DEVICE_NOT_FOUND", "Device does not exist");
    }
    if (!toBoolean_(device.active)) {
      throw new AppError("DEVICE_INACTIVE", "Device is inactive");
    }

    var now = nowDate_();
    var nowMillis = now.getTime();
    var attendanceDate = localDateAt_(now);
    var employeeRecords = records.filter(function (record) {
      return Number(record.employee_id) === employeeId;
    });
    var latest = null;
    employeeRecords.forEach(function (record) {
      if (!latest || timestampMillis_(record.event_time) > timestampMillis_(latest.event_time)) {
        latest = record;
      }
    });
    if (latest) {
      var secondsSinceLatest = Math.floor(
        (nowMillis - timestampMillis_(latest.event_time)) / 1000
      );
      if (secondsSinceLatest >= 0 && secondsSinceLatest < duplicateWindowSeconds_()) {
        throw new AppError(
          "DUPLICATE_ATTENDANCE",
          "Attendance already recorded within the duplicate window"
        );
      }
    }

    var dailyEvents = employeeRecords
      .filter(function (record) {
        return attendanceDateKey_(record.attendance_date) === attendanceDate;
      })
      .sort(function (left, right) {
        return timestampMillis_(left.event_time) - timestampMillis_(right.event_time);
      });

    var attendanceAction;
    var lateMinutes = 0;
    var earlyLeaveMinutes = 0;
    var workingMinutes = null;
    if (dailyEvents.length === 0) {
      attendanceAction = "CHECK_IN";
      lateMinutes = Math.max(0, localMinuteOfDay_(now) - shiftMinute_("SHIFT_START", "08:00"));
    } else if (
      dailyEvents.length === 1 &&
      String(dailyEvents[0].attendance_action) === "CHECK_IN"
    ) {
      attendanceAction = "CHECK_OUT";
      var checkInMillis = timestampMillis_(dailyEvents[0].event_time);
      if (nowMillis < checkInMillis) {
        throw new AppError(
          "VALIDATION_ERROR",
          "Server time is earlier than today's CHECK_IN"
        );
      }
      earlyLeaveMinutes = Math.max(
        0,
        shiftMinute_("SHIFT_END", "17:00") - localMinuteOfDay_(now)
      );
      workingMinutes = Math.max(0, Math.floor((nowMillis - checkInMillis) / 60000));
    } else {
      throw new AppError(
        "ATTENDANCE_ALREADY_COMPLETED",
        "Employee already has CHECK_IN and CHECK_OUT for this date"
      );
    }

    var created = {
      event_id: eventId,
      employee_id: employeeId,
      device_id: deviceId,
      source: source,
      attendance_action: attendanceAction,
      confidence: confidence === null ? "" : confidence,
      event_time: isoAt_(now),
      attendance_date: attendanceDate,
      late_minutes: lateMinutes,
      early_leave_minutes: earlyLeaveMinutes,
      working_minutes: workingMinutes === null ? "" : workingMinutes
    };
    appendRecord_("AttendanceEvents", created);
    SpreadsheetApp.flush();
    return attendanceRecordToProcessApi_(created, employee);
  } finally {
    lock.releaseLock();
  }
}

function listAttendance_(payload) {
  var page = optionalInteger_(payload.page, 1, 1, 100000, "page");
  var pageSize = optionalInteger_(payload.page_size, 20, 1, 100, "page_size");
  var dateFrom = optionalIsoDate_(payload.date_from, "date_from");
  var dateTo = optionalIsoDate_(payload.date_to, "date_to");
  if (dateFrom && dateTo && dateFrom > dateTo) {
    throw new AppError("VALIDATION_ERROR", "date_from must be on or before date_to");
  }
  var employeeId = null;
  if (payload.employee_id !== undefined && payload.employee_id !== null) {
    employeeId = requirePositiveInteger_(payload.employee_id, "employee_id");
    if (!findEmployeeRecord_(employeeId)) {
      throw new AppError("EMPLOYEE_NOT_FOUND", "Employee does not exist");
    }
  }
  var deviceId = null;
  if (payload.device_id !== undefined && payload.device_id !== null && payload.device_id !== "") {
    deviceId = requireString_(payload.device_id, "device_id", 64);
  }
  var source = null;
  if (payload.source !== undefined && payload.source !== null && payload.source !== "") {
    source = requireAttendanceSource_(payload.source);
  }

  var records = readRecords_("AttendanceEvents")
    .filter(function (record) {
      var attendanceDate = attendanceDateKey_(record.attendance_date);
      if (dateFrom && attendanceDate < dateFrom) return false;
      if (dateTo && attendanceDate > dateTo) return false;
      if (employeeId !== null && Number(record.employee_id) !== employeeId) return false;
      if (deviceId !== null && String(record.device_id) !== deviceId) return false;
      if (source !== null && String(record.source) !== source) return false;
      return true;
    })
    .sort(function (left, right) {
      return timestampMillis_(right.event_time) - timestampMillis_(left.event_time);
    });
  var offset = (page - 1) * pageSize;
  return {
    items: records.slice(offset, offset + pageSize).map(attendanceRecordToListApi_),
    page: page,
    page_size: pageSize,
    total: records.length
  };
}

function findAttendanceRecord_(eventId, records) {
  records = records || readRecords_("AttendanceEvents");
  for (var index = 0; index < records.length; index += 1) {
    if (String(records[index].event_id).trim().toLowerCase() === eventId) {
      return records[index];
    }
  }
  return null;
}

function attendanceRecordToProcessApi_(record, checkedEmployee) {
  var employee = checkedEmployee || findEmployeeRecord_(Number(record.employee_id));
  if (!employee) {
    throw new AppError("INTERNAL_ERROR", "Attendance employee reference is invalid");
  }
  var item = attendanceRecordToListApi_(record);
  return {
    event_id: item.event_id,
    employee: {
      id: Number(employee.employee_id),
      employee_code: String(employee.employee_code).trim(),
      full_name: String(employee.full_name).trim()
    },
    device_id: item.device_id,
    source: item.source,
    attendance_action: item.attendance_action,
    confidence: item.confidence,
    event_time: item.event_time,
    late_minutes: item.late_minutes,
    early_leave_minutes: item.early_leave_minutes,
    working_minutes: item.working_minutes
  };
}

function attendanceRecordToListApi_(record) {
  return {
    event_id: String(record.event_id).trim().toLowerCase(),
    employee_id: Number(record.employee_id),
    device_id: String(record.device_id).trim(),
    source: requireAttendanceSource_(record.source),
    attendance_action: requireAttendanceAction_(record.attendance_action),
    confidence: optionalNumber_(record.confidence),
    event_time: normalizeTimestamp_(record.event_time),
    late_minutes: Number(record.late_minutes),
    early_leave_minutes: Number(record.early_leave_minutes),
    working_minutes: optionalIntegerValue_(record.working_minutes)
  };
}

function runIdempotentWrite_(requestId, action, callback) {
  var lock = LockService.getScriptLock();
  lock.waitLock(30000);
  try {
    var replay = loadRequestReplay_(requestId, action);
    if (replay !== null) {
      return replay;
    }
    var data = callback();
    appendRecord_("RequestLog", {
      request_id: requestId,
      action: action,
      response_json: JSON.stringify(data),
      created_at: isoNow_()
    });
    SpreadsheetApp.flush();
    return data;
  } finally {
    lock.releaseLock();
  }
}

function loadRequestReplay_(requestId, action) {
  var records = readRecords_("RequestLog");
  for (var index = 0; index < records.length; index += 1) {
    if (String(records[index].request_id) === requestId) {
      if (String(records[index].action) !== action) {
        throw new AppError(
          "REQUEST_ID_CONFLICT",
          "request_id was already used for another action"
        );
      }
      try {
        return JSON.parse(String(records[index].response_json));
      } catch (error) {
        throw new AppError("STORED_RESPONSE_INVALID", "Stored replay is invalid");
      }
    }
  }
  return null;
}

function validateApiToken_(providedToken) {
  var expectedToken = getRequiredScriptProperty_("API_TOKEN");
  if (!safeEqual_(String(providedToken || ""), expectedToken)) {
    throw new AppError("UNAUTHORIZED", "Invalid API token");
  }
}

function safeEqual_(left, right) {
  if (left.length !== right.length) {
    return false;
  }
  var difference = 0;
  for (var index = 0; index < left.length; index += 1) {
    difference |= left.charCodeAt(index) ^ right.charCodeAt(index);
  }
  return difference === 0;
}

function validateUuidV4_(value, fieldName) {
  var normalized = String(value || "").trim().toLowerCase();
  var pattern = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
  if (!pattern.test(normalized)) {
    throw new AppError("VALIDATION_ERROR", fieldName + " must be a UUID v4");
  }
  return normalized;
}

function requireString_(value, fieldName, maximumLength) {
  if (typeof value !== "string") {
    throw new AppError("VALIDATION_ERROR", fieldName + " must be a string");
  }
  var normalized = value.trim();
  if (!normalized || normalized.length > maximumLength) {
    throw new AppError(
      "VALIDATION_ERROR",
      fieldName + " must contain 1 to " + maximumLength + " characters"
    );
  }
  return normalized;
}

function requirePositiveInteger_(value, fieldName) {
  var number = Number(value);
  if (!Number.isInteger(number) || number < 1) {
    throw new AppError("VALIDATION_ERROR", fieldName + " must be a positive integer");
  }
  return number;
}

function requireFingerId_(value) {
  var number = Number(value);
  if (!Number.isInteger(number) || number < 0 || number > 999) {
    throw new AppError(
      "VALIDATION_ERROR",
      "finger_id must be an integer between 0 and 999"
    );
  }
  return number;
}

function optionalInteger_(value, defaultValue, minimum, maximum, fieldName) {
  if (value === undefined || value === null || value === "") {
    return defaultValue;
  }
  var number = Number(value);
  if (!Number.isInteger(number) || number < minimum || number > maximum) {
    throw new AppError(
      "VALIDATION_ERROR",
      fieldName + " must be between " + minimum + " and " + maximum
    );
  }
  return number;
}

function requireBoolean_(value, fieldName) {
  if (value !== true && value !== false) {
    throw new AppError("VALIDATION_ERROR", fieldName + " must be a boolean");
  }
  return value;
}

function requireDeviceStatus_(value) {
  var normalized = String(value || "").trim().toUpperCase();
  if (["ONLINE", "OFFLINE", "UNKNOWN"].indexOf(normalized) === -1) {
    throw new AppError(
      "VALIDATION_ERROR",
      "status must be ONLINE, OFFLINE, or UNKNOWN"
    );
  }
  return normalized;
}

function requireAttendanceSource_(value) {
  var normalized = String(value || "").trim().toLowerCase();
  if (normalized !== "face" && normalized !== "fingerprint") {
    throw new AppError(
      "VALIDATION_ERROR",
      "source must be face or fingerprint"
    );
  }
  return normalized;
}

function requireAttendanceAction_(value) {
  var normalized = String(value || "").trim().toUpperCase();
  if (normalized !== "CHECK_IN" && normalized !== "CHECK_OUT") {
    throw new AppError("INTERNAL_ERROR", "Stored attendance action is invalid");
  }
  return normalized;
}

function requireAttendanceConfidence_(source, value) {
  if (source === "fingerprint") {
    if (value !== undefined && value !== null && value !== "") {
      throw new AppError(
        "VALIDATION_ERROR",
        "confidence must be null for fingerprint attendance"
      );
    }
    return null;
  }
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0 || value > 1) {
    throw new AppError(
      "VALIDATION_ERROR",
      "confidence between 0 and 1 is required for face attendance"
    );
  }
  return value;
}

function optionalNumber_(value) {
  if (value === undefined || value === null || value === "") {
    return null;
  }
  var number = Number(value);
  if (!Number.isFinite(number)) {
    throw new AppError("INTERNAL_ERROR", "Stored number is invalid");
  }
  return number;
}

function optionalIntegerValue_(value) {
  if (value === undefined || value === null || value === "") {
    return null;
  }
  var number = Number(value);
  if (!Number.isInteger(number)) {
    throw new AppError("INTERNAL_ERROR", "Stored integer is invalid");
  }
  return number;
}

function optionalIsoDate_(value, fieldName) {
  if (value === undefined || value === null || value === "") {
    return null;
  }
  var normalized = String(value).trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(normalized)) {
    throw new AppError("VALIDATION_ERROR", fieldName + " must use YYYY-MM-DD");
  }
  var parsed = new Date(normalized + "T00:00:00+07:00");
  if (
    Number.isNaN(parsed.getTime()) ||
    Utilities.formatDate(parsed, SMART_ATTENDANCE_TIMEZONE, "yyyy-MM-dd") !== normalized
  ) {
    throw new AppError("VALIDATION_ERROR", fieldName + " is not a valid date");
  }
  return normalized;
}

function scriptPropertyOrDefault_(name, fallback) {
  var value = PropertiesService.getScriptProperties().getProperty(name);
  return value === null || value === undefined || !String(value).trim()
    ? fallback
    : String(value).trim();
}

function duplicateWindowSeconds_() {
  var value = Number(scriptPropertyOrDefault_("DUPLICATE_WINDOW_SECONDS", "30"));
  if (!Number.isInteger(value) || value < 1 || value > 3600) {
    throw new AppError(
      "CONFIGURATION_ERROR",
      "DUPLICATE_WINDOW_SECONDS must be between 1 and 3600"
    );
  }
  return value;
}

function shiftMinute_(propertyName, fallback) {
  var value = scriptPropertyOrDefault_(propertyName, fallback);
  var match = /^(\d{2}):(\d{2})$/.exec(value);
  if (!match) {
    throw new AppError("CONFIGURATION_ERROR", propertyName + " must use HH:MM");
  }
  var hour = Number(match[1]);
  var minute = Number(match[2]);
  if (hour > 23 || minute > 59) {
    throw new AppError("CONFIGURATION_ERROR", propertyName + " must use HH:MM");
  }
  return hour * 60 + minute;
}

function nowDate_() {
  return new Date();
}

function localDateAt_(value) {
  return Utilities.formatDate(value, SMART_ATTENDANCE_TIMEZONE, "yyyy-MM-dd");
}

function attendanceDateKey_(value) {
  if (Object.prototype.toString.call(value) === "[object Date]") {
    return localDateAt_(value);
  }
  var normalized = String(value || "").trim();
  var match = /^(\d{4}-\d{2}-\d{2})/.exec(normalized);
  if (!match) {
    throw new AppError("INTERNAL_ERROR", "Stored attendance date is invalid");
  }
  return match[1];
}

function localMinuteOfDay_(value) {
  return (
    Number(Utilities.formatDate(value, SMART_ATTENDANCE_TIMEZONE, "HH")) * 60 +
    Number(Utilities.formatDate(value, SMART_ATTENDANCE_TIMEZONE, "mm"))
  );
}

function isoAt_(value) {
  return Utilities.formatDate(
    value,
    SMART_ATTENDANCE_TIMEZONE,
    "yyyy-MM-dd'T'HH:mm:ss.SSSXXX"
  );
}

function timestampMillis_(value) {
  var parsed = Object.prototype.toString.call(value) === "[object Date]"
    ? value
    : new Date(String(value));
  var milliseconds = parsed.getTime();
  if (!Number.isFinite(milliseconds)) {
    throw new AppError("INTERNAL_ERROR", "Stored attendance timestamp is invalid");
  }
  return milliseconds;
}

function toBoolean_(value) {
  return value === true || String(value).trim().toLowerCase() === "true";
}

function normalizeTimestamp_(value) {
  if (Object.prototype.toString.call(value) === "[object Date]") {
    return Utilities.formatDate(
      value,
      SMART_ATTENDANCE_TIMEZONE,
      "yyyy-MM-dd'T'HH:mm:ss.SSSXXX"
    );
  }
  return String(value || "");
}

function normalizeNullableTimestamp_(value) {
  if (value === undefined || value === null || value === "") {
    return null;
  }
  return normalizeTimestamp_(value);
}

function success_(data) {
  return { success: true, data: data, error: null };
}

function failure_(code, message) {
  return {
    success: false,
    data: null,
    error: { code: code, message: message }
  };
}

function handleError_(error) {
  if (error && error.name === "AppError") {
    return failure_(error.code, error.message);
  }
  console.error(error && error.stack ? error.stack : String(error));
  return failure_("INTERNAL_ERROR", "Unexpected Apps Script error");
}

function jsonOutput_(payload) {
  return ContentService.createTextOutput(JSON.stringify(payload))
    .setMimeType(ContentService.MimeType.JSON);
}
