"""カレンダーの ICS、フィード、接続先、庁内予定の重ね表示。ネットワークへは出さない。"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from conftest import load_service_module

TOKYO = ZoneInfo("Asia/Tokyo")

SAMPLE_ICS = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:meet-1@example.jp
DTSTART:20261221T010000Z
DTEND:20261221T020000Z
SUMMARY:朝会
LOCATION:会議室A
END:VEVENT
BEGIN:VEVENT
UID:allday-1@example.jp
DTSTART;VALUE=DATE:20261222
DTEND;VALUE=DATE:20261223
SUMMARY:終日の予定
END:VEVENT
END:VCALENDAR
"""


def test_blocks_loopback_link_local_and_metadata() -> None:
    guard = load_service_module("calendar-app/app/guard.py")
    for host in ("127.0.0.1", "169.254.169.254", "0.0.0.0", "::1", "localhost"):
        with pytest.raises(guard.CalendarBlocked):
            guard.check_host(host, 443)


def test_private_addresses_follow_the_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    guard = load_service_module("calendar-app/app/guard.py")
    monkeypatch.delenv("CALENDAR_ALLOW_PRIVATE", raising=False)
    with pytest.raises(guard.CalendarBlocked):
        guard.check_host("10.1.2.3", 443)
    monkeypatch.setenv("CALENDAR_ALLOW_PRIVATE", "1")
    assert guard.check_host("10.1.2.3", 443) == "10.1.2.3"


def test_public_host_uses_the_resolved_address(monkeypatch: pytest.MonkeyPatch) -> None:
    guard = load_service_module("calendar-app/app/guard.py")

    def fake_getaddrinfo(*_args, **_kwargs):
        return [(None, None, None, None, ("1.1.1.1", 443))]

    monkeypatch.setattr(guard.socket, "getaddrinfo", fake_getaddrinfo)
    assert guard.check_host("calendar.example.jp", 443) == "1.1.1.1"


def test_private_resolution_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    guard = load_service_module("calendar-app/app/guard.py")
    monkeypatch.delenv("CALENDAR_ALLOW_PRIVATE", raising=False)

    def fake_getaddrinfo(*_args, **_kwargs):
        return [(None, None, None, None, ("192.168.1.1", 443))]

    monkeypatch.setattr(guard.socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(guard.CalendarBlocked):
        guard.check_host("calendar.example.jp", 443)


def test_parse_and_emit_ics() -> None:
    ics = load_service_module("calendar-app/app/ics.py")
    start = datetime(2026, 12, 20, tzinfo=TOKYO)
    end = datetime(2026, 12, 27, tzinfo=TOKYO)
    events = ics.parse_ics(SAMPLE_ICS, source_id="src-1", window_start=start, window_end=end)
    titles = {item["title"] for item in events}
    assert titles == {"朝会", "終日の予定"}
    timed = next(item for item in events if item["title"] == "朝会")
    assert timed["editable"] is False
    body = ics.emit_ics(
        [
            {
                "id": "local-1",
                "uid": "local-1",
                "title": "庁内の確認",
                "start": "2026-12-21T10:00:00+09:00",
                "end": "2026-12-21T11:00:00+09:00",
                "allDay": False,
            }
        ]
    )
    assert "BEGIN:VCALENDAR" in body
    assert "庁内の確認" in body
    assert "calendar.google.com" not in body


def test_feed_excludes_imported_events_and_rotate_invalidates(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CALENDAR_SECRET", "test-calendar-secret")
    crypto = load_service_module("calendar-app/app/crypto.py")
    store_mod = load_service_module("calendar-app/app/store.py")
    db = store_mod.Store(str(tmp_path / "calendar.db"), crypto.load_fernet(str(tmp_path / "calendar.key")))
    source = db.add_source(
        "tenant-a",
        "user-1",
        label="Google",
        url="https://calendar.example.jp/secret.ics",
        kind="url",
        ics_text=SAMPLE_ICS,
    )
    db.create_event(
        "tenant-a",
        "user-1",
        {
            "title": "自分の予定",
            "start": "2026-12-21T10:00:00+09:00",
            "end": "2026-12-21T11:00:00+09:00",
        },
    )
    db.save_feed_context(
        "tenant-a",
        "user-1",
        identity={"userId": "user-1"},
        overlay=[{"id": "chosei:1", "title": "候補: 打合せ", "start": "2026-12-22T10:00:00+09:00", "end": "2026-12-22T11:00:00+09:00"}],
    )
    token = db.ensure_feed("tenant-a", "user-1")
    body = db.feed_ics(token) or ""
    assert "自分の予定" in body
    assert "候補: 打合せ" in body
    assert "朝会" not in body
    assert "calendar.example.jp/secret.ics" not in body
    listed = db.list_sources("tenant-a", "user-1")
    assert listed[0]["id"] == source["id"]
    assert "url" not in listed[0]
    rotated = db.rotate_feed("tenant-a", "user-1")
    assert rotated != token
    assert db.feed_owner(token) is None
    assert db.feed_owner(rotated) is not None


def test_overlay_marks_chosei_candidates_and_skips_done_issues() -> None:
    overlay = load_service_module("backend/app/calendar_overlay.py")
    chosei = overlay.chosei_events(
        {
            "event": {"id": "evt-1", "title": "日程の相談"},
            "dates": [
                {
                    "id": 3,
                    "date_time": "2026-12-24T10:00:00+09:00",
                    "end_time": "2026-12-24T11:00:00+09:00",
                    "is_all_day": False,
                }
            ],
        }
    )
    assert chosei[0]["title"] == "候補: 日程の相談"
    issues = overlay.tasklog_events(
        [
            {
                "id": "i-1",
                "title": "資料",
                "assignee": "user-1",
                "status": "open",
                "startDate": "2026-12-21",
                "dueDate": "2026-12-25",
            },
            {
                "id": "i-2",
                "title": "済み",
                "assignee": "user-1",
                "status": "done",
                "dueDate": "2026-12-25",
            },
            {
                "id": "i-3",
                "title": "他人",
                "assignee": "user-2",
                "status": "open",
                "dueDate": "2026-12-25",
            },
        ],
        "user-1",
    )
    titles = {item["title"] for item in issues}
    assert titles == {"開始: 資料", "期限: 資料"}
    lms = overlay.lms_events(
        [
            {"courseId": "c-1", "title": "情報セキュリティ", "dueAt": "2026-12-28", "state": "in_progress"},
            {"courseId": "c-2", "title": "修了済み", "dueAt": "2026-12-28", "state": "completed"},
        ]
    )
    assert [item["title"] for item in lms] == ["期限: 情報セキュリティ"]


def test_public_docs_and_proxy_use_example_jp() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    text = (root / "docs/calendar.md").read_text(encoding="utf-8")
    proxy = (root / "proxy/calendar.public.conf.example").read_text(encoding="utf-8")
    env = (root / ".env.example").read_text(encoding="utf-8")
    assert "calendar.example.jp" in text
    assert "calendar.example.jp" in proxy
    assert "calendar.example.jp" in env
    assert "/feeds/" in proxy
