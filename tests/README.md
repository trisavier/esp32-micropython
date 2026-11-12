# Tests

`test_stage4_foundation.py` verifies the versioned health contract, Stage 4
route registration, employee request validation, required MySQL tables,
constraints, and demo seed declarations. It intentionally does not claim to
test a real database connection.

Run from the project root on Windows:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_*.py" -v
```

The MySQL runtime check is separate because it requires a local MySQL Server and
a configured `.env`:

```powershell
.\.venv\Scripts\python.exe -m backend.database
```

Run the real MySQL integration suite only against the local development
database. It creates uniquely named temporary rows and removes them in teardown:

```powershell
$env:RUN_MYSQL_INTEGRATION_TESTS='1'
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_stage4_mysql_integration.py" -v
Remove-Item Env:\RUN_MYSQL_INTEGRATION_TESTS
```

`test_stage5_attendance_service.py` adds contract checks plus real-MySQL tests
for idempotency, the cross-source duplicate window, daily CHECK_IN/CHECK_OUT,
shift calculations, inactive records, and history filters. Run all Stage 4 and
Stage 5 tests together with:

```powershell
$env:RUN_MYSQL_INTEGRATION_TESTS='1'
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_*.py" -v
Remove-Item Env:\RUN_MYSQL_INTEGRATION_TESTS
```

`test_stage6_face_service.py` verifies Face AI routes and UUID validation,
loads the real YuNet/SFace models for a no-face inference, and tests enrollment,
profile replacement, recognition → AttendanceService, idempotent replay, and
stranger rejection against MySQL. Enable both opt-in groups with:

```powershell
$env:RUN_MYSQL_INTEGRATION_TESTS='1'
$env:RUN_FACE_MODEL_TESTS='1'
.\.venv\Scripts\python.exe -m unittest discover -s .\tests -p "test_*.py" -v
Remove-Item Env:\RUN_MYSQL_INTEGRATION_TESTS
Remove-Item Env:\RUN_FACE_MODEL_TESTS
```

These tests do not claim recognition accuracy for the project's real users.
That result must come from enrollment and recognition logs for 3–5 demo people.

Hardware results must continue to come from real ESP32 logs; automated tests do
not replace those results.
