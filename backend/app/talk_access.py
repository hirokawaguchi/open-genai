"""トークのメンバー追加で、棟の外を拒む。チームは見ない。"""

from __future__ import annotations


def outside_tenant(user_ids: list[str], tenant_member_ids: set[str]) -> str | None:
    """同じ棟の利用者なら、チームが違っても足せる。棟に居なければ拒む。"""
    for user_id in user_ids:
        if user_id and user_id not in tenant_member_ids:
            return "追加できるメンバーではありません"
    return None


def client_blocked(suffix: str) -> bool:
    """エージェント記録と確認の確定は、backend だけが talk-app へ送る。"""
    path = suffix.rstrip("/")
    if path.endswith("/agent-messages") or path.endswith("/agent-idle"):
        return True
    tail = path.rsplit("/", 1)[-1]
    return "/proposals/" in path and tail in {"begin", "finish", "abort"}


def member_ids_in(body: dict, *, creating_room: bool) -> list[str]:
    found: list[str] = []
    if creating_room:
        raw = body.get("memberIds")
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    user_id = str(item.get("userId") or "").strip()
                    if user_id:
                        found.append(user_id)
        return found
    user_id = str(body.get("userId") or "").strip()
    if user_id:
        found.append(user_id)
    return found
