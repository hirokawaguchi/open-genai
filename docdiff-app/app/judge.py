"""差分を、読み取り・言い換え・意味の変更に分ける。

差分の一覧は変えない。近い位置の削除と追加は、まとめて1回読む。
モデルが止まっていても比較結果はそのまま残す。
"""

from __future__ import annotations

import base64
import io
import json
import os

import httpx
from rapidfuzz import fuzz

_LABELS = ("読み取りの疑い", "意味は同じ", "意味が変わっている")
_OFF = {"", "0", "off", "false", "no"}
_PROMPT = """新旧の差分が1件あります。次の3つのどれかだけを label にしてください。
- 読み取りの疑い
- 意味は同じ
- 意味が変わっている

ルール:
- JSON だけを返す。形は {"label":"...","note":"..."}
- note は日本語で40字以内。本文を長く写さない
- 見えていない文章を推測で補わない
- 数値、条件、対象、義務が違えば「意味が変わっている」
- 言い換えや表記のゆれだけなら「意味は同じ」
- 表の欠け、空のセル、折り返し、図の位置の取り違えなら「読み取りの疑い」
- 図があるときは、文字と図が食い違う場合は図を優先する
"""
_GROUP_PROMPT = _PROMPT + """
この入力は、近い位置の削除と追加をまとめたものです。1件ずつではなく、全体で判定してください。
改行、箇条書き、語順、肩書の位置だけの違いなら「意味は同じ」です。
片方にしかない数値、条件、連絡先、義務があれば「意味が変わっている」です。
"""
_BUNDLE_RATIO = 68


def model_name() -> str:
    raw = os.environ.get("DOC_DIFF_JUDGE_MODEL", "gemma4:cloud").strip()
    if raw.lower() in _OFF:
        return ""
    return raw


def enabled() -> bool:
    return bool(model_name()) and bool(_base_url())


def parse_judgment(text: str) -> dict | None:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    label = str(data.get("label") or "").strip()
    if label not in _LABELS:
        return None
    note = " ".join(str(data.get("note") or "").split())
    if len(note) > 80:
        note = note[:80]
    return {"label": label, "note": note}


def related_bundles(items: list[dict]) -> list[list[dict]]:
    """近い位置で、削除のまとまりと追加のまとまりが同じ内容なら、1つの束にする。"""
    delete_runs = _runs([item for item in items if item.get("kind") == "delete"])
    insert_runs = _runs([item for item in items if item.get("kind") == "insert"])
    pairs: list[tuple[float, int, int]] = []
    for delete_index, delete_run in enumerate(delete_runs):
        for insert_index, insert_run in enumerate(insert_runs):
            if not _near(delete_run, insert_run):
                continue
            score = float(fuzz.ratio(_join(delete_run), _join(insert_run)))
            if score >= _BUNDLE_RATIO:
                pairs.append((score, delete_index, insert_index))
    pairs.sort(reverse=True)
    used_deletes: set[int] = set()
    used_inserts: set[int] = set()
    bundles: list[list[dict]] = []
    for _score, delete_index, insert_index in pairs:
        if delete_index in used_deletes or insert_index in used_inserts:
            continue
        used_deletes.add(delete_index)
        used_inserts.add(insert_index)
        bundles.append([*delete_runs[delete_index], *insert_runs[insert_index]])
    return bundles


def classify(
    *,
    kind: str,
    old_text: str,
    new_text: str,
    cells: list[dict],
    pictures: list[tuple[str, bytes]],
) -> dict:
    """1件の判定。失敗したら error を付けて返す。"""
    return _ask(_PROMPT, _user_text(kind, old_text, new_text, cells), pictures)


def classify_bundle(parts: list[dict], pictures: list[tuple[str, bytes]]) -> dict:
    """削除と追加の束を、1回で判定する。"""
    return _ask(_GROUP_PROMPT, _bundle_text(parts), pictures)


