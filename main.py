from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from app.controller import AppController
from calendar_core.database import CalendarDatabase
from calendar_core.event_service import EventService
from calendar_core.reminder_service import ReminderService
from voice.agent import VoiceAgent
from voice.qwen_realtime import QwenRealtimeVoiceClient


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
    qwen_voice_client = QwenRealtimeVoiceClient(root)

    controller = AppController(
        app=app,
        root_dir=root,
        event_service=event_service,
        reminder_service=reminder_service,
        voice_agent=voice_agent,
        qwen_voice_client=qwen_voice_client,
    )
    controller.start()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
