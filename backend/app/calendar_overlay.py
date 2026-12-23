"""庁内アプリの日時を、カレンダー重ね表示と公開フィード用の予定にする。"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

TOKYO = ZoneInfo("Asia/Tokyo")

OVERLAY_CALENDARS = (
    {"id": "overlay-chosei", "label": "日程調整", "color": "#8e24aa"},
    {"id": "overlay-tasklog", "label": "課題管理", "color": "#0b8043"},
    {"id": "overlay-lms", "label": "研修", "color": "#f4511e"},
)


def _parse(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        if len(text) >= 10 and text[4] == "-" and text[7] == "-":
            try:
                day = datetime.fromisoformat(text[:10])
            except ValueError:
                return None
            return day.replace(tzinfo=TOKYO)
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=TOKYO)
    return stamp.astimezone(TOKYO)


def _event(
    *,
    event_id: str,
    calendar_id: str,
    title: str,
    start: datetime,
    end: datetime,
    all_day: bool,
    href: str,
    color: str,
    notes: str = "",
) -> dict[str, Any]:
    return {
        "id": event_id,
        "uid": event_id,
        "calendarId": calendar_id,
        "source": "overlay",
        "title": title[:300],
        "notes": notes[:4000],
        "location": "",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "allDay": all_day,
        "editable": False,
        "href": href,
        "color": color,
    }


def chosei_events(detail: dict[str, Any]) -> list[dict[str, Any]]:
    event = detail.get("event") if isinstance(detail.get("event"), dict) else {}
    event_id = str(event.get("id") or "")
    title = str(event.get("title") or "日程調整")
    dates = detail.get("dates") if isinstance(detail.get("dates"), list) else []
    found: list[dict[str, Any]] = []
    for item in dates:
        if not isinstance(item, dict):
            continue
        start = _parse(item.get("date_time") or item.get("dateTime"))
        if not start:
            continue
        all_day = bool(item.get("is_all_day") or item.get("isAllDay"))
        end = _parse(item.get("end_time") or item.get("endTime"))
        if end is None:
            end = start + (timedelta(days=1) if all_day else timedelta(hours=1))
        date_id = str(item.get("id") or start.isoformat())
        found.append(
            _event(
                event_id=f"chosei:{event_id}:{date_id}",
                calendar_id="overlay-chosei",
                title=f"候補: {title}",
                start=start,
                end=end,
                all_day=all_day,
                href=f"/chosei/{event_id}" if event_id else "/chosei",
                color="#8e24aa",
            )
        )
    return found


def _assignee_id(issue: dict[str, Any]) -> str:
    raw = issue.get("assignee")
    if isinstance(raw, dict):
        return str(raw.get("userId") or raw.get("id") or "")
    return str(raw or "")


def tasklog_events(issues: list[Any], user_id: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in issues:
        if not isinstance(item, dict):
            continue
        if str(item.get("status") or "") == "done":
            continue
        assignee = _assignee_id(item)
        if assignee and assignee != user_id:
            continue
        issue_id = str(item.get("id") or "")
        title = str(item.get("title") or "課題")
        start = _parse(item.get("startDate"))
        due = _parse(item.get("dueDate"))
        if start:
            key = f"tasklog:{issue_id}:start"
            if key not in seen:
                seen.add(key)
                found.append(
                    _event(
                        event_id=key,
                        calendar_id="overlay-tasklog",
                        title=f"開始: {title}",
                        start=start,
                        end=start + timedelta(days=1),
                        all_day=True,
                        href="/tasklog",
                        color="#0b8043",
                    )
                )
        if due:
            key = f"tasklog:{issue_id}:due"
            if key not in seen:
                seen.add(key)
                found.append(
                    _event(
                        event_id=key,
                        calendar_id="overlay-tasklog",
                        title=f"期限: {title}",
                        start=due,
                        end=due + timedelta(days=1),
                        all_day=True,
                        href="/tasklog",
                        color="#0b8043",
                    )
                )
    return found


def lms_events(learning: list[Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for item in learning:
        if not isinstance(item, dict):
            continue
        if str(item.get("state") or "") == "completed":
            continue
        due = _parse(item.get("dueAt"))
        if not due:
            continue
        course_id = str(item.get("courseId") or "")
        title = str(item.get("title") or "研修")
        found.append(
            _event(
                event_id=f"lms:{course_id}:due",
                calendar_id="overlay-lms",
                title=f"期限: {title}",
                start=due,
                end=due + timedelta(days=1),
                all_day=True,
                href="/lms",
                color="#f4511e",
            )
        )
    return found


def collect_tasklog_issues(home: dict[str, Any]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for key in ("generalIssues",):
        rows = home.get(key)
        if isinstance(rows, list):
            issues.extend(item for item in rows if isinstance(item, dict))
    boxes = home.get("boxes") if isinstance(home.get("boxes"), dict) else {}
    for box in boxes.values():
        if not isinstance(box, dict):
            continue
        rows = box.get("issues")
        if isinstance(rows, list):
            issues.extend(item for item in rows if isinstance(item, dict))
    plan = home.get("planIssues")
    if isinstance(plan, list):
        issues.extend(item for item in plan if isinstance(item, dict))
    return issues
