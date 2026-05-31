from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from calendar_core.event_service import EventService
from calendar_core.models import CalendarEvent
from voice.agent import AgentResult, VoiceAgent


@dataclass(frozen=True)
class CalendarToolResult:
    ok: bool
    message: str
    action: str | None = None
    event_id: int | None = None
    event_date: date | None = None
    open_date: date | None = None
    candidate_event_ids: list[int] = field(default_factory=list)
    open_detail: bool = False
    close_detail: bool = False


@dataclass(frozen=True)
class EventQuery:
    normalized: str
    specific_tokens: tuple[str, ...]
    wants_meeting: bool
    wants_schedule: bool


@dataclass(frozen=True)
class EventDraft:
    title: str
    start_at: datetime
    end_at: datetime
    reminder_minutes: int
    notes: str


class CalendarToolService:
    QUERY_FILLER_PHRASES = (
        "帮我看看",
        "帮我查查",
        "帮我查",
        "看一下",
        "查一下",
        "有没有",
        "有什么",
        "有哪些",
        "什么",
        "多少",
        "一下",
        "多个",
        "全部",
        "所有",
        "这些",
        "它们",
        "删除",
        "删掉",
        "取消",
        "移除",
        "是的",
        "确认",
        "继续",
        "帮我",
        "请问",
        "看看",
        "查查",
        "查看",
        "查询",
        "告诉我",
        "我有",
        "我的",
        "还有",
        "吗",
        "呢",
        "啊",
        "呀",
        "的",
        "和",
    )
    SCHEDULE_QUERY_WORDS = (
        "日程安排",
        "会议安排",
        "安排",
        "日程",
        "计划",
        "事项",
        "事件",
        "提醒",
    )
    MEETING_QUERY_WORDS = (
        "会议",
        "开会",
        "晨会",
        "早会",
        "例会",
        "周会",
        "站会",
        "评审",
        "复盘",
        "同步",
        "沟通",
        "讨论",
        "汇报",
        "面试",
    )
    MEETING_EVENT_WORDS = (
        "会议",
        "开会",
        "晨会",
        "早会",
        "例会",
        "周会",
        "站会",
        "评审",
        "复盘",
        "同步",
        "沟通",
        "讨论",
        "汇报",
        "面试",
        "会面",
    )
    QUERY_SEPARATOR_RE = re.compile(r"[\s,，。！？?；;：:、/|]+")

    def __init__(self, event_service: EventService, fallback_agent: VoiceAgent) -> None:
        self.event_service = event_service
        self.fallback_agent = fallback_agent

    def execute(self, payload: dict[str, Any]) -> CalendarToolResult:
        command = str(payload.get("command") or "").strip()
        action = str(payload.get("action") or "").strip().lower()

        if command and not action:
            command_range = self._range_payload_from_command(payload)
            if command_range is None:
                return self._from_agent_result(self.fallback_agent.handle_text(command))
            payload = {**payload, **command_range, "action": "query"}
            action = "query"

        aliases = {
            "add": "create",
            "新增": "create",
            "添加": "create",
            "edit": "update",
            "modify": "update",
            "修改": "update",
            "delete_event": "delete",
            "remove": "delete",
            "删除": "delete",
            "cancel": "delete",
            "query": "query",
            "view": "query",
            "查看": "query",
        }
        action = aliases.get(action, action)

        try:
            if action == "create":
                return self._create(payload)
            if action == "update":
                return self._update(payload)
            if action == "delete":
                return self._delete(payload)
            if action == "query":
                return self._query(payload)
            if action == "select":
                return self._select(payload)
            if action == "detail":
                return self._detail(payload)
            if action == "close_detail":
                return CalendarToolResult(
                    True,
                    "已关闭日程详情。",
                    action="close_detail",
                    close_detail=True,
                )
        except ValueError as exc:
            return CalendarToolResult(False, str(exc), action=action)

        if command:
            return self._from_agent_result(self.fallback_agent.handle_text(command))
        return CalendarToolResult(False, "没有收到可执行的日历操作。")

    def _create(self, payload: dict[str, Any]) -> CalendarToolResult:
        drafts = [
            self._event_draft_from_payload(event_payload, index=index)
            for index, event_payload in enumerate(self._create_payloads(payload), start=1)
        ]
        events = [self._create_event(draft) for draft in drafts]
        return self._create_result(events)

    def _create_payloads(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        raw_events = payload.get("events")
        if raw_events is None:
            return [payload]
        if not isinstance(raw_events, list) or not raw_events:
            raise ValueError("批量添加日程时，events 必须是非空数组。")
        if not all(isinstance(item, dict) for item in raw_events):
            raise ValueError("批量添加日程时，events 里的每一项都必须是对象。")
        return [self._merge_create_defaults(payload, item) for item in raw_events]

    def _merge_create_defaults(self, payload: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
        defaults = {
            key: payload[key]
            for key in ("reminder_minutes",)
            if key in payload and key not in item
        }
        return {**defaults, **item}

    def _event_draft_from_payload(self, payload: dict[str, Any], index: int | None = None) -> EventDraft:
        prefix = f"第 {index} 个日程" if index is not None else "日程"
        title = self._clean_title(payload.get("title"), field_name=f"{prefix}标题")
        notes = str(payload.get("notes") or "").strip()
        start_at = self._parse_datetime(payload.get("start_at") or payload.get("start"))
        if start_at is None:
            raise ValueError(f"{prefix}缺少开始时间。")

        end_at = self._parse_datetime(payload.get("end_at") or payload.get("end"))
        if end_at is None:
            duration_minutes = self._int_or_none(payload.get("duration_minutes"))
            end_at = start_at + timedelta(minutes=duration_minutes or 60)
        if end_at <= start_at:
            raise ValueError(f"{prefix}结束时间需要晚于开始时间。")

        reminder_minutes = self._int_or_none(payload.get("reminder_minutes"))
        return EventDraft(
            title=title,
            start_at=start_at,
            end_at=end_at,
            reminder_minutes=10 if reminder_minutes is None else reminder_minutes,
            notes=notes,
        )

    def _create_event(self, draft: EventDraft) -> CalendarEvent:
        return self.event_service.create_event(
            title=draft.title,
            start_at=draft.start_at,
            end_at=draft.end_at,
            reminder_minutes=draft.reminder_minutes,
            notes=draft.notes,
        )

    def _create_result(self, events: list[CalendarEvent]) -> CalendarToolResult:
        ordered_events = sorted(events, key=lambda item: item.start_at)
        first_event = ordered_events[0]
        if len(events) == 1:
            message = f"已添加：#{first_event.id} {first_event.title}\n时间：{self._format_time_span(first_event)}"
        else:
            lines = [f"已添加 {len(events)} 个日程："]
            for event in ordered_events[:8]:
                lines.append(f"#{event.id} {self._format_time_span(event)} {event.title}")
            if len(events) > 8:
                lines.append(f"还有 {len(events) - 8} 个也已添加。")
            message = "\n".join(lines)

        return CalendarToolResult(
            True,
            message,
            action="create",
            event_id=first_event.id,
            event_date=first_event.start_at.date(),
            open_date=first_event.start_at.date(),
            candidate_event_ids=[event.id for event in events] if len(events) > 1 else [],
        )

    def _update(self, payload: dict[str, Any]) -> CalendarToolResult:
        candidates = self._resolve_target(payload)
        if len(candidates) != 1:
            return self._candidate_result("修改", candidates, payload)

        event = candidates[0]
        title = str(payload.get("title") or event.title).strip()
        if not title:
            title = event.title
        notes_value = payload.get("notes")
        notes = event.notes if notes_value is None else str(notes_value).strip()
        start_at = self._parse_datetime(payload.get("start_at") or payload.get("start")) or event.start_at
        end_at = self._parse_datetime(payload.get("end_at") or payload.get("end"))
        if end_at is None:
            end_at = event.end_at or start_at + timedelta(hours=1)
        reminder_minutes = self._int_or_none(payload.get("reminder_minutes"))

        updated = self.event_service.update_event(
            event_id=event.id,
            title=title,
            start_at=start_at,
            end_at=end_at,
            reminder_minutes=event.reminder_minutes if reminder_minutes is None else reminder_minutes,
            notes=notes,
        )
        if updated is None:
            return CalendarToolResult(False, f"没有找到编号 #{event.id} 的事件。", action="update")

        return CalendarToolResult(
            True,
            f"已修改：#{updated.id} {updated.title}\n时间：{self._format_time_span(updated)}",
            action="update",
            event_id=updated.id,
            event_date=updated.start_at.date(),
            open_date=updated.start_at.date(),
        )

    def _delete(self, payload: dict[str, Any]) -> CalendarToolResult:
        explicit_events = self._events_by_ids(self._payload_event_ids(payload))
        if explicit_events:
            return self._delete_events(explicit_events)

        candidates = self._resolve_target(payload)
        if len(candidates) > 1 and self._allows_bulk_delete(payload):
            return self._delete_events(candidates)

        if len(candidates) != 1:
            return self._candidate_result("删除", candidates, payload)

        return self._delete_events(candidates)

    def _delete_events(self, events: list[CalendarEvent]) -> CalendarToolResult:
        if not events:
            return CalendarToolResult(False, "没有找到要删除的日程。", action="delete")

        ordered_events = sorted(events, key=lambda event: event.start_at)
        deleted_ids = self.event_service.delete_events([event.id for event in ordered_events])
        deleted_id_set = set(deleted_ids)
        deleted_events = [event for event in ordered_events if event.id in deleted_id_set]
        if not deleted_events:
            return CalendarToolResult(False, "没有找到要删除的日程。", action="delete")

        first_event = deleted_events[0]
        if len(deleted_events) == 1:
            message = f"已删除：#{first_event.id} {first_event.title}。"
        else:
            lines = [f"已删除 {len(deleted_events)} 个日程："]
            for event in deleted_events[:8]:
                lines.append(f"#{event.id} {self._format_time_span(event)} {event.title}")
            if len(deleted_events) > 8:
                lines.append(f"还有 {len(deleted_events) - 8} 个也已删除。")
            message = "\n".join(lines)

        return CalendarToolResult(
            True,
            message,
            action="delete",
            event_id=first_event.id,
            event_date=first_event.start_at.date(),
            open_date=first_event.start_at.date(),
        )

    def _query(self, payload: dict[str, Any]) -> CalendarToolResult:
        command_range = self._range_payload_from_command(payload)
        if command_range is not None:
            payload = {**payload, **command_range}

        events = self._find_events(payload)
        target = events[0] if events else None
        range_start, range_end, range_label = self._query_range(payload)
        target_date = self._target_date(payload) or (target.start_at.date() if target else date.today())
        target = events[0] if self._has_locator(payload) and events else None

        if not events:
            if range_start is not None and range_end is not None:
                return CalendarToolResult(
                    True,
                    f"{range_label}没有日程。",
                    action="query",
                    open_date=range_start.date(),
                )
            return CalendarToolResult(
                True,
                f"{target_date.strftime('%Y-%m-%d')} 没有找到匹配日程。",
                action="query",
                open_date=target_date,
            )

        if range_start is not None and range_end is not None:
            return self._range_query_result(events, range_start, range_end, range_label)

        title = target_date.strftime("%Y-%m-%d 的日程")
        lines = [title]
        for event in events[:8]:
            lines.append(f"#{event.id} {self._format_time_span(event, include_date=False)} {event.title}")
        if len(events) > 8:
            lines.append(f"还有 {len(events) - 8} 个日程。")

        return CalendarToolResult(
            True,
            "\n".join(lines),
            action="query",
            event_id=target.id if target else None,
            event_date=target.start_at.date() if target else target_date,
            open_date=target.start_at.date() if target else target_date,
            candidate_event_ids=[event.id for event in events] if self._has_locator(payload) else [],
        )

    def _range_query_result(
        self,
        events: list[CalendarEvent],
        range_start: datetime,
        range_end: datetime,
        range_label: str,
    ) -> CalendarToolResult:
        ordered_events = sorted(events, key=lambda event: event.start_at)
        lines = [f"{range_label}共有 {len(ordered_events)} 个日程："]
        current_date: date | None = None
        for event in ordered_events[:12]:
            if event.start_at.date() != current_date:
                current_date = event.start_at.date()
                lines.append(current_date.strftime("%m月%d日"))
            lines.append(f"#{event.id} {self._format_time_span(event, include_date=False)} {event.title}")
        if len(ordered_events) > 12:
            lines.append(f"还有 {len(ordered_events) - 12} 个日程。")

        first_event = ordered_events[0]
        return CalendarToolResult(
            True,
            "\n".join(lines),
            action="query",
            event_id=None,
            event_date=first_event.start_at.date(),
            open_date=first_event.start_at.date(),
            candidate_event_ids=[event.id for event in ordered_events],
        )

    def _select(self, payload: dict[str, Any]) -> CalendarToolResult:
        candidates = self._resolve_target(payload)
        if len(candidates) != 1:
            return self._candidate_result("定位", candidates, payload)

        event = candidates[0]
        return CalendarToolResult(
            True,
            f"已定位：#{event.id} {self._format_time_span(event)} {event.title}",
            action="select",
            event_id=event.id,
            event_date=event.start_at.date(),
            open_date=event.start_at.date(),
            candidate_event_ids=[event.id],
        )

    def _detail(self, payload: dict[str, Any]) -> CalendarToolResult:
        candidates = self._resolve_target(payload)
        if len(candidates) != 1:
            return self._candidate_result("查看详情", candidates, payload)

        event = candidates[0]
        notes = f"\n备注：{event.notes}" if event.notes else ""
        return CalendarToolResult(
            True,
            f"已打开日程详情：#{event.id} {event.title}\n时间：{self._format_time_span(event)}{notes}",
            action="detail",
            event_id=event.id,
            event_date=event.start_at.date(),
            open_date=event.start_at.date(),
            candidate_event_ids=[event.id],
            open_detail=True,
        )

    def _resolve_target(self, payload: dict[str, Any]) -> list[CalendarEvent]:
        event_id = self._int_or_none(payload.get("event_id"))
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        if event_id is None and isinstance(target, dict):
            event_id = self._int_or_none(target.get("event_id"))
        if event_id is not None:
            event = self.event_service.get_event(event_id)
            return [event] if event else []

        context_event = self._event_from_context(payload)
        if context_event is not None:
            return [context_event]

        candidates = self._find_events(payload)
        if self._is_recent_lookup(payload) and candidates:
            return [candidates[0]]
        return candidates

    def _payload_event_ids(self, payload: dict[str, Any]) -> list[int]:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        raw_values = (
            payload.get("event_ids"),
            target.get("event_ids"),
            payload.get("event_id"),
            target.get("event_id"),
        )
        event_ids: list[int] = []
        for raw_value in raw_values:
            if isinstance(raw_value, list):
                event_ids.extend(
                    event_id
                    for value in raw_value
                    if (event_id := self._int_or_none(value)) is not None
                )
            elif (event_id := self._int_or_none(raw_value)) is not None:
                event_ids.append(event_id)
        return list(dict.fromkeys(event_ids))

    def _events_by_ids(self, event_ids: list[int]) -> list[CalendarEvent]:
        return [
            event
            for event_id in event_ids
            if (event := self.event_service.get_event(event_id)) is not None
        ]

    def _find_events(self, payload: dict[str, Any]) -> list[CalendarEvent]:
        command_range = self._range_payload_from_command(payload)
        if command_range is not None:
            payload = {**payload, **command_range}

        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        context = self._context(payload)
        date_value = (
            self._parse_date(payload.get("date"))
            or self._parse_date(target.get("date"))
            or self._parse_datetime(payload.get("start_at") or target.get("start_at"), allow_date=True)
        )
        if isinstance(date_value, datetime):
            date_value = date_value.date()

        range_start = self._parse_datetime(payload.get("range_start") or target.get("range_start"), allow_date=True)
        range_end = self._parse_datetime(payload.get("range_end") or target.get("range_end"), allow_date=True)
        if isinstance(range_start, date) and not isinstance(range_start, datetime):
            range_start = datetime.combine(range_start, time.min)
        if isinstance(range_end, date) and not isinstance(range_end, datetime):
            range_end = datetime.combine(range_end, time.min) + timedelta(days=1)

        if date_value is not None:
            start_at = datetime.combine(date_value, time.min)
            end_at = start_at + timedelta(days=1)
        elif range_start is not None and range_end is not None:
            start_at = range_start
            end_at = range_end
        elif self._context_candidate_ids(payload):
            events = [
                event
                for event_id in self._context_candidate_ids(payload)
                if (event := self.event_service.get_event(event_id)) is not None
            ]
            start_at = None
            end_at = None
        elif context.get("current_date"):
            current_date = self._parse_date(context.get("current_date"))
            start_at = datetime.combine(current_date, time.min) if current_date else None
            end_at = start_at + timedelta(days=1) if start_at else None
            events = self.event_service.events_between(start_at, end_at) if start_at and end_at else []
        else:
            today = date.today()
            start_at = datetime.combine(today - timedelta(days=1), time.min)
            end_at = datetime.combine(today + timedelta(days=30), time.min)
        if "events" not in locals():
            events = self.event_service.events_between(start_at, end_at)

        ordinal_event = self._event_by_ordinal(payload, events)
        if ordinal_event is not None:
            return [ordinal_event]

        query = " ".join(
            str(value or "").strip()
            for value in (
                payload.get("query"),
                payload.get("command") if str(payload.get("action") or "").lower() in {"delete", "select", "detail"} else "",
                payload.get("title") if str(payload.get("action") or "").lower() != "update" else "",
                target.get("query"),
                target.get("title"),
                target.get("description"),
            )
            if str(value or "").strip()
        )
        if query:
            events = self._filter_by_query(events, query)

        time_hint = (
            self._parse_time(payload.get("time_hint"))
            or self._parse_time(target.get("time_hint"))
            or self._parse_time(payload.get("start_time"))
            or self._parse_time(target.get("start_time"))
        )
        if time_hint is not None:
            events = self._rank_by_time(events, time_hint)

        if self._is_recent_lookup(payload):
            events = sorted(events, key=lambda event: event.id, reverse=True)

        return events

    def _query_range(self, payload: dict[str, Any]) -> tuple[datetime | None, datetime | None, str]:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        range_start = self._parse_datetime(payload.get("range_start") or target.get("range_start"), allow_date=True)
        range_end = self._parse_datetime(payload.get("range_end") or target.get("range_end"), allow_date=True)
        if isinstance(range_start, date) and not isinstance(range_start, datetime):
            range_start = datetime.combine(range_start, time.min)
        if isinstance(range_end, date) and not isinstance(range_end, datetime):
            range_end = datetime.combine(range_end, time.min) + timedelta(days=1)
        label = str(payload.get("date_range_label") or target.get("date_range_label") or "").strip()
        if not label and range_start is not None and range_end is not None:
            display_end = (range_end - timedelta(days=1)).date()
            label = f"{range_start.strftime('%m月%d日')}到{display_end.strftime('%m月%d日')}"
        return range_start, range_end, label or "这段时间"

    def _range_payload_from_command(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        command = str(payload.get("command") or "").strip()
        if not command:
            return None

        now = date.today()
        compact = self._compact_text(command)
        if "下周" in compact:
            start = now + timedelta(days=(7 - now.weekday()))
            end = start + timedelta(days=7)
            return {
                "range_start": start.isoformat(),
                "range_end": (end - timedelta(days=1)).isoformat(),
                "date_range_label": "下周",
            }

        match = re.search(
            r"(?:(\d{1,2})月)?(\d{1,2})[日号]?(?:到|至|~|-)(?:(\d{1,2})月)?(\d{1,2})[日号]?",
            command,
        )
        if not match:
            return None

        start_month = int(match.group(1) or now.month)
        start_day = int(match.group(2))
        end_month = int(match.group(3) or start_month)
        end_day = int(match.group(4))
        try:
            start = date(now.year, start_month, start_day)
            end = date(now.year, end_month, end_day)
        except ValueError:
            return None
        if end < start:
            end = date(now.year + 1, end_month, end_day)
        return {
            "range_start": start.isoformat(),
            "range_end": end.isoformat(),
            "date_range_label": f"{start_month}月{start_day}日到{end_month}月{end_day}日",
        }

    def _has_locator(self, payload: dict[str, Any]) -> bool:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        return any(
            str(value or "").strip()
            for value in (
                payload.get("query"),
                payload.get("time_hint"),
                payload.get("ordinal"),
                target.get("query"),
                target.get("time_hint"),
                target.get("ordinal"),
                target.get("description"),
                target.get("recent"),
            )
        )

    def _is_recent_lookup(self, payload: dict[str, Any]) -> bool:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        recent_hint = str(payload.get("recent") or target.get("recent") or "").strip().lower()
        return recent_hint in {"true", "1", "yes", "last", "latest", "刚刚", "最近"}

    def _allows_bulk_delete(self, payload: dict[str, Any]) -> bool:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        explicit = (
            payload.get("delete_all_matches"),
            payload.get("all_matches"),
            payload.get("all"),
            target.get("delete_all_matches"),
            target.get("all_matches"),
            target.get("all"),
        )
        if any(self._truthy(value) for value in explicit):
            return True

        text = "".join(
            str(value or "")
            for value in (
                payload.get("command"),
                payload.get("query"),
                target.get("query"),
                target.get("description"),
            )
        )
        compact = self._compact_text(text)
        if self._context_candidate_ids(payload) and compact in {"是", "是的", "确认", "继续", "可以", "对"}:
            return True
        return any(word in compact for word in ("全部", "所有", "多个", "这些", "它们", "都删", "都删除", "一起删"))

    def _context(self, payload: dict[str, Any]) -> dict[str, Any]:
        context = payload.get("context")
        return context if isinstance(context, dict) else {}

    def _context_candidate_ids(self, payload: dict[str, Any]) -> list[int]:
        context = self._context(payload)
        raw_ids = context.get("candidate_event_ids") or context.get("current_event_ids") or []
        if not isinstance(raw_ids, list):
            return []
        return [event_id for value in raw_ids if (event_id := self._int_or_none(value)) is not None]

    def _event_from_context(self, payload: dict[str, Any]) -> CalendarEvent | None:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        if self._has_locator(payload):
            return None

        selected_id = self._int_or_none(self._context(payload).get("selected_event_id"))
        if selected_id is None:
            selected_id = self._int_or_none(target.get("selected_event_id"))
        if selected_id is not None:
            return self.event_service.get_event(selected_id)
        return None

    def _event_by_ordinal(
        self,
        payload: dict[str, Any],
        events: list[CalendarEvent],
    ) -> CalendarEvent | None:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        ordinal = self._int_or_none(payload.get("ordinal"))
        if ordinal is None:
            ordinal = self._int_or_none(target.get("ordinal"))
        if ordinal is None:
            ordinal = self._ordinal_from_text(
                " ".join(
                    str(value or "")
                    for value in (
                        payload.get("query"),
                        target.get("query"),
                        target.get("description"),
                    )
                )
            )
        if ordinal is None or ordinal < 1 or ordinal > len(events):
            return None
        return events[ordinal - 1]

    def _ordinal_from_text(self, text: str) -> int | None:
        lowered = text.strip().lower()
        words = {
            "第一个": 1,
            "第一": 1,
            "1": 1,
            "第二个": 2,
            "第二": 2,
            "2": 2,
            "第三个": 3,
            "第三": 3,
            "3": 3,
            "第四个": 4,
            "第四": 4,
            "4": 4,
            "第五个": 5,
            "第五": 5,
            "5": 5,
        }
        for word, value in words.items():
            if word in lowered:
                return value
        return None

    def _candidate_result(
        self,
        verb: str,
        candidates: list[CalendarEvent],
        payload: dict[str, Any],
    ) -> CalendarToolResult:
        target_date = self._target_date(payload)
        action = {
            "修改": "update",
            "删除": "delete",
            "定位": "select",
            "查看详情": "detail",
        }.get(verb)
        if not candidates:
            return CalendarToolResult(
                False,
                f"没有找到要{verb}的日程。你可以再说具体日期、时间或标题。",
                action=action,
                open_date=target_date,
            )

        lines = [f"找到了多个可能要{verb}的日程，请再说编号或更具体的时间："]
        for event in candidates[:5]:
            lines.append(f"#{event.id} {self._format_time_span(event)} {event.title}")
        first = candidates[0]
        return CalendarToolResult(
            False,
            "\n".join(lines),
            action=action,
            event_id=first.id,
            event_date=first.start_at.date(),
            open_date=first.start_at.date(),
            candidate_event_ids=[event.id for event in candidates[:5]],
        )

    def _target_date(self, payload: dict[str, Any]) -> date | None:
        return self.target_date(payload)

    def target_date(self, payload: dict[str, Any]) -> date | None:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        parsed = (
            self._parse_date(payload.get("date"))
            or self._parse_date(target.get("date"))
            or self._parse_datetime(payload.get("start_at") or target.get("start_at"), allow_date=True)
        )
        if isinstance(parsed, datetime):
            return parsed.date()
        return parsed

    def _filter_by_query(self, events: list[CalendarEvent], query: str) -> list[CalendarEvent]:
        event_query = self._build_event_query(query)
        if not event_query.normalized:
            return events

        if not event_query.specific_tokens:
            if event_query.wants_meeting:
                return self._meeting_events(events)
            if event_query.wants_schedule:
                return events
            return events

        ranked = self._rank_query_matches(events, event_query)
        if ranked:
            return ranked

        if event_query.wants_meeting:
            return self._meeting_events(events)
        if event_query.wants_schedule:
            return events
        return []

    def _build_event_query(self, query: str) -> EventQuery:
        normalized = self._normalize_query(query)
        compact = normalized.replace(" ", "")
        wants_meeting = self._wants_meeting_query(compact)
        wants_schedule = any(word in compact for word in self.SCHEDULE_QUERY_WORDS)

        removable_phrases = (
            *self.QUERY_FILLER_PHRASES,
            *self.SCHEDULE_QUERY_WORDS,
            *self.MEETING_QUERY_WORDS,
            *(("会",) if wants_meeting else ()),
        )
        specific_tokens: list[str] = []
        for part in [*normalized.split(), compact]:
            token = part
            for phrase in removable_phrases:
                token = token.replace(phrase, "")
            if token:
                specific_tokens.append(token)

        return EventQuery(
            normalized=normalized,
            specific_tokens=tuple(dict.fromkeys(specific_tokens)),
            wants_meeting=wants_meeting,
            wants_schedule=wants_schedule,
        )

    def _wants_meeting_query(self, compact_query: str) -> bool:
        return (
            any(word in compact_query for word in self.MEETING_QUERY_WORDS)
            or compact_query.endswith("会")
            or "的会" in compact_query
            or "个会" in compact_query
        )

    def _normalize_query(self, query: str) -> str:
        normalized = self.QUERY_SEPARATOR_RE.sub(" ", query.strip().lower())
        return " ".join(normalized.split())

    def _rank_query_matches(
        self,
        events: list[CalendarEvent],
        event_query: EventQuery,
    ) -> list[CalendarEvent]:
        ranked: list[tuple[int, CalendarEvent]] = []
        meeting_ranked: list[tuple[int, CalendarEvent]] = []
        for event in events:
            haystack = self._event_search_text(event)
            score = sum(1 for token in event_query.specific_tokens if token in haystack)
            if not score:
                continue
            ranked.append((score, event))
            if event_query.wants_meeting and self._is_meeting_event(event):
                meeting_ranked.append((score + 1, event))

        matches = meeting_ranked if meeting_ranked else ranked
        return [
            event
            for _score, event in sorted(matches, key=lambda item: (-item[0], item[1].start_at))
        ]

    def _meeting_events(self, events: list[CalendarEvent]) -> list[CalendarEvent]:
        return [event for event in events if self._is_meeting_event(event)]

    def _is_meeting_event(self, event: CalendarEvent) -> bool:
        title = self._compact_text(event.title)
        haystack = self._event_search_text(event)
        if any(word in haystack for word in self.MEETING_EVENT_WORDS):
            return True
        return title.endswith("会")

    def _event_search_text(self, event: CalendarEvent) -> str:
        return self._compact_text(f"{event.title} {event.notes}")

    def _compact_text(self, text: str) -> str:
        return self.QUERY_SEPARATOR_RE.sub("", text.strip().lower())

    def _rank_by_time(self, events: list[CalendarEvent], time_hint: time) -> list[CalendarEvent]:
        hint_minutes = time_hint.hour * 60 + time_hint.minute

        def distance(event: CalendarEvent) -> int:
            start = event.start_at.hour * 60 + event.start_at.minute
            end_at = event.end_at or event.start_at + timedelta(hours=1)
            end = end_at.hour * 60 + end_at.minute
            if start <= hint_minutes <= end:
                return 0
            return min(abs(start - hint_minutes), abs(end - hint_minutes))

        close_events = [event for event in events if distance(event) <= 180]
        return sorted(close_events, key=lambda event: (distance(event), event.start_at))

    def _clean_title(self, value: Any, field_name: str = "日程标题") -> str:
        title = str(value or "").strip()
        if not title:
            raise ValueError(f"缺少{field_name}。")
        return title

    def _parse_datetime(self, value: Any, allow_date: bool = False) -> datetime | date | None:
        text = str(value or "").strip()
        if not text:
            return None
        normalized = text.replace("T", " ").replace("/", "-")
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(normalized, fmt)
            except ValueError:
                pass
        if allow_date:
            return self._parse_date(text)
        try:
            return datetime.fromisoformat(normalized)
        except ValueError:
            return None

    def _parse_date(self, value: Any) -> date | None:
        text = str(value or "").strip()
        if not text:
            return None
        for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                pass
        return None

    def _parse_time(self, value: Any) -> time | None:
        text = str(value or "").strip()
        if not text:
            return None
        for fmt in ("%H:%M", "%H:%M:%S"):
            try:
                return datetime.strptime(text, fmt).time()
            except ValueError:
                pass
        return None

    def _int_or_none(self, value: Any) -> int | None:
        try:
            if value is None or value == "":
                return None
            return int(value)
        except (TypeError, ValueError):
            return None

    def _truthy(self, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return value != 0
        text = str(value or "").strip().lower()
        return text in {"true", "1", "yes", "y", "确认", "是", "是的", "全部", "所有"}

    def _format_time_span(self, event: CalendarEvent, include_date: bool = True) -> str:
        end_at = event.end_at or event.start_at + timedelta(hours=1)
        if include_date:
            return f"{event.start_at.strftime('%Y-%m-%d %H:%M')} - {end_at.strftime('%H:%M')}"
        return f"{event.start_at.strftime('%H:%M')}-{end_at.strftime('%H:%M')}"

    def _from_agent_result(self, result: AgentResult) -> CalendarToolResult:
        return CalendarToolResult(
            result.ok,
            result.message,
            action=result.action,
            event_id=result.event_id,
            event_date=result.event_date,
            open_date=result.event_date,
        )
