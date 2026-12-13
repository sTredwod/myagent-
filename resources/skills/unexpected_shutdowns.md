# Skill: Unexpected shutdowns

When investigating unexpected shutdowns:
1. Treat Kernel-Power 41 and EventLog 6008 as evidence that shutdown was unexpected, not as root-cause diagnoses.
2. Inspect events immediately before the shutdown timestamp.
3. Correlate BugCheck 1001, WHEA-Logger, display-driver events, temperatures, and power-related symptoms.
4. Ask whether the system lost power, froze, restarted, or showed a blue screen.
5. Do not recommend replacing a component based on one event ID alone.
