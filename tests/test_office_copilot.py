from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

from conftest import load_service_module


def _mod():
    return load_service_module("backend/app/office_copilot.py")


def test_each_app_sees_only_its_replace_tools() -> None:
    mod = _mod()
    word = mod.tool_names("office-word")
    excel = mod.tool_names("office-excel")
    slides = mod.tool_names("office-powerpoint")
    assert word == {
        "docx_get_text",
        "docx_find_text",
        "docx_list_tables",
        "docx_get_table",
        "docx_set_table_cell",
        "docx_replace_text",
        "docx_insert_text",
        "docx_insert_paragraph",
        "docx_write_draft",
    }
    assert excel == {"xlsx_list_sheets", "xlsx_get_cells", "xlsx_set_cells"}
    assert slides == {
        "pptx_list_slides", "pptx_get_slide", "pptx_set_shape_text", "pptx_insert_shape", "pptx_set_run_format",
        "pptx_get_table", "pptx_insert_table", "pptx_set_table_cells",
    }
    assert word.isdisjoint(excel)
    assert word.isdisjoint(slides)


def test_prepare_rejects_a_bad_request() -> None:
    mod = _mod()
    try:
        mod.prepare({"app": "office-mail", "messages": [{"role": "user", "content": "こんにちは"}]})
    except mod.CopilotError as err:
        assert "アプリ" in str(err)
    else:
        raise AssertionError("unknown app was accepted")

    long = "あ" * (mod.MAX_CONTENT_CHARS + 1)
    try:
        mod.prepare({"app": "office-word", "messages": [{"role": "user", "content": long}]})
    except mod.CopilotError as err:
        assert "長すぎ" in str(err)
    else:
        raise AssertionError("oversized message was accepted")

    messages = [{"role": "user", "content": "a"}] * (mod.MAX_MESSAGES + 1)
    try:
        mod.prepare({"app": "office-word", "messages": messages})
    except mod.CopilotError as err:
        assert "長すぎ" in str(err)
    else:
        raise AssertionError("too many messages were accepted")


def test_prepare_keeps_text_and_drops_anything_else() -> None:
    mod = _mod()
    app, messages = mod.prepare(
        {
            "app": "office-word",
            "bytes": "not-a-file",
            "messages": [
                {"role": "user", "content": "文体をやわらかく"},
                {"role": "tool", "name": "docx_get_text", "content": "本文"},
            ],
        }
    )
    assert app == "office-word"
    assert messages[0] == {"role": "user", "content": "文体をやわらかく", "name": ""}
    assert "bytes" not in messages[0]
    try:
        mod.prepare(
            {
                "app": "office-word",
                "messages": [{"role": "tool", "name": "xlsx_set_cells", "content": "{}"}],
            }
        )
    except mod.CopilotError as err:
        assert "ツール" in str(err)
    else:
        raise AssertionError("a tool from another app was accepted")


def test_model_messages_carry_tool_results_as_text() -> None:
    mod = _mod()
    _, messages = mod.prepare(
        {
            "app": "office-excel",
            "messages": [
                {"role": "user", "content": "合計を直して"},
                {"role": "tool", "name": "xlsx_get_cells", "content": "{\"values\":[[1]]}"},
            ],
        }
    )
    model = mod.to_model_messages("office-excel", messages)
    assert model[0]["role"] == "system"
    assert "docx_write_draft" in model[0]["content"]
    assert "選択範囲もカーソル" in model[1]["content"]
    with_context = mod.to_model_messages("office-excel", messages, "【1】出典: 規定\n本文")
    assert "規定" in with_context[0]["content"]
    try:
        mod.read_context({"context": "あ" * (mod.MAX_CONTEXT_CHARS + 1)})
    except mod.CopilotError as err:
        assert "長すぎ" in str(err)
    else:
        raise AssertionError("oversized context was accepted")
    assert model[2]["role"] == "user"
    assert "xlsx_get_cells" in model[2]["content"]
    assert "bytes" not in json.dumps(model, ensure_ascii=False)


