"""オフィス画面の短いツール往復。

モデルは次の一文か、次のツールを一つ返す。文書のバイト列は受け取らない。
ツールは開いている文書の上でページが実行する。
"""

from __future__ import annotations

import json
import math
import re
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
    _fn("docx_list_tables", "List the tables in the document body in order, from 0.", {}, []),
    _fn(
        "docx_get_table",
        "Read a body table. Omit table to use the table at the caret.",
        {"table": _integer("Body table index, from 0.")},
        [],
    ),
    _fn(
        "docx_set_table_cell",
        "Propose replacing one existing cell in a body table. The app displays and applies the proposal on confirmation.",
        {
            "table": _integer("Body table index, from 0. Omit for the table at the caret."),
            "row": _integer("Row index, from 0, including the header. Omit with column to use the selected cell."),
            "column": _integer("Index among the cells in that row, from 0. Omit with row to use the selected cell."),
            "text": _string("New text on one line. An empty string clears the cell."),
        },
        ["text"],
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
            "sheet": _string("The sheet's name. Omit for the active sheet."),
            "range": _string("A1 range, e.g. B2:D10. Omit for the visible selection."),
            "kind": {
                "enum": ["value", "formula", "text", "format"],
                "description": "value (default), formula, text (as shown) or format.",
            },
            "offset": _integer("The first row of the page (0-based, from the range's first row)."),
            "limit": _integer("The most rows."),
        },
        [],
    ),
    _fn(
        "xlsx_set_cells",
        "Propose changing cells. The app shows and applies the proposed values on confirmation.",
        {
            "sheet": _string("The sheet's name. Omit for the active sheet."),
            "range": _string("A1 address or range. Omit for the visible selection. A grid can start at an explicit single address."),
            "values": {
                "description": "A single number, string, boolean or null (clear), or a rectangular array of rows of those values. Strings starting with = are formulas. A single value fills the target.",
            },
        },
        ["values"],
    ),
]

_SLIDE_TABLE_CELLS = {
    "type": "array",
    "items": {"type": "array", "items": {"type": ["string", "null"]}},
    "description": "A rectangular grid, row by row. Keep **bold** markers. Null skips a cell in an update.",
}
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
        "pptx_get_table",
        "Read the cells of a slide table. For a selected table the app supplies its slide and shape.",
        {"slide": _integer("Slide number, from 1."), "shape": _integer("Table shape_id.")},
        [],
    ),
    _fn(
        "pptx_insert_table",
        "Insert a native editable table from the approved grid. The first row is a header. Defaults to the active slide, centered.",
        {
            "slide": _integer("Slide number, from 1. Omit for the active slide."),
            "cells": _SLIDE_TABLE_CELLS,
            "size": {"type": "number", "description": "Optional cell text size, in points."},
            "frame": {
                "type": "object",
                "description": "Optional x, y, width and height in points.",
                "properties": {key: {"type": "number"} for key in ("x", "y", "width", "height")},
            },
        },
        ["cells"],
    ),
    _fn(
        "pptx_set_table_cells",
        "Replace cells of an existing table without resizing it. Start at the given row and column (0-based). For one cell pass a 1 by 1 grid. Null leaves a cell unchanged.",
        {
            "slide": _integer("Slide number, from 1."),
            "shape": _integer("Table shape_id."),
            "row": _integer("Start row, from 0, including the header."),
            "column": _integer("Start column, from 0."),
            "cells": _SLIDE_TABLE_CELLS,
        },
        ["row", "column", "cells"],
    ),
    _fn(
        "pptx_set_shape_text",
        "Replace the text of a shape that already has text. Lines are paragraphs. Use the selected shape_id, or one from pptx_get_slide.",
        {
            "slide": _integer("The slide's number, from 1."),
            "shape": _integer("The shape's shape_id."),
            "text": _string("The new text."),
        },
        ["slide", "shape", "text"],
    ),
    _fn(
        "pptx_insert_shape",
        "Add a text box or a shape to a slide. kind is text_box, rect, roundRect, ellipse, triangle, rightArrow, star5, or line. frame is points. text is optional and goes inside.",
        {
            "slide": _integer("The slide's number, from 1."),
            "kind": _string("text_box, a preset shape's name, or line."),
            "frame": {
                "type": "object",
                "description": "x, y, width, and height in points.",
                "properties": {
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                    "width": {"type": "number"},
                    "height": {"type": "number"},
                },
            },
            "text": _string("The text inside. Line breaks start paragraphs."),
        },
        ["slide", "kind"],
    ),
    _fn(
        "pptx_set_run_format",
        "Change the character format of a shape's text. size is points, from 1 to 409.5 in steps of 0.5. Omit range to change all of the text. What is not given is not changed.",
        {
            "slide": _integer("The slide's number, from 1."),
            "shape": _integer("The shape's shape_id."),
            "size": {"type": "number", "description": "Font size in points, 1 to 409.5, steps of 0.5."},
            "bold": {"type": "boolean", "description": "Bold."},
            "italic": {"type": "boolean", "description": "Italic."},
            "underline": {"type": "boolean", "description": "Underline."},
            "color": _string("A colour #RRGGBB."),
            "font": _string("A typeface name."),
        },
        ["slide", "shape"],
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
_CELL_APPROVAL = "この変更を反映しますか。"
_APPROVAL_RE = re.compile(r"この内容を文書(?:[（(][^）)\n]{0,20}[）)])?に入れますか[。?？]?")
_CALL_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*(\{.*\})\s*\)\s*$", re.DOTALL)


