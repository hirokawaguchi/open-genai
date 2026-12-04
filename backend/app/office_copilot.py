"""オフィス画面の短いツール往復。

モデルは次の一文か、次のツールを一つ返す。文書のバイト列は受け取らない。
ツールは開いている文書の上でページが実行する。
"""

from __future__ import annotations

import json
from typing import Any

MAX_MESSAGES = 40
MAX_CONTENT_CHARS = 20000
MAX_CONTEXT_CHARS = 20000

APPS = {
    "office-word": "文書",
    "office-excel": "表計算",
    "office-powerpoint": "スライド",
}


class CopilotError(ValueError):
    """呼び出し側へ返す入力エラー。"""


def _fn(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "properties": properties,
                "required": required,
            },
        },
    }


def _string(description: str) -> dict[str, str]:
    return {"type": "string", "description": description}


def _boolean(description: str) -> dict[str, str]:
    return {"type": "boolean", "description": description}


def _integer(description: str) -> dict[str, str]:
    return {"type": "integer", "description": description}


_DOCX = [
    _fn(
        "docx_get_text",
        "The text of the document as Markdown (headings, tables) or plain text, paged by lines.",
        {
            "format": {"enum": ["markdown", "plain"], "description": "markdown (default) or plain."},
            "offset": _integer("The first line."),
            "limit": _integer("The most lines."),
        },
        [],
    ),
    _fn(
        "docx_find_text",
        "Where a text is in the body paragraphs.",
        {
            "query": _string("The text to find."),
            "match_case": _boolean("Match upper and lower case (default false)."),
            "limit": _integer("The most places."),
        },
        ["query"],
    ),
    _fn(
        "docx_replace_text",
        "Replace every (or the first) place of a text in the body and the tables with another text, as one undo step. The new text has no line breaks.",
        {
            "find": _string("The text to find."),
            "replace": _string("The new text (no line breaks)."),
            "match_case": _boolean("Match upper and lower case (default false)."),
            "all": _boolean("Replace every place (default true); false: the first one."),
        },
        ["find", "replace"],
    ),
    _fn(
        "docx_insert_text",
        "Insert text into a body paragraph. Use this to write into an empty paragraph. No line breaks. at is {paragraph, offset}, both numbers. An empty document is paragraph 0, offset 0.",
        {
            "at": {
                "type": "object",
                "description": "Where the text goes.",
                "properties": {
                    "paragraph": _integer("Body paragraph number, from 0."),
                    "offset": _integer("Characters from the start of that paragraph."),
                },
                "required": ["paragraph", "offset"],
            },
            "text": _string("The text to insert. No line breaks."),
        },
        ["at", "text"],
    ),
    _fn(
        "docx_insert_paragraph",
        "Insert a new paragraph before or after a body paragraph. The text has no line breaks. Use this when the new text is its own paragraph.",
        {
            "paragraph": _integer("The body paragraph (0-based) the new one is next to."),
            "position": {"enum": ["before", "after"], "description": "before or after that paragraph (default after)."},
            "text": _string("The text of the new paragraph (no line breaks)."),
        },
        ["paragraph"],
    ),
    _fn(
        "docx_write_draft",
        "Put the accepted draft into the document. text may contain line breaks, and each line becomes its own paragraph. The page chooses the place from the selection or the caret.",
        {"text": _string("The accepted draft. The question is not included.")},
        ["text"],
    ),
]

_XLSX = [
    _fn(
        "xlsx_list_sheets",
        "The sheets of the workbook in order, hidden ones too: name, state, and used range.",
        {},
        [],
    ),
    _fn(
        "xlsx_get_cells",
        "The cells of a range, row by row: value (calculated), formula, or text (as shown). Paged by rows.",
        {
            "sheet": _string("The sheet's name."),
            "range": _string("A1 range, e.g. B2:D10."),
            "kind": {
                "enum": ["value", "formula", "text", "format"],
                "description": "value (default), formula, text (as shown) or format.",
            },
            "offset": _integer("The first row of the page (0-based, from the range's first row)."),
            "limit": _integer("The most rows."),
        },
        ["sheet", "range"],
    ),
    _fn(
        "xlsx_set_cells",
        "Put values in a range: rows of numbers, strings, true/false or null (clears the cell). A string starting with = is a formula. A single value fills the whole range.",
        {
            "sheet": _string("The sheet's name."),
            "range": _string("A1 range; its first cell is where the values start."),
            "values": {
                "description": "A value, or rows of values.",
            },
        },
        ["sheet", "range", "values"],
    ),
]

