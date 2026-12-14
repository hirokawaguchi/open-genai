"""Backend から署名された棟・利用者だけを受け付ける。"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from fastapi import Header, HTTPException

SCOPE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}")


@dataclass(frozen=True)
class Actor:
    user_id: str
    scope: str
    can_export_metrics: bool


def signing_secret() -> bytes:
    return os.environ.get("INTERNAL_SIGNING_SECRET", "").encode()


def data_root() -> Path:
    return Path(os.environ.get("OPEN_DATA_DIR", "/data"))


def scope_dir(scope: str) -> Path:
    if not SCOPE_PATTERN.fullmatch(scope):
        raise ValueError("棟 ID が不正です")
    return data_root() / scope


def actor(
    x_api_key: str = Header(default="", include_in_schema=False),
    x_user_id: str = Header(default="", include_in_schema=False),
    x_scope: str = Header(default="", include_in_schema=False),
    x_user_groups: str = Header(default="", include_in_schema=False),
    x_user_ts: str = Header(default="", include_in_schema=False),
    x_user_sig: str = Header(default="", include_in_schema=False),
) -> Actor:
    key = os.environ.get("RAG_API_KEY", "local-rag-key").encode()
    secret = signing_secret()
    if not secret:
        raise HTTPException(503, "内部署名が未設定です")
    if (
        not key
        or not hmac.compare_digest(key, x_api_key.encode())
        or not x_user_id
        or len(x_user_id) > 256
        or not SCOPE_PATTERN.fullmatch(x_scope)
        or not re.fullmatch(r"[0-9]{1,12}", x_user_ts)
        or abs(int(time.time()) - int(x_user_ts)) > int(os.environ.get("INTERNAL_SIG_MAX_AGE", "300"))
    ):
        raise HTTPException(401, "認証が必要です")
    groups = sorted(g.strip() for g in x_user_groups.split(",") if g.strip())
    # backend/app/intauth.py と同じ正規化。タグはこのアプリには渡さない。
    message = "\n".join((x_user_id, ",".join(groups), x_scope, "", x_user_ts))
    expected = hmac.new(secret, message.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode(), x_user_sig.encode()):
        raise HTTPException(401, "認証が必要です")
    return Actor(x_user_id, x_scope, "OpenDataEvaluator" in groups)