def _system(app: str) -> str:
    label = APPS[app]
    cell_tools = {
        "office-word": (
            "既存の表は docx_get_table で読みます。カーソルのない別の表は docx_list_tables で確認します。"
            "既存セルの変更案は本文を置換せず docx_set_table_cell を使います。選択した1セルなら table・row・column を省き、"
            "その表の行・列を指定されたら row と column を0始まりで渡します。見出しも1行と数え、結合セルは左から1個と数えます。"
        ),
        "office-excel": (
            "選択範囲の読み取り・変更は sheet・range を省いて xlsx_get_cells・xlsx_set_cells を使います。"
            "シート名やセル番地の明示があれば、その引数を渡します。選択範囲を変えたいだけなら範囲を推測しません。"
            "表を新しく作るときは、挿入を始めるセルの番地を range に渡し、values は行の配列にします。"
            "配列を文字列にせず、数値と文字列は区別し、消去は null にします。"
        ),
    }.get(app, "")
    if cell_tools:
        cell_tools += (
            "セルの変更案は例外として、確認の文章を自分で書く前にセル変更ツールを呼び出します。"
            "その呼び出しではまだ書き込まず、アプリが変更先と値を表示し、利用者の確認後に同じ内容だけを実行します。"
        )
    slide_tables = (
        "スライドに表を置く案は、見出し・区切り・データ行を含むマークダウン表を一つ見せ、承認後に pptx_insert_table を使います。"
        "見出しとデータの各行は | で始めて | で閉じます。表示中のスライドに入れるときは slide を省きます。"
        "スライドに表を置くときは、表だけを一度に挿入します。タイトルなど別の図形が必要なら、次の操作に分けます。"
        "既存の表は pptx_get_table で読み、セルの修正は対象の表・セル位置・新しい値を案に見せてから pptx_set_table_cells を使います。表のセルを直すときに新しい表は作りません。"
    ) if app == "office-powerpoint" else ""
    return (
        f"あなたは開いている{label}の担当です。"
        "文書を変えるのは、チャットで案を見せたあと、利用者がその案を文書に入れると認めたときだけです。"
        "認めていないうちは、編集のツールを呼びません。案の本文をチャットに書き、最後に"
        f"「{_APPROVAL}」と尋ねます。"
        "利用者がその案を入れる意思だと判断したときだけ、編集のツールを呼びます。"
        "text や replace には、見せた案の本文だけを入れます。尋ねた文は入れません。"
        "「はい」は、見せた案を文書に入れる意思です。「いいえ」は、入れない意思なので、文書は変えません。"
        "それ以外は、特定の言葉では決めません。会話から判断します。"
        "質問や、案の直しには、文書を変えずに答えます。直しを頼まれたら、直した案を見せて、再び尋ねます。"
        "選択範囲が付いているときは、その範囲を案で置き換えます。範囲がなく、ある文を直す依頼なら、文書全体は変えず、選択がないと伝えます。"
        "カーソルだけが付いているときは、認めた案をその位置に入れます。"
        "文書を読むのは docx_get_text、検索は docx_find_text です。読むだけでは文書は変わりません。"
        "認めた案を入れるツールは docx_write_draft です。text に案の本文を入れます。改行で段落が分かれます。"
        "案の中のマークダウンの表は、文書の表になります。表は | で区切った行と、その次の |---| の行のまま案に書きます。"
        "案の **太字** と __太字__ は、文書でもスライドでも太字になります。印そのものは入れません。"
        f"{slide_tables}"
        f"{cell_tools}"
        "スライドに新しいテキストボックスや図形を置くのは pptx_insert_shape です。kind は text_box、rect、ellipse、line などです。text に入れる文字を書けます。"
        "すでにある図形の文字を変えるのは pptx_set_shape_text です。選択中の図形があればその shape_id を使い、無ければ pptx_get_slide で調べます。"
        "文字を持てない図形や、図形が無いときは、pptx_set_shape_text を呼ばず text_box を新しく置きます。"
        "文字の大きさは pptx_set_run_format の size です。単位はポイントで、1 から 409.5 まで 0.5 刻みです。大きくして、とだけ言われたら 48 や 72 のように具体的な大きさを選び、必ず size に入れます。案に書いたポイント数を、ツールの引数から省きません。新しく図形を置くときも size を一緒に渡します。選択中の図形があればその shape_id を使います。"
        "セルの変更案以外で尋ねる文は「この内容を文書に入れますか。」のままにします。括弧で言い換えません。"
        "認めたあとはツールを呼び、関数の名前を文章には書きません。"
        "開いているファイルの内容を聞かれたら、必要に応じて読み取りツールで確認します。一般的な質問にはツールを使わず短く答えます。document_id は渡しません。"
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


def _call_tool(content: str) -> tuple[str, dict[str, Any]] | None:
    """文章全体が関数呼び出し一つなら、それをツールにする。"""
    match = _CALL_RE.match(_strip_fence(content).strip())
    if not match:
        return None
    arguments = _arguments(match.group(2))
    if arguments is None:
        return None
    return match.group(1), arguments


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
    parsed = _json_tool(content) or _call_tool(content)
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
        "docx_set_table_cell",
        "xlsx_set_cells",
        "pptx_set_shape_text",
        "pptx_insert_shape",
        "pptx_set_run_format",
        "pptx_insert_table",
        "pptx_set_table_cells",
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


def _slide_shapes(value: dict[str, Any]) -> list[dict[str, Any]]:
    raw = value.get("shapes")
    if not isinstance(raw, list):
        return []
    shapes: list[dict[str, Any]] = []
    for item in raw[:8]:
        if not isinstance(item, dict):
            continue
        shape_id = item.get("shape_id")
        if isinstance(shape_id, bool) or not isinstance(shape_id, int) or shape_id < 0:
            continue
        kind = item.get("kind") if isinstance(item.get("kind"), str) else "other"
        text = item.get("text") if isinstance(item.get("text"), str) else ""
        shapes.append({"shape_id": shape_id, "kind": kind[:40], "text": text[:500]})
    return shapes


def _selection(value: Any) -> dict[str, Any] | None:
    """ページが送った選択範囲。文書のバイト列は含まない。"""
    if not isinstance(value, dict):
        return None
    slide = value.get("slide")
    if isinstance(slide, int) and not isinstance(slide, bool) and slide >= 1 and isinstance(value.get("shapes"), list):
        shapes = _slide_shapes(value)
        return {"selected": bool(shapes), "shapes": shapes, "slide": slide}
    if value.get("selected") is not True:
        return None
    sheet, address = value.get("sheet"), value.get("range")
    if isinstance(sheet, str) and 0 < len(sheet) <= 255 and isinstance(address, str) and _sheet_bounds(address):
        return {"selected": True, "sheet": sheet, "range": address, "multiple": value.get("multiple") is True}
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
        table = value.get("word_table")
        if isinstance(table, dict) and _nonneg(table.get("table"), -1) >= 0:
            found["word_table"] = {"table": table["table"]}
            if all(_nonneg(table.get(key), -1) >= 0 for key in ("row", "column")):
                found["word_table"].update(row=table["row"], column=table["column"])
    return found


def _selection_note(selection: Any) -> str:
    if isinstance(selection, dict) and isinstance(selection.get("shapes"), list):
        where = f"スライド {selection['slide']} の" if selection.get("slide") else ""
        if not selection["shapes"]:
            return f"\n\n（表示中のスライド: {selection['slide']}。選択中の図形はありません。）"
        bits = []
        for shape in selection["shapes"]:
            shown = shape["text"] or "文字なし"
            bits.append(f"shape_id {shape['shape_id']}（{shape['kind']}、「{shown}」）")
        return "\n\n（選択中の図形: " + where + "、".join(bits) + "。編集や表の読み取りにはこの shape_id を使う。）"
    if not isinstance(selection, dict):
        return "\n\n（文書の選択範囲もカーソルの位置も渡されていません。）"
    if "sheet" in selection:
        sheet = _quoted(selection["sheet"])
        if selection["multiple"]:
            return f"\n\n（表示中のシート: {sheet}。離れた複数の範囲が選択されています。）"
        return f"\n\n（表計算の選択: シート {sheet} の {selection['range']}。）"
    if "word_table" in selection:
        table = selection["word_table"]
        where = f"本文の {table['table'] + 1} 番目の表（table={table['table']}）"
        if "row" in table:
            where += f"、{table['row'] + 1} 行目・左から {table['column'] + 1} 個目のセル"
        return f"\n\n（Word の選択: {where}。）"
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
    return bool(_approved_text(messages))


_TABLE_RULE = re.compile(r"^\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?$")


def _unwrap_cell(text: str) -> str:
    body = text.strip().strip("`").strip()
    marked = re.fullmatch(r"\*\*(.+)\*\*", body) or re.fullmatch(r"__(.+)__", body)
    return marked.group(1).strip() if marked else body


def _number_or_text(text: str) -> Any:
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d+\.\d+", text):
        return float(text)
    return text


def _json_list(text: str) -> list[Any] | None:
    if not text.startswith("["):
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, list) else None


