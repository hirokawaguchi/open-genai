"""Verify the authenticated OpenGENAI API against the real Open Data ASGI app."""

import asyncio
import importlib
from pathlib import Path
from types import SimpleNamespace

import httpx


ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "open-data-app" / "samples"
API = "/open-data"  # nginx removes /api before forwarding to backend.


def test_authenticated_open_data_workflow(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.syspath_prepend(str(ROOT / "backend"))
    gateway = importlib.import_module("app.main")
    service = importlib.import_module("open-data-app.app.main")
    store = gateway.teams_store
    app_data = tmp_path / "open-data"
    secret = "open-data-integration-only-signing-key"
    monkeypatch.setenv("OPEN_DATA_DIR", str(app_data))
    monkeypatch.setenv("INTERNAL_SIGNING_SECRET", secret)
    monkeypatch.setenv("RAG_API_KEY", "integration-key")
    monkeypatch.setattr(gateway.intauth, "SECRET", secret)
    monkeypatch.setattr(gateway, "RAG_API_KEY", "integration-key")
    monkeypatch.setattr(gateway, "OPEN_DATA_APP_URL", "http://open-data-app:8026")
    monkeypatch.setattr(gateway, "OPEN_DATA_MODEL", "test-provider")
    monkeypatch.setenv("OPEN_DATA_MODEL", "test-provider")
    monkeypatch.setattr(gateway.policy, "is_model_allowed", lambda *_args: True)
    monkeypatch.setattr(gateway.ngwords, "check", lambda *_args: (False, None))

    async def propose_queries(question, **_options):
        assert question == "月ごとの住民数を知りたい"
        return ["人口", "世帯数"]

    monkeypatch.setattr(service, "propose_queries", propose_queries)
    monkeypatch.setattr(gateway.audit, "record_access", lambda *args, **kwargs: None)
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "teams.db"))
    monkeypatch.setattr(gateway.sessions, "DB_PATH", str(tmp_path / "sessions.db"))
    monkeypatch.setattr(gateway.auth, "APP_JWT_SECRET", "open-data-integration-only-jwt-secret")

    def upstream_client(**kwargs):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=service.app), **kwargs)

    # Keep both real ASGI routers, session validation and signed headers; replace only the network.
    monkeypatch.setattr(gateway, "httpx", SimpleNamespace(
        AsyncClient=upstream_client, HTTPError=httpx.HTTPError,
    ))
    store.init_db(seed_exapps=gateway.EXAPP_SEEDS)
    tenant = store.create_tenant("試用棟")["tenantId"]
    other = store.create_tenant("比較棟")["tenantId"]
    db = app_data / tenant / "catalog.db"
    catalog_module = importlib.import_module("open-data-app.app.catalog")
    catalog_module.import_snapshot(db, SAMPLES / "manifest.json")

    def login(user, *, admin=False):
        store.upsert_tenant_membership(tenant, user, role=store.TENANT_ROLE_PRIMARY, is_admin=admin)
        store.upsert_tenant_membership(other, user, role=store.TENANT_ROLE_GUEST, is_admin=admin)
        token = gateway.auth.mint_token(sub=user, email=user, name="試用担当", groups=[])
        return {"authorization": f"Bearer {token}", "x-open-data-scope": tenant}

    member = login("staff@example.jp")
    evaluator = login("evaluator@example.jp", admin=True)

    async def workflow():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway.app), base_url="https://genai.example.jp",
        ) as client:
            assert (await client.get(f"{API}/datasets")).status_code == 401
            assert (await client.get(f"{API}/health", headers=member)).status_code == 404
            cfg = await client.get(f"{API}/config", headers=member)
            assert cfg.json() == {"enabled": True, "canExportMetrics": False}
            catalog = await client.get(f"{API}/datasets", params={"q": "人口"}, headers=member)
            assert catalog.json()["items"][0]["id"] == "sample-population"
            natural_path = f"{API}/catalog/search"
            question = {"question": "月ごとの住民数を知りたい"}
            assert (await client.post(natural_path, json=question)).status_code == 401
            natural = await client.post(natural_path, headers=member, json=question)
            assert [item["id"] for item in natural.json()["items"]] == ["sample-population"]
            with monkeypatch.context() as blocked:
                blocked.setattr(gateway.policy, "is_model_allowed", lambda *_args: False)
                assert (await client.post(natural_path, headers=member, json=question)).status_code == 403
            with monkeypatch.context() as blocked:
                blocked.setattr(gateway.ngwords, "check", lambda *_args: (True, "blocked"))
                assert (await client.post(natural_path, headers=member, json=question)).status_code == 403

            resource = "sample-population-csv"
            original = await client.get(f"{API}/resources/{resource}/file", headers=member)
            assert original.content == (SAMPLES / "population.csv").read_bytes()
            assert original.headers["content-disposition"] == 'attachment; filename="source.csv"'
            plan = {"operation": "sum", "measure": "人口", "groupBy": "集計日"}
            run = await client.post(f"{API}/analysis/run", headers=member, json={
                "resourceId": resource, "plan": plan,
            })
            assert run.json()["rows"] == [
                ["2025-01-01", 2585], ["2025-02-01", 2598], ["2025-03-01", 2617],
            ]
            cleaning = {"resourceId": resource, "options": {"renameColumns": {"3": "人口（人）"}}}
            preview = await client.post(f"{API}/cleaning/preview", headers=member, json=cleaning)
            assert preview.json()["scores"]["engine"] == "Harunobu"
            exported = await client.post(f"{API}/cleaning/export", headers=member, json={
                **cleaning, "confirmation": preview.json()["confirmation"],
            })
            assert exported.status_code == 200 and "人口（人）" in exported.text

            event = {"feature": "catalog", "variant": "raw", "taskCode": "Find-01",
                     "success": True, "elapsedSeconds": 24.5, "reworkSeconds": 1.5}
            recorded = await client.post(f"{API}/trial/events", headers=member, json=event)
            assert recorded.status_code == 201
            metrics_path = f"{API}/trial/events.csv"
            assert (await client.get(metrics_path, headers=member)).status_code == 403
            metrics = await client.get(metrics_path, headers=evaluator)
            assert "Find-01" in metrics.text and "staff@example.jp" not in metrics.text

            store.set_active_tenant_id("staff@example.jp", other)
            assert (await client.get(f"{API}/datasets", headers=member)).status_code == 409
            switched = {**member, "x-open-data-scope": other}
            assert (await client.get(f"{API}/datasets", headers=switched)).json()["total"] == 0
            assert (await client.post(natural_path, headers=member, json=question)).status_code == 409
            assert (await client.post(natural_path, headers=switched, json=question)).json()["items"] == []
            assert (await client.get(f"{API}/resources/{resource}/file", headers=switched)).status_code == 404
            store.update_tenant(other, features={"open-data": False})
            assert (await client.get(f"{API}/config", headers=switched)).json()["enabled"] is False
            assert (await client.get(f"{API}/datasets", headers=switched)).status_code == 403

    asyncio.run(workflow())
