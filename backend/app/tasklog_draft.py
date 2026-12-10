"""課題管理の空欄に、チャット補完で短い案を返す。台帳には書かない。"""

import json
import re
from typing import Any

KINDS = frozenset({"completion", "detail", "titles", "wiki"})

_SYSTEM = """あなたは課題管理の入力を手伝う担当です。利用者は、名前や文章を何と書けばよいか迷っています。
回答は JSON オブジェクト一つだけです。説明、前置き、コードフェンスは付けません。
渡された件名やメモに無い数値、担当、期限、組織名は足しません。
言葉は短く、庁内の仕事の文章にします。"""


class DraftError(Exception):
    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


def _clip(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def user_prompt(kind: str, title: str, hint: str, body: str) -> str:
    lines = [f"件名: {title}" if title else "", f"メモ: {hint}" if hint else "", f"本文: {body}" if body else ""]
    source = "\n".join(line for line in lines if line)
    if kind == "completion":
        shape = (
            '{"completionText":"終わったと判断できる一文","checks":["確認できること","確認できること"]}\n'
            "checks は2個または3個。各項目は40字以内。completionText は60字以内。\n"
            "完了条件は、これから満たす状態を「〜がある」「〜できている」で書く。終わったあとの報告や「成功しました」にはしない。"
        )
    elif kind == "detail":
        shape = (
            '{"body":"背景を一文。\\n\\nいま困っていることを一文。\\n\\n終わった状態を一文。"}\n'
            "全体は400字以内。見出しは付けません。"
        )
    elif kind == "titles":
        shape = '{"titles":["短い件名","短い件名","短い件名"]}\n各件名は30字以内。3個。'
    else:
        shape = (
            '{"body":"## 節名\\n\\nその節で書くことを一文。\\n\\n## 節名\\n\\n一文。"}\n'
            "節は3個まで。各節の本文は一文。"
        )
    return f"{source}\n\n次の JSON だけを返します。\n{shape}"


def parse_draft(kind: str, raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise DraftError("案の形が読めませんでした。")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as e:
        raise DraftError("案の形が読めませんでした。") from e
    if not isinstance(data, dict):
        raise DraftError("案の形が読めませんでした。")
    if kind == "completion":
        checks = [
            _clip(item, 40)
            for item in (data.get("checks") or [])
            if _clip(item, 40)
        ][:3]
        completion = _clip(data.get("completionText"), 80)
        if not completion or not checks:
            raise DraftError("完了条件の案が足りませんでした。")
        return {"completionText": completion, "checks": checks}
    if kind == "titles":
        titles = [_clip(item, 40) for item in (data.get("titles") or []) if _clip(item, 40)][:3]
        if not titles:
            raise DraftError("件名の案が足りませんでした。")
        return {"titles": titles}
    text_body = _clip(data.get("body"), 800)
    if not text_body:
        raise DraftError("文章の案が足りませんでした。")
    return {"body": text_body}


async def build_draft(kind: str, title: str, hint: str, body: str) -> dict[str, Any]:
    if kind not in KINDS:
        raise DraftError("どの案を出すか指定してください。")
    if not (title.strip() or hint.strip() or body.strip()):
        raise DraftError("件名かメモを書いてから、案を出します。")
    from app import llm

    raw = await llm.chat_once(
        [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": user_prompt(kind, title, hint, body)},
        ],
        None,
    )
    return parse_draft(kind, raw)
