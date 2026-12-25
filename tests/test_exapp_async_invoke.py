"""/exapps/invoke が 202 を受けてから、履歴 API で結果を返すまで。"""

from __future__ import annotations

import base64
import json
import sqlite3
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

REQUEST_ID = "a1b2c3d4-e5f6-7890-1234-567890abcdef"
ACCEPTED = {
    "outputs": "リクエストを受け付けました",
    "request_id": REQUEST_ID,
    "status": "PENDING",
    "status_url": f"/status/{REQUEST_ID}",
}
PDF = b"%PDF-1.0 dummy"


def _import_main():
    """SAML のネイティブ依存が無いテスト環境でも backend を読み込む。"""
    try:
        import onelogin.saml2.auth  # noqa: F401
    except ImportError:
        for name, attr in (
            ("onelogin", None),
            ("onelogin.saml2", None),
            ("onelogin.saml2.auth", "OneLogin_Saml2_Auth"),
            ("onelogin.saml2.idp_metadata_parser", "OneLogin_Saml2_IdPMetadataParser"),
            ("onelogin.saml2.settings", "OneLogin_Saml2_Settings"),
        ):
            module = types.ModuleType(name)
            if attr:
                setattr(module, attr, type(attr, (), {}))
            sys.modules[name] = module
    from app import main

    return main


class MockApp:
    """仕様書の応答例を返す AI アプリ。replies を順に返し、最後を繰り返す。"""

    def __init__(self) -> None:
        self.accept: tuple[int, object] = (202, ACCEPTED)
        self.replies: list[tuple[int, object]] = [(200, {"status": "PENDING"})]
        self.polls: list[tuple[str, dict[str, str]]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _send(self, status: int, body: object) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("content-length") or 0))
                self._send(*outer.accept)

            def do_GET(self) -> None:
                reply = outer.replies[min(len(outer.polls), len(outer.replies) - 1)]
                headers = {k.lower(): v for k, v in self.headers.items()}
                outer.polls.append((self.path, headers))
                self._send(*reply)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/requests"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def mock_app():
    app = MockApp()
    yield app
    app.close()


