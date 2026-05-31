from __future__ import annotations

import subprocess
import sys
from pathlib import Path


class AlarmPlayer:
    def __init__(self, sound_path: Path, volume: int = 80, duration_seconds: int = 10) -> None:
        self.sound_path = sound_path
        self.volume = max(0, min(100, volume))
        self.duration_seconds = max(1, duration_seconds)

    def play(self) -> bool:
        if not self.sound_path.exists():
            return False
        if sys.platform != "win32":
            return False
        return self._play_on_windows()

    def _play_on_windows(self) -> bool:
        script = ";".join(
            (
                "$ErrorActionPreference='SilentlyContinue'",
                "$player=New-Object -ComObject WMPlayer.OCX",
                f"$player.URL={self._quote_powershell(str(self.sound_path))}",
                f"$player.settings.volume={self.volume}",
                "$player.controls.play()",
                f"Start-Sleep -Seconds {self.duration_seconds}",
                "$player.controls.stop()",
            )
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    script,
                ],
                creationflags=creationflags,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return False
        return True

    def _quote_powershell(self, value: str) -> str:
        return "'" + value.replace("'", "''") + "'"
