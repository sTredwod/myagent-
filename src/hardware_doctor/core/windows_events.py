"""Read recent Windows System log errors without modifying the OS."""
from __future__ import annotations

import json
import platform
import subprocess
from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class WindowsEvent:
    time_created: str
    event_id: int
    level: str
    provider: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


POWERSHELL_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$start = (Get-Date).AddDays(-7)
$items = Get-WinEvent -FilterHashtable @{ LogName='System'; Level=1,2; StartTime=$start } -MaxEvents 40 |
    Select-Object @{Name='time_created';Expression={$_.TimeCreated.ToString('o')}},
                  @{Name='event_id';Expression={$_.Id}},
                  @{Name='level';Expression={$_.LevelDisplayName}},
                  @{Name='provider';Expression={$_.ProviderName}},
                  @{Name='message';Expression={$_.Message}}
if ($null -eq $items) { '[]' } else { ConvertTo-Json -InputObject @($items) -Depth 3 -Compress }
"""


def get_recent_windows_errors(timeout: float = 12.0) -> list[WindowsEvent]:
    if platform.system() != "Windows":
        return []

    try:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                POWERSHELL_SCRIPT,
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode != 0 or not result.stdout.strip():
            return []
        payload = json.loads(result.stdout.strip())
        if isinstance(payload, dict):
            payload = [payload]
        events: list[WindowsEvent] = []
        for item in payload if isinstance(payload, list) else []:
            try:
                events.append(
                    WindowsEvent(
                        time_created=str(item.get("time_created") or ""),
                        event_id=int(item.get("event_id") or 0),
                        level=str(item.get("level") or "Unknown"),
                        provider=str(item.get("provider") or "Unknown"),
                        message=str(item.get("message") or "").strip(),
                    )
                )
            except (TypeError, ValueError):
                continue
        return events
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return []
