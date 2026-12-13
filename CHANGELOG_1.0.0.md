# Hardware Doctor 1.0.0 — Auto Doctor

## New
- Added a dedicated Auto Doctor page for live session analysis.
- Auto Doctor can start telemetry automatically or join an already-running monitoring session.
- Added conservative anomaly rules for sustained CPU/GPU temperature, RAM/VRAM pressure, rapid temperature rises, and GPU zero-RPM behavior only under sustained high temperature/load.
- Added CPU/GPU clock-limitation indicators based on sustained frequency reduction under high temperature and utilization.
- Added CPU/GPU load-temperature and GPU load-clock Pearson correlations.
- Added in-app notifications for newly detected findings.
- Added JSON and Markdown session reports.
- Added ReAct tool `get_auto_diagnostic_report` and diagnostic Skill `auto`.

## Telemetry improvements
- Added CPU current frequency and percentage of OS-reported maximum.
- Added GPU core/memory clocks, fan percentage and P-State to the fast NVIDIA query where supported.
- Extended SQLite telemetry schema with an in-place migration; existing telemetry rows and chat/RAG data are preserved.
- CSV export now includes the added telemetry fields.

## Validation
- 75 automated tests passed.
- Python compileall passed.
- Qt GUI runtime still requires a smoke test on Windows.