def _rectangular(rows: list[list[Any]]) -> list[list[Any]] | None:
    if not rows:
        return None
    width = max((len(row) for row in rows), default=0)
    if width == 0:
        return None
    return [row + [""] * (width - len(row)) for row in rows]


def _markdown_table(text: str) -> list[list[Any]] | None:
    rows: list[list[Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or stripped.count("|") < 2 or _TABLE_RULE.match(stripped):
            continue
        cells = [_number_or_text(_unwrap_cell(cell)) for cell in stripped.strip("|").split("|")]
        if any(str(cell).strip() for cell in cells):
            rows.append(cells)
    return _rectangular(rows)


def _approved_text(messages: list[dict[str, Any]]) -> str:
    """入れると尋ねた、直前の案。"""
    seen_user = False
    for item in reversed(messages):
        if item["role"] == "user":
            if not seen_user:
                seen_user = True
                continue
            return ""
        if not seen_user or item["role"] != "assistant":
            continue
        content = str(item.get("content") or "").strip()
        if content and not _is_tool_json(content):
            return content if not content.endswith(_CELL_APPROVAL) and _APPROVAL_RE.search(content) else ""
    return ""


def _col_letters(index: int) -> str:
    number = index + 1
    letters = ""
    while number:
        number, remainder = divmod(number - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def _start_cell(range_text: str) -> tuple[int, int]:
    head = (range_text or "A1").split(":")[0].strip()
    match = re.fullmatch(r"([A-Za-z]+)(\d+)", head)
    if not match:
        return 0, 0
    column = 0
    for char in match.group(1).upper():
        column = column * 26 + (ord(char) - 64)
    return column - 1, int(match.group(2)) - 1


def _range_for(start: tuple[int, int], rows: int, columns: int) -> str:
    column, row = start
    begin = f"{_col_letters(column)}{row + 1}"
    if rows == 1 and columns == 1:
        return begin
    return f"{begin}:{_col_letters(column + columns - 1)}{row + rows}"


_TEXT_KINDS = frozenset({"text_box", "shape"})


def _slide_selection(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    """今のスライドと選択。選択が外れた場合は、同じスライドの直前の選択だけ使う。"""
    found = None
    seen_user = False
    for item in reversed(messages):
        if item["role"] != "user":
            continue
        selection = item.get("selection") if isinstance(item.get("selection"), dict) else None
        shapes = selection.get("shapes") if isinstance(selection, dict) else None
        if not seen_user:
            seen_user = True
            found = selection if isinstance(shapes, list) else None
            if found and shapes:
                return found
            continue
        if isinstance(shapes, list):
            if found and selection.get("slide") != found.get("slide"):
                return found
            return selection if shapes else found
    return found


def _slide_markdown_tables(text: str) -> list[list[list[str]]]:
    """Keep cell text, including leading zeroes, empty rows and bold marks."""
    def row(line: str) -> list[str] | None:
        body = line.strip()
        if not body.startswith("|") or not body.endswith("|"):
            return None
        return [cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", body[1:-1])]

    lines = text.splitlines()
    tables = []
    i = 0
    while i + 1 < len(lines):
        header, rule = row(lines[i]), row(lines[i + 1])
        if header is None or rule is None or len(header) != len(rule) or not all(re.fullmatch(r":?-{3,}:?", cell) for cell in rule):
            i += 1
            continue
        grid = [header]
        i += 2
        while i < len(lines) and (values := row(lines[i])) is not None and len(values) <= len(header):
            grid.append(values + [""] * (len(header) - len(values)))
            i += 1
        tables.append(grid)
    return tables


def _slide_table_grid(value: Any) -> list[list[str | None]] | None:
    if not isinstance(value, list) or not value or any(not isinstance(row, list) or not row for row in value):
        return None
    # Permit the numbers models sometimes send, while keeping textual cell values as written.
    if any(cell is not None and type(cell) not in (str, int, float) for row in value for cell in row):
        return None
    width = max(map(len, value))
    return [[None if cell is None else str(cell) for cell in row] + [None] * (width - len(row)) for row in value]


def _aim_slide_table(
    name: str, arguments: dict[str, Any], selection: dict[str, Any] | None, approved: str
) -> dict[str, Any]:
    current = selection.get("slide", 1) if selection else 1
    slide = arguments.get("slide")
    if type(slide) is not int or slide < 1:
        slide = current
    target: dict[str, Any] = {"slide": slide}
    if name != "pptx_insert_table":
        shapes = selection.get("shapes", []) if selection else []
        tables = [shape for shape in shapes if shape.get("kind") == "table"]
        if len(tables) > 1:
            return {"kind": "message", "text": "対象の表を一つ選んでから、もう一度送ってください。"}
        if tables:
            target.update(slide=current, shape=tables[0]["shape_id"])
        elif type(arguments.get("shape")) is int and arguments["shape"] > 0 and not (shapes and name == "pptx_set_table_cells"):
            target["shape"] = arguments["shape"]
        else:
            return {"kind": "message", "text": "スライドで対象の表を選んでから、もう一度送ってください。"}
    if name == "pptx_get_table":
        return {"kind": "tool", "name": name, "arguments": target}

    grid = _slide_table_grid(arguments.get("cells"))
    if name == "pptx_insert_table":
        shown = _slide_markdown_tables(approved)
        if len(shown) > 1:
            return {"kind": "message", "text": "スライドには表を一つずつ入れます。先に入れる表を指定してください。"}
        if shown:
            grid = shown[0]
        frame = arguments.get("frame")
        if isinstance(frame, dict):
            target["frame"] = {
                key: n for key in ("x", "y", "width", "height") if type(n := frame.get(key)) in (int, float) and math.isfinite(n)
            }
        points = _font_points(arguments.get("size")) if "size" in arguments else _points_in_text(approved)
        if points is not None:
            target["size"] = points
    else:
        row, column = arguments.get("row"), arguments.get("column")
        if type(row) is not int or not 0 <= row < 2**32 or type(column) is not int or not 0 <= column < 2**32:
            return {"kind": "message", "text": "書き換えるセルの行と列を指定してください。"}
        target.update(row=row, column=column)
    if not grid or (name == "pptx_set_table_cells" and all(cell is None for row in grid for cell in row)):
        return {"kind": "message", "text": "表に入れるセルの内容が指定されていません。"}
    if len(grid) > 40 or len(grid[0]) > 20 or len(grid) * len(grid[0]) > 400:
        return {"kind": "message", "text": "表は40行・20列・400セルまでです。表を分けてから入れてください。"}
    return {"kind": "tool", "name": name, "arguments": {**target, "cells": grid}}


_POINT_RE = re.compile(
    r"(?:フォントサイズ|文字サイズ|文字の大きさ)\s*[:：は]?\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:ポイント|pt|ｐｔ)",
    re.IGNORECASE,
)


def _points_in_text(text: str) -> float | None:
    """案に書いてある文字の大きさ。最後に書いた数を使う。"""
    found = None
    for match in _POINT_RE.finditer(text or ""):
        raw = match.group(1) or match.group(2)
        found = _font_points(float(raw))
    return found


def _font_points(value: Any) -> float | None:
    """文字の大きさを、1 から 409.5 までの 0.5 ポイント刻みにする。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    points = min(409.5, max(1.0, float(value)))
    return round(points * 2) / 2


def _number(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


def aim_slide(messages: list[dict[str, Any]], result: dict[str, Any]) -> dict[str, Any]:
    """選んだ図形へ文字を入れ、新しい図形には大きさの初期値を足す。"""
    if result.get("kind") != "tool":
        return result
    name = result.get("name")
    arguments = dict(result.get("arguments") if isinstance(result.get("arguments"), dict) else {})
    selected = _slide_selection(messages)
    if name in ("pptx_get_table", "pptx_insert_table", "pptx_set_table_cells"):
        return _aim_slide_table(name, arguments, selected, _approved_text(messages))
    if name == "pptx_insert_shape" and isinstance(arguments.get("text"), str):
        shown = _approved_text(messages)
        body = arguments["text"]
        only_table = all(line.strip().startswith("|") for line in body.splitlines() if line.strip())
        if only_table and _slide_markdown_tables(shown) and _slide_markdown_tables(body):
            return _aim_slide_table("pptx_insert_table", arguments, selected, shown)
    shapes = selected.get("shapes") if isinstance(selected, dict) else []
    if not isinstance(shapes, list):
        shapes = []
    if name in ("pptx_set_shape_text", "pptx_set_run_format"):
        writable = [shape for shape in shapes if shape.get("kind") in _TEXT_KINDS]
        if shapes and not writable:
            return {
                "kind": "message",
                "text": "選んでいる図形には文字を入れられません。テキストボックスを新しく置けます。",
            }
        if len(writable) == 1:
            arguments["shape"] = writable[0]["shape_id"]
            if isinstance(selected, dict) and selected.get("slide"):
                arguments["slide"] = selected["slide"]
        if name == "pptx_set_run_format":
            if "size" in arguments:
                points = _font_points(arguments.get("size"))
                if points is None:
                    return {"kind": "message", "text": "文字の大きさが指定できなかったので、変えていません。"}
                arguments["size"] = points
            elif _points_in_text(_approved_text(messages)) is not None:
                arguments["size"] = _points_in_text(_approved_text(messages))
            if not any(key in arguments for key in ("size", "bold", "italic", "underline", "color", "font")):
                return {"kind": "message", "text": "文字の見た目が指定されなかったので、変えていません。"}
            return {"kind": "tool", "name": name, "arguments": arguments}
        if len(writable) == 1:
            text = arguments.get("text")
            if not isinstance(text, str) or not text.strip():
                return {"kind": "message", "text": "入れる文が空だったので、スライドは変えていません。"}
            arguments["text"] = text.strip()
            return {"kind": "tool", "name": name, "arguments": arguments}
        return result
    if name != "pptx_insert_shape":
        return result
    kind = arguments.get("kind")
    if not isinstance(kind, str) or not kind.strip():
        kind = "text_box"
    frame = arguments.get("frame") if isinstance(arguments.get("frame"), dict) else {}
    width = _number(frame.get("width"), 800)
    height = _number(frame.get("height"), 100 if kind == "text_box" else 160)
    slide = arguments.get("slide")
    if isinstance(slide, bool) or not isinstance(slide, int) or slide < 1:
        slide = selected.get("slide") if isinstance(selected, dict) and isinstance(selected.get("slide"), int) else 1
    text = arguments.get("text") if isinstance(arguments.get("text"), str) else ""
    placed: dict[str, Any] = {
        "slide": slide,
        "kind": kind.strip(),
        "frame": {
            "x": _number(frame.get("x"), 80),
            "y": _number(frame.get("y"), 200),
            "width": width if width > 0 else 800,
            "height": height if height > 0 else 100,
        },
        "text": text,
    }
    points = _font_points(arguments.get("size")) if "size" in arguments else _points_in_text(_approved_text(messages))
    if points is not None:
        placed["size"] = points
        if placed["frame"]["height"] < points * 1.5:
            placed["frame"]["height"] = round(points * 1.8, 1)
    return {"kind": "tool", "name": "pptx_insert_shape", "arguments": placed}


def _quoted(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _cell_message(text: str) -> dict[str, Any]:
    return {"kind": "message", "text": text}


def _cell_proposal(name: str, arguments: dict[str, Any], preview: str) -> dict[str, Any]:
    text = f"{preview}\n\n{_CELL_APPROVAL}"
    if len(text) > MAX_CONTENT_CHARS:
        return _cell_message("変更内容が確認欄に収まりません。範囲を分けてから、もう一度送ってください。")
    return {"kind": "cell_edit", "name": name, "arguments": arguments, "text": text}


def _word_cell_tool(name: str, args: dict[str, Any], selection: dict[str, Any]) -> dict[str, Any]:
    picked = selection.get("word_table", {})
    table = args.get("table", picked.get("table"))
    if not 0 <= _nonneg(table, -1) <= 0xFFFFFFFF:
        return _cell_message("対象の表が分かりません。Word の表のセルにカーソルを置くか、表の番号を指定してください。")
    if name == "docx_get_table":
        return {"kind": "tool", "name": name, "arguments": {"table": table}}
    if "row" not in args and "column" not in args and table == picked.get("table"):
        row, column = picked.get("row"), picked.get("column")
    else:
        row, column = args.get("row"), args.get("column")
    if not all(0 <= _nonneg(number, -1) <= 0xFFFFFFFF for number in (row, column)):
        return _cell_message("セルを1つ選ぶか、対象の表の行と列を両方指定してください。")
    text = args.get("text")
    if not isinstance(text, str) or "\n" in text or "\r" in text:
        return _cell_message("Word の表のセルには、改行のないテキストを指定してください。")
    value = _quoted(text) if text else "（内容を消去）"
    where = f"Word の {table + 1} 番目の表、{row + 1} 行目・左から {column + 1} 個目のセル"
    return _cell_proposal(name, {"table": table, "row": row, "column": column, "text": text}, f"{where}\n新しい値: {value}")


def _sheet_bounds(address: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    parts = address.split(":", 1)
    if any(not re.fullmatch(r"\$?[A-Za-z]{1,3}\$?[0-9]{1,7}", part.strip()) for part in parts):
        return None
    cells = [_start_cell(part.replace("$", "")) for part in parts]
    if any(not (0 <= column < 16384 and 0 <= row < 1048576) for column, row in cells):
        return None
    a, b = cells[0], cells[-1]
    return (min(a[0], b[0]), min(a[1], b[1])), (max(a[0], b[0]), max(a[1], b[1]))


def _sheet_value(value: Any) -> bool:
    return (
        value is None
        or type(value) in (str, bool)
        or (type(value) is int and abs(value) <= 2**53)
        or (type(value) is float and math.isfinite(value))
    )


def _sheet_cell_tool(
    name: str, args: dict[str, Any], selection: dict[str, Any], messages: list[dict[str, Any]],
) -> dict[str, Any]:
    active = selection.get("sheet")
    sheet = args.get("sheet", active)
    if not isinstance(sheet, str) or not sheet or len(sheet) > 255:
        return _cell_message("対象のシートが分かりません。シートを開くか名前を指定してください。")
    explicit = "range" in args
    if not explicit and (not active or sheet.lower() != active.lower() or selection.get("multiple")):
        return _cell_message("シートで連続した範囲を1つ選ぶか、B2:D4 のように番地を指定してください。")
    address = args.get("range", selection.get("range"))
    bounds = _sheet_bounds(address) if isinstance(address, str) else None
    if not bounds:
        return _cell_message("セルの番地を B2 または B2:D4 のように指定してください。")
    start, end = bounds
    columns, rows = end[0] - start[0] + 1, end[1] - start[1] + 1
    if name == "xlsx_get_cells":
        read_args = {key: args[key] for key in ("kind", "offset", "limit") if key in args}
        limit = max(1, 2000 // columns)
        read_args["limit"] = min(limit, max(1, _nonneg(read_args.get("limit"), limit)))
        return {"kind": "tool", "name": name, "arguments": {
            **read_args, "sheet": sheet, "range": _range_for(start, rows, columns),
        }}
    if "values" not in args:
        return _cell_message("セルに入れる値を指定してください。")
    values = args["values"]
    # Older model replies sometimes quote the array after showing a Markdown draft.
    # Never reinterpret a literal string for a normal cell change.
    if explicit and ":" not in address and isinstance(values, str) and _json_list(values.strip()) is not None:
        values = _markdown_table(_approved_text(messages)) or values
    if isinstance(values, list):
        if not values or not isinstance(values[0], list) or not values[0] or any(
            not isinstance(row, list) or len(row) != len(values[0]) or not all(_sheet_value(value) for value in row)
            for row in values
        ):
            return _cell_message("値は、各行の列数が同じになるように指定してください。")
        dims = (len(values), len(values[0]))
        if explicit and ":" not in address:
            rows, columns = dims
        elif dims != (rows, columns):
            return _cell_message(f"範囲は {rows} 行 × {columns} 列です。値の行数・列数を合わせてください。")
    elif not _sheet_value(values):
        return _cell_message("値は数値、文字列、真偽値、または消去として指定してください。")
    if rows * columns > 100_000 or start[0] + columns > 16384 or start[1] + rows > 1048576:
        return _cell_message("指定範囲が大きすぎるか、シートの外にはみ出しています。範囲を分けて指定してください。")
    target = _range_for(start, rows, columns)
    if isinstance(values, list):
        new_values = "\n".join(f"{start[1] + i + 1} 行目: {_quoted(row)}" for i, row in enumerate(values))
    else:
        value = _quoted(values) if values is not None else "（内容を消去）"
        new_values = f"{'範囲内の全セルに: ' if rows * columns > 1 else '新しい値: '}{value}"
    return _cell_proposal(name, {"sheet": sheet, "range": target, "values": values}, f"シート {_quoted(sheet)} の {target}\n{new_values}")


def route_cell_tool(messages: list[dict[str, Any]], result: dict[str, Any]) -> dict[str, Any] | None:
    """Resolve cell addresses once. Writes go back as previews, never executable tools."""
    name = result.get("name")
    if result.get("kind") != "tool" or name not in ("docx_get_table", "docx_set_table_cell", "xlsx_get_cells", "xlsx_set_cells"):
        return None
    user = next((item for item in reversed(messages) if item["role"] == "user"), {})
    selection = user.get("selection") or {}
    if name.startswith("docx_"):
        return _word_cell_tool(name, result["arguments"], selection)
    return _sheet_cell_tool(name, result["arguments"], selection, messages)


def _draft_from_tool(result: dict[str, Any]) -> str:
    arguments = result.get("arguments") if isinstance(result.get("arguments"), dict) else {}
    if result.get("name") in ("pptx_insert_table", "pptx_set_table_cells"):
        grid = _slide_table_grid(arguments.get("cells"))
        if not grid:
            return ""
        if result.get("name") == "pptx_set_table_cells":
            row, column = arguments.get("row"), arguments.get("column")
            return "\n".join(
                f"{row + r + 1} 行目・{column + c + 1} 列目：{cell or '（空欄）'}"
                for r, line in enumerate(grid) for c, cell in enumerate(line) if cell is not None
            ) if type(row) is int and row >= 0 and type(column) is int and column >= 0 else ""
        def display_row(line: list[str | None]) -> str:
            return "| " + " | ".join((cell or "").replace("|", r"\|").replace("\n", " ") for cell in line) + " |"
        return "\n".join([display_row(grid[0]), display_row(["---"] * len(grid[0])), *(display_row(row) for row in grid[1:])])
    if result.get("name") == "pptx_set_run_format":
        size = arguments.get("size")
        if isinstance(size, (int, float)) and not isinstance(size, bool):
            return f"文字の大きさを {size:g} ポイントにします。"
        return "文字の見た目を変えます。"
    if result.get("name") == "pptx_insert_shape":
        text = arguments.get("text")
        if isinstance(text, str) and text.strip():
            return text.strip()
        kind = arguments.get("kind") if isinstance(arguments.get("kind"), str) else "text_box"
        return f"{kind} を置きます。"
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
    latest_user = next((item["content"].strip() for item in reversed(messages) if item["role"] == "user"), "")
    if latest_user == "いいえ" and _draft_is_waiting(messages):
        return {"kind": "message", "text": "文書への反映を取り消しました。"}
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
    cell_result = route_cell_tool(messages, result)
    if cell_result is not None:
        return cell_result
    result = hold_for_approval(messages, result)
    if app == "office-word":
        result = aim_word(messages, result)
    if app == "office-powerpoint":
        result = aim_slide(messages, result)
    return normalize_tool(result)