def test_interpret_reads_a_native_tool_call_and_a_json_reply() -> None:
    mod = _mod()
    allowed = mod.tool_names("office-word")
    native = mod.interpret(
        {
            "tool_calls": [
                {"function": {"name": "docx_replace_text", "arguments": "{\"find\":\"です\",\"replace\":\"である\"}"}}
            ]
        },
        allowed,
    )
    assert native == {
        "kind": "tool",
        "name": "docx_replace_text",
        "arguments": {"find": "です", "replace": "である"},
    }
    fenced = mod.interpret(
        {"content": "```json\n{\"tool\":\"docx_get_text\",\"arguments\":{\"format\":\"plain\"}}\n```"},
        allowed,
    )
    assert fenced["kind"] == "tool"
    assert fenced["name"] == "docx_get_text"
    prose = mod.interpret({"content": "見出しを確認しました。{\"tool\":\"docx_get_text\"}"}, allowed)
    assert prose["kind"] == "message"
    asked = [{"role": "user", "content": "適当に挨拶文を書いて", "selection": {"selected": True, "collapsed": True, "text": "", "start": {"paragraph": 0, "offset": 0}, "end": {"paragraph": 0, "offset": 0}}}]
    early = mod.hold_for_approval(
        asked,
        {"kind": "tool", "name": "docx_insert_text", "arguments": {"text": "いつもお世話になっております。\n今日はよい天気です。"}},
    )
    assert early["kind"] == "message"
    assert "いつもお世話になっております。" in early["text"]
    assert "今日はよい天気です。" in early["text"]
    assert mod._APPROVAL in early["text"]
    question = mod.hold_for_approval(
        [{"role": "user", "content": "挨拶文は？"}],
        {"kind": "message", "text": "いつもお世話になっております。"},
    )
    assert question["kind"] == "message"
    proposed = asked + [{"role": "assistant", "content": early["text"]}]
    accepted = proposed + [{"role": "user", "content": "入れて", "selection": asked[0]["selection"]}]
    aimed = mod.aim_word(
        accepted,
        {"kind": "tool", "name": "docx_write_draft", "arguments": {"text": "いつもお世話になっております。\n今日はよい天気です。"}},
    )
    assert aimed == {
        "kind": "tool",
        "name": "docx_write_draft",
        "arguments": {"text": "いつもお世話になっております。\n今日はよい天気です。", "at": {"paragraph": 0, "offset": 0}},
    }
    selected = {
        "selected": True,
        "collapsed": False,
        "text": "です",
        "start": {"paragraph": 1, "offset": 2},
        "end": {"paragraph": 1, "offset": 4},
    }
    replaced = mod.aim_word(
        [{"role": "user", "content": "短くして", "selection": selected}, {"role": "assistant", "content": f"だ。\n\n{mod._APPROVAL}"}, {"role": "user", "content": "入れて", "selection": selected}],
        {"kind": "tool", "name": "docx_replace_text", "arguments": {"find": "です", "replace": "だ"}},
    )
    assert replaced["name"] == "docx_write_draft"
    assert replaced["arguments"]["range"] == {"from": selected["start"], "to": selected["end"]}
    assert replaced["arguments"]["text"] == "だ"
    no_selection = mod.aim_word(
        [{"role": "user", "content": "短くして"}, {"role": "assistant", "content": f"だ。\n\n{mod._APPROVAL}"}, {"role": "user", "content": "入れて"}],
        {"kind": "tool", "name": "docx_replace_text", "arguments": {"find": "です", "replace": "だ"}},
    )
    assert no_selection["kind"] == "message"
    assert "選択がありません" in no_selection["text"]

    refused = mod.interpret(
        {"tool_calls": [{"function": {"name": "docx_set_run_format", "arguments": "{}"}}]},
        allowed,
    )
    assert refused["kind"] == "message"
    assert "まだできません" in refused["text"]

    broken = mod.normalize_tool(
        {
            "kind": "tool",
            "name": "docx_insert_text",
            "arguments": {"text": "こんにちは。\n今日はよい天気です。"},
        }
    )
    assert broken == {
        "kind": "tool",
        "name": "docx_insert_text",
        "arguments": {"at": {"paragraph": 0, "offset": 0}, "text": "こんにちは。今日はよい天気です。"},
    }
    empty = mod.normalize_tool({"kind": "tool", "name": "docx_insert_text", "arguments": {"text": "\n"}})
    assert empty["kind"] == "message"

    wrote = asked + [
        {"role": "tool", "name": "docx_insert_text", "content": "{\"inserted\":12,\"dirty\":true}"},
    ]
    assert mod.finish_after_tool(wrote) == {"kind": "message", "text": "書きました。"}
    failed = asked + [
        {
            "role": "tool",
            "name": "docx_insert_text",
            "content": "{\"error\":{\"code\":\"unsupported_operation\",\"message\":\"this tool is not available in the page\"}}",
        }
    ]
    stopped = mod.finish_after_tool(failed)
    assert stopped["kind"] == "message"
    assert "再読み込み" in stopped["text"]
    reading = asked + [{"role": "tool", "name": "docx_get_text", "content": "{\"text\":\"本文\"}"}]
    assert mod.finish_after_tool(reading) is None


