"""オフィス画面の画像対話。生成そのものはページが行う。"""

import asyncio

from app import office_image


def test_a_tool_choice_returns_the_prompt_the_model_passed():
    got = office_image.apply_model_choice(
        {
            "tool_calls": [
                {"function": {"name": "generate_image", "arguments": {"text": "夕暮れの庁舎、正面から"}}}
            ]
        }
    )
    assert got["kind"] == "image"
    assert got["prompt"] == "夕暮れの庁舎、正面から"
    assert got["text"] == "画像にしました。"


def test_a_chat_reply_does_not_generate_even_if_the_user_agreed():
    got = office_image.apply_model_choice({"content": "窓の灯りの入り方を変えますか。"})
    assert got == {"kind": "message", "text": "窓の灯りの入り方を変えますか。"}


def test_dialogue_follows_the_model_for_the_same_words(monkeypatch):
    history = {
        "messages": [
            {"role": "user", "content": "夕暮れの庁舎"},
            {"role": "assistant", "content": "正面から、窓に灯りの入った庁舎にしますか。"},
            {"role": "user", "content": "オッケー"},
        ]
    }

    async def talk(_messages):
        return {"content": "空の色を赤くしますか。"}

    monkeypatch.setattr(office_image, "_model_message", talk)
    talked = asyncio.run(office_image.dialogue_turn(history))
    assert talked["kind"] == "message"
    assert "prompt" not in talked

    async def draw(_messages):
        return {
            "tool_calls": [
                {"function": {"name": "generate_image", "arguments": {"text": "夕暮れの庁舎、正面、窓に灯り"}}}
            ]
        }

    monkeypatch.setattr(office_image, "_model_message", draw)
    drawn = asyncio.run(office_image.dialogue_turn(history))
    assert drawn["kind"] == "image"
    assert drawn["prompt"] == "夕暮れの庁舎、正面、窓に灯り"


def test_a_selected_passage_is_given_to_the_model(monkeypatch):
    seen: dict[str, list] = {}

    async def talk(messages):
        seen["messages"] = messages
        return {"content": "この文章の庁舎を描きますか。"}

    monkeypatch.setattr(office_image, "_model_message", talk)
    got = asyncio.run(
        office_image.dialogue_turn(
            {"messages": [{"role": "user", "content": "この文章で絵にして", "quote": "庁舎の正面に灯がともる。"}]}
        )
    )
    assert got["kind"] == "message"
    assert "庁舎の正面に灯がともる。" in seen["messages"][0]["content"]
    assert "選択した本文" in seen["messages"][0]["content"]
    bare = office_image.prepare_dialogue({"messages": [{"role": "user", "content": "夕暮れ", "quote": "  "}]})
    assert "選択した本文" not in bare[0]["content"]


def test_a_json_tool_reply_returns_a_prompt_and_an_empty_one_does_not():
    raw = '{"tool":"generate_image","arguments":{"text":"雨の庁舎"}}'
    got = office_image.apply_model_choice({"content": raw})
    assert got["kind"] == "image"
    assert got["prompt"] == "雨の庁舎"
    thin = office_image.apply_model_choice(
        {"tool_calls": [{"function": {"name": "generate_image", "arguments": {"text": "  "}}}]}
    )
    assert thin["kind"] == "message"
    assert "prompt" not in thin
