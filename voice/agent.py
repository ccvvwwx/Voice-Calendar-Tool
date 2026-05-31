from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from calendar_core.event_service import EventService
from calendar_core.models import CalendarEvent
from voice.calendar_tool import combine_end_at, extract_date_from_text, extract_time_range_from_text


@dataclass(frozen=True)
class AgentResult:
    ok: bool
    message: str
    event_id: int | None = None
    event_date: date | None = None
    action: str | None = None


class VoiceAgent:
    """Text-command bridge. Replace internals with model tool-calling later."""

    def __init__(self, event_service: EventService) -> None:
        self.event_service = event_service

    def handle_text(self, text: str) -> AgentResult:
        normalized = text.strip()
        if not normalized:
            return AgentResult(False, "我没有听清楚。")

        try:
            if normalized.startswith(("添加", "新增", "创建", "安排", "记录", "记一下")):
                return self._handle_add(normalized)
            if normalized.startswith(("修改", "编辑", "更改")) or re.match(r"^把\s*#?\d+\s*改", normalized):
                return self._handle_update(normalized)
            if normalized.startswith(("删除", "取消")):
                return self._handle_delete(normalized)
            if normalized.startswith(("查看", "查询", "今天", "明天", "本周")):
                return self._handle_query(normalized)
            if normalized in {"帮助", "help", "?"}:
                return AgentResult(True, self._help_text())
        except ValueError as exc:
            return AgentResult(False, str(exc))

        return AgentResult(False, "暂时只支持添加、删除、查看日程。输入“帮助”可以看示例。")

    def _handle_add(self, text: str) -> AgentResult:
        payload = re.sub(r"^(添加|新增|创建|安排|记录|记一下)\s*", "", text).strip()
        date_part, rest = self._extract_date(payload)
        start_time, end_time, title = self._extract_time_range(rest)
        if not title:
            raise ValueError("请告诉我事件内容，例如：添加 明天 9:00 团队晨会")
        if end_time is None:
            raise ValueError("请告诉我结束时间或持续时间，例如：添加 明天 9:00 到 10:00 团队晨会")

        start_at = datetime.combine(date_part, start_time)
        if start_at <= datetime.now():
            raise ValueError("开始时间已经过去。只能安排未来时间的日程。")
        end_at = self._combine_end_at(date_part, start_time, end_time)
        event = self.event_service.create_event(title=title, start_at=start_at, end_at=end_at)
        return AgentResult(
            True,
            f"已添加：#{event.id} {event.title}\n时间：{self._format_time_span(event)}",
            event_id=event.id,
            event_date=event.start_at.date(),
            action="create",
        )

    def _handle_update(self, text: str) -> AgentResult:
        match = re.search(r"#?(\d+)", text)
        if not match:
            raise ValueError("请告诉我要修改的事件编号，例如：修改 3 明天 9:00 到 10:00 团队晨会")

        event_id = int(match.group(1))
        event = self.event_service.get_event(event_id)
        if event is None:
            return AgentResult(False, f"没有找到编号 #{event_id} 的事件。")

        payload = text[match.end() :].strip()
        payload = re.sub(r"^(改成|改为|改到|修改为|编辑为|更改为)\s*", "", payload).strip()
        payload = re.sub(r"^到\s*", "", payload).strip()
        if not payload:
            raise ValueError("请告诉我新的时间或内容，例如：修改 3 明天 9:00 到 10:00 团队晨会")

        try:
            date_part, rest = self._extract_date(payload, default_date=event.start_at.date())
            start_time, end_time, title = self._extract_time_range(rest)
            start_at = datetime.combine(date_part, start_time)
            end_at = self._combine_end_at(date_part, start_time, end_time)
            new_title = title or event.title
        except ValueError:
            start_at = event.start_at
            end_at = event.end_at or event.start_at + timedelta(hours=1)
            new_title = payload

        updated = self.event_service.update_event(
            event_id=event.id,
            title=new_title,
            start_at=start_at,
            end_at=end_at,
            reminder_minutes=event.reminder_minutes,
            notes=event.notes,
        )
        if updated is None:
            return AgentResult(False, f"没有找到编号 #{event_id} 的事件。")
        return AgentResult(
            True,
            f"已修改：#{updated.id} {updated.title}\n时间：{self._format_time_span(updated)}",
            event_id=updated.id,
            event_date=updated.start_at.date(),
            action="update",
        )

    def _handle_delete(self, text: str) -> AgentResult:
        match = re.search(r"\d+", text)
        if not match:
            raise ValueError("请告诉我要删除的事件编号，例如：删除 3")
        event_id = int(match.group())
        event = self.event_service.get_event(event_id)
        deleted = self.event_service.delete_event(event_id)
        if not deleted:
            return AgentResult(False, f"没有找到编号 #{event_id} 的事件。")
        return AgentResult(
            True,
            f"已删除编号 #{event_id} 的事件。",
            event_id=event_id,
            event_date=event.start_at.date() if event else None,
            action="delete",
        )

    def _handle_query(self, text: str) -> AgentResult:
        if "明天" in text:
            events = self.event_service.events_tomorrow()
            title = "明天的日程"
        elif "本周" in text or "接下来" in text:
            events = self.event_service.events_this_week()
            title = "本周日程"
        else:
            events = self.event_service.events_today()
            title = "今天的日程"

        if not events:
            return AgentResult(True, f"{title}为空。")
        return AgentResult(True, self._format_events(title, events))

    # ── 日期 / 时间解析委托给 calendar_tool 模块级共用函数 ──

    def _extract_date(self, payload: str, default_date: date | None = None) -> tuple[date, str]:
        return extract_date_from_text(payload, default_date)

    def _extract_time_range(self, payload: str) -> tuple[time, time | None, str]:
        return extract_time_range_from_text(payload)

    def _combine_end_at(self, date_part: date, start_time: time, end_time: time | None) -> datetime:
        return combine_end_at(date_part, start_time, end_time)

    def _format_events(self, title: str, events: list[CalendarEvent]) -> str:
        lines = [title]
        for event in events:
            lines.append(
                f"#{event.id} {self._format_time_span(event, include_date=False)} {event.title}"
            )
        return "\n".join(lines)

    def _format_time_span(self, event: CalendarEvent, include_date: bool = True) -> str:
        end_at = event.end_at or event.start_at + timedelta(hours=1)
        if include_date:
            return f"{event.start_at.strftime('%Y-%m-%d %H:%M')} - {end_at.strftime('%H:%M')}"
        return f"{event.start_at.strftime('%m-%d %H:%M')}-{end_at.strftime('%H:%M')}"

    def _help_text(self) -> str:
        return "\n".join(
            [
                "可以这样说：",
                "添加 明天 9:00 团队晨会",
                "添加 明天 9:00 到 10:00 团队晨会",
                "添加 今天 18:30 健身",
                "查看 今天",
                "查看 本周",
                "修改 3 明天 10:00 到 11:00 项目会",
                "删除 3",
            ]
        )
