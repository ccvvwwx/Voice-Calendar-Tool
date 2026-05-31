from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from calendar_core.event_service import EventService
from calendar_core.models import CalendarEvent

# ═══════════════════════════════════════════════════════════════
# 模块级共用解析函数（CalendarToolService 和 VoiceAgent 共用）
# ═══════════════════════════════════════════════════════════════

_QUERY_SEPARATOR_RE = re.compile(r"[\s,，。！？?；;：:、/|]+")

_OPEN_PHRASES = (
    "打开日历", "显示日历", "查看日历", "看日历",
    "打开日程", "显示日程", "打开日程表", "显示日程表",
)
_CLOSE_PHRASES = (
    "关闭日历", "关掉日历", "隐藏日历", "收起日历",
    "关闭日程", "隐藏日程", "关闭日程表", "隐藏日程表",
)


def _now_cst() -> datetime:
    """Return current datetime in Asia/Shanghai timezone."""
    try:
        tz = ZoneInfo("Asia/Shanghai")
    except ZoneInfoNotFoundError:
        tz = timezone(timedelta(hours=8))
    return datetime.now(tz)


def compact_text(text: str) -> str:
    """Remove separators and lowercase for fuzzy matching."""
    return _QUERY_SEPARATOR_RE.sub("", text.strip().lower())


def looks_like_open_command(payload: dict[str, Any]) -> bool:
    """Check whether a tool payload intends to open the calendar window."""
    action = str(payload.get("action") or "").strip().lower()
    if action in {"open", "show"}:
        return True
    combined = " ".join(
        str(payload.get(key) or "") for key in ("command", "_spoken_text", "query")
    )
    normalized = compact_text(combined)
    if any(word in normalized for word in ("日历", "日程")) and any(
        verb in normalized for verb in ("翻到", "翻至", "跳到", "跳至", "切换到", "切到", "转到")
    ):
        return True
    return any(phrase in normalized for phrase in _OPEN_PHRASES)


def looks_like_close_command(payload: dict[str, Any]) -> bool:
    """Check whether a tool payload intends to close the calendar window."""
    action = str(payload.get("action") or "").strip().lower()
    if action in {"close", "hide"}:
        return True
    combined = " ".join(
        str(payload.get(key) or "") for key in ("command", "_spoken_text", "query")
    )
    normalized = compact_text(combined)
    return any(phrase in normalized for phrase in _CLOSE_PHRASES)


_CN_DIGITS: dict[str, int] = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}
_CN_NUMBER_PATTERN = r"(?:零|一|二|两|三|四|五|六|七|八|九|十[一二三四五六七八九]?|[一二三四五六七八九]十[一二三四五六七八九]?)"
_DATE_NUMBER_PATTERN = rf"(?:\d{{1,2}}|{_CN_NUMBER_PATTERN})"
_MONTH_DAY_RE = re.compile(
    rf"(?P<month>{_DATE_NUMBER_PATTERN})\s*[月/-]\s*(?P<day>{_DATE_NUMBER_PATTERN})\s*[日号]?"
)
_LEADING_MONTH_DAY_RE = re.compile(
    rf"(?P<month>{_DATE_NUMBER_PATTERN})\s*[月/-]\s*(?P<day>{_DATE_NUMBER_PATTERN})\s*[日号]?\s*(?P<rest>.*)"
)


def _cn_to_int(text: str) -> int | None:
    """Convert Chinese numeral to integer. Returns None on failure."""
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        pass
    if text in _CN_DIGITS:
        return _CN_DIGITS[text]
    if "百" in text:
        left, _, right = text.partition("百")
        hundreds = _CN_DIGITS.get(left, 1 if not left else 0)
        remainder = _cn_to_int(right) if right else 0
        return hundreds * 100 + int(remainder or 0) if remainder is not None else None
    if "十" in text:
        left, _, right = text.partition("十")
        tens = _CN_DIGITS.get(left, 1 if not left else 0)
        ones = _CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    return None


def _month_day_to_date(month_text: str, day_text: str, *, roll_forward: bool) -> date | None:
    month = _cn_to_int(month_text)
    day = _cn_to_int(day_text)
    if month is None or day is None:
        return None

    today = _now_cst().date()
    try:
        parsed = today.replace(month=month, day=day)
    except ValueError:
        return None
    if roll_forward and parsed < today:
        try:
            return parsed.replace(year=parsed.year + 1)
        except ValueError:
            return None
    return parsed


def _parse_spoken_date(text: str) -> date | None:
    """Extract a date from Chinese text. Returns None if no date found
    (unlike extract_date_from_text which falls back to today)."""
    today = _now_cst().date()
    normalized = compact_text(text)
    if "后天" in normalized:
        return today + timedelta(days=2)
    if "明天" in normalized:
        return today + timedelta(days=1)
    if "今天" in normalized:
        return today

    match = _MONTH_DAY_RE.search(text)
    if match:
        return _month_day_to_date(
            match.group("month"),
            match.group("day"),
            roll_forward=False,
        )
    return None


def extract_date_from_text(text: str, default_date: date | None = None) -> tuple[date, str]:
    """Extract a date from natural Chinese text. Returns (date, remaining_text).
    Supports both ASCII digits (6月3日) and Chinese numerals (六月三日)."""
    today = _now_cst().date()
    if text.startswith("明天"):
        return today + timedelta(days=1), text[2:].strip()
    if text.startswith("后天"):
        return today + timedelta(days=2), text[2:].strip()
    if text.startswith("今天"):
        return today, text[2:].strip()

    match = _LEADING_MONTH_DAY_RE.match(text)
    if match:
        parsed = _month_day_to_date(
            match.group("month"),
            match.group("day"),
            roll_forward=False,
        )
        if parsed is not None:
            return parsed, match.group("rest").strip()

    return default_date or today, text


def extract_time_range_from_text(payload: str) -> tuple[time, time | None, str]:
    """Extract start_time, end_time, title from natural Chinese text."""
    payload = re.sub(r"^(从|在|于)\s*", "", payload.strip())
    start_time, rest, period = _consume_time_from_text(payload)
    connector = re.match(r"^(?:到|至|-|~|—)\s*(.*)", rest)
    if not connector:
        return start_time, None, rest.strip()
    end_time, title, _period = _consume_time_from_text(connector.group(1), default_period=period)
    return start_time, end_time, title.strip()


def _consume_time_from_text(payload: str, default_period: str = "") -> tuple[time, str, str]:
    """Parse a time expression from the start of a Chinese text."""
    match = re.match(
        r"(?:(上午|下午|晚上|中午|早上)\s*)?([0-9一二两三四五六七八九十]{1,3})(?:(?::|：|点|时)(半|[0-9一二两三四五六七八九十]{0,3})?)?分?\s*(.*)",
        payload,
    )
    if not match:
        raise ValueError("请告诉我时间，例如：添加 明天 9:00 团队晨会")
    period = match.group(1) or default_period
    hour = _cn_to_int(match.group(2))
    if hour is None:
        raise ValueError("时间格式不正确。")
    minute_text = match.group(3) or ""
    minute = 30 if minute_text == "半" else (_cn_to_int(minute_text) or 0)
    rest = match.group(4).strip()
    if period in {"下午", "晚上"} and hour < 12:
        hour += 12
    elif period == "中午" and hour < 11:
        hour += 12
    if hour > 23 or minute > 59:
        raise ValueError("时间格式不正确。")
    return time(hour=hour, minute=minute), rest, period


