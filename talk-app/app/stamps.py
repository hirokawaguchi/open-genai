"""トークで使う固定スタンプ。画像は持たない。"""

from __future__ import annotations

STAMPS: list[dict[str, str]] = [
    {"id": "ok", "label": "了解"},
    {"id": "confirmed", "label": "確認しました"},
    {"id": "thanks", "label": "ありがとうございます"},
    {"id": "please", "label": "お願いします"},
    {"id": "onit", "label": "対応します"},
    {"id": "urgent", "label": "急ぎ"},
    {"id": "done", "label": "完了"},
    {"id": "question", "label": "質問"},
    {"id": "good", "label": "いいですね"},
    {"id": "welcome", "label": "よろしくお願いします"},
    {"id": "sorry", "label": "すみません"},
    {"id": "wait", "label": "少々お待ちください"},
    {"id": "help", "label": "助かります"},
    {"id": "otsukare", "label": "お疲れさまです"},
    {"id": "ganbare", "label": "がんばれ"},
    {"id": "great", "label": "すばらしい"},
    {"id": "look", "label": "見ておきます"},
    {"id": "later", "label": "あとで返します"},
    {"id": "congrats", "label": "おめでとうございます"},
    {"id": "trouble", "label": "困った"},
]

STAMP_IDS = {item["id"] for item in STAMPS}
AGENT_ID = "agent"
AGENT_NAME = "エージェント"

MAX_FILES = 5
MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
MAX_BODY = 8000


def stamp_label(stamp_id: str) -> str:
    for item in STAMPS:
        if item["id"] == stamp_id:
            return item["label"]
    return ""


def check_attachment_sizes(sizes: list[int]) -> str | None:
    """件数とバイト数。中身は見ない。"""
    if len(sizes) > MAX_FILES:
        return f"添付は{MAX_FILES}件までです"
    total = 0
    for size in sizes:
        if size > MAX_FILE_BYTES:
            return "添付は1件15MBまでです"
        total += size
    if total > MAX_TOTAL_BYTES:
        return "添付の合計は20MBまでです"
    return None