def _cell_route(mod, app, name, args, selection=None):
    _, messages = mod.prepare({
        "app": app,
        "messages": [{"role": "user", "content": "選択箇所", "selection": selection}],
    })
    return mod.route_cell_tool(messages, {"kind": "tool", "name": name, "arguments": args})


def test_word_reads_the_selected_table_and_proposes_a_single_pinned_cell() -> None:
    mod = _mod()
    picked = {"selected": True, "place": "outside", "word_table": {"table": 1, "row": 2, "column": 3}}

    def route(name, args, selection=picked):
        return _cell_route(mod, "office-word", name, args, selection)

    assert route("docx_get_table", {})["arguments"] == {"table": 1}
    assert route("docx_get_table", {"table": 0})["arguments"] == {"table": 0}
    proposed = route("docx_set_table_cell", {"text": "確認済み"})
    assert proposed["kind"] == "cell_edit"
    assert proposed["arguments"] == {"table": 1, "row": 2, "column": 3, "text": "確認済み"}
    assert '2 番目の表、3 行目・左から 4 個目のセル\n新しい値: "確認済み"' in proposed["text"]
    cleared = route("docx_set_table_cell", {"row": 1, "column": 0, "text": ""})
    assert cleared["arguments"] == {"table": 1, "row": 1, "column": 0, "text": ""}
    assert "消去" in cleared["text"]
    assert route("docx_set_table_cell", {"table": 0, "text": "X"})["kind"] == "message"
    assert route("docx_set_table_cell", {"row": 1, "text": "X"})["kind"] == "message"
    assert route("docx_set_table_cell", {"text": "X\nY"})["kind"] == "message"
    assert route("docx_set_table_cell", {"text": "X"}, None)["kind"] == "message"
    multi = {**picked, "word_table": {"table": 1}}
    assert route("docx_set_table_cell", {"text": "X"}, multi)["kind"] == "message"
    assert route("docx_get_table", {}, multi)["arguments"] == {"table": 1}


