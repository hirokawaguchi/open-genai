"""Matterbridge の API と、部屋の本文だけを往復する。

スタンプ、反応、添付、入力中は渡さない。外から来た人はメンバーにしない。
資格情報は環境変数に置き、このモジュールはトークンを外へ返さない。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Callable
from typing import Any

import httpx

from .stamps import MAX_BODY

_GATEWAY = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_LOCAL_USER = "talk:"


def configured_gateways() -> list[str]:
    found: list[str] = []
    for item in os.environ.get("MATTERBRIDGE_GATEWAYS", "").split(","):
        name = item.strip()
        if name and _GATEWAY.fullmatch(name) and name not in found:
            found.append(name)
    return found


def bridge_enabled() -> bool:
    return bool(
        os.environ.get("MATTERBRIDGE_URL", "").strip()
        and os.environ.get("MATTERBRIDGE_TOKEN", "").strip()
        and configured_gateways()
    )


def choose_gateway(raw: str) -> tuple[str, str | None]:
    name = str(raw or "").strip()
    if not name:
        return "", None
    if not bridge_enabled():
        return "", "ほかのチャットとはつながっていません"
    if name not in configured_gateways():
        return "", "その接続先はありません"
    return name, None


def outbound_text(message: dict[str, Any]) -> str:
    """部屋の発言から、橋へ出す本文だけを残す。"""
    if message.get("bridged") or message.get("deleted"):
        return ""
    kind = str(message.get("kind") or "")
    if kind in {"stamp", "file"}:
        return ""
    text = str(message.get("body") or "").replace("\r\n", "\n").strip()
    if not text:
        return ""
    if message.get("proposal"):
        text = f"{text}\n登録の確認はトークの画面で行います。"
    return text[:MAX_BODY]


def outbound_payload(gateway: str, username: str, author_id: str, text: str) -> dict[str, str]:
    return {
        "text": text,
        "username": (username or "トーク")[:80],
        "userid": f"{_LOCAL_USER}{author_id}",
        "gateway": gateway,
    }


def inbound_message(payload: Any) -> dict[str, str] | None:
    """橋から来た JSON を、残す本文へ直す。自分の発信と空文は捨てる。"""
    if not isinstance(payload, dict):
        return None
    if str(payload.get("event") or "") == "api_connected":
        return None
    if str(payload.get("protocol") or "") == "api":
        return None
    userid = str(payload.get("userid") or "")
    if userid.startswith(_LOCAL_USER):
        return None
    text = str(payload.get("text") or "").replace("\r\n", "\n").strip()
    if not text:
        return None
    gateway = str(payload.get("gateway") or "").strip()
    if gateway not in configured_gateways():
        return None
    username = str(payload.get("username") or "").replace("\n", " ").strip() or "ほかのチャット"
    return {
        "gateway": gateway,
        "username": username[:80],
        "remote_id": userid[:80],
        "text": text[:MAX_BODY],
    }


def _base() -> str:
    return os.environ.get("MATTERBRIDGE_URL", "").strip().rstrip("/")


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {os.environ.get('MATTERBRIDGE_TOKEN', '').strip()}"}


async def deliver(gateway: str, username: str, author_id: str, text: str) -> None:
    if not bridge_enabled() or gateway not in configured_gateways() or not text:
        return
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            res = await client.post(
                f"{_base()}/api/message",
                headers=_headers(),
                json=outbound_payload(gateway, username, author_id, text),
            )
            res.raise_for_status()
    except httpx.HTTPError as exc:
        print(f"[talk-bridge] 発言を渡せませんでした: {exc}")


async def stream_forever(accept: Callable[[dict[str, str]], None], *, sleep: Callable[[float], Any] | None = None) -> None:
    """接続が切れても、短い待ちのあとで聞き直す。"""
    pause = sleep or asyncio.sleep
    while True:
        if not bridge_enabled():
            await pause(5)
            continue
        try:
            async with httpx.AsyncClient(timeout=None) as client:
                async with client.stream("GET", f"{_base()}/api/stream", headers=_headers()) as res:
                    res.raise_for_status()
                    async for line in res.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            payload = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        incoming = inbound_message(payload)
                        if incoming is not None:
                            accept(incoming)
        except asyncio.CancelledError:
            raise
        except httpx.HTTPError as exc:
            print(f"[talk-bridge] 接続を聞き直せません: {exc}")
        await pause(3)
