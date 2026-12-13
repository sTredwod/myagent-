# Hardware Doctor 1.1.0 — Session History

## Added
- Auto Doctor session history list with date, duration, sample count and status.
- Open saved session reports and Qwen analysis inside the application.
- Compare exactly two sessions using CPU/GPU/RAM/VRAM metrics, temperatures, frequencies, GPU power and fan values.
- Cross-session trend chart with selectable average/maximum metrics.
- Re-run local Qwen3 Think analysis against any saved session and save the result beside the source report.
- Automatic discovery of existing `reports/AutoDoctor/*/auto_doctor.json` folders.

## Improved
- The history index retains only summaries in memory; full telemetry arrays are loaded on demand.
- Corrupted or incomplete report files are skipped without blocking the history view.
- Russian status labels in the history list.

## Verification
- `python -m compileall -q src tests` — passed.
- `pytest -q` — 88 passed.
