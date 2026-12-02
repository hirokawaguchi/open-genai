"""WebSocket の Upgrade が手前で落ちたときのマイク文字起こし。

ブラウザとの間は通常の HTTP で完結させる。音声と制御は POST し、
文字起こしは応答を保留してまとめて返す。OpenAI との間は今まで通り WebSocket。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

HOLD_SEC = 15.0
COALESCE_SEC = 0.05
IDLE_SEC = 25.0
WATCH_SEC = 5.0
MAX_BODY = 1024 * 1024
MAX_TEXT = 256 * 1024
MAX_MESSAGES = 32


class LiveHttpError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class LiveClosed(LiveHttpError):
    def __init__(self) -> None:
        super().__init__(410, "マイクの文字起こしが切れました")


def is_live_http_path(path: str) -> bool:
    """音声の POST と文字起こしの取り出し。回数制限とアクセス監査から外す。"""
    parts = [part for part in path.split("/") if part]
    return (
        len(parts) == 5
        and parts[0] == "whisper"
        and parts[1] == "live"
        and parts[2] == "sessions"
        and parts[4] in {"stream", "input"}
    )


def messages_from_body(data: bytes) -> list[str]:
    """POST の本文を、中継へ渡す JSON 文字列にする。"""
    if len(data) > MAX_BODY:
        raise LiveHttpError(413, "送信が大きすぎます")
    try:
        parsed = json.loads(data)
    except json.JSONDecodeError as exc:
        raise LiveHttpError(400, "接続パラメータが不正です") from exc
    if isinstance(parsed, dict) and "messages" in parsed:
        items = parsed["messages"]
    elif isinstance(parsed, dict):
        items = [parsed]
    else:
        raise LiveHttpError(400, "接続パラメータが不正です")
    if not isinstance(items, list) or len(items) > MAX_MESSAGES:
        raise LiveHttpError(400, "接続パラメータが不正です")
    encoded: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            raise LiveHttpError(400, "接続パラメータが不正です")
        raw = json.dumps(item, ensure_ascii=False)
        if len(raw) > MAX_TEXT:
            raise LiveHttpError(413, "送信が大きすぎます")
        encoded.append(raw)
    return encoded


class LiveHttpClient:
    """run_live_session が WebSocket と同じ受け取り方で読む窓口。"""

    def __init__(
        self,
        *,
        on_close: Callable[[], None] | None = None,
        hold_sec: float = HOLD_SEC,
        coalesce_sec: float = COALESCE_SEC,
        idle_sec: float = IDLE_SEC,
        watch_sec: float = WATCH_SEC,
    ) -> None:
        self.hold_sec = hold_sec
        self.coalesce_sec = coalesce_sec
        self.idle_sec = idle_sec
        self.inbound: asyncio.Queue[str | None] = asyncio.Queue()
        self.outbound: asyncio.Queue[str | None] = asyncio.Queue()
        self.closed = asyncio.Event()
        self.last_used = time.monotonic()
        self._on_close = on_close
        self._shut = False
        self._task: asyncio.Task[None] | None = None
        self._watch = asyncio.create_task(self._watch_idle(watch_sec))

    def touch(self) -> None:
        self.last_used = time.monotonic()

    def start(self, work: Awaitable[None]) -> None:
        self._task = asyncio.create_task(work)

    async def _watch_idle(self, watch_sec: float) -> None:
        try:
            while not self.closed.is_set():
                await asyncio.sleep(watch_sec)
                if time.monotonic() - self.last_used > self.idle_sec:
                    await self.close()
                    return
        except asyncio.CancelledError:
            return

    def push(self, text: str) -> None:
        if self.closed.is_set():
            raise LiveClosed()
        self.touch()
        self.inbound.put_nowait(text)

    async def receive(self) -> dict[str, Any]:
        """WebSocket.receive と同じ形。切れれば disconnect。"""
        item = await self.inbound.get()
        if item is None:
            return {"type": "websocket.disconnect"}
        self.touch()
        return {"type": "websocket.receive", "text": item}

    async def send_text(self, text: str) -> None:
        if self.closed.is_set():
            return
        self.touch()
        await self.outbound.put(text)

    async def pull(self) -> list[str] | None:
        """次の文字起こし。無ければ空、セッションが終わっていれば None。"""
        self.touch()
        if self.closed.is_set() and self.outbound.empty():
            return None
        try:
            first = await asyncio.wait_for(self.outbound.get(), self.hold_sec)
        except asyncio.TimeoutError:
            self.touch()
            if self.closed.is_set() and self.outbound.empty():
                return None
            return []
        if first is None:
            return None
        messages = [first]
        deadline = time.monotonic() + self.coalesce_sec
        while len(messages) < MAX_MESSAGES:
            timeout = deadline - time.monotonic()
            if timeout <= 0:
                break
            try:
                nxt = await asyncio.wait_for(self.outbound.get(), timeout)
            except asyncio.TimeoutError:
                break
            if nxt is None:
                self.outbound.put_nowait(None)
                break
            messages.append(nxt)
        self.touch()
        return messages

    def _fire_close(self) -> None:
        callback = self._on_close
        self._on_close = None
        if callback is None:
            return
        try:
            callback()
        except Exception:  # noqa: BLE001
            pass

    async def close(self) -> None:
        if self._shut:
            await self.closed.wait()
            return
        self._shut = True
        self.closed.set()
        current = asyncio.current_task()
        if self._watch is not current:
            self._watch.cancel()
        self.outbound.put_nowait(None)
        self.inbound.put_nowait(None)
        self._fire_close()


class LiveHttpHub:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str], LiveHttpClient] = {}
        self._lock = asyncio.Lock()

    async def open(self, user_id: str, session_id: str) -> LiveHttpClient:
        async with self._lock:
            previous = [client for (owner, _), client in self._items.items() if owner == user_id]
            client = LiveHttpClient(
                on_close=lambda: self._items.pop((user_id, session_id), None)
            )
            self._items[(user_id, session_id)] = client
        for old in previous:
            await old.close()
        return client

    def get(self, user_id: str, session_id: str) -> LiveHttpClient | None:
        client = self._items.get((user_id, session_id))
        if client is None or client.closed.is_set():
            return None
        return client


hub = LiveHttpHub()
