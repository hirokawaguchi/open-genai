import asyncio
from pathlib import Path

from conftest import load_service_module

live_http = load_service_module("backend/app/whisper_live_http.py")


def test_live_http_paths_are_the_streaming_pair() -> None:
    session = "a" * 32
    assert live_http.is_live_http_path(f"/whisper/live/sessions/{session}/stream")
    assert live_http.is_live_http_path(f"/whisper/live/sessions/{session}/input")
    assert not live_http.is_live_http_path("/whisper/live")
    assert not live_http.is_live_http_path("/whisper/live/config")
    assert not live_http.is_live_http_path("/whisper/live/sessions")


def test_live_http_is_exempt_from_rate_limit_and_access_log() -> None:
    text = (Path(__file__).resolve().parents[1] / "backend/app/main.py").read_text(encoding="utf-8")
    assert text.count("whisper_live_http.is_live_http_path") >= 2


def test_messages_from_body_accepts_a_batch() -> None:
    raw = b'{"messages":[{"type":"commit"},{"type":"audio","audio":"YQ=="}]}'
    assert live_http.messages_from_body(raw) == [
        '{"type": "commit"}',
        '{"type": "audio", "audio": "YQ=="}',
    ]


def test_messages_from_body_rejects_a_list_at_the_top() -> None:
    try:
        live_http.messages_from_body(b'[{"type":"commit"}]')
    except live_http.LiveHttpError as exc:
        assert exc.status == 400
    else:
        raise AssertionError("expected LiveHttpError")


def test_client_reads_pushed_text_like_a_websocket() -> None:
    async def scenario() -> None:
        client = live_http.LiveHttpClient(idle_sec=30, watch_sec=30)
        client.push('{"type":"stop"}')
        message = await client.receive()
        assert message == {"type": "websocket.receive", "text": '{"type":"stop"}'}
        await client.send_text('{"type":"ready"}')
        assert await client.pull() == ['{"type":"ready"}']
        await client.close()
        assert await client.receive() == {"type": "websocket.disconnect"}
        assert await client.pull() is None

    asyncio.run(scenario())


def test_pull_holds_then_returns_empty() -> None:
    async def scenario() -> None:
        client = live_http.LiveHttpClient(hold_sec=0.05, idle_sec=30, watch_sec=30)
        assert await client.pull() == []
        await client.close()

    asyncio.run(scenario())


def test_hub_keeps_one_session_per_user() -> None:
    async def scenario() -> None:
        hub = live_http.LiveHttpHub()
        first = await hub.open("user", "a" * 32)
        second = await hub.open("user", "b" * 32)
        assert hub.get("user", "a" * 32) is None
        assert hub.get("user", "b" * 32) is second
        assert first.closed.is_set()
        try:
            first.push('{"type":"stop"}')
        except live_http.LiveClosed:
            pass
        else:
            raise AssertionError("expected LiveClosed")
        await second.close()

    asyncio.run(scenario())


def test_idle_session_closes() -> None:
    async def scenario() -> None:
        client = live_http.LiveHttpClient(idle_sec=0.05, watch_sec=0.02)
        await asyncio.sleep(0.12)
        assert client.closed.is_set()

    asyncio.run(scenario())
