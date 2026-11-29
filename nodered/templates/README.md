# Node-RED Dashboard templates

The Node-RED `ui-template` sources are kept as ordinary HTML files here:

- `attendance_report.html` — the full daily attendance report page.
- `attendance-report-frame.html` — the small Node-RED wrapper that embeds the report.
- `face-enrollment.html` — the face-enrollment page.

Node-RED Dashboard stores template content inline in the flow JSON. After
editing either source file, rebuild the deployable flow from the project root:

```powershell
.\.venv\Scripts\python.exe .\nodered\build_flow_templates.py
```

Then import `nodered/smart-attendance-flow.json` into Node-RED and deploy. To
recreate the source files from an existing flow, use `--extract` once:

```powershell
.\.venv\Scripts\python.exe .\nodered\build_flow_templates.py --extract
```
