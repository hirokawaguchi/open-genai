"""ICS の読み書き。表示と公開フィードに必要な項目だけ扱う。"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

TOKYO = ZoneInfo("Asia/Tokyo")
_UNFOLD = re.compile(r"\r?\n[ \t]")
_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_DATETIME = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z)?$")


def _unfold(text: str) -> str:
    return _UNFOLD.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def _unescape(value: str) -> str:
    return (
        value.replace("\\n", "\n")
        .replace("\\N", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
    )


def _escape(value: str) -> str:
    return (
        (value or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def _parse_params(raw: str) -> tuple[str, dict[str, str]]:
    parts = raw.split(";")
    name = parts[0].upper()
    params: dict[str, str] = {}
    for item in parts[1:]:
        if "=" not in item:
            continue
        key, value = item.split("=", 1)
        params[key.upper()] = value.strip('"')
    return name, params


def _parse_when(value: str, params: dict[str, str]) -> tuple[datetime, bool]:
    text = (value or "").strip()
    date_only = params.get("VALUE", "").upper() == "DATE" or bool(_DATE.match(text))
    if date_only:
        match = _DATE.match(text)
        if not match:
            raise ValueError("日付が不正です")
        day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        return datetime(day.year, day.month, day.day, tzinfo=TOKYO), True
    match = _DATETIME.match(text)
    if not match:
        raise ValueError("日時が不正です")
    stamp = datetime(
        int(match.group(1)),
        int(match.group(2)),
        int(match.group(3)),
        int(match.group(4)),
        int(match.group(5)),
        int(match.group(6)),
    )
    if match.group(7) == "Z":
        return stamp.replace(tzinfo=timezone.utc).astimezone(TOKYO), False
    tzid = params.get("TZID") or "Asia/Tokyo"
    try:
        zone = ZoneInfo(tzid)
    except Exception:
        zone = TOKYO
    return stamp.replace(tzinfo=zone).astimezone(TOKYO), False


def _parse_rrule(value: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (value or "").split(";"):
        if "=" not in part:
            continue
        key, item = part.split("=", 1)
        out[key.upper()] = item
    return out


def _add_months(stamp: datetime, months: int) -> datetime:
    month = stamp.month - 1 + months
    year = stamp.year + month // 12
    month = month % 12 + 1
    day = min(stamp.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return stamp.replace(year=year, month=month, day=day)


def _expand(event: dict[str, Any], window_start: datetime, window_end: datetime) -> list[dict[str, Any]]:
    rule = event.get("rrule") or {}
    freq = (rule.get("FREQ") or "").upper()
    if freq not in {"DAILY", "WEEKLY", "MONTHLY"}:
        return [event]
    interval = max(1, int(rule.get("INTERVAL") or "1"))
    count = int(rule["COUNT"]) if rule.get("COUNT") else None
    until = None
    if rule.get("UNTIL"):
        until, _ = _parse_when(rule["UNTIL"], {})
    byday = [item[-2:] for item in (rule.get("BYDAY") or "").split(",") if item]
    weekday = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
    duration = event["end"] - event["start"]
    found: list[dict[str, Any]] = []
    cursor = event["start"]
    seen = 0
    guard = 0
    while cursor < window_end and guard < 800:
        guard += 1
        if until and cursor > until:
            break
        include = True
        if freq == "WEEKLY" and byday:
            include = cursor.weekday() in {weekday[item] for item in byday if item in weekday}
        if include:
            seen += 1
            if count is not None and seen > count:
                break
            occ_end = cursor + duration
            if occ_end > window_start and cursor < window_end:
                clone = dict(event)
                clone["start"] = cursor
                clone["end"] = occ_end
                clone["id"] = f"{event['id']}:{cursor.isoformat()}"
                found.append(clone)
        if freq == "DAILY":
            cursor = cursor + timedelta(days=interval)
        elif freq == "WEEKLY":
            cursor = cursor + timedelta(days=1 if byday else 7 * interval)
            if byday and cursor.weekday() == event["start"].weekday():
                cursor = cursor + timedelta(days=7 * (interval - 1))
        else:
            cursor = _add_months(cursor, interval)
        if count is not None and seen >= count:
            break
    return found or [event]


def parse_ics(text: str, *, source_id: str, window_start: datetime, window_end: datetime) -> list[dict[str, Any]]:
    body = _unfold(text or "")
    events: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw in body.split("\n"):
        line = raw.strip("\n")
        if not line:
            continue
        if line == "BEGIN:VEVENT":
            current = {"exdates": []}
            continue
        if line == "END:VEVENT":
            if current and current.get("start"):
                events.extend(_finish_event(current, source_id, window_start, window_end))
            current = None
            continue
        if current is None or ":" not in line:
            continue
        left, value = line.split(":", 1)
        name, params = _parse_params(left)
        if name == "UID":
            current["uid"] = value.strip()
        elif name == "SUMMARY":
            current["title"] = _unescape(value)
        elif name == "DESCRIPTION":
            current["notes"] = _unescape(value)
        elif name == "LOCATION":
            current["location"] = _unescape(value)
        elif name == "DTSTART":
            current["start"], current["allDay"] = _parse_when(value, params)
        elif name == "DTEND":
            current["end"], _ = _parse_when(value, params)
        elif name == "RRULE":
            current["rrule"] = _parse_rrule(value)
        elif name == "EXDATE":
            for item in value.split(","):
                stamp, _ = _parse_when(item, params)
                current["exdates"].append(stamp)
        elif name == "URL":
            current["href"] = value.strip()
    return events


def _finish_event(
    raw: dict[str, Any],
    source_id: str,
    window_start: datetime,
    window_end: datetime,
) -> list[dict[str, Any]]:
    start = raw["start"]
    all_day = bool(raw.get("allDay"))
    end = raw.get("end")
    if end is None:
        end = start + (timedelta(days=1) if all_day else timedelta(hours=1))
    event = {
        "id": f"{source_id}:{raw.get('uid') or start.isoformat()}",
        "uid": raw.get("uid") or "",
        "calendarId": source_id,
        "source": "import",
        "title": (raw.get("title") or "（題名なし）")[:300],
        "notes": (raw.get("notes") or "")[:4000],
        "location": (raw.get("location") or "")[:300],
        "start": start,
        "end": end,
        "allDay": all_day,
        "editable": False,
        "href": raw.get("href") or "",
        "rrule": raw.get("rrule") or {},
    }
    expanded = _expand(event, window_start, window_end)
    blocked = set(raw.get("exdates") or [])
    kept = []
    for item in expanded:
        if item["start"] in blocked:
            continue
        if item["end"] <= window_start or item["start"] >= window_end:
            continue
        kept.append(item)
    return kept


def _fmt(stamp: datetime, all_day: bool) -> str:
    local = stamp.astimezone(TOKYO)
    if all_day:
        return local.strftime("%Y%m%d")
    return local.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def emit_ics(events: list[dict[str, Any]], *, name: str = "Open GENAI") -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Open GENAI//Calendar//JA",
        "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_escape(name)}",
    ]
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for event in events:
        start = event["start"]
        end = event["end"]
        all_day = bool(event.get("allDay"))
        if isinstance(start, str):
            start = datetime.fromisoformat(start)
        if isinstance(end, str):
            end = datetime.fromisoformat(end)
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{_escape(str(event.get('uid') or event.get('id') or start.isoformat()))}@open-genai",
                f"DTSTAMP:{now}",
                f"DTSTART{';VALUE=DATE' if all_day else ''}:{_fmt(start, all_day)}",
                f"DTEND{';VALUE=DATE' if all_day else ''}:{_fmt(end, all_day)}",
                f"SUMMARY:{_escape(str(event.get('title') or ''))}",
            ]
        )
        if event.get("location"):
            lines.append(f"LOCATION:{_escape(str(event['location']))}")
        if event.get("notes"):
            lines.append(f"DESCRIPTION:{_escape(str(event['notes']))}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def public_event(event: dict[str, Any]) -> dict[str, Any]:
    start = event["start"]
    end = event["end"]
    if isinstance(start, datetime):
        start = start.isoformat()
    if isinstance(end, datetime):
        end = end.isoformat()
    return {
        "id": event["id"],
        "calendarId": event.get("calendarId") or "",
        "source": event.get("source") or "local",
        "title": event.get("title") or "",
        "notes": event.get("notes") or "",
        "location": event.get("location") or "",
        "start": start,
        "end": end,
        "allDay": bool(event.get("allDay")),
        "editable": bool(event.get("editable")),
        "href": event.get("href") or "",
        "color": event.get("color") or "",
    }