_PPTX = [
    _fn(
        "pptx_list_slides",
        "The slides: number, id, title (the first text), and shapes.",
        {},
        [],
    ),
    _fn(
        "pptx_get_slide",
        "The shapes of a slide: id, kind, position and size, and text.",
        {"slide": _integer("The slide's number, from 1.")},
        ["slide"],
    ),
    _fn(
        "pptx_set_shape_text",
        "Replace the text of a shape. Lines are paragraphs.",
        {
            "slide": _integer("The slide's number, from 1."),
            "shape": _integer("The shape's shape_id."),
            "text": _string("The new text."),
        },
        ["slide", "shape", "text"],
    ),
]

_BY_APP = {
    "office-word": _DOCX,
    "office-excel": _XLSX,
    "office-powerpoint": _PPTX,
}


def tools_for(app: str) -> list[dict[str, Any]]:
    try:
        return _BY_APP[app]
    except KeyError as err:
        raise CopilotError("アプリの指定が正しくありません") from err


def tool_names(app: str) -> set[str]:
    return {item["function"]["name"] for item in tools_for(app)}


_APPROVAL = "この内容を文書に入れますか。"


def _system(app: str) -> str:
    label = APPS[app]
    return (
        f"あなたは開いている{label}の担当です。"
        "文書を変えるのは、チャットで案を見せたあと、利用者がその案を文書に入れると認めたときだけです。"
        "認めていないうちは、編集のツールを呼びません。案の本文をチャットに書き、最後に"
        f"「{_APPROVAL}」と尋ねます。"
        "利用者がその案を入れる意思だと判断したときだけ、編集のツールを呼びます。"
        "text や replace には、見せた案の本文だけを入れます。尋ねた文は入れません。"
        "特定の言葉では決めません。会話から判断します。"
        "質問や、案の直しには、文書を変えずに答えます。直しを頼まれたら、直した案を見せて、再び尋ねます。"
        "選択範囲が付いているときは、その範囲を案で置き換えます。範囲がなく、ある文を直す依頼なら、文書全体は変えず、選択がないと伝えます。"
        "カーソルだけが付いているときは、認めた案をその位置に入れます。"
        "文書を読むのは docx_get_text、検索は docx_find_text です。読むだけでは文書は変わりません。"
        "認めた案を入れるツールは docx_write_draft です。text に案の本文を入れます。改行で段落が分かれます。"
        "表計算は xlsx_set_cells、スライドの文字は pptx_set_shape_text です。"
        "質問にはツールを使わず短く答えます。document_id は渡しません。"
        "ツールを使えないときは、応答全体を {\"tool\":\"名前\",\"arguments\":{}} の JSON 一つにします。"
    )


