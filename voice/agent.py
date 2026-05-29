from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from calendar_core.event_service import EventService
from calendar_core.models import CalendarEvent


@dataclass(frozen=True)
class AgentResult:
    ok: bool
    message: str


class VoiceAgent:
    """Text-command bridge. Replace internals with model tool-calling later."""

    def __init__(self, event_service: EventService) -> None:
        self.event_service = event_service

    def handle_text(self, text: str) -> AgentResult:
        normalized = text.strip()
        if not normalized:
            return AgentResult(False, "我没有听清楚。")

        try:
            if normalized.startswith(("添加", "新增", "创建")):
                return self._handle_add(normalized)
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
        payload = re.sub(r"^(添加|新增|创建)\s*", "", text).strip()
        date_part, rest = self._extract_date(payload)
        start_time, title = self._extract_time(rest)
        if not title:
            raise ValueError("请告诉我事件内容，例如：添加 明天 9:00 团队晨会")

        start_at = datetime.combine(date_part, start_time)
        event = self.event_service.create_event(title=title, start_at=start_at)
        return AgentResult(
            True,
            f"已添加：#{event.id} {event.title}\n时间：{event.start_at.strftime('%Y-%m-%d %H:%M')}",
        )

    def _handle_delete(self, text: str) -> AgentResult:
        match = re.search(r"\d+", text)
        if not match:
            raise ValueError("请告诉我要删除的事件编号，例如：删除 3")
        event_id = int(match.group())
        deleted = self.event_service.delete_event(event_id)
        if not deleted:
            return AgentResult(False, f"没有找到编号 #{event_id} 的事件。")
        return AgentResult(True, f"已删除编号 #{event_id} 的事件。")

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

    def _extract_date(self, payload: str) -> tuple[datetime.date, str]:
        now = datetime.now()
        if payload.startswith("明天"):
            return now.date() + timedelta(days=1), payload[2:].strip()
        if payload.startswith("后天"):
            return now.date() + timedelta(days=2), payload[2:].strip()
        if payload.startswith("今天"):
            return now.date(), payload[2:].strip()

        match = re.match(r"(\d{1,2})[月/-](\d{1,2})[日号]?\s*(.*)", payload)
        if match:
            month = int(match.group(1))
            day = int(match.group(2))
            date_value = now.date().replace(month=month, day=day)
            return date_value, match.group(3).strip()

        return now.date(), payload

    def _extract_time(self, payload: str) -> tuple[time, str]:
        match = re.match(r"(?:(上午|下午|晚上|中午|早上)\s*)?(\d{1,2})(?::|点)?(\d{1,2})?分?\s*(.*)", payload)
        if not match:
            raise ValueError("请告诉我时间，例如：添加 明天 9:00 团队晨会")

        period = match.group(1) or ""
        hour = int(match.group(2))
        minute = int(match.group(3) or 0)
        title = match.group(4).strip()

        if period in {"下午", "晚上"} and hour < 12:
            hour += 12
        elif period == "中午" and hour < 11:
            hour += 12

        if hour > 23 or minute > 59:
            raise ValueError("时间格式不正确。")
        return time(hour=hour, minute=minute), title

    def _format_events(self, title: str, events: list[CalendarEvent]) -> str:
        lines = [title]
        for event in events:
            lines.append(
                f"#{event.id} {event.start_at.strftime('%m-%d %H:%M')} {event.title}"
            )
        return "\n".join(lines)

    def _help_text(self) -> str:
        return "\n".join(
            [
                "可以这样说：",
                "添加 明天 9:00 团队晨会",
                "添加 今天 18:30 健身",
                "查看 今天",
                "查看 本周",
                "删除 3",
            ]
        )
