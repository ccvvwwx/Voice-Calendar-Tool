from __future__ import annotations

from datetime import datetime, time, timedelta
from sqlite3 import Row

from calendar_core.database import CalendarDatabase
from calendar_core.models import CalendarEvent


class EventService:
    DEFAULT_REMINDER_MINUTES = 30

    def __init__(self, database: CalendarDatabase) -> None:
        self.database = database

    def create_event(
        self,
        title: str,
        start_at: datetime,
        end_at: datetime | None = None,
        reminder_minutes: int = DEFAULT_REMINDER_MINUTES,
        notes: str = "",
    ) -> CalendarEvent:
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("事件标题不能为空")
        if end_at is not None and end_at <= start_at:
            raise ValueError("结束时间需要晚于开始时间")
        conflicts = self.overlapping_events(start_at, self._event_end(start_at, end_at))
        if conflicts:
            raise ValueError(self._conflict_message(conflicts[0]))

        with self.database.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO events (title, start_at, end_at, reminder_minutes, notes)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    clean_title,
                    start_at.isoformat(timespec="minutes"),
                    end_at.isoformat(timespec="minutes") if end_at else None,
                    reminder_minutes,
                    notes.strip(),
                ),
            )
            event_id = int(cursor.lastrowid)
        event = self.get_event(event_id)
        if event is None:
            raise RuntimeError("事件创建后读取失败")
        return event

    def get_event(self, event_id: int) -> CalendarEvent | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM events WHERE id = ?",
                (event_id,),
            ).fetchone()
        return self._row_to_event(row) if row else None

    def delete_event(self, event_id: int) -> bool:
        with self.database.connect() as connection:
            cursor = connection.execute("DELETE FROM events WHERE id = ?", (event_id,))
            return cursor.rowcount > 0

    def delete_events(self, event_ids: list[int]) -> list[int]:
        unique_ids = list(dict.fromkeys(event_ids))
        if not unique_ids:
            return []

        placeholders = ",".join("?" for _ in unique_ids)
        with self.database.connect() as connection:
            rows = connection.execute(
                f"SELECT id FROM events WHERE id IN ({placeholders})",
                unique_ids,
            ).fetchall()
            existing_ids = [int(row["id"]) for row in rows]
            if existing_ids:
                delete_placeholders = ",".join("?" for _ in existing_ids)
                connection.execute(
                    f"DELETE FROM events WHERE id IN ({delete_placeholders})",
                    existing_ids,
                )
        return existing_ids

    def update_event(
        self,
        event_id: int,
        title: str,
        start_at: datetime,
        end_at: datetime | None = None,
        reminder_minutes: int = DEFAULT_REMINDER_MINUTES,
        notes: str = "",
    ) -> CalendarEvent | None:
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("事件标题不能为空")
        if end_at is not None and end_at <= start_at:
            raise ValueError("结束时间需要晚于开始时间")
        conflicts = self.overlapping_events(
            start_at,
            self._event_end(start_at, end_at),
            exclude_event_id=event_id,
        )
        if conflicts:
            raise ValueError(self._conflict_message(conflicts[0]))

        with self.database.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE events
                SET title = ?,
                    start_at = ?,
                    end_at = ?,
                    reminder_minutes = ?,
                    notes = ?,
                    notified_at = NULL
                WHERE id = ?
                """,
                (
                    clean_title,
                    start_at.isoformat(timespec="minutes"),
                    end_at.isoformat(timespec="minutes") if end_at else None,
                    reminder_minutes,
                    notes.strip(),
                    event_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_event(event_id)

    def events_between(self, start_at: datetime, end_at: datetime) -> list[CalendarEvent]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM events
                WHERE start_at >= ? AND start_at < ?
                ORDER BY start_at ASC
                """,
                (
                    start_at.isoformat(timespec="minutes"),
                    end_at.isoformat(timespec="minutes"),
                ),
            ).fetchall()
        return [self._row_to_event(row) for row in rows]

    def overlapping_events(
        self,
        start_at: datetime,
        end_at: datetime,
        exclude_event_id: int | None = None,
    ) -> list[CalendarEvent]:
        if end_at <= start_at:
            raise ValueError("结束时间需要晚于开始时间")

        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM events
                WHERE start_at < ?
                  AND (end_at IS NULL OR end_at > ?)
                ORDER BY start_at ASC
                """,
                (
                    end_at.isoformat(timespec="minutes"),
                    start_at.isoformat(timespec="minutes"),
                ),
            ).fetchall()

        events = [self._row_to_event(row) for row in rows]
        return [
            event
            for event in events
            if event.id != exclude_event_id
            and event.start_at < end_at
            and self._event_end(event.start_at, event.end_at) > start_at
        ]

    def events_today(self, now: datetime | None = None) -> list[CalendarEvent]:
        current = now or datetime.now()
        start = datetime.combine(current.date(), time.min)
        end = start + timedelta(days=1)
        return self.events_between(start, end)

    def events_tomorrow(self, now: datetime | None = None) -> list[CalendarEvent]:
        current = now or datetime.now()
        start = datetime.combine(current.date() + timedelta(days=1), time.min)
        end = start + timedelta(days=1)
        return self.events_between(start, end)

    def events_this_week(self, now: datetime | None = None) -> list[CalendarEvent]:
        current = now or datetime.now()
        start = datetime.combine(current.date(), time.min)
        end = start + timedelta(days=7)
        return self.events_between(start, end)

    def due_reminders(self, now: datetime | None = None) -> list[CalendarEvent]:
        current = now or datetime.now()
        lower_bound = current - timedelta(days=1)
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM events
                WHERE notified_at IS NULL
                  AND start_at >= ?
                ORDER BY start_at ASC
                """,
                (
                    lower_bound.isoformat(timespec="minutes"),
                ),
            ).fetchall()
        events = [self._row_to_event(row) for row in rows]
        return [
            event
            for event in events
            if event.start_at - timedelta(minutes=event.reminder_minutes) <= current
        ]

    def mark_notified(self, event_id: int, notified_at: datetime | None = None) -> None:
        current = notified_at or datetime.now()
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE events SET notified_at = ? WHERE id = ?",
                (current.isoformat(timespec="minutes"), event_id),
            )

    def _row_to_event(self, row: Row) -> CalendarEvent:
        return CalendarEvent(
            id=int(row["id"]),
            title=str(row["title"]),
            start_at=datetime.fromisoformat(str(row["start_at"])),
            end_at=datetime.fromisoformat(str(row["end_at"])) if row["end_at"] else None,
            reminder_minutes=int(row["reminder_minutes"]),
            notes=str(row["notes"] or ""),
            notified_at=datetime.fromisoformat(str(row["notified_at"]))
            if row["notified_at"]
            else None,
        )

    def _event_end(self, start_at: datetime, end_at: datetime | None) -> datetime:
        return end_at or start_at + timedelta(hours=1)

    def _conflict_message(self, event: CalendarEvent) -> str:
        end_at = self._event_end(event.start_at, event.end_at)
        return (
            "这个时间段已经有安排："
            f"#{event.id} {event.start_at.strftime('%Y-%m-%d %H:%M')} - "
            f"{end_at.strftime('%H:%M')} {event.title}"
        )