def test_a_sheet_selection_uses_the_active_sheet_without_losing_types_or_explicit_addresses() -> None:
    mod = _mod()
    picked = {"selected": True, "sheet": "売上", "range": "B2:C3"}

    def route(name, args, selection=picked):
        return _cell_route(mod, "office-excel", name, args, selection)

    read = route("xlsx_get_cells", {"kind": "formula"})
    assert read["arguments"] == {"sheet": "売上", "range": "B2:C3", "kind": "formula", "limit": 1000}
    assert route("xlsx_get_cells", {"range": "$D$1"})["arguments"]["range"] == "D1"
    grid = [["007", 7], [True, "=SUM(B2:C2)"]]
    proposed = route("xlsx_set_cells", {"values": grid})
    assert proposed["kind"] == "cell_edit"
    assert proposed["arguments"] == {"sheet": "売上", "range": "B2:C3", "values": grid}
    assert 'シート "売上" の B2:C3\n2 行目: ["007", 7]' in proposed["text"]
    assert route("xlsx_set_cells", {"values": 0})["arguments"]["values"] == 0
    clear = route("xlsx_set_cells", {"sheet": "在庫", "range": "F3", "values": None})
    assert clear["arguments"] == {"sheet": "在庫", "range": "F3", "values": None}
    assert "消去" in clear["text"]
    assert route("xlsx_set_cells", {"range": "G7", "values": "[1,2]"})["arguments"]["values"] == "[1,2]"
    assert route("xlsx_set_cells", {"values": [[1, 2]]})["kind"] == "message"
    assert route("xlsx_set_cells", {"range": "Q4:R5", "values": [[1]]})["kind"] == "message"
    assert route("xlsx_set_cells", {"range": "XFD1", "values": [[1, 2]]})["kind"] == "message"
    assert route("xlsx_get_cells", {"range": "A0"})["kind"] == "message"
    assert route("xlsx_get_cells", {"sheet": "在庫"})["kind"] == "message"
    multi = {**picked, "multiple": True}
    assert route("xlsx_get_cells", {}, multi)["kind"] == "message"
    assert route("xlsx_set_cells", {"values": 1}, multi)["kind"] == "message"
    assert route("xlsx_set_cells", {"range": "B2", "values": 1}, multi)["kind"] == "cell_edit"


def test_step_never_releases_model_generated_cell_writes_even_with_a_prior_approval(monkeypatch) -> None:
    mod = _mod()
    call = {"content": 'xlsx_set_cells({"sheet":"売上","range":"B2","values":3})'}

    async def post(*_):
        return SimpleNamespace(json=lambda: {"choices": [{"message": call}]})

    monkeypatch.setitem(sys.modules, f"{mod.__package__}.llm", SimpleNamespace(
        resolve_office_model=lambda: "test-model", _provider_for=lambda _: "test-provider",
        _chat_payload=lambda *_args, **_kwargs: {}, _endpoint=lambda _: "", REQUEST_TIMEOUT=1,
    ))
    monkeypatch.setitem(sys.modules, "shared.llm_fallback", SimpleNamespace(post_chat=post))
    result = asyncio.run(mod.step({
        "app": "office-excel",
        "messages": [
            {"role": "user", "content": "B2を3に"},
            {"role": "assistant", "content": f"B2を3にします。\n\n{mod._APPROVAL}"},
            {"role": "user", "content": "はい"},
        ],
    }))
    assert result["kind"] == "cell_edit"
    assert result["arguments"] == {"sheet": "売上", "range": "B2", "values": 3}


def test_a_cell_preview_is_not_approval_to_write_a_word_draft() -> None:
    mod = _mod()
    messages = [
        {"role": "user", "content": "これを表に"},
        {"role": "assistant", "content": f'新しい値: "{mod._APPROVAL}"\n\n{mod._CELL_APPROVAL}'},
        {"role": "user", "content": "本文の案は？"},
    ]
    assert not mod._draft_is_waiting(messages)


