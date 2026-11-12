# Project structure

The repository is organized by runtime responsibility while remaining a small,
single-person MVP. Stage 6 adds the Face AI adapter on top of the transactional
attendance service; a file existing here still does not imply that every later
feature works.

## Directories and current state

| Path | Role | Current state |
| --- | --- | --- |
| `firmware/` | MicroPython application and ESP32 peripheral integrations. | `camera_smoke_test.py` is the existing Stage 0 hardware test. `hardware_config.py` is the constants-only source of GPIO assignments. `config.example.py` is a safe template. `main.py`, `camera_handler.py`, `fingerprint.py`, `rfid.py`, `door.py`, `wifi_manager.py`, and `mqtt_client.py` are skeletons and perform no hardware or network access. |
| `backend/` | FastAPI entry points, configuration, persistence, and business services. | Stage 6 activates `face_service.py`, the three `/api/v1/faces` routes, and `download_face_models.py` in addition to the Stage 4/5 services. `mock_camera_receiver.py` remains the separate camera test app. MQTT service is still a skeleton. |
| `backend/models/` | Local OpenCV Zoo ONNX weights downloaded by the setup command. | YuNet and SFace are verified by SHA-256 and ignored by Git; raw face photos are never stored here. |
| `database/` | MySQL schema and deterministic demo seed. | `schema.sql` defines the MySQL 8 tables, foreign keys, unique constraints, indexes, and three demo employees. It was verified on local MySQL 8.4.9 and never drops existing tables. |
| `nodered/` | Future Node-RED dashboard export. | `flows.json` is an empty valid flow array; no dashboard, MQTT credential, or MySQL node exists. |
| `google_sheets/` | Optional one-way report synchronization. | `sync.py` is a documentation-only skeleton. No Google API or network integration exists. |
| `tests/` | Automated foundation, transaction, Face AI, and hardware-test policy. | Stage 4 foundation tests run without MySQL; Stage 4–6 integration/model tests are opt-in. Real user-face and hardware results remain separate runtime checks. |
| `docs/` | Architecture, contracts, data design, and project documentation. | Stage 1 design documents are active specifications, not implementations. |
| `.venv/` | Local Windows Python environment. | Local-only and ignored by Git. |

## Configuration and generated artifacts

- `.env.example` and `firmware/config.example.py` contain placeholders safe to
  commit.
- Real secrets belong only in `.env` and `firmware/secrets.py`. Both paths are
  ignored by Git and must never be committed.
- `firmware/firmware.bin` and the camera firmware ZIP remain in `firmware/` so
  Stage 0 flash instructions keep working. Git ignores both artifact types.
- Stages 4–6 use MySQL Connector/Python and read local database credentials from
  `.env`. MySQL Server 8.4.9 is installed directly on Windows as service
  `MySQL84`, not through Docker.
- YuNet/SFace recognition is implemented and connected to AttendanceService,
  but remains pending validation with 3–5 real demo users. Mosquitto MQTT,
  Node-RED, peripheral integrations, fingerprint adapter, and Google Sheets
  synchronization are not implemented yet.

## Design documents

- `SYSTEM_ARCHITECTURE.md`: MVP components, ownership, data flows, startup, and
  fail-safe rules.
- `REST_API_CONTRACT.md`: versioned REST endpoints, envelopes, examples, and
  error codes.
- `MQTT_CONTRACT.md`: topics, message envelopes, QoS, retain, Last Will, and
  reconnect rules.
- `DATA_MODEL.md`: planned MySQL tables, keys, indexes, relationships, and
  transaction invariants.
- `DEFERRED_HARDWARE_TESTS.md`: actual ESP32-S3-CAM results from Stage 3,
  including the explicitly partial 10-minute soak observation.
