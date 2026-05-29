from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class CalendarEvent:
    id: int
    title: str
    start_at: datetime
    end_at: datetime | None
    reminder_minutes: int
    notes: str
    notified_at: datetime | None = None