def prepare(body: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """アプリと履歴を確かめる。バイト列は受け取らない。"""
    if not isinstance(body, dict):
        raise CopilotError("JSON を読めませんでした")
    app = body.get("app")
    if app not in APPS:
        raise CopilotError("アプリの指定が正しくありません")
    raw = body.get("messages")
    if not isinstance(raw, list) or not raw:
        raise CopilotError("メッセージがありません")
    if len(raw) > MAX_MESSAGES:
        raise CopilotError("メッセージが長すぎます")
    names = tool_names(app)
    messages: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise CopilotError("メッセージの形が正しくありません")
        role = item.get("role")
        if role not in ("user", "assistant", "tool"):
            raise CopilotError("メッセージの形が正しくありません")
        content = item.get("content", "")
        if not isinstance(content, str):
            raise CopilotError("メッセージの形が正しくありません")
        if len(content) > MAX_CONTENT_CHARS:
            raise CopilotError("メッセージが長すぎます")
        name = item.get("name") or ""
        if name and not isinstance(name, str):
            raise CopilotError("メッセージの形が正しくありません")
        if role == "tool" and name not in names:
            raise CopilotError("使えないツールの結果です")
        message: dict[str, Any] = {"role": role, "content": content, "name": name}
        if role == "user" and "selection" in item:
            selection = _selection(item.get("selection"))
            if selection:
                message["selection"] = selection
        messages.append(message)
    return app, messages


def read_context(body: dict[str, Any]) -> str:
    """ナレッジと Web 検索の抜粋。文書のバイト列は受け取らない。"""
    raw = body.get("context") or ""
    if not isinstance(raw, str):
        raise CopilotError("参照の形が正しくありません")
    if len(raw) > MAX_CONTEXT_CHARS:
        raise CopilotError("参照が長すぎます")
    return raw.strip()


def to_model_messages(app: str, messages: list[dict[str, Any]], context: str = "") -> list[dict[str, Any]]:
    """モデルへ渡す履歴。ツール結果は本文として渡す。ファイルは含めない。"""
    system = _system(app)
    if context:
        system += "\n参照はこの抜粋だけです。抜粋に無い事実は、参照の内容として書かないでください。\n" + context
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for item in messages:
        if item["role"] == "tool":
            out.append(
                {
                    "role": "user",
                    "content": f"ツール「{item['name']}」の結果:\n{item['content']}",
                }
            )
        elif item["role"] == "user":
            out.append({"role": "user", "content": item["content"] + _selection_note(item.get("selection"))})
        else:
            out.append({"role": item["role"], "content": item["content"]})
    return out


def _strip_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _arguments(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return None
        if isinstance(parsed, dict):
            return parsed
    return None


def _json_tool(content: str) -> tuple[str, dict[str, Any]] | None:
    text = _strip_fence(content)
    if not text.startswith("{"):
        return None
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or not set(obj).issubset({"tool", "name", "arguments", "args"}):
        return None
    name = obj.get("tool") or obj.get("name")
    if not isinstance(name, str) or not name:
        return None
    arguments = _arguments(obj.get("arguments", obj.get("args")))
    if arguments is None:
        return None
    return name, arguments


def interpret(message: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
    """モデルの一文を、次のツールかチャットの返答にする。"""
    tool_calls = message.get("tool_calls") or []
    if isinstance(tool_calls, list) and tool_calls:
        function = tool_calls[0].get("function") if isinstance(tool_calls[0], dict) else None
        function = function if isinstance(function, dict) else {}
        name = function.get("name")
        arguments = _arguments(function.get("arguments"))
        if isinstance(name, str) and name and arguments is not None:
            if name not in allowed:
                return {"kind": "message", "text": "その操作は、この画面ではまだできません。"}
            return {"kind": "tool", "name": name, "arguments": arguments}
    content = message.get("content") or ""
    if not isinstance(content, str):
        content = ""
    parsed = _json_tool(content)
    if parsed:
        name, arguments = parsed
        if name not in allowed:
            return {"kind": "message", "text": "その操作は、この画面ではまだできません。"}
        return {"kind": "tool", "name": name, "arguments": arguments}
    text = content.strip()
    return {"kind": "message", "text": text or "応答を受け取れませんでした。もう一度送ってください。"}


def _one_paragraph(text: str) -> str:
    body = text.strip()
    if body.startswith("「") and body.endswith("」") and len(body) > 2:
        body = body[1:-1].strip()
    return "".join(body.splitlines()).strip()


_EDIT_TOOLS = frozenset(
    {
        "docx_replace_text",
        "docx_insert_text",
        "docx_insert_paragraph",
        "docx_write_draft",
        "xlsx_set_cells",
        "pptx_set_shape_text",
    }
)

_ERROR_JA = {
    "unsupported_operation": "この操作は、開いているエディターではまだ使えません。ページを再読み込みしてから、もう一度送ってください。",
    "not_ready": "エディターの準備ができていません。文書が開いてからもう一度送ってください。",
    "invalid_argument": "指示の形が合わなかったので、文書は変えていません。",
    "out_of_range": "指定した位置が文書の範囲外だったので、文書は変えていません。",
    "edit_rejected": "文書側がその編集を拒んだので、変えていません。",
}


def _nonneg(value: Any, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default
    return value if value >= 0 else default


def finish_after_tool(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    """編集の結果が出たあとは、モデルへ戻して同じ操作を繰り返さない。"""
    if not messages or messages[-1]["role"] != "tool":
        return None
    last = messages[-1]
    try:
        body = json.loads(last["content"])
    except json.JSONDecodeError:
        body = None
    if isinstance(body, dict) and isinstance(body.get("error"), dict):
        code = str(body["error"].get("code") or "")
        return {"kind": "message", "text": _ERROR_JA.get(code, "文書は変えていません。")}
    if last.get("name") in _EDIT_TOOLS:
        return {"kind": "message", "text": "書きました。"}
    return None


def normalize_tool(result: dict[str, Any]) -> dict[str, Any]:
    """挿入の引数を、空の文書の先頭へ入る形に揃える。"""
    if result.get("kind") != "tool" or result.get("name") != "docx_insert_text":
        return result
    arguments = result.get("arguments") if isinstance(result.get("arguments"), dict) else {}
    text = _one_paragraph(str(arguments.get("text") or ""))
    if not text:
        return {"kind": "message", "text": "入れる文が空だったので、文書は変えていません。"}
    at = arguments.get("at") if isinstance(arguments.get("at"), dict) else {}
    return {
        "kind": "tool",
        "name": "docx_insert_text",
        "arguments": {
            "at": {
                "paragraph": _nonneg(at.get("paragraph"), 0),
                "offset": _nonneg(at.get("offset"), 0),
            },
            "text": text,
        },
    }


def _position(value: Any) -> dict[str, int] | None:
    if not isinstance(value, dict):
        return None
    paragraph = value.get("paragraph")
    offset = value.get("offset")
    if isinstance(paragraph, bool) or not isinstance(paragraph, int) or paragraph < 0:
        return None
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        return None
    return {"paragraph": paragraph, "offset": offset}


def _selection(value: Any) -> dict[str, Any] | None:
    """ページが送った選択範囲。文書のバイト列は含まない。"""
    if not isinstance(value, dict) or value.get("selected") is not True:
        return None
    text = value.get("text") or ""
    if not isinstance(text, str):
        return None
    start = _position(value.get("start"))
    end = _position(value.get("end"))
    collapsed = bool(value.get("collapsed"))
    if start and end and start == end:
        collapsed = True
    found: dict[str, Any] = {"selected": True, "collapsed": collapsed, "text": text[:4000]}
    if start:
        found["start"] = start
    if end:
        found["end"] = end
    if value.get("place") == "outside":
        found["place"] = "outside"
    return found


def _selection_note(selection: Any) -> str:
    if not isinstance(selection, dict):
        return "\n\n（文書の選択範囲もカーソルの位置も渡されていません。）"
    if selection.get("place") == "outside":
        return "\n\n（選択は本文の段落ではありません。）"
    start = selection.get("start") if isinstance(selection.get("start"), dict) else None
    end = selection.get("end") if isinstance(selection.get("end"), dict) else None
    if selection.get("collapsed") and start:
        return (
            f"\n\n（選択範囲はありません。カーソルは段落 {start['paragraph']} の"
            f" {start['offset']} 文字目です。）"
        )
    if start and end and not selection.get("collapsed"):
        shown = str(selection.get("text") or "")
        return (
            f"\n\n（選択範囲: 「{shown}」 段落 {start['paragraph']} の {start['offset']} 文字目から、"
            f"段落 {end['paragraph']} の {end['offset']} 文字目まで。）"
        )
    return "\n\n（文書の選択範囲もカーソルの位置も渡されていません。）"


def _is_tool_json(content: str) -> bool:
    text = content.strip()
    return text.startswith("{") and '"tool"' in text


def _draft_is_waiting(messages: list[dict[str, Any]]) -> bool:
    """直前のチャットが、文書に入れる案を見せて尋ねている。"""
    seen_user = False
    for item in reversed(messages):
        if item["role"] == "user":
            if not seen_user:
                seen_user = True
                continue
            return False
        if not seen_user or item["role"] != "assistant":
            continue
        content = str(item.get("content") or "").strip()
        if content and not _is_tool_json(content):
            return _APPROVAL in content
    return False


def _draft_from_tool(result: dict[str, Any]) -> str:
    arguments = result.get("arguments") if isinstance(result.get("arguments"), dict) else {}
    if result.get("name") == "xlsx_set_cells":
        return json.dumps(arguments.get("values"), ensure_ascii=False)
    text = arguments.get("text")
    if not isinstance(text, str) or not text.strip():
        text = arguments.get("replace")
    if not isinstance(text, str):
        return ""
    body = text.strip()
    if body.endswith(_APPROVAL):
        body = body[: -len(_APPROVAL)].strip()
    return body


def _selection_for_write(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    """入れる位置。この送信に無ければ、案を頼んだときの位置を使う。"""
    found = None
    seen_user = False
    for item in reversed(messages):
        if item["role"] != "user":
            continue
        selection = item.get("selection") if isinstance(item.get("selection"), dict) else None
        if not seen_user:
            seen_user = True
            found = selection
            if selection and (selection.get("start") or selection.get("place") == "outside"):
                return selection
            continue
        if selection and (selection.get("start") or selection.get("place") == "outside"):
            return selection
    return found


def _has_range(selection: dict[str, Any] | None) -> bool:
    if not selection or selection.get("collapsed") or selection.get("place") == "outside":
        return False
    start = selection.get("start")
    end = selection.get("end")
    return isinstance(start, dict) and isinstance(end, dict) and start != end


def hold_for_approval(messages: list[dict[str, Any]], result: dict[str, Any]) -> dict[str, Any]:
    """案を見せる前の編集は、文書に入れずにチャットへ戻す。"""
    if result.get("kind") != "tool" or result.get("name") not in _EDIT_TOOLS:
        return result
    if result.get("name") == "docx_replace_text" and not _has_range(_selection_for_write(messages)):
        return {
            "kind": "message",
            "text": "選択がありません。直す箇所を文書の中で選んでから、もう一度送ってください。",
        }
    if _draft_is_waiting(messages):
        return result
    text = _draft_from_tool(result)
    if not text:
        return {"kind": "message", "text": "入れる文が空だったので、文書は変えていません。"}
    return {"kind": "message", "text": f"{text}\n\n{_APPROVAL}"}


def aim_word(messages: list[dict[str, Any]], result: dict[str, Any]) -> dict[str, Any]:
    """認めた案は、選択範囲かカーソルへ入れる。範囲のない置換はしない。"""
    if result.get("kind") != "tool":
        return result
    name = result.get("name")
    if name not in ("docx_replace_text", "docx_insert_text", "docx_insert_paragraph", "docx_write_draft"):
        return result
    selection = _selection_for_write(messages)
    text = _draft_from_tool(result)
    if not text:
        return {"kind": "message", "text": "入れる文が空だったので、文書は変えていません。"}
    if selection and selection.get("place") == "outside":
        return {
            "kind": "message",
            "text": "その場所は本文の段落ではないので、文書は変えていません。本文の段落を選んでください。",
        }
    if name == "docx_replace_text" and not _has_range(selection):
        return {
            "kind": "message",
            "text": "選択がありません。直す箇所を文書の中で選んでから、もう一度送ってください。",
        }
    if _has_range(selection):
        return {
            "kind": "tool",
            "name": "docx_write_draft",
            "arguments": {
                "text": text,
                "range": {"from": selection["start"], "to": selection["end"]},
            },
        }
    start = selection.get("start") if isinstance(selection, dict) else None
    if isinstance(start, dict):
        return {"kind": "tool", "name": "docx_write_draft", "arguments": {"text": text, "at": start}}
    return {
        "kind": "message",
        "text": "入れる位置が分かりません。文書の中で場所をクリックしてから、もう一度送ってください。",
    }


async def step(body: dict[str, Any]) -> dict[str, Any]:
    """モデルに次の一手を聞く。文書は見ない。"""
    app, messages = prepare(body)
    context = read_context(body)
    done = finish_after_tool(messages)
    if done is not None:
        return done
    from . import llm
    from shared.llm_fallback import post_chat

    model_id = llm.resolve_office_model()
    provider = llm._provider_for(model_id)
    payload = llm._chat_payload(
        provider,
        model_id,
        to_model_messages(app, messages, context),
        stream=False,
    )
    payload["tools"] = tools_for(app)
    payload["tool_choice"] = "auto"
    res = await post_chat(llm._endpoint(provider), payload, llm.REQUEST_TIMEOUT)
    data = res.json()
    choices = data.get("choices") or [{}]
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(message, dict):
        message = {}
    result = interpret(message, tool_names(app))
    result = hold_for_approval(messages, result)
    if app == "office-word":
        result = aim_word(messages, result)
    return normalize_tool(result)