def test_a_shown_table_is_written_as_cells_not_one_array_string() -> None:
    mod = load_service_module("backend/app/office_copilot.py")
    shown = "\n".join(
        [
            "| × | 1 | 2 |",
            "| --- | --- | --- |",
            "| **1** | 1 | 2 |",
            "| **2** | 2 | 4 |",
            "",
            "この内容を文書に入れますか。",
        ]
    )
    messages = [
        {"role": "user", "content": "九九を作って"},
        {"role": "assistant", "content": shown},
        {"role": "user", "content": "はい"},
    ]
    laid = mod.route_cell_tool(
        messages,
        {"kind": "tool", "name": "xlsx_set_cells", "arguments": {"sheet": "Sheet1", "range": "A1", "values": '["×",1,2]'}},
    )
    assert laid["kind"] == "cell_edit"
    assert laid["arguments"]["range"] == "A1:C3"
    assert laid["arguments"]["values"][0] == ["×", 1, 2]
    assert laid["arguments"]["values"][1] == [1, 1, 2]
    assert laid["arguments"]["values"][2] == [2, 2, 4]
    own = mod.route_cell_tool(
        [
            {"role": "user", "content": "式を入れて"},
            {"role": "assistant", "content": "B2から式を入れます。\n\nこの内容を文書に入れますか。"},
            {"role": "user", "content": "はい"},
        ],
        {"kind": "tool", "name": "xlsx_set_cells", "arguments": {"sheet": "Sheet1", "range": "B2", "values": [["=B$1*$A2", "=C$1*$A2"], ["=B$1*$A3", "=C$1*$A3"]]}},
    )
    assert own["arguments"]["sheet"] == "Sheet1"
    assert own["arguments"]["range"] == "B2:C3"
    assert own["arguments"]["values"][0][0] == "=B$1*$A2"


def test_a_selected_text_box_receives_the_draft_and_a_new_box_gets_a_frame() -> None:
    mod = load_service_module("backend/app/office_copilot.py")
    selected = {"selected": True, "slide": 1, "shapes": [{"shape_id": 4, "kind": "text_box", "text": ""}]}
    messages = [
        {"role": "user", "content": "犬と書いて"},
        {"role": "assistant", "content": "犬\n\nこの内容を文書に入れますか。"},
        {"role": "user", "content": "はい", "selection": selected},
    ]
    aimed = mod.aim_slide(
        messages,
        {"kind": "tool", "name": "pptx_set_shape_text", "arguments": {"slide": 1, "shape": 99, "text": "犬"}},
    )
    assert aimed["arguments"]["shape"] == 4
    assert aimed["arguments"]["text"] == "犬"
    picture = mod.aim_slide(
        messages,
        {"kind": "tool", "name": "pptx_set_shape_text", "arguments": {"slide": 1, "shape": 4, "text": "犬"}},
    )
    picture_messages = [
        {"role": "user", "content": "はい", "selection": {"selected": True, "slide": 1, "shapes": [{"shape_id": 4, "kind": "picture", "text": ""}]}}
    ]
    refused = mod.aim_slide(
        picture_messages,
        {"kind": "tool", "name": "pptx_set_shape_text", "arguments": {"slide": 1, "shape": 4, "text": "犬"}},
    )
    assert refused["kind"] == "message"
    assert "テキストボックス" in refused["text"]
    placed = mod.aim_slide(
        [{"role": "user", "content": "はい"}],
        {"kind": "tool", "name": "pptx_insert_shape", "arguments": {"kind": "ellipse", "text": "犬"}},
    )
    assert placed["arguments"]["kind"] == "ellipse"
    assert placed["arguments"]["slide"] == 1
    assert placed["arguments"]["frame"]["width"] > 0
    assert placed["arguments"]["text"] == "犬"
    assert picture["arguments"]["shape"] == 4
    sized = mod.aim_slide(
        messages,
        {"kind": "tool", "name": "pptx_set_run_format", "arguments": {"slide": 1, "shape": 99, "size": 72.2}},
    )
    assert sized["arguments"]["shape"] == 4
    assert sized["arguments"]["size"] == 72
    assert "72" in mod._draft_from_tool(sized)
    agreed = [
        {"role": "user", "content": "犬を大きく"},
        {"role": "assistant", "content": "文字サイズ：72pt\n\nこの内容を文書に入れますか。"},
        {"role": "user", "content": "はい"},
    ]
    with_size = mod.aim_slide(
        agreed,
        {"kind": "tool", "name": "pptx_insert_shape", "arguments": {"kind": "text_box", "text": "犬"}},
    )
    assert with_size["arguments"]["size"] == 72
    carried = mod.aim_slide(
        agreed,
        {"kind": "tool", "name": "pptx_set_run_format", "arguments": {"slide": 1, "shape": 4}},
    )
    assert carried["arguments"]["size"] == 72