def limit_png(png: bytes) -> bytes:
    """モデルへ渡す図を、長辺 1024 までに縮める。"""
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(png)).convert("RGB")
    except Exception:  # noqa: BLE001
        return png
    image.thumbnail((1024, 1024))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def crop_png(png: bytes, bbox: list[float] | tuple[float, ...]) -> bytes | None:
    """ページ画像から、差分の枠の周辺を切り出す。"""
    from PIL import Image

    if len(bbox) < 4:
        return None
    try:
        image = Image.open(io.BytesIO(png)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None
    width, height = image.size
    if width <= 0 or height <= 0:
        return None
    pad_x = width * 0.03
    pad_y = height * 0.03
    left = max(0, int(bbox[0] * width - pad_x))
    top = max(0, int(bbox[1] * height - pad_y))
    right = min(width, int(bbox[2] * width + pad_x))
    bottom = min(height, int(bbox[3] * height + pad_y))
    if right - left < 32:
        right = min(width, left + 32)
    if bottom - top < 32:
        bottom = min(height, top + 32)
    if right <= left or bottom <= top:
        return None
    cropped = image.crop((left, top, right, bottom))
    cropped.thumbnail((1024, 1024))
    buffer = io.BytesIO()
    cropped.save(buffer, format="PNG")
    return buffer.getvalue()


def _ask(prompt: str, user_text: str, pictures: list[tuple[str, bytes]]) -> dict:
    if not enabled():
        return {"label": "", "note": "", "error": "判定するモデルがありません"}
    content: list[dict] = [{"type": "text", "text": user_text}]
    for label, raw in pictures[:4]:
        encoded = base64.b64encode(raw).decode("ascii")
        content.append({"type": "text", "text": label})
        content.append(
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{encoded}"}}
        )
    payload = {
        "model": model_name(),
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": content},
        ],
        "temperature": 0,
        "max_tokens": 200,
    }
    timeout = float(os.environ.get("DOC_DIFF_JUDGE_TIMEOUT", "25"))
    try:
        data = _post(payload, timeout)
        message = ((data.get("choices") or [{}])[0].get("message") or {})
        parsed = parse_judgment(_message_text(message))
    except Exception as exc:  # noqa: BLE001
        print(f"[docdiff-judge] 判定に失敗: {exc}")
        parsed = None
    if parsed is None:
        return {"label": "", "note": "", "error": "判定できませんでした"}
    return parsed


def _runs(items: list[dict]) -> list[list[dict]]:
    runs: list[list[dict]] = []
    for item in sorted(items, key=lambda piece: int(piece.get("index") or 0)):
        if runs and int(item.get("index") or 0) == int(runs[-1][-1].get("index") or 0) + 1:
            runs[-1].append(item)
        else:
            runs.append([item])
    return runs


def _join(items: list[dict]) -> str:
    return "\n".join(str(item.get("text") or "") for item in items)


def _near(left: list[dict], right: list[dict]) -> bool:
    return abs(_center(left) - _center(right)) <= 0.25


def _center(items: list[dict]) -> float:
    count = max(int(items[0].get("side_count") or 0), 1)
    indexes = [int(item.get("index") or 0) for item in items]
    return (sum(indexes) / len(indexes)) / count


def _bundle_text(parts: list[dict]) -> str:
    lines = ["近い位置の削除と追加です。1件ずつではなく、全体で判定してください。"]
    for title, kind in (("削除", "delete"), ("追加", "insert")):
        lines.append(f"{title}:")
        found = [part for part in parts if part.get("kind") == kind]
        if not found:
            lines.append("（なし）")
            continue
        for index, part in enumerate(found, start=1):
            lines.append(f"{index}. {_clip(str(part.get('text') or ''))}")
    return "\n".join(lines)


def _user_text(kind: str, old_text: str, new_text: str, cells: list[dict]) -> str:
    lines = [
        f"種別: {kind}",
        "旧:",
        _clip(old_text) or "（なし）",
        "新:",
        _clip(new_text) or "（なし）",
    ]
    if cells:
        lines.append("セル:")
        for cell in cells[:8]:
            lines.append(
                f"{int(cell.get('row') or 0) + 1}行{int(cell.get('col') or 0) + 1}列 "
                f"旧「{_clip(str(cell.get('old') or ''), 120)}」 "
                f"新「{_clip(str(cell.get('new') or ''), 120)}」"
            )
    return "\n".join(lines)


def _clip(text: str, limit: int = 800) -> str:
    compact = " ".join((text or "").split())
    if len(compact) <= limit:
        return compact
    return compact[:limit] + "…"


def _base_url() -> str:
    ollama = os.environ.get("OLLAMA_BASE_URL", "http://host.docker.internal:11434").rstrip("/")
    return (os.environ.get("OPENAI_BASE_URL") or f"{ollama}/v1").rstrip("/")


def _post(payload: dict, timeout: float) -> dict:
    headers = {"Content-Type": "application/json"}
    key = os.environ.get("OPENAI_API_KEY") or "ollama"
    if key:
        headers["Authorization"] = f"Bearer {key}"
    with httpx.Client(timeout=timeout) as client:
        response = client.post(f"{_base_url()}/chat/completions", json=payload, headers=headers)
        response.raise_for_status()
        data = response.json()
    if not isinstance(data, dict):
        raise ValueError("判定の応答が JSON ではありません")
    return data


def _message_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text") or ""))
        return "".join(parts)
    return ""
