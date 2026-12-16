"""確認後にだけ、日程調整・台帳・課題・ノートへ書く。"""

from __future__ import annotations

import base64
from typing import Any, Awaitable, Callable

Post = Callable[[str, str, str, dict[str, Any]], Awaitable[dict[str, Any]]]

SUMMARIES = {
    "chosei_event": "日程調整を登録しました",
    "ledger_row": "台帳に行を登録しました",
    "task_issue": "課題を登録しました",
    "notebook_source": "ノートに渡しました",
}


def should_perform(status: str) -> bool:
    """未確認の提案だけ書く。確認中と登録済みは、作成関数を呼ばない。"""
    return status == "pending"


async def perform(kind: str, payload: dict[str, Any], post: Post) -> tuple[str, str]:
    if kind == "chosei_event":
        body: dict[str, Any] = {
            "title": payload.get("title") or "",
            "description": payload.get("description") or "",
            "dates": payload.get("dates") or [],
        }
        password = str(payload.get("event_password") or "").strip()
        if password:
            body["event_password"] = password
        saved = await post("chosei", "POST", "/events", body)
        return _id(saved), _summary("chosei_event", _id(saved))
    if kind == "ledger_row":
        ledger_id = str(payload.get("ledgerId") or "").strip()
        if not ledger_id:
            raise ValueError("台帳が指定されていません")
        saved = await post(
            "ledger",
            "POST",
            f"/ledgers/{ledger_id}/rows",
            {"fields": payload.get("fields") or {}, "comment": payload.get("comment") or ""},
        )
        return _id(saved), _summary("ledger_row", _id(saved))
    if kind == "task_issue":
        team_id = str(payload.get("teamId") or "").strip()
        if not team_id:
            raise ValueError("課題の登録先チームを選んでください")
        saved = await post(
            "tasklog",
            "POST",
            "/issues",
            {
                "teamId": team_id,
                "title": payload.get("title") or "",
                "body": payload.get("body") or "",
                "status": "open",
            },
        )
        return _id(saved), _summary("task_issue", _id(saved))
    if kind == "notebook_source":
        created = await post("notebook", "POST", "/sessions", {"title": payload.get("title") or ""})
        session_id = _id(created)
        if not session_id:
            raise ValueError("ノートを作れませんでした")
        filename = str(payload.get("filename") or "トーク.md")
        text = str(payload.get("text") or "")
        await post(
            "notebook",
            "POST",
            f"/sessions/{session_id}/files",
            {
                "filename": filename,
                "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
                "describe": False,
            },
        )
        return session_id, _summary("notebook_source", session_id)
    raise ValueError("その提案は登録できません")


def _summary(kind: str, target_id: str) -> str:
    label = SUMMARIES.get(kind, "登録しました")
    if target_id:
        return f"{label}（{target_id}）"
    return label


def _id(data: dict[str, Any]) -> str:
    if data.get("id"):
        return str(data["id"])
    for key in ("event", "session", "issue", "row"):
        inner = data.get(key)
        if isinstance(inner, dict) and inner.get("id"):
            return str(inner["id"])
    return ""
