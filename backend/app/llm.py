"""OpenAI 互換 API (/v1/chat/completions, /v1/models) へのプロキシ。

複数の OpenAI 互換プロバイダ（Ollama / さくら / OpenAI / Azure OpenAI / Gemini 等）を
`LLM_PROVIDERS`(JSON) で登録し、リクエストの modelId からプロバイダを逆引きして
呼び分ける。`LLM_PROVIDERS` 未設定時は従来どおり単一の `OPENAI_BASE_URL`
（未指定なら Ollama の /v1）を使う（後方互換）。

源内 Web が要求する「改行区切り JSON (StreamingChunk)」を生成するための
ヘルパも提供する。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx

from shared.docextract import extract_doc_text_full
from shared.llm_fallback import Endpoint, iter_chat_lines, post_chat

from .doc_mapreduce import CHAT_DOC_INLINE_CHARS, condense_document
from .filesig import file_key_from_stored_url
from .history_compact import compact_history, condense_large_paste

OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://host.docker.internal:11434")
# OpenAI 互換のベース URL（未指定/空なら Ollama の /v1 を使う）
OPENAI_BASE_URL = (
    os.environ.get("OPENAI_BASE_URL") or f"{OLLAMA_BASE_URL.rstrip('/')}/v1"
).rstrip("/")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY") or "ollama"
DEFAULT_MODEL = os.environ.get("DEFAULT_MODEL", "qwen2.5:7b")
REQUEST_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "600"))
# 添付の抽出・整理は最初の本文まで無通信になる。中継の無通信切断より短く空行を流す。
CHAT_PREPARE_KEEPALIVE_SEC = float(os.environ.get("CHAT_PREPARE_KEEPALIVE_SEC", "15"))
_LARGE_DOC_NOTICE = "※ 添付資料が大きいため、内容を整理してから回答します…\n\n"
# チャット添付の保存先。質問時は保存済みファイルをここから読む。
FILES_DIR = os.environ.get("FILES_DIR", "/data/files")
# 同じ保存ファイルの再抽出を避ける。続きの質問でも使い回す。
_DOC_TEXT_CACHE_MAX = int(os.environ.get("CHAT_DOC_TEXT_CACHE_MAX", "32"))
_DOC_TEXT_CACHE: OrderedDict[str, str] = OrderedDict()
_DOC_TEXT_CACHE_LOCK = threading.Lock()
# 末尾がこの字数ぶん、同じ短い語句の連続になったら生成を打ち切る。
# 「はい、」の繰り返しは会議の相づちを写したあと崩れやすく、120字あれば引用と区別できる。
_REPETITION_MIN_CHARS = 120
_REPETITION_MAX_UNIT = 24
_REPETITION_STOP_NOTE = (
    "\n\n同じ語句の繰り返しが続いたため、ここで生成を止めました。"
    "直す箇所や、会議録だけを作るなど、範囲を指定してもう一度お試しください。\n"
)


@dataclass
class Provider:
    """OpenAI 互換 API 1 系統ぶんの接続情報。"""

    name: str
    base_url: str
    api_key: str | None = None
    # 認証ヘッダ名と値の接頭辞。既定は `Authorization: Bearer <key>`。
    # Azure OpenAI は `api-key: <key>`（接頭辞なし）。
    auth_header: str = "Authorization"
    auth_prefix: str = "Bearer "
    # クエリ文字列（Azure の api-version 等）。
    query: dict[str, str] = field(default_factory=dict)
    # 明示モデル一覧（空なら /models を照会）。
    models: list[str] = field(default_factory=list)
    # 追加ヘッダ / リクエスト本文（Anthropic の max_tokens 等）。
    extra_headers: dict[str, str] = field(default_factory=dict)
    extra_body: dict[str, Any] = field(default_factory=dict)

    def headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h[self.auth_header] = f"{self.auth_prefix}{self.api_key}"
        h.update(self.extra_headers)
        return h


def _build_providers() -> tuple[list[Provider], dict[str, Provider]]:
    """`LLM_PROVIDERS` からプロバイダ一覧と model→provider 索引を作る。

    未設定/空/不正時は従来の単一プロバイダ（OPENAI_BASE_URL）へフォールバック。
    """
    providers: list[Provider] = []
    raw = os.environ.get("LLM_PROVIDERS", "").strip()
    if raw:
        try:
            entries = json.loads(raw)
            if not isinstance(entries, list):
                raise ValueError("LLM_PROVIDERS must be a JSON array")
            for e in entries:
                if not isinstance(e, dict) or not e.get("base_url"):
                    continue
                key = None
                if e.get("api_key_env"):
                    key = os.environ.get(str(e["api_key_env"])) or None
                elif e.get("api_key"):
                    key = str(e["api_key"]) or None
                extra_headers = {
                    str(k): str(v) for k, v in (e.get("extra_headers") or {}).items()
                }
                extra_body = dict(e.get("extra_body") or {})
                providers.append(
                    Provider(
                        name=str(e.get("name") or e["base_url"]),
                        base_url=str(e["base_url"]).rstrip("/"),
                        api_key=key,
                        auth_header=str(e.get("auth_header") or "Authorization"),
                        auth_prefix=(
                            e["auth_prefix"]
                            if e.get("auth_prefix") is not None
                            else "Bearer "
                        ),
                        query={str(k): str(v) for k, v in (e.get("query") or {}).items()},
                        models=[str(m) for m in (e.get("models") or [])],
                        extra_headers=extra_headers,
                        extra_body=extra_body,
                    )
                )
        except (ValueError, TypeError) as exc:  # noqa: BLE001
            print(f"[llm] LLM_PROVIDERS の解析に失敗、単一プロバイダにフォールバック: {exc}")
            providers = []

    if not providers:
        # 後方互換: 単一の OpenAI 互換プロバイダ。
        providers = [
            Provider(name="default", base_url=OPENAI_BASE_URL, api_key=OPENAI_API_KEY)
        ]

    index: dict[str, Provider] = {}
    for p in providers:
        for mid in p.models:
            if mid in index:
                print(
                    f"[llm] モデルID重複 '{mid}': '{index[mid].name}' を優先し "
                    f"'{p.name}' の割当は無視"
                )
                continue
            index[mid] = p
    return providers, index


_PROVIDERS, _MODEL_INDEX = _build_providers()
# 索引に無いモデル（request 指定・DEFAULT_MODEL）用の既定プロバイダ。
_DEFAULT_PROVIDER = _PROVIDERS[0]

for _p in _PROVIDERS:
    print(
        f"[llm] provider '{_p.name}' base={_p.base_url} "
        f"auth={'yes' if _p.api_key else 'none'} models={_p.models or '(query /models)'}"
    )


def _resolve_model(model: dict[str, Any] | None) -> str:
    if model and model.get("modelId"):
        mid = str(model["modelId"])
        # フロントに残った旧 modelId は、登録済みならそれを、未登録なら既定へ。
        if mid in _MODEL_INDEX or not _MODEL_INDEX:
            return mid
        print(f"[llm] 未登録モデル '{mid}' → 既定 '{DEFAULT_MODEL}'")
        return DEFAULT_MODEL
    return DEFAULT_MODEL


def resolve_model(model: dict[str, Any] | None) -> str:
    """リクエストの model 指定から実際に使うモデル ID を解決する（公開版）。"""
    return _resolve_model(model)


def resolve_office_model() -> str:
    """文書画面のチャット、画像、図。OFFICE_MODEL があればそれを使う。"""
    chosen = os.environ.get("OFFICE_MODEL", "").strip()
    return chosen or resolve_model(None)


def _provider_for(model_id: str) -> Provider:
    """modelId からプロバイダを逆引き。未登録は既定プロバイダ。"""
    return _MODEL_INDEX.get(model_id, _DEFAULT_PROVIDER)


def _endpoint(provider: Provider) -> Endpoint:
    return Endpoint(
        base_url=provider.base_url,
        headers=provider.headers(),
        params=dict(provider.query),
        extra_body=dict(provider.extra_body),
    )


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _name_set(name: str, default: str) -> set[str]:
    raw = os.environ.get(name)
    if raw is None:
        raw = default
    return {item.strip() for item in raw.split(",") if item.strip()}


def _chat_max_output_tokens() -> int:
    """チャット1回の出力上限。0 以下で、プロバイダの指定をそのまま使う。"""
    return _int_env("CHAT_MAX_OUTPUT_TOKENS", 4096)


def _charges_token_premium(model_id: str) -> bool:
    """入力単価の高いモデルか。長い貼り付けはここへ全文を載せない。"""
    # Ollama Cloud は gemma4:cloud と gpt-oss:120b-cloud の両方がある。
    if model_id.endswith(":cloud") or model_id.endswith("-cloud"):
        return True
    if model_id in _name_set("CHAT_PREMIUM_MODELS", ""):
        return True
    provider = _provider_for(model_id)
    return provider.name in _name_set(
        "CHAT_PREMIUM_PROVIDERS", "openai,anthropic,azure"
    )


def _endpoint_for_chat(provider: Provider, model_id: str) -> Endpoint:
    """高いモデルのチャット出力上限。プロバイダ側の大きな max_tokens よりこちらを優先する。"""
    extra = dict(provider.extra_body)
    cap = _chat_max_output_tokens()
    if cap > 0 and _charges_token_premium(model_id):
        current = extra.get("max_tokens")
        try:
            current_int = int(current) if current is not None else None
        except (TypeError, ValueError):
            current_int = None
        if current_int is None or current_int > cap:
            extra["max_tokens"] = cap
    return Endpoint(
        base_url=provider.base_url,
        headers=provider.headers(),
        params=dict(provider.query),
        extra_body=extra,
    )


def _usage_dict(chunk: dict[str, Any]) -> dict[str, int] | None:
    usage = chunk.get("usage")
    if not isinstance(usage, dict):
        return None

    def num(*keys: str) -> int | None:
        for key in keys:
            if usage.get(key) is None:
                continue
            try:
                return int(usage[key])
            except (TypeError, ValueError):
                return None
        return None

    prompt = num("prompt_tokens", "input_tokens")
    completion = num("completion_tokens", "output_tokens")
    total = num("total_tokens")
    if prompt is None and completion is None and total is None:
        return None
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    return {
        "promptTokens": prompt or 0,
        "completionTokens": completion or 0,
        "totalTokens": total or 0,
    }


def _with_stream_usage(payload: dict[str, Any], provider: Provider) -> dict[str, Any]:
    """OpenAI 互換のストリームは、指定しないと usage が返らない。"""
    if provider.name not in {"openai", "azure"}:
        return payload
    merged = dict(payload)
    merged["stream_options"] = {"include_usage": True}
    return merged


# 画像生成アシスタントは JSON のみを期待する。Qwen が会話文を返すと UI が落ちる。
IMAGE_PROMPT_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "prompt": {"type": "string"},
        "negativePrompt": {"type": "string"},
        "comment": {"type": "string"},
        "recommendedStylePreset": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": [
        "prompt",
        "negativePrompt",
        "comment",
        "recommendedStylePreset",
    ],
}


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
            else:
                parts.append(str(part))
        return " ".join(parts)
    return str(content or "")


def _has_word_char(text: str) -> bool:
    """句読点だけの繰り返しでは止めない。"""
    for ch in text:
        if ch.isalnum():
            return True
        code = ord(ch)
        if 0x3040 <= code <= 0x30FF or 0x4E00 <= code <= 0x9FFF:
            return True
    return False


def _repetition_detected(recent: str) -> bool:
    """末尾が同じ短い語句の連続なら True。"""
    if len(recent) < _REPETITION_MIN_CHARS:
        return False
    suffix = recent[-(_REPETITION_MAX_UNIT * 40) :]
    size = len(suffix)
    for unit_len in range(1, _REPETITION_MAX_UNIT + 1):
        if unit_len * 8 > size:
            continue
        unit = suffix[-unit_len:]
        if not _has_word_char(unit):
            continue
        count = 0
        index = size
        while index >= unit_len and suffix[index - unit_len : index] == unit:
            count += 1
            index -= unit_len
        if count >= 8 and count * unit_len >= _REPETITION_MIN_CHARS:
            return True
    return False


class _RepetitionGuard:
    """ストリームをまたいで、同じ語句の連続を見る。"""

    def __init__(self) -> None:
        self._recent = ""

    def push(self, text: str) -> bool:
        if not text:
            return False
        self._recent = (self._recent + text)[-(_REPETITION_MIN_CHARS * 4) :]
        return _repetition_detected(self._recent)


def _assistant_visible_text(part: dict[str, Any]) -> str:
    """ユーザ向け本文。reasoning / reasoning_content は出さない。"""
    content = part.get("content")
    if isinstance(content, str) and content:
        return content
    if content is not None and not isinstance(content, str):
        return _content_text(content)
    return ""


def _is_image_prompt_task(
    messages: list[dict[str, Any]], request_id: str | None = None
) -> bool:
    rid = (request_id or "").split("?")[0]
    if rid == "/image" or rid.startswith("/image/"):
        return True
    for message in messages:
        if message.get("role") != "system":
            continue
        text = _content_text(message.get("content"))
        if "Stable Diffusionのプロンプト" in text:
            return True
        if "recommendedStylePreset" in text and "negativePrompt" in text:
            return True
    return False


def _image_prompt_extra_body() -> dict[str, Any]:
    return {
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "sd_image_prompt",
                "schema": IMAGE_PROMPT_JSON_SCHEMA,
            },
        }
    }


def _chat_payload(
    provider: Provider,
    model_id: str,
    messages: list[dict[str, Any]],
    *,
    stream: bool,
    temperature: float | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """chat/completions 用ペイロード。provider.extra_body を後勝ちでマージする。"""
    payload: dict[str, Any] = {
        "model": model_id,
        "messages": messages,
        "stream": stream,
    }
    if temperature is not None:
        payload["temperature"] = temperature
    payload.update(provider.extra_body)
    if extra:
        payload.update(extra)
    return payload


def _data_url(media_type: str, data: str) -> str:
    """base64(prefix有無どちらでも)を data URL に正規化する。"""
    if data.startswith("data:"):
        return data
    mt = media_type or "image/png"
    return f"data:{mt};base64,{data}"


def _extract_image_urls(message: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for extra in message.get("extraData") or []:
        if not isinstance(extra, dict) or extra.get("type") != "image":
            continue
        source = extra.get("source") or {}
        data = source.get("data")
        if data:
            urls.append(_data_url(source.get("mediaType", "image/png"), data))
    return urls


async def _complete(
    messages: list[dict[str, Any]],
    model_id: str,
    *,
    temperature: float = 0.0,
    max_tokens: int | None = None,
) -> str:
    """内部利用の非ストリーム補完（添付の要約/読み計画に使う）。"""
    provider = _provider_for(model_id)
    payload = _chat_payload(
        provider, model_id, messages, stream=False, temperature=temperature
    )
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    res = await post_chat(_endpoint(provider), payload, REQUEST_TIMEOUT)
    data = res.json()
    choices = data.get("choices") or [{}]
    message = choices[0].get("message") or {}
    return _assistant_visible_text(message)


def _safe_chat_file_path(key: str) -> str:
    """FILES_DIR 配下に収まる保存パスへ解決する。"""
    full = os.path.normpath(os.path.join(FILES_DIR, key))
    root = os.path.abspath(FILES_DIR)
    if not full.startswith(root + os.sep) and full != root:
        raise ValueError("invalid path")
    return full


def _stored_file_key(data: str) -> str | None:
    """保存済み添付の URL またはキーからオブジェクトキーを取り出す。"""
    key = file_key_from_stored_url(data)
    if key:
        return key
    if not data or data.startswith(("data:", "blob:", "http://", "https://", "s3://")):
        return None
    raw = data.lstrip("/")
    for prefix in ("api/files/", "files/"):
        if raw.startswith(prefix):
            raw = raw[len(prefix) :]
            break
    if not raw or raw.startswith("..") or raw != os.path.normpath(raw):
        return None
    if "/" not in raw:
        return None
    return raw


def _looks_like_stored_file_ref(source: dict[str, Any], data: str) -> bool:
    stype = str(source.get("type") or "")
    if stype in ("s3", "url", "file"):
        return True
    if "/files/" in data.split("?", 1)[0]:
        return True
    return _stored_file_key(data) is not None and stype != "base64"


def _cache_get(key: str) -> str | None:
    with _DOC_TEXT_CACHE_LOCK:
        text = _DOC_TEXT_CACHE.get(key)
        if text is None:
            return None
        _DOC_TEXT_CACHE.move_to_end(key)
        return text


def _cache_put(key: str, text: str) -> None:
    with _DOC_TEXT_CACHE_LOCK:
        _DOC_TEXT_CACHE[key] = text
        _DOC_TEXT_CACHE.move_to_end(key)
        while len(_DOC_TEXT_CACHE) > max(1, _DOC_TEXT_CACHE_MAX):
            _DOC_TEXT_CACHE.popitem(last=False)


def _read_stored_file_b64(data: str) -> tuple[str | None, str | None]:
    """保存済みファイルを読み、`(cache_key, base64)` を返す。読めなければ `(None, None)`。"""
    key = _stored_file_key(data)
    if not key:
        return None, None
    try:
        path = _safe_chat_file_path(key)
    except ValueError:
        return None, None
    if not os.path.isfile(path):
        return None, None
    st = os.stat(path)
    cache_key = f"file:{path}:{int(st.st_mtime)}:{st.st_size}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cache_key, ""
    with open(path, "rb") as fh:
        raw = fh.read()
    return cache_key, base64.b64encode(raw).decode("ascii")


def _extract_one_doc(name: str, media_type: str, source: dict[str, Any]) -> str | None:
    """添付 1 件を抽出する。保存済みならディスクから読み、結果をキャッシュする。"""
    data = source.get("data")
    if not isinstance(data, str) or not data:
        return None
    cache_key: str | None = None
    payload = data
    if _looks_like_stored_file_ref(source, data):
        cache_key, stored_b64 = _read_stored_file_b64(data)
        if cache_key is None:
            return f"(添付ファイル {name} を保存先から読めませんでした)"
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached
        payload = stored_b64 or ""
        if not payload:
            return f"(添付ファイル {name} を保存先から読めませんでした)"
    else:
        digest = hashlib.sha256(data.encode("utf-8", "ignore")).hexdigest()
        cache_key = f"b64:{name}:{media_type}:{digest}"
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached
    text = extract_doc_text_full(name, media_type, payload)
    if text and cache_key:
        _cache_put(cache_key, text)
    return text


def _extract_doc_texts_full_sync(message: dict[str, Any]) -> list[tuple[str, str]]:
    """extraData の file 添付から全文抽出する（30k 切り捨てを行わない）。"""
    out: list[tuple[str, str]] = []
    for extra in message.get("extraData") or []:
        if not isinstance(extra, dict) or extra.get("type") != "file":
            continue
        source = extra.get("source") or {}
        if not isinstance(source, dict):
            continue
        name = extra.get("name", "file")
        text = _extract_one_doc(name, source.get("mediaType", ""), source)
        if text:
            out.append((name, text))
    return out


async def _extract_doc_texts_full(message: dict[str, Any]) -> list[tuple[str, str]]:
    """PDF 抽出は重いので、アップロード時と同様に別スレッドで行う。"""
    return await asyncio.to_thread(_extract_doc_texts_full_sync, message)


def _messages_have_file_attachments(messages: list[dict[str, Any]]) -> bool:
    for message in messages:
        for extra in message.get("extraData") or []:
            if isinstance(extra, dict) and extra.get("type") == "file":
                source = extra.get("source") or {}
                if isinstance(source, dict) and source.get("data"):
                    return True
    return False


async def _summarize_history(messages: list[dict[str, Any]]) -> str:
    """会話前半の要約。選択中のモデルではなく、要約用モデルへ送る。"""
    model_id = os.environ.get("CHAT_HISTORY_SUMMARY_MODEL", "").strip() or DEFAULT_MODEL
    return await _complete(messages, model_id, max_tokens=1024)


async def _prepare_openai_messages(
    messages: list[dict[str, Any]],
    model: dict[str, Any] | None,
    events: asyncio.Queue[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """OpenAI 形式へ変換しつつ、大きい添付はその場マップリデュースで圧縮する。

    小さい添付は全文注入。大きい添付は抜粋/要約に圧縮し、どう参照したかの注記を集約する。
    長い会話は、選択中のモデルへ渡す前に前半を要約へ畳む。
    戻り値: (openai_messages, notes)
    """
    model_id = _resolve_model(model)

    async def _llm(oai_messages: list[dict[str, Any]]) -> str:
        return await _complete(oai_messages, model_id)

    result: list[dict[str, Any]] = []
    notes: list[str] = []
    large_notice_sent = False
    for m in messages:
        role = m.get("role", "user")
        if role not in ("system", "user", "assistant"):
            role = "user"
        text = m.get("content", "") or ""

        doc_texts = await _extract_doc_texts_full(m)
        if doc_texts:
            if (
                events is not None
                and not large_notice_sent
                and any(len(full_text) > CHAT_DOC_INLINE_CHARS for _name, full_text in doc_texts)
            ):
                large_notice_sent = True
                await events.put("large")
            parts = [text] if text else []
            for name, full_text in doc_texts:
                ctx, note = await condense_document(name, full_text, text, _llm)
                if note:
                    notes.append(note)
                parts.append(f"\n\n--- 添付ファイル: {name} ---\n{ctx}")
            text = "".join(parts)

        image_urls = _extract_image_urls(m)
        if image_urls:
            content: list[dict[str, Any]] = [{"type": "text", "text": text}]
            for url in image_urls:
                content.append({"type": "image_url", "image_url": {"url": url}})
            result.append({"role": role, "content": content})
        else:
            result.append({"role": role, "content": text})

    # 重複注記は畳む（同名ファイルが複数ターンに出た場合など）
    deduped: list[str] = []
    for n in notes:
        if n not in deduped:
            deduped.append(n)
    result = await compact_history(result, _summarize_history)
    result, paste_notes = await _condense_premium_pastes(result, model_id)
    for note in paste_notes:
        if note not in deduped:
            deduped.append(note)
    return result, deduped


async def _condense_premium_pastes(
    messages: list[dict[str, Any]], model_id: str
) -> tuple[list[dict[str, Any]], list[str]]:
    """高いモデルへ渡す直前に、長い貼り付けの中間を安いモデルで要約する。"""
    if not _charges_token_premium(model_id):
        return messages, []
    notes: list[str] = []
    out: list[dict[str, Any]] = []
    changed = False
    for message in messages:
        content = message.get("content")
        if message.get("role") != "user" or not isinstance(content, str):
            out.append(message)
            continue
        replaced = await condense_large_paste(content, _summarize_history)
        if replaced is None or replaced == content:
            out.append(message)
            continue
        changed = True
        out.append({**message, "content": replaced})
    if changed:
        print(f"[llm] large paste condensed model={model_id}")
        notes.append("貼り付けが長いため、中間を要約してから回答します")
    return out, notes


def _notes_prefix(notes: list[str]) -> str:
    if not notes:
        return ""
    return "※ " + " / ".join(notes) + "\n\n"


async def chat_once(
    messages: list[dict[str, Any]],
    model: dict[str, Any] | None,
    *,
    request_id: str | None = None,
) -> str:
    """ストリームなしでチャット補完を取得する。"""
    model_id = _resolve_model(model)
    provider = _provider_for(model_id)
    openai_messages, notes = await _prepare_openai_messages(messages, model)
    extra = (
        _image_prompt_extra_body()
        if _is_image_prompt_task(messages, request_id)
        else None
    )
    payload = _chat_payload(
        provider, model_id, openai_messages, stream=False, extra=extra
    )
    res = await post_chat(
        _endpoint_for_chat(provider, model_id), payload, REQUEST_TIMEOUT
    )
    data = res.json()
    choices = data.get("choices") or [{}]
    message = choices[0].get("message") or {}
    answer = _assistant_visible_text(message)
    return _notes_prefix(notes) + answer


def _ndjson(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False) + "\n"


def _attach_prepare_error(exc: BaseException) -> str:
    return _ndjson(
        {
            "text": (
                "添付ファイルの処理中にエラーが発生しました。"
                "ファイルを分割するか、指示を具体にして再度お試しください。"
                f"（詳細: {type(exc).__name__}）"
            ),
            "stopReason": "error",
        }
    )


async def _prepare_stream_inputs(
    messages: list[dict[str, Any]],
    model: dict[str, Any] | None,
    events: asyncio.Queue[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    """抽出と整理を行う。大きい添付と分かった時点で events へ知らせる。"""
    return await _prepare_openai_messages(messages, model, events)


async def chat_stream(
    messages: list[dict[str, Any]],
    model: dict[str, Any] | None,
    *,
    request_id: str | None = None,
) -> AsyncIterator[str]:
    """源内 Web 互換の改行区切り JSON (StreamingChunk) を yield する。

    OpenAI 互換の SSE(`data: {...}`) を読み、各行を {"text": "..."} 形式に変換する。
    最後に stopReason を付与した行を流す。
    大きい添付はマップリデュース完了後に本編ストリームを開始する。
    準備中は空の text を流し、中継の無通信切断を避ける。
    """
    model_id = _resolve_model(model)
    provider = _provider_for(model_id)
    # 抽出より先に本文を流し、中継が無通信で切らないようにする。
    if _messages_have_file_attachments(messages):
        yield _ndjson({"text": ""})
    events: asyncio.Queue[str] = asyncio.Queue()
    task = asyncio.create_task(_prepare_stream_inputs(messages, model, events))
    notice_sent = False
    try:
        while not task.done():
            getter = asyncio.create_task(events.get())
            finished, _pending = await asyncio.wait(
                {task, getter},
                timeout=CHAT_PREPARE_KEEPALIVE_SEC,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if getter in finished:
                if getter.result() == "large" and not notice_sent:
                    notice_sent = True
                    yield _ndjson({"text": _LARGE_DOC_NOTICE})
            else:
                getter.cancel()
                try:
                    await getter
                except asyncio.CancelledError:
                    pass
            if task not in finished and not task.done() and getter not in finished:
                yield _ndjson({"text": ""})
        while True:
            try:
                kind = events.get_nowait()
            except asyncio.QueueEmpty:
                break
            if kind == "large" and not notice_sent:
                notice_sent = True
                yield _ndjson({"text": _LARGE_DOC_NOTICE})
        openai_messages, notes = task.result()
    except Exception as e:  # noqa: BLE001 - ストリームでユーザ向けに返す
        if not task.done():
            task.cancel()
        yield _attach_prepare_error(e)
        return
    prefix = _notes_prefix(notes)
    if prefix:
        yield json.dumps({"text": prefix}, ensure_ascii=False) + "\n"
    extra = (
        _image_prompt_extra_body()
        if _is_image_prompt_task(messages, request_id)
        else None
    )
    payload = _with_stream_usage(
        _chat_payload(provider, model_id, openai_messages, stream=True, extra=extra),
        provider,
    )
    try:
        finish_reason = "stop"
        repetition = _RepetitionGuard()
        usage: dict[str, int] | None = None
        async for line in iter_chat_lines(
            _endpoint_for_chat(provider, model_id), payload, REQUEST_TIMEOUT
        ):
            line = line.strip()
            if not line or not line.startswith("data:"):
                continue
            payload_str = line[len("data:") :].strip()
            if payload_str == "[DONE]":
                break
            try:
                chunk = json.loads(payload_str)
            except json.JSONDecodeError:
                continue
            found = _usage_dict(chunk)
            if found:
                usage = found
            choice = (chunk.get("choices") or [{}])[0]
            delta = choice.get("delta") or {}
            text = _assistant_visible_text(delta)
            if text and repetition.push(text):
                print(f"[llm] repetition stop model={model_id}")
                stop = {"text": _REPETITION_STOP_NOTE, "stopReason": "stop"}
                if usage:
                    stop["usage"] = usage
                yield json.dumps(stop, ensure_ascii=False) + "\n"
                return
            if text:
                yield json.dumps({"text": text}, ensure_ascii=False) + "\n"
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]

        done: dict[str, Any] = {"text": "", "stopReason": finish_reason or "stop"}
        if usage:
            done["usage"] = usage
        yield json.dumps(done, ensure_ascii=False) + "\n"
    except httpx.HTTPStatusError as e:
        body = (e.response.text or "")[:500]
        yield json.dumps(
            {
                "text": f"[LLM エラー {e.response.status_code}] {body}",
                "stopReason": "error",
            },
            ensure_ascii=False,
        ) + "\n"
        return
    except httpx.HTTPError as e:
        yield json.dumps(
            {
                "text": (
                    "[LLM に接続できませんでした] "
                    f"provider '{provider.name}' ({provider.base_url}) を確認してください: {e}"
                ),
                "stopReason": "error",
            },
            ensure_ascii=False,
        ) + "\n"


async def _list_provider_models(provider: Provider) -> list[str]:
    """明示 models があればそれを、無ければ provider の /models を照会する。"""
    if provider.models:
        return list(provider.models)
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            res = await client.get(
                f"{provider.base_url}/models",
                headers=provider.headers(),
                params=provider.query or None,
            )
            res.raise_for_status()
            data = res.json()
        return [m["id"] for m in data.get("data", [])]
    except httpx.HTTPError:
        return []


async def list_models() -> list[str]:
    """全プロバイダのモデルを統合して返す（重複は登録順で除外）。"""
    seen: set[str] = set()
    out: list[str] = []
    for provider in _PROVIDERS:
        for mid in await _list_provider_models(provider):
            if mid not in seen:
                seen.add(mid)
                out.append(mid)
    return out
