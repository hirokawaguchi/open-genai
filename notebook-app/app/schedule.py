"""日程調整の候補を整え、確認後に案件を1件作る。招待は送らない。"""

from __future__ import annotations

import os
import re
from typing import Any

import httpx

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})?$"
)


_STATUS = {"ok": "参加できる", "maybe": "未定", "ng": "参加できない"}


def event_id(raw: Any) -> str:
    value = str(raw or "").strip()
    if not value or "/" in value or len(value) > 80:
        return ""
    return value


def list_view(payload: Any) -> list[dict[str, Any]]:
    events = payload.get("events") if isinstance(payload, dict) else None
    if not isinstance(events, list):
        return []
    slim = []
    for item in events:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        slim.append(
            {
                "id": item.get("id"),
                "title": item.get("title") or "",
                "description": item.get("description") or "",
                "created_at": item.get("created_at"),
            }
        )
    return slim


def participation_view(detail: Any) -> dict[str, Any]:
    """候補日ごとの回答だけを残す。参加用のトークンは含めない。"""
    event = detail.get("event") if isinstance(detail, dict) and isinstance(detail.get("event"), dict) else {}
    dates = detail.get("dates") if isinstance(detail, dict) and isinstance(detail.get("dates"), list) else []
    responses = (
        detail.get("responses") if isinstance(detail, dict) and isinstance(detail.get("responses"), list) else []
    )
    by_date: dict[str, list[dict[str, str]]] = {}
    for row in responses:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "")
        by_date.setdefault(str(row.get("event_date_id") or ""), []).append(
            {
                "name": str(row.get("participant_name") or ""),
                "status": _STATUS.get(status, status),
            }
        )
    rows = []
    lines = []
    for item in dates:
        if not isinstance(item, dict):
            continue
        answers = by_date.get(str(item.get("id") or ""), [])
        rows.append(
            {
                "date": item.get("date_time"),
                "end": item.get("end_time"),
                "allDay": bool(item.get("is_all_day")),
                "answers": answers,
            }
        )
        lines.append(_participation_line(item, answers))
    return {
        "id": event.get("id"),
        "title": event.get("title") or "",
        "description": event.get("description") or "",
        "dates": rows,
        "lines": lines,
    }


def _clock(raw: Any) -> str:
    text = str(raw or "").replace("T", " ")
    for mark in ("+", "Z"):
        if mark in text:
            text = text.split(mark, 1)[0]
    return text[:16]


def _participation_line(item: dict[str, Any], answers: list[dict[str, str]]) -> str:
    if item.get("is_all_day"):
        when = str(item.get("date_time") or "")[:10] + " 終日"
    else:
        when = _clock(item.get("date_time"))
        end = _clock(item.get("end_time")) if item.get("end_time") else ""
        if end:
            when = f"{when}から{end[11:] if end[:10] == when[:10] else end}"
    named = [f"{row['name']}は{row['status']}" for row in answers if row.get("name")]
    if not named:
        return f"{when} まだ回答はありません"
    return f"{when} " + "、".join(named)


def chosei_base() -> str:
    raw = os.environ.get("CHOSEI_URL", "http://chosei-app:8010").strip().rstrip("/")
    if raw.endswith("/invoke"):
        raw = raw[: -len("/invoke")]
    return raw


def normalize_dates(raw: Any) -> tuple[list[dict[str, Any]] | None, str | None]:
    if not isinstance(raw, list) or not raw:
        return None, "候補日がありません。日付が決まっていなければ、一度だけ聞いて止めてください。"
    if len(raw) > 12:
        return None, "候補日は12件までです。"
    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            start, end, all_day, err = _one_date(item, None, False)
        elif isinstance(item, dict):
            start, end, all_day, err = _one_date(
                item.get("start_time"),
                item.get("end_time"),
                bool(item.get("is_all_day")),
            )
        else:
            return None, "候補日は YYYY-MM-DD または YYYY-MM-DDTHH:MM で渡してください。"
        if err or not start:
            return None, err or "候補日の形式が不正です。"
        out.append({"start_time": start, "end_time": end, "is_all_day": all_day})
    return out, None


