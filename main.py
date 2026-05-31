from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from app.controller import AppController
from calendar_core.database import CalendarDatabase
from calendar_core.event_service import EventService
from calendar_core.reminder_service import ReminderService
from voice.agent import VoiceAgent
from voice.location_service import WindowsLocationService
from voice.qwen_realtime import QwenRealtimeVoiceClient
from voice.speaker_verification import SpeakerVerificationService
from voice.weather_service import WeatherService


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("语音日历助手")
    app.setQuitOnLastWindowClosed(False)

    root = Path(__file__).resolve().parent
    data_dir = root / "data"
    data_dir.mkdir(exist_ok=True)

    database = CalendarDatabase(data_dir / "calendar.db")
    event_service = EventService(database)
    reminder_service = ReminderService(event_service)
    voice_agent = VoiceAgent(event_service)
    speaker_verification = SpeakerVerificationService(data_dir / "speaker_profile.json")
    location_service = WindowsLocationService()
    weather_service = WeatherService(root, location_service=location_service)
    qwen_voice_client = QwenRealtimeVoiceClient(root, speaker_verification=speaker_verification)

    controller = AppController(
        app=app,
        root_dir=root,
        event_service=event_service,
        reminder_service=reminder_service,
        voice_agent=voice_agent,
        qwen_voice_client=qwen_voice_client,
        speaker_verification=speaker_verification,
        weather_service=weather_service,
    )
    controller.start()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
