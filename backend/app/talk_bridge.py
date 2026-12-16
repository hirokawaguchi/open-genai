"""発言のあとのエージェントと、提案の確認。作成は confirm の中だけ。"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from . import talk_agent, talk_exec

Perform = Callable[[str, dict[str, Any]], Awaitable[tuple[str, str]]]


async def reply(
    room_messages: list[dict[str, Any]],
    *,
    read_tool,
    available,
    web_context: str = "",
    mcp_tools: list[dict[str, Any]] | None = None,
    mcp_notes: str = "",
    mcp_tool=None,
) -> dict[str, Any]:
    """エージェント宛の発言に対する本文と、未保存の提案。各アプリへは書かない。"""
    try:
        return await talk_agent.run_turn(
            room_messages,
            read_tool=read_tool,
            available=available,
            web_context=web_context,
            mcp_tools=mcp_tools,
            mcp_notes=mcp_notes,
            mcp_tool=mcp_tool,
        )
    except Exception as exc:  # noqa: BLE001 - 部屋の発言は残し、失敗だけ返す
        return {"text": f"エージェントが答えられませんでした。{exc}", "proposal": None}


async def confirm(
    status: str,
    payload: dict[str, Any],
    perform: Perform,
    begin: Callable[[], Awaitable[dict[str, Any] | None]],
    finish: Callable[[str, str], Awaitable[None]],
    abort: Callable[[], Awaitable[None]],
) -> dict[str, Any]:
    """pending のときだけ perform する。二度目は登録しない。"""
    if not talk_exec.should_perform(status):
        return {"ok": True, "performed": False}
    locked = await begin()
    if not locked:
        return {"ok": False, "performed": False, "error": "この提案はすでに処理されています"}
    try:
        target_id, summary = await perform(str(locked.get("kind") or ""), payload)
    except Exception as exc:  # noqa: BLE001
        await abort()
        return {"ok": False, "performed": False, "error": str(exc)}
    await finish(target_id, summary)
    return {"ok": True, "performed": True, "targetId": target_id, "summary": summary}