def _one_date(
    start_raw: Any, end_raw: Any, all_day: bool
) -> tuple[str, str | None, bool, str | None]:
    start = str(start_raw or "").strip()
    if _DATE.fullmatch(start):
        return start, None, True, None
    if not _DATETIME.fullmatch(start):
        return "", None, False, "候補日は YYYY-MM-DD または YYYY-MM-DDTHH:MM で渡してください。"
    end = str(end_raw or "").strip()
    if all_day:
        return start, None, True, None
    if not end:
        return start, None, False, None
    if not _DATETIME.fullmatch(end):
        return "", None, False, "終了日時は YYYY-MM-DDTHH:MM で渡してください。"
    return start, end, False, None


def proposal(title: str, description: str, dates: Any) -> tuple[dict[str, Any] | None, str | None]:
    name = title.strip()
    if not name:
        return None, "タイトルがありません。一度だけ聞いて止めてください。"
    if len(name) > 80:
        return None, "タイトルは80文字までです。"
    body = description.strip()
    if len(body) > 1000:
        return None, "説明は1000文字までです。"
    normalized, err = normalize_dates(dates)
    if err or normalized is None:
        return None, err or "候補日がありません。"
    return {
        "status": "proposed",
        "title": name,
        "description": body,
        "dates": normalized,
        "event_id": "",
    }, None


async def create_event(
    headers: dict[str, str], proposal_body: dict[str, Any]
) -> tuple[str, str]:
    """案件 ID と、失敗したときの案内。成功するまで ID は空。"""
    base = chosei_base()
    if not base:
        return "", "日程調整が止まっています。案件は作っていません。"
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.post(
                f"{base}/events",
                headers=headers,
                json={
                    "title": proposal_body.get("title") or "",
                    "description": proposal_body.get("description") or "",
                    "dates": proposal_body.get("dates") or [],
                },
            )
    except Exception as exc:  # noqa: BLE001
        print(f"[notebook-schedule] 日程調整へ接続できません: {exc}")
        return "", "日程調整が止まっています。案件は作っていません。"
    if res.status_code >= 400:
        print(f"[notebook-schedule] 作成に失敗 status={res.status_code}")
        return "", "案件を作れませんでした。招待は送っていません。"
    try:
        payload = res.json()
    except ValueError:
        return "", "案件を作れませんでした。招待は送っていません。"
    event = payload.get("event") if isinstance(payload, dict) else None
    event_id = str((event or {}).get("id") or "").strip()
    if not event_id:
        return "", "案件を作れませんでした。招待は送っていません。"
    return event_id, ""


def _signed_headers(headers: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in headers.items() if key.lower().startswith("x-")}


async def list_events(headers: dict[str, str]) -> tuple[list[dict[str, Any]], str]:
    base = chosei_base()
    if not base:
        return [], "日程調整が止まっています。"
    signed = _signed_headers(headers)
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.get(f"{base}/events", headers=signed)
            if res.status_code >= 400:
                return [], "日程調整を読めませんでした。"
            try:
                visible = list_view(res.json())
            except ValueError:
                return [], "日程調整を読めませんでした。"
            views: list[dict[str, Any]] = []
            for item in visible[:8]:
                detail_res = await client.get(f"{base}/events/{item['id']}", headers=signed)
                if detail_res.status_code >= 400:
                    continue
                try:
                    views.append(participation_view(detail_res.json()))
                except ValueError:
                    continue
    except Exception as exc:  # noqa: BLE001
        print(f"[notebook-schedule] 日程調整へ接続できません: {exc}")
        return [], "日程調整が止まっています。"
    return views, ""


async def read_participation(
    headers: dict[str, str], raw_id: Any
) -> tuple[dict[str, Any] | None, str]:
    target = event_id(raw_id)
    if not target:
        return None, "日程の ID がありません。"
    base = chosei_base()
    if not base:
        return None, "日程調整が止まっています。"
    signed = _signed_headers(headers)
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            listed = await client.get(f"{base}/events", headers=signed)
            if listed.status_code >= 400:
                return None, "日程調整を読めませんでした。"
            try:
                visible = {str(item.get("id") or "") for item in list_view(listed.json())}
            except ValueError:
                return None, "日程調整を読めませんでした。"
            if target not in visible:
                return None, "その日程は見られません。"
            res = await client.get(f"{base}/events/{target}", headers=signed)
    except Exception as exc:  # noqa: BLE001
        print(f"[notebook-schedule] 日程調整へ接続できません: {exc}")
        return None, "日程調整が止まっています。"
    if res.status_code >= 400:
        return None, "日程調整を読めませんでした。"
    try:
        detail = res.json()
    except ValueError:
        return None, "日程調整を読めませんでした。"
    return participation_view(detail), ""