@pytest.fixture()
def env(tmp_path, monkeypatch, mock_app):
    main = _import_main()
    ts = main.teams_store
    for module, name in (
        (ts, "DB_PATH"),
        (main.storage, "DB_PATH"),
        (main.notices, "DB_PATH"),
        (main.sessions, "DB_PATH"),
        (main.audit, "AUDIT_DB_PATH"),
        (main.ngwords, "NGWORD_DB_PATH"),
        (main.policy, "POLICY_DB_PATH"),
    ):
        monkeypatch.setattr(module, name, str(tmp_path / f"{module.__name__}.db"))
    monkeypatch.setattr(main, "FILES_DIR", str(tmp_path / "files"))
    monkeypatch.setattr(main.exapp_async, "POLL_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(main.exapp_async, "POLL_INTERVAL_MAX_SECONDS", 0.05)
    monkeypatch.setattr(main.audit, "start", lambda: None)
    monkeypatch.setattr(main.objstore, "start_retention_scheduler", lambda: None)
    monkeypatch.setattr(main.objstore, "is_configured", lambda: False)
    records: list[dict] = []
    monkeypatch.setattr(
        main.audit, "record", lambda request=None, **kw: records.append(kw)
    )
    # Bearer の値をそのまま利用者 ID として扱う
    monkeypatch.setattr(
        main.auth,
        "verify_token",
        lambda token: {
            "sub": token,
            "email": f"{token}@example.jp",
            "name": token,
            "groups": ["UserGroup"],
        },
    )
    ts.init_db(seed_exapps=[])
    other = ts.create_tenant("別の棟")["tenantId"]
    for user, tenant in (("user-1", ts.DEFAULT_TENANT_ID), ("user-2", ts.DEFAULT_TENANT_ID)):
        ts.upsert_tenant_membership(tenant, user, role=ts.TENANT_ROLE_PRIMARY)
    app = ts.create_exapp(
        ts.COMMON_TEAM_ID,
        {
            "exAppName": "模擬アプリ",
            "endpoint": mock_app.endpoint,
            "apiKey": "YOUR_API_KEY",
            "status": "published",
        },
    )
    return types.SimpleNamespace(
        main=main, ts=ts, app=app, other_tenant=other, records=records
    )


def _client(env):
    from fastapi.testclient import TestClient

    return TestClient(env.main.app)


def _invoke(client, env, *, user="user-1", host="tenant.example.jp", inputs=None):
    return client.post(
        "/exapps/invoke",
        headers={"authorization": f"Bearer {user}", "x-forwarded-host": host},
        json={
            "teamId": env.ts.COMMON_TEAM_ID,
            "exAppId": env.app["exAppId"],
            "inputs": inputs or {"question": "日本の歴史について"},
        },
    )


def _history(client, env, created, *, user="user-1"):
    res = client.get(
        "/exapps/history",
        headers={"authorization": f"Bearer {user}"},
        params={
            "teamId": env.ts.COMMON_TEAM_ID,
            "exAppId": env.app["exAppId"],
            "createdDate": created,
        },
    )
    return res.json()["history"]


def _wait(check, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("時間内に条件を満たしませんでした")


def _wait_closed(client, env, created):
    def _closed():
        hist = _history(client, env, created)
        return hist if hist["status"] in ("COMPLETED", "ERROR") else None

    return _wait(_closed)


def _audits(env):
    return [r for r in env.records if r["action"] == "exapp.invoke"]


def _fake_storage(env, monkeypatch):
    stored: dict[str, tuple[bytes, str]] = {}

    def _put(data, *, filename, content_type, user_id, expiry=None):
        key = f"exapp/x/{len(stored)}/{filename}"
        stored[key] = (data, content_type)
        return f"https://files.example.jp/{key}?sig=1", key

    monkeypatch.setattr(env.main.objstore, "is_configured", lambda: True)
    monkeypatch.setattr(env.main.objstore, "put_and_presign", _put)
    return stored


def test_result_is_available_from_the_history_api(env, mock_app) -> None:
    mock_app.replies = [
        (200, {"status": "PENDING"}),
        (200, {"status": "IN_PROGRESS", "progress": "処理中... ステップ 3/5"}),
        (200, {"status": "COMPLETED", "outputs": "<think>途中</think>結果", "progress": "済"}),
    ]
    seen: list[tuple[str, str]] = []
    update = env.ts.update_exapp_history

    def _spy(*args, **kw):
        seen.append((kw.get("status"), kw.get("progress")))
        return update(*args, **kw)

    env.ts.update_exapp_history = _spy
    try:
        with _client(env) as client:
            res = _invoke(client, env)
            assert res.status_code == 200
            body = res.json()
            assert body["status"] == "ACCEPTED"
            assert body["outputs"] == "リクエストを受け付けました"
            hist = _wait_closed(client, env, body["createdDate"])
            _wait(lambda: _audits(env))
    finally:
        env.ts.update_exapp_history = update
    assert (hist["status"], hist["outputs"], hist["progress"]) == ("COMPLETED", "結果", "")
    assert seen == [
        ("ACCEPTED", None),
        ("IN_PROGRESS", "処理中... ステップ 3/5"),
        ("COMPLETED", ""),
    ]
    assert not {"statusUrl", "statusOrigin", "delivery"} & set(hist)
    assert mock_app.polls[0][0] == f"/status/{REQUEST_ID}"
    assert mock_app.polls[0][1]["x-api-key"] == "YOUR_API_KEY"
    assert [(a["status"], a["user_email"], a["output_text"]) for a in _audits(env)] == [
        (200, "user-1@example.jp", "結果")
    ]


def test_app_error_detail_stays_in_the_server_log(env, mock_app, capsys) -> None:
    mock_app.replies = [
        (
            200,
            {
                "status": "ERROR",
                "error": {
                    "details": "Required resource not found.",
                    "message": "An error occurred during processing.",
                },
            },
        )
    ]
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        hist = _wait_closed(client, env, created)
        _wait(lambda: _audits(env))
    assert hist["status"] == "ERROR"
    assert hist["outputs"] == env.main._EXAPP_ERROR_MESSAGES["WORKFLOW_ERROR"]
    assert "Required resource" not in json.dumps(hist)
    assert "Required resource not found." in capsys.readouterr().out
    assert _audits(env)[0]["status"] == 502


@pytest.mark.parametrize(
    "body",
    [
        {"outputs": "受付"},
        {"error_code": "RATE_LIMIT"},
        {"status_url": "https://evil.example.jp/status/1"},
        {"status_url": "//evil.example.jp/status/1"},
        ["x"],
    ],
)
def test_202_without_a_usable_status_url_is_an_error(env, mock_app, body) -> None:
    mock_app.accept = (202, body)
    with _client(env) as client:
        res = _invoke(client, env)
        assert res.status_code == 502
        assert res.json()["error_code"] == "WORKFLOW_ERROR"
    assert mock_app.polls == []
    assert env.ts.list_pending_async_exapp_histories() == []


def test_accept_fails_when_the_history_cannot_be_saved(env, mock_app) -> None:
    with _client(env) as client:
        res = _invoke(client, env, user="no-tenant")
    assert res.status_code == 500
    assert mock_app.polls == []
    assert [a["status"] for a in _audits(env)] == [500]


def test_polling_resumes_after_a_restart(env, mock_app) -> None:
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        _wait(lambda: mock_app.polls)
    assert _audits(env) == []
    # 停止中にキーが替わっても、履歴ではなくアプリ定義の値を使う
    env.ts.update_exapp(
        env.ts.COMMON_TEAM_ID, env.app["exAppId"], {"apiKey": "YOUR_NEW_API_KEY"}
    )
    mock_app.replies = [(200, {"status": "COMPLETED", "outputs": "再起動後の結果"})]
    mock_app.polls.clear()
    with _client(env) as client:
        hist = _wait_closed(client, env, created)
        _wait(lambda: _audits(env))
    assert (hist["status"], hist["outputs"]) == ("COMPLETED", "再起動後の結果")
    assert mock_app.polls[0][1]["x-api-key"] == "YOUR_NEW_API_KEY"
    audit = _audits(env)[0]
    assert (audit["user_id"], audit["user_email"], audit["groups"]) == ("user-1", "", [])


@pytest.mark.parametrize("restart", [False, True])
def test_changed_endpoint_never_receives_the_api_key(env, mock_app, restart) -> None:
    other = MockApp()
    try:
        client = _client(env)
        with client:
            created = _invoke(client, env).json()["createdDate"]
            _wait(lambda: mock_app.polls)
            if not restart:
                env.ts.update_exapp(
                    env.ts.COMMON_TEAM_ID, env.app["exAppId"], {"endpoint": other.endpoint}
                )
                hist = _wait_closed(client, env, created)
        if restart:
            env.ts.update_exapp(
                env.ts.COMMON_TEAM_ID, env.app["exAppId"], {"endpoint": other.endpoint}
            )
            with _client(env) as client:
                hist = _wait_closed(client, env, created)
        assert hist["status"] == "ERROR"
        assert other.polls == []
    finally:
        other.close()


def test_deleted_app_closes_the_history(env, mock_app) -> None:
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        _wait(lambda: mock_app.polls)
        env.ts.delete_exapp(env.ts.COMMON_TEAM_ID, env.app["exAppId"])
        assert _wait_closed(client, env, created)["status"] == "ERROR"


def test_deleted_history_stops_polling(env, mock_app) -> None:
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        _wait(lambda: mock_app.polls)
        client.delete(
            f"/teams/{env.ts.COMMON_TEAM_ID}/exapps/{env.app['exAppId']}/history",
            headers={"authorization": "Bearer user-1"},
            params={"createdDate": created},
        )
        _wait(lambda: not env.main._async_exapp_tasks)
        assert _history(client, env, created) is None
    assert [a["status"] for a in _audits(env)] == [499]


def test_result_deleted_during_the_last_step_leaves_no_file(
    env, mock_app, monkeypatch
) -> None:
    _fake_storage(env, monkeypatch)
    deleted: list[str] = []
    monkeypatch.setattr(env.main.objstore, "delete_keys", deleted.extend)
    put = env.main.objstore.put_and_presign

    def _put_then_delete(data, **kw):
        job = env.ts.list_pending_async_exapp_histories()[0]
        env.ts.delete_exapp_history(
            job["teamId"], job["exAppId"], job["createdDate"], "user-1", job["tenantId"]
        )
        return put(data, **kw)

    monkeypatch.setattr(env.main.objstore, "put_and_presign", _put_then_delete)
    mock_app.replies = [(200, _completed_with("dummy-report.pdf"))]
    with _client(env) as client:
        _invoke(client, env)
        _wait(lambda: deleted)
    assert deleted == ["exapp/x/0/dummy-report.pdf"]


def test_unsaved_result_is_fetched_again_after_a_restart(
    env, mock_app, monkeypatch
) -> None:
    mock_app.replies = [(200, {"status": "COMPLETED", "outputs": None})]
    update = env.ts.update_exapp_history

    def _broken(*args, **kw):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(env.ts, "update_exapp_history", _broken)
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        _wait(lambda: mock_app.polls and not env.main._async_exapp_tasks)
        assert _history(client, env, created)["status"] == "ACCEPTED"
    assert _audits(env) == []
    monkeypatch.setattr(env.ts, "update_exapp_history", update)
    with _client(env) as client:
        hist = _wait_closed(client, env, created)
        _wait(lambda: _audits(env))
    # outputs が null でも「null」とは表示しない
    assert (hist["status"], hist["outputs"]) == ("COMPLETED", "")
    assert len(_audits(env)) == 1


def _completed_with(name: str) -> dict:
    return {
        "status": "COMPLETED",
        "outputs": "結果",
        "artifacts": [
            {"contents": base64.b64encode(PDF).decode(), "display_name": name}
        ],
    }


@pytest.mark.parametrize("name", ["dummy-report.pdf", "a.docx", "a.xlsx", "a.pptx"])
def test_contents_only_file_can_be_downloaded(env, mock_app, monkeypatch, name) -> None:
    stored = _fake_storage(env, monkeypatch)
    mock_app.replies = [(200, _completed_with(name))]
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        hist = _wait_closed(client, env, created)
    art = hist["artifacts"][0]
    data, mime = stored[art["object_key"]]
    assert data == PDF
    assert art["file_url"].startswith("https://files.example.jp/")
    assert art["content"] == ""
    assert art["mime_type"] == mime and not mime.startswith("image/")
    assert art["file_url"] in hist["outputs"]


def test_file_is_kept_inline_without_storage(env, mock_app) -> None:
    mock_app.replies = [(200, _completed_with("dummy-report.pdf"))]
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        art = _wait_closed(client, env, created)["artifacts"][0]
    # 画面は mime_type が image/* でない content をダウンロードボタンにする
    assert art["mime_type"] == "application/pdf"
    assert base64.b64decode(art["content"]) == PDF


@pytest.mark.parametrize(
    ("host", "carrier"),
    [("tenant.example.lgwan.jp", True), ("tenant.example.jp", False)],
)
def test_auto_delivery_survives_a_restart(
    env, mock_app, monkeypatch, host, carrier
) -> None:
    _fake_storage(env, monkeypatch)
    monkeypatch.setattr(env.main, "ARTIFACT_DELIVERY_MODE", "auto")
    with _client(env) as client:
        created = _invoke(client, env, host=host).json()["createdDate"]
        _wait(lambda: mock_app.polls)
    mock_app.replies = [(200, _completed_with("dummy-report.pdf"))]
    with _client(env) as client:
        hist = _wait_closed(client, env, created)
    assert hist["artifacts"][0]["object_key"]
    assert ("https://files.example.jp" not in json.dumps(hist)) is carrier


def test_other_users_and_tenants_cannot_see_or_change_the_history(env, mock_app) -> None:
    ts = env.ts
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        _wait(lambda: mock_app.polls)
        assert _history(client, env, created, user="user-2") is None
        client.delete(
            f"/teams/{ts.COMMON_TEAM_ID}/exapps/{env.app['exAppId']}/history",
            headers={"authorization": "Bearer user-2"},
            params={"createdDate": created},
        )
        ts.upsert_tenant_membership(
            env.other_tenant, "user-1", role=ts.TENANT_ROLE_GUEST
        )
        # 途中で別の棟へ切り替えても、受け付けた棟の履歴だけが更新される
        ts.set_active_tenant_id("user-1", env.other_tenant)
        assert _history(client, env, created) is None
        mock_app.replies = [(200, {"status": "COMPLETED", "outputs": "結果"})]
        _wait(lambda: not env.main._async_exapp_tasks)
        assert _history(client, env, created) is None
        ts.set_active_tenant_id("user-1", ts.DEFAULT_TENANT_ID)
        assert _history(client, env, created)["outputs"] == "結果"


def test_synchronous_result_is_unchanged(env, mock_app) -> None:
    artifact = {"content": "QQ==", "display_name": "dummy-report.pdf"}
    mock_app.accept = (200, {"outputs": "同期の結果", "artifacts": [artifact]})
    with _client(env) as client:
        res = _invoke(client, env)
    body = res.json()
    assert set(body) == {"outputs", "artifacts", "timestamps"}
    assert (body["outputs"], body["artifacts"]) == ("同期の結果", [artifact])
    assert mock_app.polls == []
    assert [a["status"] for a in _audits(env)] == [200]


def test_whisper_interruption_is_still_an_error(env, mock_app) -> None:
    ts = env.ts
    saved = ts.create_exapp_history(
        {
            "teamId": ts.COMMON_TEAM_ID,
            "exAppId": "whisper",
            "userId": "user-1",
            "tenantId": ts.DEFAULT_TENANT_ID,
            "status": "IN_PROGRESS",
            "progress": "処理中",
        }
    )
    with _client(env):
        hist = ts.get_exapp_history(
            ts.COMMON_TEAM_ID, "whisper", saved["createdDate"], "user-1", ts.DEFAULT_TENANT_ID
        )
    assert (hist["status"], hist["outputs"]) == (
        "ERROR",
        env.main.WHISPER_INTERRUPTED_MESSAGE,
    )


def test_pending_202_is_a_valid_status_response(env, mock_app):
    mock_app.replies = [(202, {"status": "PENDING"})] * 6 + [
        (200, {"status": "COMPLETED", "outputs": "結果"})
    ]
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        assert _wait_closed(client, env, created)["outputs"] == "結果"
    assert len(mock_app.polls) == 7


@pytest.mark.parametrize("stage", ["IN_PROGRESS", "COMPLETED"])
def test_temporary_database_error_does_not_lose_the_result(env, mock_app, monkeypatch, stage):
    stored = _fake_storage(env, monkeypatch)
    mock_app.replies = [
        (200, {"status": "IN_PROGRESS"}),
        (200, _completed_with("dummy-report.pdf")),
    ]
    update = env.ts.update_exapp_history
    failures = []

    def _fail_once(*args, **kw):
        if kw.get("status") == stage and len(failures) < (4 if stage == "COMPLETED" else 1):
            failures.append(stage)
            raise sqlite3.OperationalError("database is locked")
        return update(*args, **kw)

    monkeypatch.setattr(env.ts, "update_exapp_history", _fail_once)
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        assert _wait_closed(client, env, created)["status"] == "COMPLETED"
        _wait(lambda: _audits(env))
    assert failures == [stage] * (4 if stage == "COMPLETED" else 1)
    assert len(stored) == len(_audits(env)) == 1
    assert len(mock_app.polls) == 2


@pytest.mark.parametrize("when", ["response", "storage"])
def test_deleted_app_during_completion_discards_the_result(env, mock_app, monkeypatch, when):
    _fake_storage(env, monkeypatch)
    deleted = []
    monkeypatch.setattr(env.main.objstore, "delete_keys", deleted.extend)
    mock_app.replies = [(200, _completed_with("dummy-report.pdf"))]

    def _delete():
        env.ts.delete_exapp(env.ts.COMMON_TEAM_ID, env.app["exAppId"])

    if when == "response":
        request = env.main.exapp_async._request_status

        async def _request(*args):
            response = await request(*args)
            _delete()
            return response

        monkeypatch.setattr(env.main.exapp_async, "_request_status", _request)
    else:
        put = env.main.objstore.put_and_presign

        def _put(*args, **kw):
            _delete()
            return put(*args, **kw)

        monkeypatch.setattr(env.main.objstore, "put_and_presign", _put)
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        hist = _wait_closed(client, env, created)
    assert hist["status"] == "ERROR"
    assert not hist["artifacts"]
    assert bool(deleted) == (when == "storage")


@pytest.mark.parametrize("fetch_success", [False, True])
def test_carrier_hides_source_url_on_failure(env, mock_app, monkeypatch, fetch_success):
    monkeypatch.setattr(env.main, "ARTIFACT_DELIVERY_MODE", "auto")
    url = "https://files.example.jp/dummy-report.pdf"

    async def _fetch(file_url):
        return (PDF if fetch_success else None), "application/pdf"

    monkeypatch.setattr(env.main, "_fetch_artifact", _fetch)
    mock_app.replies = [(200, {"status": "COMPLETED", "artifacts": [
        {"file_url": url, "object_key": "external", "display_name": "dummy-report.pdf"}
    ]})]
    with _client(env) as client:
        created = _invoke(client, env, host="tenant.example.lgwan.jp").json()["createdDate"]
        hist = _wait_closed(client, env, created)
    assert url not in json.dumps(hist)
    assert "object_key" not in hist["artifacts"][0]
    assert "ファイルを保存できませんでした" in hist["outputs"]


def test_synchronous_invoke_does_not_require_a_tenant(env, mock_app):
    mock_app.accept = (200, {"outputs": "同期の結果"})
    with _client(env) as client:
        assert _invoke(client, env, user="no-tenant").json()["outputs"] == "同期の結果"


@pytest.mark.parametrize("accepted", [True, False])
def test_tenant_switch_while_waiting_for_202(env, mock_app, monkeypatch, accepted):
    if not accepted:
        mock_app.accept = (202, {})
    ts = env.ts
    ts.upsert_tenant_membership(env.other_tenant, "user-1", role=ts.TENANT_ROLE_GUEST)
    post = env.main.httpx.AsyncClient.post

    async def _post(*args, **kw):
        response = await post(*args, **kw)
        ts.set_active_tenant_id("user-1", env.other_tenant)
        return response

    monkeypatch.setattr(env.main.httpx.AsyncClient, "post", _post)
    with _client(env) as client:
        response = _invoke(client, env)
        assert response.status_code == (200 if accepted else 502)
        with sqlite3.connect(ts.DB_PATH) as conn:
            created = conn.execute("SELECT createdDate FROM exapp_histories").fetchone()[0]
        assert _history(client, env, created) is None
        ts.set_active_tenant_id("user-1", ts.DEFAULT_TENANT_ID)
        assert _history(client, env, created)["tenantId"] == ts.DEFAULT_TENANT_ID


def test_carrier_preserves_content_when_storage_fails(env, mock_app, monkeypatch):
    monkeypatch.setattr(env.main, "ARTIFACT_DELIVERY_MODE", "auto")
    result = _completed_with("dummy-report.pdf")
    result["artifacts"][0]["file_url"] = "https://files.example.jp/dummy-report.pdf"
    mock_app.replies = [(200, result)]
    with _client(env) as client:
        created = _invoke(client, env, host="tenant.example.lgwan.jp").json()["createdDate"]
        hist = _wait_closed(client, env, created)
    assert base64.b64decode(hist["artifacts"][0]["content"]) == PDF
    assert "https://" not in json.dumps(hist)
    assert "ファイルを保存できませんでした" not in hist["outputs"]


def test_failed_final_update_only_removes_newly_stored_files(env, mock_app, monkeypatch):
    _fake_storage(env, monkeypatch)
    deleted = []
    monkeypatch.setattr(env.main.objstore, "delete_keys", deleted.extend)
    result = _completed_with("dummy-report.pdf")
    result["artifacts"].append({
        "display_name": "image.png",
        "contents": "QQ==",
        "file_url": "https://files.example.jp/exapp/example/image.png",
        "object_key": "exapp/example/other.png",
    })
    mock_app.replies = [(200, result)]
    attempts = []

    def _broken(*args, **kw):
        attempts.append(kw["status"])
        raise RuntimeError("database is locked")

    monkeypatch.setattr(env.ts, "update_exapp_history", _broken)
    with _client(env) as client:
        created = _invoke(client, env).json()["createdDate"]
        _wait(lambda: not env.main._async_exapp_tasks)
        assert _history(client, env, created)["status"] == "ACCEPTED"
    assert attempts == ["COMPLETED", "ERROR"]
    assert deleted == ["exapp/x/0/dummy-report.pdf"]
    assert len(mock_app.polls) == 1
    assert _audits(env) == []


@pytest.mark.parametrize("shape", ["map", "list", "mixed"])
def test_async_file_body_is_not_saved_in_history(env, mock_app, shape):
    item = {"filename": "input.txt", "contents": "aGVsbG8gd29ybGQ="}
    if shape == "map":
        files = {"source_document": item}
    elif shape == "list":
        files = [{"key": "source_document", **item}]
    else:
        files = [{"key": "source_document", "files": [item], "contents": item["contents"]}]
    with _client(env) as client:
        created = _invoke(client, env, inputs={"files": files}).json()["createdDate"]
        hist = _history(client, env, created)
        assert item["contents"] not in json.dumps(hist)
        assert hist["inputs"]["files"] == [{"key": "source_document", "files": [{"filename": "input.txt", "content": ""}]}]
        with sqlite3.connect(env.ts.DB_PATH) as conn:
            stored = conn.execute(
                "SELECT inputs FROM exapp_histories WHERE createdDate = ?", (created,)
            ).fetchone()[0]
        assert item["contents"] not in stored


def test_team_lookup_failure_after_202_is_audited(env, mock_app, monkeypatch):
    def _broken(*args):
        raise sqlite3.OperationalError("database is locked")

    with _client(env) as client:
        monkeypatch.setattr(env.ts, "get_team", _broken)
        response = _invoke(client, env)
    assert response.status_code == 500
    assert "database is locked" not in response.text
    assert [a["status"] for a in _audits(env)] == [500]
    assert not mock_app.polls


def test_invalid_unicode_in_async_response_is_replaced(env, mock_app):
    mock_app.accept = (202, {**ACCEPTED, "outputs": "受付\ud83d"})
    mock_app.replies = [
        (200, {"status": "IN_PROGRESS", "progress": "途中\ud83d"}),
        (200, {"status": "COMPLETED", "outputs": "結果\ud83d", "artifacts": [
            {"display_name": "dummy\ud83d.pdf", "contents": "QQ=="}
        ]}),
    ]
    with _client(env) as client:
        response = _invoke(client, env).json()
        assert response["outputs"] == "受付?"
        hist = _wait_closed(client, env, response["createdDate"])
    assert hist["outputs"] == "結果?"
    assert hist["artifacts"][0]["display_name"] == "dummy?.pdf"


def test_rejected_202_does_not_save_file_body(env, mock_app):
    mock_app.accept = (202, {})
    inputs = {"files": [{"key": "source_document", "filename": "input.txt", "contents": "QQ=="}]}
    with _client(env) as client:
        assert _invoke(client, env, inputs=inputs).status_code == 502
    with sqlite3.connect(env.ts.DB_PATH) as conn:
        stored = conn.execute("SELECT inputs FROM exapp_histories").fetchone()[0]
    assert "QQ==" not in stored
    assert "input.txt" in stored


def test_invalid_file_shape_during_acceptance_is_audited(env, mock_app):
    with _client(env) as client:
        response = _invoke(client, env, inputs={"files": [{"key": "a", "files": 5}]})
    assert response.status_code == 500
    assert [a["status"] for a in _audits(env)] == [500]
    assert not mock_app.polls
