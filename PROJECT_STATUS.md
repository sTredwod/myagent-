# Hardware Doctor — Project Status

## Current version: 1.3.0 — Windows Installer

### Installer release
- Classic per-user Windows installer built with Inno Setup 6; no portable package is produced.
- Installs to `%LOCALAPPDATA%\\Programs\\Hardware Doctor` and creates Start Menu and optional desktop shortcuts.
- User database, chat history, RAG index, reports and logs are stored in `%LOCALAPPDATA%\\HardwareDoctor`, outside the installation directory.
- Existing `data`, `reports` and `logs` from the previous source/EXE layout are merged into the new user-data directory without overwriting existing destination files.
- User data is preserved by uninstall.
- Frozen app uses the writable user-data root rather than writing into the installation directory.
- On startup, the app checks the local Ollama API and attempts to start `ollama serve` silently when Ollama is installed but not running.
- Ollama and model weights remain separate local components; the installer does not bundle `qwen3:8b` or `nomic-embed-text`.

### Validation
- Automated tests: 91 passed in the build-preparation environment.
- Python compileall: passed.
- ZIP integrity and required installer files: passed.
- Actual Windows PyInstaller + Inno Setup compilation and installer GUI run: pending validation on the target Windows PC.

## Previous version: 1.1.0 — Auto Doctor Session History

### Implemented
- Added an Auto Doctor session history list with date, duration, sample count, status and Qwen-analysis marker.
- Automatically discovers existing reports in `reports/AutoDoctor/*/auto_doctor.json`; previous session folders are not moved or migrated.
- Opens saved JSON/Markdown reports and saved Qwen analysis directly in the Auto Doctor page.
- Compares two selected sessions across CPU/GPU load, CPU/GPU temperatures, CPU/GPU clocks, RAM/VRAM usage, GPU power and fan values.
- Adds a selectable cross-session trend chart for average and maximum telemetry metrics.
- Allows Qwen3 Think re-analysis of any saved session; the updated analysis is written beside that session's original report.
- Keeps only report summaries in the in-memory history index; full telemetry samples are loaded on demand.
- Skips corrupted/incomplete JSON reports without breaking the history page.

### Validation
- Automated tests: 88 passed.
- Python compileall: passed.
- Qt GUI runtime smoke test: not run in this build environment because PySide6 is not installed here; validate on the user's Windows machine.
- Live Qwen/Ollama request: not run in this build environment; re-analysis uses the existing tested report-analysis service.

## Previous version: 1.0.2 — Auto Doctor + Qwen report analysis


## Version 1.0.2 — Auto Doctor + Qwen report analysis

### Implemented
- PySide6 Windows desktop application with local Qwen3 8B through Ollama, ReAct and optional Think mode.
- System and hardware diagnostics; Windows Event Log, BSOD/WHEA discovery and available SMART counters.
- Local RAG over user documents, SQLite chat history and messenger-style chat bubbles.
- Hardware health page with NVIDIA telemetry and optional CPU temperature sensors through LibreHardwareMonitor/OpenHardwareMonitor WMI.
- Live telemetry page with selectable intervals from 0.5 to 60 seconds, precise Qt timer and background sampling.
- CPU/RAM/GPU load and temperature history in SQLite; graph downsampling, CSV export and retention by age/sample cap.
- CPU current frequency and percentage of OS-reported maximum, GPU core/memory clocks, fan percentage and P-State are now collected where drivers expose them.
- Existing telemetry SQLite databases are migrated in place to add the new fields; prior history is preserved.
- Auto Doctor page starts or joins a telemetry session, performs rolling anomaly analysis, lists new findings and creates JSON/Markdown session reports.
- Auto Doctor heuristics cover sustained high CPU/GPU temperature, sustained RAM/VRAM pressure, rapid temperature rises under load, GPU zero-RPM only when both hot and highly loaded, and possible clock limitation under high temperature/load.
- Pearson correlations for CPU/GPU load versus temperature and GPU load versus core clock are included in session summaries.
- ReAct tool `get_auto_diagnostic_report` and built-in `auto` Skill let the local agent inspect stored telemetry trends.
- Auto Doctor now automatically saves each session into `reports/AutoDoctor/<timestamp>/` and launches a local Qwen3 8B interpretation.
- The “Analyze now” button runs the same report-to-Qwen workflow; AI output is displayed in the Auto Doctor page and saved as `qwen_analysis.md/json` next to the source report.
- Diagnostics, extended hardware-health reports and CSV telemetry exports are grouped into separate timestamped category folders.
- Reports page opens the shared `reports` root; Auto Doctor page is scrollable to keep the AI result visible on smaller screens.

### Operational details
- Monitoring and Auto Doctor are opt-in. Auto Doctor stops monitoring only if it started that monitoring session itself.
- Missing sensor readings remain null and are listed as unavailable.
- Zero-RPM GPU fan behavior is not flagged at low temperature/load; a warning requires sustained high temperature and high GPU utilization.
- Frequency reduction is flagged as a possible clock limitation when it coincides with high temperature and high load.
- Thresholds are configurable.
- A 0.5-second interval means up to 2 samples per second; actual cadence can be slower if the NVIDIA driver query takes longer.
- CPU temperature is a cached sensor value refreshed separately about every 5 seconds and requires LibreHardwareMonitor/OpenHardwareMonitor WMI sensors.
- GPU metrics require NVIDIA SMI support. CPU frequency depends on what psutil/Windows reports.

### Validation
- Automated tests: 83 passed.
- Python compileall: passed.
- Qt GUI runtime smoke test: not run in this build environment because PySide6 is not installed here; validate on the user's Windows machine.
- Live Qwen/Ollama request not run in this build environment; the integration path is covered with a mocked local model in unit tests.
