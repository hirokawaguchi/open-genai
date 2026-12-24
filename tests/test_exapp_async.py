"""AI アプリの非同期処理（202 とポーリング）の部品。"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import time
from pathlib import Path

import httpx
import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app import artifact_delivery, exapp_async  # noqa: E402

ENDPOINT = "http://app.example.jp:8010/v1/requests"
STATUS_URL = "/status/a1b2c3d4-e5f6-7890-1234-567890abcdef"


@pytest.mark.parametrize(
    ("status_url", "expected"),
    [
        (STATUS_URL, f"http://app.example.jp:8010{STATUS_URL}"),
        ("/status?id=1&x=a%20b", "http://app.example.jp:8010/status?id=1&x=a%20b"),
        # パスの正規化で別オリジンにはならない
        ("/..//evil.example.jp/x", "http://app.example.jp:8010/evil.example.jp/x"),
    ],
)
def test_status_url_is_resolved_from_the_endpoint_origin(status_url, expected) -> None:
    assert exapp_async.resolve_status_url(status_url, ENDPOINT) == expected


@pytest.mark.parametrize(
    "status_url",
    [
        None,
        "",
        123,
        "status/1",
        "?id=1",
        "http://app.example.jp:8010/status/1",
        "https://evil.example.jp/status/1",
        "//evil.example.jp/status/1",
        "/\\evil.example.jp/status/1",
        "/status/1#top",
        "/status/1\r\nx-api-key: a",
        "/status/\x00",
        "/status/\x85",
        " /status/1",
        "/status/1 ",
        "/" + "a" * 2048,
    ],
)
def test_unsafe_status_url_is_rejected(status_url) -> None:
    with pytest.raises(exapp_async.StatusUrlError):
        exapp_async.resolve_status_url(status_url, ENDPOINT)


def test_endpoint_origin_ignores_path_and_default_port() -> None:
    origin = exapp_async.endpoint_origin
    assert origin("https://App.example.jp:443/a") == origin("https://app.example.jp/b")
    assert origin("https://app.example.jp") != origin("http://app.example.jp")
    assert origin("http://app.example.jp") != origin("http://app.example.jp:8080")
    for bad in ("", "/requests", "ftp://app.example.jp/"):
        with pytest.raises(exapp_async.StatusUrlError):
            origin(bad)


@pytest.mark.parametrize(
    ("name", "mime"),
    [
        ("dummy-report.pdf", "application/pdf"),
        ("DUMMY.PDF", "application/pdf"),
        (
            "a.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        ("a.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        (
            "a.pptx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ),
        ("a.png", "image/png"),
        ("a.html", "application/octet-stream"),
        ("a.svg", "application/octet-stream"),
        ("拡張子なし", "application/octet-stream"),
    ],
)
def test_contents_becomes_content_with_a_mime_type(name, mime) -> None:
    out = exapp_async.normalize_artifacts([{"contents": "QQ==", "display_name": name}])
    assert out == [{"content": "QQ==", "display_name": name, "mime_type": mime}]


def test_external_object_key_is_discarded() -> None:
    item = {"display_name": "dummy-report.pdf", "object_key": "external"}
    assert exapp_async.normalize_artifacts([item]) == [{"display_name": "dummy-report.pdf"}]


def test_artifact_fields_given_by_the_app_are_kept() -> None:
    given = [
        {"content": "QQ==", "display_name": "a.pdf", "mime_type": "text/plain"},
        {"file_url": "https://files.example.jp/a.pdf", "display_name": "a.pdf"},
    ]
    assert exapp_async.normalize_artifacts(given) == given
    assert exapp_async.normalize_artifacts(None) is None


@pytest.mark.parametrize(
    ("mode", "saved", "expected"),
    [
        ("auto", "carrier", "carrier"),
        ("auto", "open", "open"),
        ("auto", None, "carrier"),
        ("open", "carrier", "carrier"),
        ("open", None, "open"),
        ("carrier", "open", "carrier"),
    ],
)
def test_saved_delivery_never_loosens_carrier(mode, saved, expected) -> None:
    assert artifact_delivery.resolve_saved_delivery(mode, saved) == expected


def _poll(monkeypatch, handler, *, accepted_at=None, app=None, alive=lambda: True):
    """MockTransport で問い合わせる。(結果, 途中経過, 待ち時間) を返す。"""
    waits: list[float] = []
    reports: list[tuple[str, str | None]] = []
    real_client = httpx.AsyncClient

    async def _sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(exapp_async.asyncio, "sleep", _sleep)
    monkeypatch.setattr(
        exapp_async.httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )

    def _report(status: str, progress: str | None) -> bool:
        reports.append((status, progress))
        return True

    result = asyncio.run(
        exapp_async.poll_until_done(
            status_url=STATUS_URL,
            origin=exapp_async.endpoint_origin(ENDPOINT),
            user_id="user-1",
            accepted_at=time.time() if accepted_at is None else accepted_at,
            load_app=app or (lambda: {"endpoint": ENDPOINT, "apiKey": "YOUR_API_KEY"}),
            is_alive=alive,
            report=_report,
        )
    )
    return result, reports, waits


def _replies(*items):
    """順に返し、尽きたら最後の応答を繰り返す。"""
    seen: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        item = items[min(len(seen), len(items) - 1)]
        seen.append(request)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, httpx.Response):
            return httpx.Response(item.status_code, headers=item.headers)
        return httpx.Response(200, json=item)

    return _handler, seen


def test_interval_grows_up_to_the_maximum(monkeypatch) -> None:
    handler, seen = _replies(*[{"status": "PENDING"}] * 8, {"status": "COMPLETED"})
    result, _, waits = _poll(monkeypatch, handler)
    assert result.status == "COMPLETED"
    assert waits[:3] == [5.0, 7.5, 11.25]
    assert max(waits) == waits[-1] == 30.0
    assert {(r.method, r.headers["x-api-key"], r.headers["x-user-id"]) for r in seen} == {
        ("GET", "YOUR_API_KEY", "user-1")
    }


def test_missing_progress_never_becomes_empty(monkeypatch) -> None:
    """空にすると、画面に文字起こし用の文言が出る。"""
    handler, _ = _replies(
        {"status": "PENDING"},
        {"status": "IN_PROGRESS", "progress": " "},
        {"status": "IN_PROGRESS", "progress": "ステップ 3/5"},
        {"status": "COMPLETED"},
    )
    _, reports, _ = _poll(monkeypatch, handler)
    assert reports == [
        ("ACCEPTED", None),
        ("IN_PROGRESS", exapp_async.PROGRESS_MESSAGE),
        ("IN_PROGRESS", "ステップ 3/5"),
    ]
    assert exapp_async.accepted_message({"outputs": " "}) == exapp_async.ACCEPTED_MESSAGE


def test_temporary_failures_are_retried(monkeypatch) -> None:
    handler, seen = _replies(
        *[httpx.ConnectError("down")] * 6,
        *[httpx.Response(503)] * 6,
        httpx.Response(429),
        httpx.Response(404),
        {"status": "COMPLETED"},
    )
    result, _, _ = _poll(monkeypatch, handler)
    assert result.status == "COMPLETED"
    assert len(seen) == 15


@pytest.mark.parametrize("bad", [httpx.Response(404), ["x"], {"status": "UNKNOWN"}])
def test_hopeless_responses_give_up(monkeypatch, bad) -> None:
    handler, seen = _replies(bad)
    result, _, _ = _poll(monkeypatch, handler)
    assert (result.status, result.error_code) == ("ERROR", "WORKFLOW_ERROR")
    assert len(seen) == exapp_async.MAX_BAD_RESPONSES


def test_redirect_is_not_followed(monkeypatch) -> None:
    handler, seen = _replies(
        httpx.Response(302, headers={"location": "https://evil.example.jp/"})
    )
    result, _, _ = _poll(monkeypatch, handler)
    assert result.status == "ERROR"
    assert [r.url.host for r in seen] == ["app.example.jp"]


def test_expired_job_is_closed_without_a_request(monkeypatch) -> None:
    expired = time.time() - exapp_async.JOB_TIMEOUT_SECONDS - 1
    handler, seen = _replies({"status": "COMPLETED"})
    result, _, waits = _poll(monkeypatch, handler, accepted_at=expired)
    assert (result.status, result.error_code) == ("ERROR", "WORKFLOW_ERROR")
    assert seen == []
    assert waits == [0.0]


def test_slow_request_is_cancelled_at_the_deadline(monkeypatch) -> None:
    async def _slow(request):
        await asyncio.Event().wait()

    accepted = time.time() - exapp_async.JOB_TIMEOUT_SECONDS + 0.05
    result, _, _ = _poll(monkeypatch, _slow, accepted_at=accepted)
    assert result.status == "ERROR"


def test_temporary_db_failure_before_request(monkeypatch) -> None:
    handler, seen = _replies({"status": "COMPLETED"})
    attempts = iter([False, True])

    def _alive():
        if not next(attempts):
            raise sqlite3.OperationalError("database is locked")
        return True

    result, _, waits = _poll(monkeypatch, handler, alive=_alive)
    assert result.status == "COMPLETED"
    assert len(seen) == 1
    assert waits == [5.0, 7.5]


@pytest.mark.parametrize(
    "app",
    [None, {"endpoint": "http://other.example.jp/requests", "apiKey": "NEW"}],
)
def test_changed_or_deleted_app_is_never_called(monkeypatch, app) -> None:
    handler, seen = _replies({"status": "COMPLETED"})
    result, _, _ = _poll(monkeypatch, handler, app=lambda: app)
    assert result.status == "ERROR"
    assert seen == []


def test_deleted_history_stops_before_the_request(monkeypatch) -> None:
    handler, seen = _replies({"status": "COMPLETED"})
    result, _, _ = _poll(monkeypatch, handler, alive=lambda: False)
    assert result.status == "DELETED"
    assert seen == []


# --- 履歴テーブル -----------------------------------------------------------
@pytest.fixture()
def store(tmp_path, monkeypatch):
    from app import teams_store as ts

    monkeypatch.setattr(ts, "DB_PATH", str(tmp_path / "teams.db"))
    return ts


def test_existing_database_is_migrated_in_place(store) -> None:
    conn = sqlite3.connect(store.DB_PATH)
    conn.execute(
        "CREATE TABLE exapp_histories (teamId TEXT NOT NULL, exAppId TEXT NOT NULL,"
        " createdDate TEXT NOT NULL, teamName TEXT NOT NULL DEFAULT '',"
        " exAppName TEXT NOT NULL DEFAULT '', userId TEXT NOT NULL DEFAULT '',"
        " tenantId TEXT NOT NULL DEFAULT '', inputs TEXT NOT NULL DEFAULT '{}',"
        " outputs TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'COMPLETED',"
        " progress TEXT NOT NULL DEFAULT '', artifacts TEXT, sessionId TEXT,"
        " PRIMARY KEY (teamId, exAppId, createdDate))"
    )
    conn.execute(
        "INSERT INTO exapp_histories (teamId, exAppId, createdDate, userId, tenantId,"
        " outputs, status) VALUES ('t', 'a', '1000', 'u', ?, '古い結果', 'IN_PROGRESS')",
        (store.DEFAULT_TENANT_ID,),
    )
    conn.commit()
    conn.close()
    store.init_db(seed_exapps=[])
    store.init_db(seed_exapps=[])  # 2 回目の起動でも失敗しない
    kept = store.get_exapp_history("t", "a", "1000", "u", store.DEFAULT_TENANT_ID)
    assert kept["outputs"] == "古い結果"
    # 問い合わせ先の無い古い履歴は再開の対象にしない
    assert store.list_pending_async_exapp_histories() == []


def test_closed_history_is_not_reopened(store) -> None:
    store.init_db(seed_exapps=[])
    saved = store.create_exapp_history(
        {
            "teamId": "t",
            "exAppId": "a",
            "userId": "u",
            "tenantId": store.DEFAULT_TENANT_ID,
            "status": "ACCEPTED",
            "statusUrl": STATUS_URL,
            "statusOrigin": "http://app.example.jp",
            "delivery": "open",
        }
    )
    assert not {"statusUrl", "statusOrigin", "delivery"} & set(saved)
    assert [j["statusUrl"] for j in store.list_pending_async_exapp_histories()] == [
        STATUS_URL
    ]
    key = ("t", "a", saved["createdDate"])
    scope = {"user_id": "u", "tenant_id": store.DEFAULT_TENANT_ID, "pending_only": True}
    assert store.update_exapp_history(*key, status="COMPLETED", outputs="済", **scope)
    assert store.list_pending_async_exapp_histories() == []
    assert store.update_exapp_history(*key, status="ERROR", outputs="上書き", **scope) is None
    conn = sqlite3.connect(store.DB_PATH)
    assert conn.execute(
        "SELECT outputs, statusUrl FROM exapp_histories WHERE teamId = 't'"
    ).fetchone() == ("済", None)
    conn.close()


def test_unreadable_json_is_retried(monkeypatch) -> None:
    replies = iter([
        httpx.Response(200, content=b'{"id":' + b"1" * 5000 + b"}"),
        httpx.Response(200, json={"status": "COMPLETED"}),
    ])
    result, _, waits = _poll(monkeypatch, lambda request: next(replies))
    assert result.status == "COMPLETED"
    assert waits == [5.0, 7.5]


def test_cleanup_of_async_history_uses_only_stored_object_keys(store):
    from app import objstore

    store.init_db(seed_exapps=[])
    artifacts = [
        {"file_url": "https://files.example.jp/exapp/example/other.pdf"},
        {"object_key": "exapp/example/own.pdf"},
    ]
    scope = ("t", "a")
    owner = ("u", store.DEFAULT_TENANT_ID)
    saved = store.create_exapp_history({
        "teamId": "t", "exAppId": "a", "userId": "u", "tenantId": owner[1],
        "sessionId": "s", "delivery": "open", "status": "COMPLETED",
        "artifacts": artifacts, "createdDate": "1000",
    })
    assert saved["artifacts"] == artifacts
    histories = [
        store.get_exapp_history(*scope, "1000", *owner, for_cleanup=True),
        store.list_exapp_histories_by_session(*scope, "s", *owner)[0],
        store.list_exapp_histories_older_than("2000")[0],
    ]
    for hist in histories:
        assert objstore.keys_from_artifacts(hist["artifacts"]) == ["exapp/example/own.pdf"]
    assert store.get_exapp_history(*scope, "1000", *owner)["artifacts"] == artifacts