def combine_end_at(date_part: date, start_time: time, end_time: time | None) -> datetime:
    """Combine date + start_time + end_time, handling overnight spans."""
    start_at = datetime.combine(date_part, start_time)
    if end_time is None:
        return start_at + timedelta(hours=1)
    end_at = datetime.combine(date_part, end_time)
    if end_at <= start_at:
        end_at += timedelta(days=1)
    return end_at

# ═══════════════════════════════════════════════════════════════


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
    open_window: bool = False
    close_window: bool = False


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
    DEFAULT_REMINDER_MINUTES = 30
    MAX_DELETE_HISTORY = 10
    REMINDER_UNIT_MINUTES = {
        "minute": 1,
        "minutes": 1,
        "分钟": 1,
        "分": 1,
        "hour": 60,
        "hours": 60,
        "小时": 60,
        "个小时": 60,
        "钟头": 60,
        "day": 1440,
        "days": 1440,
        "天": 1440,
        "日": 1440,
    }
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
        "几个",
        "几项",
        "数量",
        "总数",
        "总共",
        "一共",
        "未来",
        "以后",
        "之后",
        "今后",
        "后面",
        "接下来",
        "往后",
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
    QUERY_SEPARATOR_RE = _QUERY_SEPARATOR_RE  # 委托给模块级共用正则

    def __init__(self, event_service: EventService, fallback_agent: VoiceAgent) -> None:
        self.event_service = event_service
        self.fallback_agent = fallback_agent
        self.deleted_event_batches: list[list[CalendarEvent]] = []

    def execute(self, payload: dict[str, Any]) -> CalendarToolResult:
        command = str(payload.get("command") or "").strip()
        action = str(payload.get("action") or "").strip().lower()

        if command and not action:
            reminder_update = None
            if looks_like_open_command(payload) and not looks_like_close_command(payload):
                payload = {**payload, "action": "open"}
                action = "open"
            elif looks_like_close_command(payload) and not looks_like_open_command(payload):
                payload = {**payload, "action": "close"}
                action = "close"
            elif self._looks_like_restore_command(command):
                payload = {**payload, "action": "restore"}
                action = "restore"
            else:
                reminder_update = self._reminder_update_payload_from_command(command)
            if not action and reminder_update is not None:
                payload = {**payload, **reminder_update, "action": "update"}
                action = "update"
            elif not action:
                if self._looks_like_create_command(command):
                    create_payload = self._create_payload_from_command(command)
                    if create_payload is not None:
                        payload = {**payload, **create_payload, "action": "create"}
                        action = "create"
                    else:
                        try:
                            self._ensure_create_request_is_not_past_intent({"command": command})
                        except ValueError as exc:
                            return CalendarToolResult(False, str(exc), action="create")
                if not action:
                    command_range = self._range_payload_from_command(payload)
                    if (
                        command_range is None
                        and self._looks_like_delete_command(command)
                        and self._looks_like_bulk_delete_command(command)
                    ):
                        command_range = self._date_payload_from_text(command)
                    if command_range is None:
                        return self._from_agent_result(self.fallback_agent.handle_text(command))
                    action = "delete" if self._looks_like_delete_command(command) else "query"
                    payload = {**payload, **command_range, "action": action}

        aliases = {
            "add": "create",
            "新增": "create",
            "添加": "create",
            "edit": "update",
            "modify": "update",
            "reminder": "update",
            "update_reminder": "update",
            "adjust_reminder": "update",
            "修改": "update",
            "delete_event": "delete",
            "remove": "delete",
            "删除": "delete",
            "cancel": "delete",
            "query": "query",
            "view": "query",
            "查看": "query",
            "restore": "restore",
            "recover": "restore",
            "undo": "restore",
            "undo_delete": "restore",
            "恢复": "restore",
            "还原": "restore",
            "撤销": "restore",
        }
        action = aliases.get(action, action)

        # ── 窗口打开 / 关闭检测 ──
        # 在执行业务逻辑前先判断是否为日历窗口操作，
        # 避免 open/close 被错误路由到 query 等 action。
        if looks_like_open_command(payload) and not looks_like_close_command(payload):
            target_date = self.target_date(payload)
            return CalendarToolResult(
                True, "已打开日历窗口。", action="open",
                open_window=True, open_date=target_date,
            )
        if looks_like_close_command(payload) and not looks_like_open_command(payload):
            return CalendarToolResult(
                True, "已关闭日历窗口。", action="close",
                close_window=True,
            )

        try:
            if action == "create":
                return self._create(payload)
            if action == "update":
                return self._update(payload)
            if action == "delete":
                return self._delete(payload)
            if action == "restore":
                return self._restore_deleted(payload)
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
            if action in {"open", "show"}:
                target_date = self.target_date(payload)
                return CalendarToolResult(
                    True,
                    "已打开日历窗口。",
                    action="open",
                    open_window=True,
                    open_date=target_date,
                )
            if action in {"close", "hide"}:
                return CalendarToolResult(
                    True,
                    "已关闭日历窗口。",
                    action="close",
                    close_window=True,
                )
        except ValueError as exc:
            return CalendarToolResult(False, str(exc), action=action)

        if command:
            return self._from_agent_result(self.fallback_agent.handle_text(command))
        return CalendarToolResult(False, "没有收到可执行的日历操作。")

    def _create(self, payload: dict[str, Any]) -> CalendarToolResult:
        self._ensure_create_request_is_not_past_intent(payload)
        create_payloads = self._create_payloads(payload)
        create_payloads = [
            self._align_spoken_date_with_payload(ep, payload) for ep in create_payloads
        ]
        is_batch = len(create_payloads) > 1
        drafts = [
            self._event_draft_from_payload(event_payload, index=index if is_batch else None)
            for index, event_payload in enumerate(create_payloads, start=1)
        ]
        self._ensure_drafts_available(drafts)
        events = [self._create_event(draft) for draft in drafts]
        return self._create_result(events)

    def _align_spoken_date_with_payload(
        self, event_payload: dict[str, Any], parent_payload: dict[str, Any]
    ) -> dict[str, Any]:
        """If the user's spoken text contains a date that doesn't match the model's
        structured date/start_at, correct the structured field to match the spoken date.
        This prevents model date calculation errors (e.g. "6月1号" → June 3)."""
        spoken_text = str(parent_payload.get("_spoken_text") or "").strip()
        if not spoken_text:
            return event_payload
        # Use strict parsing: only correct if a date was actually found in the text.
        spoken_date = _parse_spoken_date(spoken_text)
        if spoken_date is None:
            return event_payload

        event_payload = dict(event_payload)
        structured_date = self._parse_date(event_payload.get("date"))
        structured_dt = self._parse_datetime(event_payload.get("start_at") or event_payload.get("start"))
        if isinstance(structured_dt, datetime):
            structured_date = structured_dt.date()

        if structured_date is None:
            event_payload["date"] = spoken_date.isoformat()
            return event_payload
        if structured_date == spoken_date:
            return event_payload

        if "date" in event_payload:
            event_payload["date"] = spoken_date.isoformat()
        if "start_at" in event_payload:
            old_start = self._parse_datetime(event_payload["start_at"])
            if isinstance(old_start, datetime) and old_start.date() == structured_date:
                event_payload["start_at"] = datetime.combine(
                    spoken_date, old_start.time()
                ).strftime("%Y-%m-%d %H:%M")
        if "end_at" in event_payload:
            old_end = self._parse_datetime(event_payload["end_at"])
            if isinstance(old_end, datetime) and old_end.date() == structured_date:
                event_payload["end_at"] = datetime.combine(
                    spoken_date, old_end.time()
                ).strftime("%Y-%m-%d %H:%M")
        return event_payload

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
            for key in (
                "reminder_minutes",
                "reminder_value",
                "reminder_unit",
                "duration_minutes",
                "duration_value",
                "duration_unit",
                "duration",
                "_spoken_text",
                "command",
            )
            if key in payload and key not in item
        }
        return {**defaults, **item}

    def _event_draft_from_payload(self, payload: dict[str, Any], index: int | None = None) -> EventDraft:
        prefix = f"第 {index} 个日程" if index is not None else "日程"
        title = self._clean_title(payload.get("title"), field_name=f"{prefix}标题")
        notes = str(payload.get("notes") or "").strip()

        # Try to build start_at from various field combinations the model may send
        start_at = self._parse_datetime(payload.get("start_at") or payload.get("start"))
        if start_at is None:
            # Model may send date + start_time as separate fields
            date_val = self._parse_date(payload.get("date"))
            time_val = self._parse_time(payload.get("start_time") or payload.get("time"))
            if date_val is not None and time_val is not None:
                start_at = datetime.combine(date_val, time_val)
            elif date_val is not None:
                start_at = datetime.combine(date_val, time.min)
        if start_at is None:
            raise ValueError(f"{prefix}缺少开始时间。请提供 start_at（格式 YYYY-MM-DD HH:MM）或同时提供 date 与 start_time。")
        # Ensure start_at is datetime, not date
        if isinstance(start_at, date) and not isinstance(start_at, datetime):
            start_at = datetime.combine(start_at, time.min)
        self._ensure_future_start_at(start_at, prefix)

        # Try to build end_at similarly
        end_at = self._parse_datetime(payload.get("end_at") or payload.get("end"))
        if end_at is None:
            end_date_val = self._parse_date(payload.get("end_date"))
            end_time_val = self._parse_time(payload.get("end_time"))
            if end_date_val is not None and end_time_val is not None:
                end_at = datetime.combine(end_date_val, end_time_val)
            elif end_date_val is not None:
                end_at = datetime.combine(end_date_val, time.min)
        if end_at is None:
            duration_minutes = self._duration_minutes_from_payload(payload)
            if duration_minutes is None:
                raise ValueError(f"{prefix}缺少结束时间。请提供 end_at 或 duration_minutes，或同时提供 end_date 与 end_time。")
            end_at = start_at + timedelta(minutes=duration_minutes)
        if isinstance(end_at, date) and not isinstance(end_at, datetime):
            end_at = datetime.combine(end_at, time.min)
        if end_at <= start_at:
            raise ValueError(f"{prefix}结束时间需要晚于开始时间。")

        reminder_minutes = self._reminder_minutes_from_payload(payload)
        return EventDraft(
            title=title,
            start_at=start_at,
            end_at=end_at,
            reminder_minutes=self.DEFAULT_REMINDER_MINUTES if reminder_minutes is None else reminder_minutes,
            notes=notes,
        )

    def _ensure_future_start_at(self, start_at: datetime, label: str) -> None:
        """Reject start times that are in the past (using Asia/Shanghai timezone)."""
        now = _now_cst().replace(tzinfo=None)
        if start_at <= now:
            raise ValueError(f"{label}开始时间（{start_at.strftime('%Y-%m-%d %H:%M')}）已经过去，只能安排未来时间。")

    def _ensure_create_request_is_not_past_intent(self, payload: dict[str, Any]) -> None:
        text = " ".join(
            str(value or "")
            for value in (payload.get("_spoken_text"), payload.get("command"))
            if str(value or "").strip()
        )
        spoken_date = _parse_spoken_date(text) if text else None

        # ── 结构化字段检查（date / start_at） ──
        # 即使 _spoken_text 中没有日期文本，模型也可能直接用 date 字段传过去日期。
        structured_date = spoken_date or self._parse_date(payload.get("date"))
        if structured_date is None:
            structured_dt = self._parse_datetime(payload.get("start_at") or payload.get("start"))
            if isinstance(structured_dt, datetime):
                structured_date = structured_dt.date()
        if structured_date is not None:
            self._reject_past_date(structured_date.year, structured_date.month, structured_date.day)

        if not text:
            return

        compact = compact_text(text)
        if any(word in compact for word in ("昨天", "前天", "大前天", "上周", "上个月", "去年", "已经过去")):
            raise ValueError("不能向过去日期添加日程。只能安排未来时间的日程。")
        if any(word in compact for word in ("过去日期", "过去时间", "过往日期", "过往时间")):
            raise ValueError("不能向过去日期添加日程。只能安排未来时间的日程。")

        today = _now_cst().date()
        explicit_year = re.search(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})[日号]?", text)
        if explicit_year:
            year = int(explicit_year.group(1))
            month = int(explicit_year.group(2))
            day = int(explicit_year.group(3))
            self._reject_past_date(year, month, day)
            return

        if any(word in compact for word in ("明年", "后年", "下个月", "下周", "明天", "后天", "未来", "接下来")):
            return

        month_day = _MONTH_DAY_RE.search(text)
        if not month_day:
            return
        month = _cn_to_int(month_day.group("month"))
        day = _cn_to_int(month_day.group("day"))
        if month is None or day is None:
            return
        self._reject_past_date(today.year, month, day)

    def _reject_past_date(self, year: int, month: int, day: int) -> None:
        try:
            requested_date = date(year, month, day)
        except ValueError:
            return
        if requested_date < _now_cst().date():
            raise ValueError("不能向过去日期添加日程。只能安排未来时间的日程。")

    def _format_draft_time_span(self, draft: EventDraft) -> str:
        return f"{draft.start_at.strftime('%Y-%m-%d %H:%M')} - {draft.end_at.strftime('%H:%M')}"

    def _create_event(self, draft: EventDraft) -> CalendarEvent:
        return self.event_service.create_event(
            title=draft.title,
            start_at=draft.start_at,
            end_at=draft.end_at,
            reminder_minutes=draft.reminder_minutes,
            notes=draft.notes,
        )

    def _ensure_drafts_available(self, drafts: list[EventDraft]) -> None:
        for draft in drafts:
            conflicts = self.event_service.overlapping_events(draft.start_at, draft.end_at)
            if conflicts:
                raise ValueError(self._draft_conflict_message(draft, conflicts[0]))

        ordered = sorted(drafts, key=lambda item: item.start_at)
        for previous, current in zip(ordered, ordered[1:]):
            if previous.end_at > current.start_at:
                raise ValueError(
                    "这几个安排之间时间冲突："
                    f"{self._format_draft_time_span(previous)} {previous.title}，"
                    f"{self._format_draft_time_span(current)} {current.title}"
                )

    def _draft_conflict_message(self, draft: EventDraft, conflict: CalendarEvent) -> str:
        return (
            f"{self._format_draft_time_span(draft)} {draft.title} 不能安排，"
            f"这个时间段已经有安排：#{conflict.id} {self._format_time_span(conflict)} {conflict.title}"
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
        explicit_event_ids = self._payload_event_ids(payload)
        candidates = self._events_by_ids(explicit_event_ids) if explicit_event_ids else self._resolve_target(payload)
        reminder_minutes = self._reminder_minutes_from_payload(payload)
        if len(candidates) != 1:
            if (
                reminder_minutes is not None
                and candidates
                and (len(explicit_event_ids) > 1 or self._allows_bulk_update(payload))
            ):
                return self._update_reminders(candidates, reminder_minutes)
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
            self._update_result_message(updated, reminder_changed=reminder_minutes is not None),
            action="update",
            event_id=updated.id,
            event_date=updated.start_at.date(),
            open_date=updated.start_at.date(),
        )

    def _update_reminders(
        self,
        events: list[CalendarEvent],
        reminder_minutes: int,
    ) -> CalendarToolResult:
        ordered_events = sorted(events, key=lambda event: event.start_at)
        updated_events: list[CalendarEvent] = []
        for event in ordered_events:
            updated = self.event_service.update_event(
                event_id=event.id,
                title=event.title,
                start_at=event.start_at,
                end_at=event.end_at,
                reminder_minutes=reminder_minutes,
                notes=event.notes,
            )
            if updated is not None:
                updated_events.append(updated)

        if not updated_events:
            return CalendarToolResult(False, "没有找到要修改提醒时间的日程。", action="update")

        first_event = updated_events[0]
        lines = [
            f"已把 {len(updated_events)} 个日程的提醒时间改为提前 {self._format_reminder_minutes(reminder_minutes)}："
        ]
        for event in updated_events[:8]:
            lines.append(f"#{event.id} {self._format_time_span(event)} {event.title}")
        if len(updated_events) > 8:
            lines.append(f"还有 {len(updated_events) - 8} 个也已修改。")
        return CalendarToolResult(
            True,
            "\n".join(lines),
            action="update",
            event_id=first_event.id,
            event_date=first_event.start_at.date(),
            open_date=first_event.start_at.date(),
            candidate_event_ids=[event.id for event in updated_events],
        )

    def _update_result_message(self, event: CalendarEvent, reminder_changed: bool) -> str:
        lines = [f"已修改：#{event.id} {event.title}", f"时间：{self._format_time_span(event)}"]
        if reminder_changed:
            lines.append(f"提醒：提前 {self._format_reminder_minutes(event.reminder_minutes)}")
        return "\n".join(lines)

    def _delete(self, payload: dict[str, Any]) -> CalendarToolResult:
        explicit_event_ids = self._payload_event_ids(payload)
        scoped_bulk_delete = (
            self._allows_bulk_delete(payload) and self._has_bulk_delete_scope(payload)
        )
        explicit_events = self._events_by_ids(explicit_event_ids)
        if explicit_events and not scoped_bulk_delete:
            return self._delete_events(explicit_events)

        candidates = (
            self._find_events(self._payload_without_event_ids(payload))
            if scoped_bulk_delete
            else self._resolve_target(payload)
        )
        if scoped_bulk_delete or (
            len(candidates) > 1 and self._allows_bulk_delete(payload)
        ):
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

        self._remember_deleted_events(deleted_events)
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

    def _restore_deleted(self, _payload: dict[str, Any]) -> CalendarToolResult:
        if not self.deleted_event_batches:
            return CalendarToolResult(False, "当前没有可恢复的误删日程。", action="restore")

        snapshots = self.deleted_event_batches[-1]
        for snapshot in snapshots:
            conflicts = self.event_service.overlapping_events(
                snapshot.start_at,
                self._effective_end_at(snapshot),
            )
            if conflicts:
                conflict = conflicts[0]
                return CalendarToolResult(
                    False,
                    (
                        "无法恢复，原时间段已经有新安排："
                        f"#{conflict.id} {self._format_time_span(conflict)} {conflict.title}"
                    ),
                    action="restore",
                    event_id=conflict.id,
                    event_date=conflict.start_at.date(),
                    open_date=conflict.start_at.date(),
                )

        restored_events: list[CalendarEvent] = []
        try:
            for snapshot in snapshots:
                restored_events.append(
                    self.event_service.create_event(
                        title=snapshot.title,
                        start_at=snapshot.start_at,
                        end_at=snapshot.end_at,
                        reminder_minutes=snapshot.reminder_minutes,
                        notes=snapshot.notes,
                    )
                )
        except ValueError as exc:
            if restored_events:
                self.event_service.delete_events([event.id for event in restored_events])
            return CalendarToolResult(False, f"恢复失败：{exc}", action="restore")

        self.deleted_event_batches.pop()
        first_event = restored_events[0]
        if len(restored_events) == 1:
            message = f"已恢复：#{first_event.id} {first_event.title}\n时间：{self._format_time_span(first_event)}"
        else:
            lines = [f"已恢复 {len(restored_events)} 个日程："]
            for event in restored_events[:8]:
                lines.append(f"#{event.id} {self._format_time_span(event)} {event.title}")
            if len(restored_events) > 8:
                lines.append(f"还有 {len(restored_events) - 8} 个也已恢复。")
            message = "\n".join(lines)
        return CalendarToolResult(
            True,
            message,
            action="restore",
            event_id=first_event.id,
            event_date=first_event.start_at.date(),
            open_date=first_event.start_at.date(),
            candidate_event_ids=[event.id for event in restored_events],
        )

    def _remember_deleted_events(self, events: list[CalendarEvent]) -> None:
        self.deleted_event_batches.append(list(events))
        if len(self.deleted_event_batches) > self.MAX_DELETE_HISTORY:
            del self.deleted_event_batches[: len(self.deleted_event_batches) - self.MAX_DELETE_HISTORY]

    def _query(self, payload: dict[str, Any]) -> CalendarToolResult:
        command_range = self._range_payload_from_command(payload)
        if command_range is not None:
            payload = {**payload, **command_range}

        events = self._find_events(payload)
        target = events[0] if events else None
        range_start, range_end, range_label = self._query_range(payload)
        target_date = self._target_date(payload) or (target.start_at.date() if target else _now_cst().date())
        target = events[0] if self._has_locator(payload) and events else None
        count_only = self._is_count_only_query(payload)

        if not events:
            if count_only:
                label = range_label if range_start is not None and range_end is not None else target_date.strftime("%Y-%m-%d")
                return CalendarToolResult(
                    True,
                    f"{label}共有 0 个日程。",
                    action="query",
                    open_date=range_start.date() if range_start is not None else target_date,
                )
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

        if count_only:
            return self._count_query_result(events, range_start, range_end, range_label, target_date)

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

    def _count_query_result(
        self,
        events: list[CalendarEvent],
        range_start: datetime | None,
        range_end: datetime | None,
        range_label: str,
        target_date: date,
    ) -> CalendarToolResult:
        ordered_events = sorted(events, key=lambda event: event.start_at)
        label = range_label if range_start is not None and range_end is not None else target_date.strftime("%Y-%m-%d")
        first_event = ordered_events[0]
        return CalendarToolResult(
            True,
            f"{label}共有 {len(ordered_events)} 个日程。",
            action="query",
            event_id=None,
            event_date=first_event.start_at.date(),
            open_date=first_event.start_at.date(),
            candidate_event_ids=[event.id for event in ordered_events],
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

    def _payload_without_event_ids(self, payload: dict[str, Any]) -> dict[str, Any]:
        cleaned = dict(payload)
        cleaned.pop("event_id", None)
        cleaned.pop("event_ids", None)
        target = cleaned.get("target")
        if isinstance(target, dict):
            cleaned_target = dict(target)
            cleaned_target.pop("event_id", None)
            cleaned_target.pop("event_ids", None)
            cleaned["target"] = cleaned_target
        return cleaned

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
            today = _now_cst().date()
            start_at = datetime.combine(today - timedelta(days=1), time.min)
            end_at = datetime.combine(today + timedelta(days=30), time.min)
        if "events" not in locals():
            events = self.event_service.events_between(start_at, end_at)

        ordinal_event = self._event_by_ordinal(payload, events)
        if ordinal_event is not None:
            return [ordinal_event]

        action = str(payload.get("action") or "").lower()
        command_query = (
            payload.get("command")
            if action in {"delete", "select", "detail"}
            and not (action == "delete" and self._allows_bulk_delete(payload))
            else ""
        )
        query = " ".join(
            str(value or "").strip()
            for value in (
                payload.get("query"),
                command_query,
                payload.get("title") if action != "update" else "",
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
        action = str(payload.get("action") or "").lower()
        if not command and action in {"query", "delete"}:
            command = str(payload.get("query") or "").strip()
        if not command and action in {"query", "delete"}:
            target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
            command = str(target.get("query") or target.get("description") or "").strip()
        if not command:
            return None

        now = _now_cst().date()
        compact = self._compact_text(command)
        month_range = self._month_range_from_text(command)
        if month_range is not None:
            return month_range

        future_duration_range = self._future_duration_range_from_text(command)
        if future_duration_range is not None:
            return future_duration_range

        if self._wants_future_range(compact):
            current = _now_cst().replace(second=0, microsecond=0)
            return {
                "range_start": current.strftime("%Y-%m-%d %H:%M"),
                "range_end": "9999-12-31 23:59",
                "date_range_label": "未来",
            }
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
            return self._until_range_from_text(command)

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

    def _month_range_from_text(self, text: str) -> dict[str, Any] | None:
        match = re.search(
            rf"(?:(?P<year>\d{{4}})\s*年\s*)?(?P<month>{_DATE_NUMBER_PATTERN})\s*月(?:份|整月|全月)?(?!\s*{_DATE_NUMBER_PATTERN}\s*[日号])",
            text,
        )
        if not match:
            return None

        month = _cn_to_int(match.group("month"))
        if month is None or not 1 <= month <= 12:
            return None
        year = int(match.group("year") or _now_cst().year)
        last_day = calendar.monthrange(year, month)[1]
        start = date(year, month, 1)
        end = date(year, month, last_day)
        return {
            "range_start": start.isoformat(),
            "range_end": end.isoformat(),
            "date_range_label": f"{year}年{month}月",
        }

    def _future_duration_range_from_text(self, text: str) -> dict[str, Any] | None:
        match = re.search(
            r"(?:未来|接下来|之后|今后|往后|后面)\s*([0-9一二两三四五六七八九十百半个]+)\s*(天|日|周|星期|礼拜|个月|月|年)",
            text,
        )
        if not match:
            return None

        amount_text = match.group(1).replace("个", "") or "一"
        amount = self._number_from_text(amount_text)
        if amount is None or amount <= 0:
            return None

        current = _now_cst().replace(second=0, microsecond=0)
        unit = match.group(2)
        if unit in {"天", "日"}:
            end_at = current + timedelta(days=int(amount))
            label = f"未来 {int(amount)} 天"
        elif unit in {"周", "星期", "礼拜"}:
            end_at = current + timedelta(days=int(amount * 7))
            label = "未来一个星期" if amount == 1 else f"未来 {int(amount)} 个星期"
        elif unit in {"个月", "月"}:
            end_at = self._add_months(current, int(amount))
            label = "未来一个月" if amount == 1 else f"未来 {int(amount)} 个月"
        elif unit == "年":
            end_at = self._add_years(current, int(amount))
            label = "未来一年" if amount == 1 else f"未来 {int(amount)} 年"
        else:
            return None

        return {
            "range_start": current.strftime("%Y-%m-%d %H:%M"),
            "range_end": end_at.strftime("%Y-%m-%d %H:%M"),
            "date_range_label": label,
        }

    def _until_range_from_text(self, text: str) -> dict[str, Any] | None:
        match = re.search(r"(?:截至|截止到|截止|到)\s*(?:(\d{1,2})月)?(\d{1,2})[日号]", text)
        if not match:
            return None

        today = _now_cst().date()
        month = int(match.group(1) or today.month)
        day = int(match.group(2))
        try:
            end_date = date(today.year, month, day)
        except ValueError:
            return None
        if end_date < today:
            end_date = date(today.year + 1, month, day)

        current = _now_cst().replace(second=0, microsecond=0)
        return {
            "range_start": current.strftime("%Y-%m-%d %H:%M"),
            "range_end": end_date.isoformat(),
            "date_range_label": f"截至 {end_date.strftime('%m月%d日')}",
        }

    def _add_months(self, value: datetime, months: int) -> datetime:
        month_index = value.month - 1 + months
        year = value.year + month_index // 12
        month = month_index % 12 + 1
        day = min(value.day, calendar.monthrange(year, month)[1])
        return value.replace(year=year, month=month, day=day)

    def _add_years(self, value: datetime, years: int) -> datetime:
        try:
            return value.replace(year=value.year + years)
        except ValueError:
            return value.replace(year=value.year + years, month=2, day=28)

    def _wants_future_range(self, compact_text: str) -> bool:
        if not any(word in compact_text for word in ("未来", "以后", "之后", "今后", "后面", "接下来", "往后")):
            return False
        return any(word in compact_text for word in self.SCHEDULE_QUERY_WORDS + self.MEETING_QUERY_WORDS)

    def _create_payload_from_command(self, command: str) -> dict[str, Any] | None:
        text = re.sub(r"^(?:添加|新增|创建|安排|记录|记一下)\s*", "", command.strip())
        try:
            date_part, rest = extract_date_from_text(text)
            start_time, end_time, title = extract_time_range_from_text(rest)
        except ValueError:
            return None

        title = self._clean_duration_from_title(title)
        if not title:
            return None

        start_at = datetime.combine(date_part, start_time)
        if end_time is not None:
            end_at = combine_end_at(date_part, start_time, end_time)
        else:
            duration_minutes = self._duration_minutes_from_text(command)
            if duration_minutes is None:
                return None
            end_at = start_at + timedelta(minutes=duration_minutes)

        return {
            "title": title,
            "start_at": start_at.strftime("%Y-%m-%d %H:%M"),
            "end_at": end_at.strftime("%Y-%m-%d %H:%M"),
            "command": command,
        }

    def _clean_duration_from_title(self, title: str) -> str:
        cleaned = re.sub(
            r"[，,。；;]?\s*(?:持续|时长|用时|历时|开|进行)\s*[0-9一二两三四五六七八九十百半]+\s*(?:分钟|分|个小时|小时|钟头).*",
            "",
            title,
        )
        cleaned = re.sub(r"^(?:有一个|有个|一个|一场|有一场)\s*", "", cleaned.strip())
        return cleaned.strip()

    def _looks_like_create_command(self, command: str) -> bool:
        compact = self._compact_text(command)
        return any(word in compact for word in ("添加", "新增", "创建", "安排", "记录", "记一下", "加入日历", "加到日历"))

    def _looks_like_delete_command(self, command: str) -> bool:
        compact = self._compact_text(command)
        return any(word in compact for word in ("删除", "删掉", "取消", "清除", "清空", "移除"))

    def _looks_like_bulk_delete_command(self, command: str) -> bool:
        compact = self._compact_text(command)
        return any(
            word in compact
            for word in (
                "全部",
                "所有",
                "清除",
                "清空",
                "都删",
                "都删除",
                "一起删",
                "这段时间",
                "这个月",
                "本月",
                "整月",
                "全月",
                "安排",
                "日程",
            )
        )

    def _looks_like_restore_command(self, command: str) -> bool:
        compact = self._compact_text(command)
        if not any(word in compact for word in ("恢复", "还原", "撤销", "找回")):
            return False
        return any(word in compact for word in ("删除", "误删", "日程", "安排", "刚刚", "上一个", "那个", "清除", "清空"))

    def _is_count_only_query(self, payload: dict[str, Any]) -> bool:
        if self._truthy(payload.get("count_only")):
            return True
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        text = self._compact_text(
            "".join(
                str(value or "")
                for value in (
                    payload.get("command"),
                    payload.get("query"),
                    target.get("query"),
                    target.get("description"),
                )
            )
        )
        return any(word in text for word in ("多少", "几个", "几项", "数量", "总数", "总共", "一共"))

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

    def _has_range_filter(self, payload: dict[str, Any]) -> bool:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        has_structured_range = bool(
            str(payload.get("range_start") or target.get("range_start") or "").strip()
            and str(payload.get("range_end") or target.get("range_end") or "").strip()
        )
        return has_structured_range or self._range_payload_from_command(payload) is not None

    def _has_date_filter(self, payload: dict[str, Any]) -> bool:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        return bool(str(payload.get("date") or target.get("date") or "").strip())

    def _has_bulk_delete_scope(self, payload: dict[str, Any]) -> bool:
        return (
            self._has_range_filter(payload)
            or self._has_date_filter(payload)
            or bool(self._context_candidate_ids(payload))
        )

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
        if self._has_range_filter(payload):
            return not compact or self._looks_like_bulk_delete_command(compact)
        if self._has_date_filter(payload) and not self._has_locator(payload):
            return self._looks_like_bulk_delete_command(compact)
        if self._context_candidate_ids(payload) and compact in {"是", "是的", "确认", "继续", "可以", "对"}:
            return True
        if self._range_payload_from_command(payload) is not None:
            return self._looks_like_bulk_delete_command(compact)
        return any(word in compact for word in ("全部", "所有", "多个", "这些", "它们", "都删", "都删除", "一起删"))

    def _allows_bulk_update(self, payload: dict[str, Any]) -> bool:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        explicit = (
            payload.get("update_all_matches"),
            payload.get("all_matches"),
            payload.get("all"),
            target.get("update_all_matches"),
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
        return any(word in compact for word in ("全部", "所有", "多个", "这些", "它们", "都改", "都调整", "统一"))

    def _reminder_minutes_from_payload(self, payload: dict[str, Any]) -> int | None:
        minutes = self._int_or_none(payload.get("reminder_minutes"))
        if minutes is None:
            minutes = self._int_or_none(payload.get("reminder_before_minutes"))
        if minutes is None:
            raw_reminder_value = payload.get("reminder_value")
            if raw_reminder_value is None:
                raw_reminder_value = payload.get("reminder_amount")
            reminder_value = self._number_from_text(raw_reminder_value)
            reminder_unit = str(payload.get("reminder_unit") or "").strip()
            unit_minutes = self._reminder_unit_factor(reminder_unit)
            if reminder_value is not None and unit_minutes is not None:
                minutes = int(reminder_value * unit_minutes)
        if minutes is None:
            minutes = self._reminder_minutes_from_text(
                " ".join(
                    str(value or "")
                    for value in (
                        payload.get("command"),
                        payload.get("reminder"),
                        payload.get("description"),
                    )
                    if str(value or "").strip()
                )
            )
        if minutes is None:
            return None
        if minutes < 0:
            raise ValueError("提醒时间不能是负数。")
        if minutes > 525600:
            raise ValueError("提醒时间不能超过提前一年。")
        return minutes

    def _duration_minutes_from_payload(self, payload: dict[str, Any]) -> int | None:
        minutes = self._int_or_none(payload.get("duration_minutes"))
        if minutes is None:
            raw_duration_value = payload.get("duration_value")
            if raw_duration_value is None:
                raw_duration_value = payload.get("duration_amount")
            duration_value = self._duration_number_from_text(raw_duration_value)
            duration_unit = str(payload.get("duration_unit") or "").strip()
            unit_minutes = self._reminder_unit_factor(duration_unit)
            if duration_value is not None and unit_minutes is not None:
                minutes = int(duration_value * unit_minutes)
        if minutes is None:
            minutes = self._duration_minutes_from_text(
                " ".join(
                    str(value or "")
                    for value in (
                        payload.get("duration"),
                        payload.get("command"),
                        payload.get("_spoken_text"),
                    )
                    if str(value or "").strip()
                )
            )
        if minutes is None:
            return None
        if minutes <= 0:
            raise ValueError("持续时间需要大于 0 分钟。")
        if minutes > 24 * 60:
            raise ValueError("单个日程持续时间不能超过 24 小时。")
        return minutes

    def _duration_minutes_from_text(self, text: str) -> int | None:
        if not text:
            return None
        if re.search(r"(?:持续|时长|用时|历时|开|进行)\s*半\s*(?:个)?(?:小时|钟头)", text):
            return 30

        match = re.search(
            r"(?:持续|时长|用时|历时|开|进行)\s*([0-9一二两三四五六七八九十百半]+)\s*(分钟|分|个小时|小时|钟头)",
            text,
        )
        if not match:
            return None
        value = self._duration_number_from_text(match.group(1))
        unit_minutes = self._reminder_unit_factor(match.group(2))
        if value is None or unit_minutes is None:
            return None
        return int(value * unit_minutes)

    def _duration_number_from_text(self, value: Any) -> float | None:
        text = str(value or "").strip()
        if not text:
            return None
        if text == "半":
            return 0.5
        return self._number_from_text(text)

    def _reminder_minutes_from_text(self, text: str) -> int | None:
        if not text:
            return None

        half_hour = re.search(r"提前\s*半\s*(?:个)?(?:小时|钟头)", text)
        if half_hour:
            return 30

        match = re.search(
            r"提前\s*([0-9一二两三四五六七八九十百]+)\s*(分钟|分|个小时|小时|钟头|天|日)",
            text,
        )
        if not match:
            return None
        value = self._number_from_text(match.group(1))
        unit_minutes = self._reminder_unit_factor(match.group(2))
        if value is None or unit_minutes is None:
            return None
        return int(value * unit_minutes)

    def _reminder_unit_factor(self, unit: str) -> int | None:
        normalized = unit.strip().lower()
        if normalized in self.REMINDER_UNIT_MINUTES:
            return self.REMINDER_UNIT_MINUTES[normalized]
        if "天" in normalized or "日" in normalized or "day" in normalized:
            return 1440
        if "小时" in normalized or "钟头" in normalized or "hour" in normalized:
            return 60
        if "分" in normalized or "minute" in normalized:
            return 1
        return None

    def _reminder_update_payload_from_command(self, command: str) -> dict[str, Any] | None:
        if "提醒" not in command or "提前" not in command:
            return None
        reminder_minutes = self._reminder_minutes_from_text(command)
        if reminder_minutes is None:
            return None

        payload: dict[str, Any] = {
            "reminder_minutes": reminder_minutes,
            "command": command,
        }
        date_payload = self._date_payload_from_text(command)
        if date_payload:
            payload.update(date_payload)
        time_hint = self._time_hint_from_text(command)
        if time_hint is not None:
            payload["time_hint"] = time_hint.strftime("%H:%M")

        query = self._reminder_query_from_command(command)
        if query:
            payload["query"] = query
        if any(word in self._compact_text(command) for word in ("全部", "所有", "这些", "它们", "都", "统一")):
            payload["update_all_matches"] = True
        return payload

    def _date_payload_from_text(self, text: str) -> dict[str, str] | None:
        today = _now_cst().date()
        compact = self._compact_text(text)
        if "今天" in compact:
            return {"date": today.isoformat()}
        if "明天" in compact:
            return {"date": (today + timedelta(days=1)).isoformat()}
        if "后天" in compact:
            return {"date": (today + timedelta(days=2)).isoformat()}

        month_day = re.search(r"(\d{1,2})月(\d{1,2})[日号]?", text)
        if month_day:
            month = int(month_day.group(1))
            day = int(month_day.group(2))
            try:
                target_date = date(today.year, month, day)
            except ValueError:
                return None
            if target_date < today:
                target_date = date(today.year + 1, month, day)
            return {"date": target_date.isoformat()}

        weekday_payload = self._weekday_payload_from_text(compact)
        if weekday_payload is not None:
            return weekday_payload
        return None

    def _weekday_payload_from_text(self, compact_text: str) -> dict[str, str] | None:
        weekday_words = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
        today = _now_cst().date()
        this_monday = today - timedelta(days=today.weekday())
        next_monday = this_monday + timedelta(days=7)

        match = re.search(r"下周([一二三四五六日天])?", compact_text)
        if match:
            weekday = match.group(1)
            if weekday:
                return {"date": (next_monday + timedelta(days=weekday_words[weekday])).isoformat()}
            return {
                "range_start": next_monday.isoformat(),
                "range_end": (next_monday + timedelta(days=6)).isoformat(),
                "date_range_label": "下周",
            }

        match = re.search(r"本周([一二三四五六日天])", compact_text)
        if match:
            return {"date": (this_monday + timedelta(days=weekday_words[match.group(1)])).isoformat()}
        return None

    def _time_hint_from_text(self, text: str) -> time | None:
        match = re.search(
            r"(?:(上午|下午|晚上|中午|早上)\s*)?([0-9一二两三四五六七八九十]{1,3})(?::|：|点|时)(半|[0-9一二两三四五六七八九十]{0,3})?",
            text,
        )
        if not match:
            return None

        period = match.group(1) or ""
        hour_value = self._number_from_text(match.group(2))
        minute_text = match.group(3) or ""
        minute_value = 30 if minute_text == "半" else (self._number_from_text(minute_text) or 0)
        if hour_value is None:
            return None

        hour = int(hour_value)
        minute = int(minute_value)
        if period in {"下午", "晚上"} and hour < 12:
            hour += 12
        elif period == "中午" and hour < 11:
            hour += 12
        if hour > 23 or minute > 59:
            return None
        return time(hour=hour, minute=minute)

    def _reminder_query_from_command(self, command: str) -> str:
        query = command
        removals = (
            r"提醒时间?(?:调整|改|修改|更改|设置|设为|改成|改为)?为?提前\s*[0-9一二两三四五六七八九十百半]+\s*(?:分钟|分|个小时|小时|钟头|天|日)",
            r"提前\s*[0-9一二两三四五六七八九十百半]+\s*(?:分钟|分|个小时|小时|钟头|天|日)提醒",
            r"\d{1,2}月\d{1,2}[日号]?",
            r"(?:今天|明天|后天|本周[一二三四五六日天]?|下周[一二三四五六日天]?)",
            r"(?:(?:上午|下午|晚上|中午|早上)\s*)?[0-9一二两三四五六七八九十]{1,3}(?::|：|点|时)(?:半|[0-9一二两三四五六七八九十]{0,3})?",
        )
        for pattern in removals:
            query = re.sub(pattern, " ", query)
        for word in ("把", "将", "的", "日程", "安排", "提醒", "时间", "调整", "修改", "更改", "改成", "改为", "设置", "设为"):
            query = query.replace(word, " ")
        return " ".join(query.split())

    def _number_from_text(self, value: Any) -> float | None:
        return _cn_to_int(str(value or ""))

    def _format_reminder_minutes(self, minutes: int) -> str:
        if minutes == 0:
            return "开始时"
        if minutes % 1440 == 0:
            return f"{minutes // 1440} 天"
        if minutes % 60 == 0:
            return f"{minutes // 60} 小时"
        return f"{minutes} 分钟"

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
            or self._calendar_page_date(payload)
        )
        if isinstance(parsed, datetime):
            return parsed.date()
        return parsed

    def _calendar_page_date(self, payload: dict[str, Any]) -> date | None:
        target = payload.get("target") if isinstance(payload.get("target"), dict) else {}
        target = target if isinstance(target, dict) else {}
        from_fields = self._year_month_date(
            payload.get("year") or target.get("year"),
            payload.get("month") or target.get("month"),
        )
        if from_fields is not None:
            return from_fields

        for value in (
            payload.get("year_month"),
            target.get("year_month"),
            payload.get("calendar_page"),
            target.get("calendar_page"),
            payload.get("command"),
            payload.get("_spoken_text"),
            payload.get("query"),
            target.get("query"),
            target.get("description"),
        ):
            parsed = self._year_month_from_text(value)
            if parsed is not None:
                return parsed
        return None

    def _year_month_date(self, year_value: Any, month_value: Any) -> date | None:
        month = self._month_number(month_value)
        if month is None:
            return None
        year = self._year_number(year_value) or _now_cst().year
        try:
            return date(year, month, 1)
        except ValueError:
            return None

    def _year_month_from_text(self, value: Any) -> date | None:
        text = str(value or "").strip()
        if not text:
            return None

        explicit_year = re.search(
            rf"(?P<year>\d{{4}}|[零〇一二两三四五六七八九]{{4}})\s*(?:年|[-_/])\s*"
            rf"(?P<month>{_DATE_NUMBER_PATTERN})\s*(?:月|月份)?"
            rf"(?!\s*(?:[-_/]|{_DATE_NUMBER_PATTERN}\s*[日号]))",
            text,
        )
        if explicit_year:
            return self._year_month_date(
                explicit_year.group("year"),
                explicit_year.group("month"),
            )

        month_only = re.search(
            rf"(?P<month>{_DATE_NUMBER_PATTERN})\s*月(?:份)?"
            rf"(?!\s*{_DATE_NUMBER_PATTERN}\s*[日号])",
            text,
        )
        if month_only:
            return self._year_month_date(None, month_only.group("month"))
        return None

    def _year_number(self, value: Any) -> int | None:
        text = str(value or "").strip()
        if not text:
            return None
        digits = re.search(r"\d{4}", text)
        if digits:
            return int(digits.group(0))
        chinese_digits = re.search(r"[零〇一二两三四五六七八九]{4}", text)
        if not chinese_digits:
            return None
        mapping = {
            "零": "0",
            "〇": "0",
            "一": "1",
            "二": "2",
            "两": "2",
            "三": "3",
            "四": "4",
            "五": "5",
            "六": "6",
            "七": "7",
            "八": "8",
            "九": "9",
        }
        return int("".join(mapping[char] for char in chinese_digits.group(0)))

    def _month_number(self, value: Any) -> int | None:
        match = re.search(_DATE_NUMBER_PATTERN, str(value or ""))
        if not match:
            return None
        month = _cn_to_int(match.group(0))
        if month is None or not 1 <= month <= 12:
            return None
        return month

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
        normalized = self._normalize_query(self._strip_range_query_terms(query))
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

    def _strip_range_query_terms(self, query: str) -> str:
        cleaned = query
        patterns = (
            r"(?:未来|接下来|之后|今后|往后|后面)\s*[0-9一二两三四五六七八九十百半个]+\s*(?:天|日|周|星期|礼拜|个月|月|年)",
            r"(?:截至|截止到|截止)\s*(?:(?:\d{1,2})月)?(?:\d{1,2})[日号]",
            r"(?:(?:\d{1,2})月)?(?:\d{1,2})[日号]?(?:到|至|~|-)(?:(?:\d{1,2})月)?(?:\d{1,2})[日号]?",
            r"(?:未来|以后|之后|今后|后面|接下来|往后|下周|本周)",
        )
        for pattern in patterns:
            cleaned = re.sub(pattern, " ", cleaned)
        return cleaned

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
        return compact_text(text)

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
        normalized = text.replace("T", " ").replace("/", "-").replace("_", " ")
        # Try common datetime formats
        for fmt in (
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M:%S.%f",
            "%Y-%m-%dT%H:%M",
            "%Y-%m-%dT%H:%M:%S",
        ):
            try:
                return datetime.strptime(normalized, fmt)
            except ValueError:
                pass
        # Try date-only formats (return as datetime at midnight)
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y年%m月%d日"):
            try:
                parsed_date = datetime.strptime(normalized, fmt).date()
                if allow_date:
                    return parsed_date
                return datetime.combine(parsed_date, time.min)
            except ValueError:
                pass
        # Try ISO format as fallback
        try:
            parsed = datetime.fromisoformat(normalized)
            if isinstance(parsed, datetime):
                return parsed
            if allow_date:
                return parsed  # date object
            return datetime.combine(parsed, time.min)
        except (ValueError, TypeError):
            pass
        if allow_date:
            return self._parse_date(text)
        return None

    def _parse_date(self, value: Any) -> date | None:
        text = str(value or "").strip()
        if not text:
            return None
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                pass
        # Try Chinese date format: 2026年5月31日
        match = re.match(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", text)
        if match:
            try:
                return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            except ValueError:
                return None
        # Try ISO format fallback
        try:
            parsed = datetime.fromisoformat(text)
            if isinstance(parsed, datetime):
                return parsed.date()
            return parsed
        except (ValueError, TypeError):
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
        end_at = self._effective_end_at(event)
        if include_date:
            return f"{event.start_at.strftime('%Y-%m-%d %H:%M')} - {end_at.strftime('%H:%M')}"
        return f"{event.start_at.strftime('%H:%M')}-{end_at.strftime('%H:%M')}"

    def _effective_end_at(self, event: CalendarEvent) -> datetime:
        return event.end_at or event.start_at + timedelta(hours=1)

    def _from_agent_result(self, result: AgentResult) -> CalendarToolResult:
        return CalendarToolResult(
            result.ok,
            result.message,
            action=result.action,
            event_id=result.event_id,
            event_date=result.event_date,
            open_date=result.event_date,
        )