def test_slide_table_uses_the_shown_cells_on_the_current_slide() -> None:
    mod = _mod()
    table = "| 品目 | 数量 |\n| --- | ---: |\n| **鉛筆** | 02 |\n| A\\|B | |\n| | |"
    result = {"kind": "tool", "name": "pptx_insert_table", "arguments": {"cells": [["違う値"]], "size": 20}}
    messages = [
        {"role": "user", "content": "表を入れて"},
        {"role": "assistant", "content": f"{table}\n\nこの内容を文書に入れますか。"},
        {"role": "user", "content": "はい", "selection": mod._selection({"selected": False, "slide": 3, "shapes": []})},
    ]
    assert mod.hold_for_approval(messages[:1], result)["kind"] == "message"
    assert mod.hold_for_approval(messages, result) == result
    expected = {
        "kind": "tool", "name": "pptx_insert_table",
        "arguments": {"slide": 3, "size": 20, "cells": [["品目", "数量"], ["**鉛筆**", "02"], ["A|B", ""], ["", ""]]},
    }
    assert mod.aim_slide(messages, result) == expected
    shape = {"kind": "tool", "name": "pptx_insert_shape", "arguments": {"text": table, "size": 20}}
    assert mod.aim_slide(messages, shape) == expected
    messages[-1]["content"] = "いいえ"
    assert mod.hold_for_approval(messages, result)["kind"] == "message"


def test_slide_table_updates_target_the_selected_table_and_validate_cells() -> None:
    mod = _mod()
    selected = {"selected": True, "slide": 2, "shapes": [{"shape_id": 7, "kind": "table", "text": ""}]}
    messages = [{"role": "user", "content": "表を変更して", "selection": selected}]
    read = {"kind": "tool", "name": "pptx_get_table", "arguments": {}}
    assert mod.aim_slide(messages, read)["arguments"] == {"slide": 2, "shape": 7}
    change = {
        "kind": "tool", "name": "pptx_set_table_cells",
        "arguments": {"slide": 1, "shape": 1, "row": 1, "column": 0, "cells": [[None, "**3**"]]},
    }
    held = mod.hold_for_approval(messages, change)
    assert held["kind"] == "message"
    assert "2 行目・2 列目：**3**" in held["text"]
    approved = messages + [{"role": "assistant", "content": held["text"]}, {"role": "user", "content": "はい", "selection": selected}]
    assert mod.aim_slide(approved, mod.hold_for_approval(approved, change))["arguments"] == {
        "slide": 2, "shape": 7, "row": 1, "column": 0, "cells": [[None, "**3**"]],
    }
    oversized = {"kind": "tool", "name": "pptx_insert_table", "arguments": {"cells": [["項目"] * 21]}}
    assert mod.aim_slide(messages, oversized)["kind"] == "message"
    multiple = {**selected, "shapes": selected["shapes"] * 2}
    assert mod.aim_slide([{"role": "user", "content": "はい", "selection": multiple}], change)["kind"] == "message"


def test_office_model_overrides_the_default(monkeypatch) -> None:
    llm = load_service_module("backend/app/llm.py")
    monkeypatch.setenv("OFFICE_MODEL", "glm-5.2:cloud")
    assert llm.resolve_office_model() == "glm-5.2:cloud"
    monkeypatch.setenv("OFFICE_MODEL", "  ")
    assert llm.resolve_office_model() == llm.DEFAULT_MODEL
