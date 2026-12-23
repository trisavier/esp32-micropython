# GitHub Upload Checklist

`X` means keep the file local and do not upload it. `OK` means it is source,
documentation, or a safe example suitable for the private repository.

| Item | Upload | Reason |
| --- | --- | --- |
| `firmware/secrets.py` | X | Wi-Fi password, MQTT host, local backend URL |
| `.env` | X | Runtime tokens and deployment configuration |
| `google_apps_script/.clasp.json` | X | Apps Script deployment credentials/configuration |
| `run_logs/` | X | Runtime logs, internal addresses, flow snapshots |
| `SESSION_HANDOFF_SMART_ATTENDANCE.txt` | X | Internal project/session notes and network details |
| Deployed YuNet and ArcFace ONNX files in `backend/models/` | OK | Stored in Git LFS. Other local downloads stay ignored |
| `training/YuNet-ArcFace-Tai-lieu/` | OK | Reports and charts in Git, ONNX and PTH files in Git LFS |
| `training/YuNet-ArcFace/`, `faces.dat` | X | Reference Windows application and local identities |
| `firmware/*.bin`, `firmware/*.zip` | X | Firmware/build artifacts; upload separately when needed |
| `firmware/config.example.py` | OK | Placeholder configuration with no real credentials |
| `firmware/hardware_config.py` | OK | Public GPIO contract and hardware mapping |
| `data/`, `Backup/` | X | Local database, password verifier, snapshots and archived Node-RED files |
| `backend/`, `firmware/`, `google_apps_script/`, `tests/` | OK | Project source and tests. Check for personal data before sharing. |
| `README.md`, `PROJECT_CONTEXT.md`, `docs/` | OK | Documentation; remove any customer-specific data before public sharing |
| `run-smart-attendance.cmd` and `run-smart-attendance.ps1` | OK | Launch scripts; they read local secrets instead of embedding them |

Before pushing, verify ignored files with:

```powershell
git check-ignore -v firmware/secrets.py .env google_apps_script/.clasp.json run_logs/ data/ Backup/ training/YuNet-ArcFace/ SESSION_HANDOFF_SMART_ATTENDANCE.txt
git lfs ls-files
git diff --cached --check
```
