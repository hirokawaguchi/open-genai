from __future__ import annotations

import json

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
        "docx_replace_text",
        "docx_insert_text",
        "docx_insert_paragraph",
        "docx_write_draft",
    }
    assert excel == {"xlsx_list_sheets", "xlsx_get_cells", "xlsx_set_cells"}
    assert slides == {"pptx_list_slides", "pptx_get_slide", "pptx_set_shape_text"}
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


def test_office_model_overrides_the_default(monkeypatch) -> None:
    llm = load_service_module("backend/app/llm.py")
    monkeypatch.setenv("OFFICE_MODEL", "glm-5.2:cloud")
    assert llm.resolve_office_model() == "glm-5.2:cloud"
    monkeypatch.setenv("OFFICE_MODEL", "  ")
    assert llm.resolve_office_model() == llm.DEFAULT_MODEL
