"""オフィス画面の画像の対話。

モデルは次の文章か、画像にする説明を一つ返す。
画像の生成と文書への挿入はページが行う。
"""

from __future__ import annotations

from typing import Any

from . import llm

MAX_MESSAGES = 40
MAX_CONTENT_CHARS = 4000
MAX_PROMPT_CHARS = 1000

_SYSTEM = """あなたは、開いている文書に入れる画像を、対話の中で作る担当です。
毎回、チャットの文章か generate_image のどちらか一つを返します。

何を描くかまだ曖昧なとき、または利用者が直しを求めているときは、絵の内容を短く提案して尋ねます。このときはツールを呼びません。
画像にしてよいと対話から判断できるときは、generate_image を一度だけ呼びます。判断は対話の内容で行い、特定の言葉が含まれることでは決めません。
text には、描く絵の説明を一つ書きます。直前の提案を省かず、直しがあれば直した説明にします。
質問にはツールを使わず短く答えます。
（選択した本文）が付いているときは、その本文を題材にします。本文に書いていない事物を、本文の内容として足しません。
ツールを使えないときは、応答全体を {"tool":"generate_image","arguments":{"text":"..."}} の JSON 一つにします。
"""

_TOOL = {
    "type": "function",
    "function": {
        "name": "generate_image",
        "description": "説明から画像を1枚作る。text は描く絵の説明を一つ書く。",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "text": {"type": "string", "description": "描く絵の説明。"},
            },
            "required": ["text"],
        },
    },
}


def _with_quote(content: str, quote: Any) -> str:
    """選択した本文を、モデルへ渡す依頼に添える。画面の吹き出しには出さない。"""
    if not isinstance(quote, str) or not quote.strip():
        return content
    body = quote.strip()[:2000]
    joined = f"{content}\n\n（選択した本文）\n{body}"
    if len(joined) <= MAX_CONTENT_CHARS:
        return joined
    room = MAX_CONTENT_CHARS - len(content) - len("（選択した本文）") - 4
    if room < 20:
        return content
    return f"{content}\n\n（選択した本文）\n{body[:room]}"


class ImageError(ValueError):
    """画像の対話へ返す入力エラー。"""


def prepare_dialogue(body: dict[str, Any]) -> list[dict[str, str]]:
    """画像の対話履歴を確かめる。文書のバイト列は受け取らない。"""
    if not isinstance(body, dict):
        raise ImageError("JSON を読めませんでした")
    raw = body.get("messages")
    if not isinstance(raw, list) or not raw:
        raise ImageError("メッセージがありません")
    if len(raw) > MAX_MESSAGES:
        raise ImageError("メッセージが長すぎます")
    messages: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ImageError("メッセージの形が正しくありません")
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            raise ImageError("メッセージの形が正しくありません")
        text = content.strip()
        if not text:
            raise ImageError("メッセージがありません")
        if len(text) > MAX_CONTENT_CHARS:
            raise ImageError("メッセージが長すぎます")
        if role == "user":
            text = _with_quote(text, item.get("quote"))
        messages.append({"role": role, "content": text})
    if messages[-1]["role"] != "user":
        raise ImageError("メッセージの形が正しくありません")
    return messages


def apply_model_choice(message: dict[str, Any]) -> dict[str, str]:
    """モデルが選んだ一手を、画像の説明かチャットの文章にする。利用者の言葉では決めない。"""
    from . import office_copilot

    choice = office_copilot.interpret(message, {"generate_image"})
    if choice.get("kind") != "tool":
        text = str(choice.get("text") or "").strip()
        return {"kind": "message", "text": text or "どんな絵か、教えてください。"}
    arguments = choice.get("arguments") if isinstance(choice.get("arguments"), dict) else {}
    prompt = str(arguments.get("text") or "").strip()
    if not prompt:
        return {"kind": "message", "text": "画像にする内容が足りなかったので、まだ作っていません。"}
    return {"kind": "image", "prompt": prompt[:MAX_PROMPT_CHARS], "text": "画像にしました。"}


async def _model_message(messages: list[dict[str, str]]) -> dict[str, Any]:
    """モデルに、次の文章か generate_image かを選ばせる。"""
    from shared.llm_fallback import post_chat

    model_id = llm.resolve_office_model()
    provider = llm._provider_for(model_id)
    payload = llm._chat_payload(
        provider,
        model_id,
        [{"role": "system", "content": _SYSTEM}, *messages],
        stream=False,
    )
    payload["tools"] = [_TOOL]
    payload["tool_choice"] = "auto"
    res = await post_chat(llm._endpoint(provider), payload, llm.REQUEST_TIMEOUT)
    data = res.json()
    choices = data.get("choices") or [{}]
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    return message if isinstance(message, dict) else {}


async def dialogue_turn(body: dict[str, Any]) -> dict[str, str]:
    """モデルの次の一手を実行する。画像にするかどうかはモデルが決める。"""
    messages = prepare_dialogue(body)
    return apply_model_choice(await _model_message(messages))
