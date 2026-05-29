from __future__ import annotations

from datetime import datetime

from calendar_core.event_service import EventService
from calendar_core.models import CalendarEvent


class ReminderService:
    def __init__(self, event_service: EventService) -> None:
        self.event_service = event_service

    def collect_due_reminders(self, now: datetime | None = None) -> list[CalendarEvent]:
        due_events = self.event_service.due_reminders(now)
        for event in due_events:
            self.event_service.mark_notified(event.id, now)
        return due_events
