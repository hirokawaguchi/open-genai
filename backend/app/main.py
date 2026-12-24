"""Open GENAI ローカルバックエンド (FastAPI)。

デジタル庁 源内 Web (genai-web) が呼び出すクラウド API
(genU API / Team Access Control API / Lambda ストリーム) を、
ローカル LLM (Ollama) 向けに最小実装で代替する。

- 認証は行わない（ローカル前提。フロント側でダミー化済み）。
- チャット履歴は SQLite に保存。
- チーム / AI アプリ (exApp) 系はローカルでは未対応のため空応答を返す。
"""

from __future__ import annotations

import asyncio
import sqlite3
import base64
import csv
import hashlib
import hmac
import html
import io
import json
import os
import re
import time
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, unquote, urlparse

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)

from app.exapp_history import async_history_inputs, history_inputs
from shared import ssrfguard

from . import wm_gate
from . import (
    account_rate,
    audit,
    auth,
    browser_relay,
    diagram_supplement,
    exapp_async,
    image_supplement,
    filesig,
    image_gen,
    mail_attach,
    intauth,
    talk_access,
    talk_agent,
    talk_bridge,
    talk_exec,
    calendar_overlay,
    llm,
    ngwords,
    objstore,
    access_split,
    artifact_delivery,
    notices,
    office_copilot,
    office_image,
    ops_login,
    portal_login,
    policy,
    security_warn,
    service_tokens,
    sessions,
    storage,
    teams_store,
    think_text,
    titlegen,
    websearch,
    whisper_file,
    whisper_live,
    whisper_live_http,
)

# ファイル添付の保存先と、ブラウザから見たバックエンドの公開 URL
FILES_DIR = os.environ.get("FILES_DIR", "/data/files")
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000")

# チャットタイトル生成方式: "heuristic"（既定・LLM 不使用）/ "llm"
TITLE_MODE = os.environ.get("TITLE_MODE", "heuristic").strip().lower()

# リバースプロキシが /api を除去して転送する場合の公開 API パス prefix（SAML Recipient 検証用）
PUBLIC_API_PATH_PREFIX = os.environ.get("PUBLIC_API_PATH_PREFIX", "/api").rstrip("/")

# ログイン後に戻るフロントエンド URL
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:5173").rstrip("/")

# 認証不要のパス
# /health は完全一致のみ（/health/details は JWT 必須）。
# /files/ は Authorization を付けられない img/PUT 用。認可は HMAC クエリで行う。
# /ssh/ws と /browser/ws と /browser/audio と /whisper/live はブラウザが Upgrade に Authorization を付けられない。JWT は accept 後の最初の JSON で検証する。
PUBLIC_EXACT_PATHS = frozenset({"/health", "/ssh/ws", "/browser/ws", "/browser/audio", "/whisper/live", "/worldmonitor/gate", "/office/gate"})
PUBLIC_PATH_PREFIXES = (
    "/auth/",
    "/files/",
    "/docs",
    "/openapi.json",
    "/redoc",
    # 定型の受付鍵だけで呼ぶ。画面のボタンはログイン側の /nishukan/templates/.../arrivals。
    "/nishukan/arrivals/",
    "/tasklog/arrivals/",
    # Google / Outlook が秘密トークン付き ICS を取りに来る。ログインは求めない。
    "/calendar/feeds/",
)


def _is_public_path(path: str) -> bool:
    if path in PUBLIC_EXACT_PATHS:
        return True
    return any(path.startswith(p) for p in PUBLIC_PATH_PREFIXES)

# RAG「AI アプリ」連携先（外部マイクロサービス）
RAG_APP_URL = os.environ.get("RAG_APP_URL", "http://rag-app:8001/invoke")
RAG_API_KEY = os.environ.get("RAG_API_KEY", "local-rag-key")

# 監査ログ参照「AI アプリ」連携先（管理者限定）
AUDIT_APP_URL = os.environ.get("AUDIT_APP_URL", "http://audit-app:8005/invoke")

# 利用者一括管理「AI アプリ」連携先（管理者限定）
USERMGMT_APP_URL = os.environ.get("USERMGMT_APP_URL", "http://usermgmt-app:8006/invoke")

# モデル利用制御「AI アプリ」連携先（管理者限定）
MODELPOLICY_APP_URL = os.environ.get(
    "MODELPOLICY_APP_URL", "http://modelpolicy-app:8007/invoke"
)

# 禁止ワード/機密情報 入力制限「AI アプリ」連携先（管理者限定）
NGWORD_APP_URL = os.environ.get("NGWORD_APP_URL", "http://ngword-app:8008/invoke")

# プロンプトテンプレート「AI アプリ」連携先（全ユーザー利用可）
PROMPT_APP_URL = os.environ.get("PROMPT_APP_URL", "http://prompt-app:8009/invoke")

# 日程調整（Compose profiles: ["chosei"] でオプション起動。未起動時は専用ページが案内を出す）
# 実 API は /chosei/* プロキシ。endpoint 末尾の /invoke はヘルスチェック導出用（実体なし可）。
CHOSEI_APP_URL = os.environ.get("CHOSEI_APP_URL", "http://chosei-app:8010/invoke")
CHOSEI_PUBLIC_ENDPOINT = (os.environ.get("CHOSEI_PUBLIC_ENDPOINT") or "").rstrip("/")
# 書類領域分割チェック（Compose profiles: ["doccheck"]）
DOCCHECK_APP_URL = os.environ.get("DOCCHECK_APP_URL", "http://doccheck-app:8011/invoke")
DOCCHECK_PUBLIC_ENDPOINT = (os.environ.get("DOCCHECK_PUBLIC_ENDPOINT") or "").rstrip("/")
# フォーム（Compose profiles: ["patchform"]）。実 API は /patchform/* プロキシ。
PATCHFORM_APP_URL = os.environ.get("PATCHFORM_APP_URL", "http://patchform-app:8012/invoke")
PATCHFORM_PUBLIC_ENDPOINT = (os.environ.get("PATCHFORM_PUBLIC_ENDPOINT") or "").rstrip("/")
# 台帳（Compose profiles: ["ledger"]）。実 API は /ledger/* プロキシ。
LEDGER_APP_URL = os.environ.get("LEDGER_APP_URL", "http://ledger-app:8023/invoke")
# procureTech Navigator（Compose profiles: ["procuretech-navigator"]）。実 API は /procuretech-navigator/* プロキシ。
PROCURETECH_APP_URL = os.environ.get(
    "PROCURETECH_APP_URL", "http://procuretech-navigator-app:8014/invoke"
)
# 更新版 xlsx を SeaweedFS(S3 互換) 経由で配信するか。有効かつ objstore 構成済みのときのみ、
# 署名付き URL を返す（未構成・失敗時は直接ダウンロードにフォールバック）。
PROCURETECH_DOWNLOAD_VIA_S3 = os.environ.get(
    "PROCURETECH_DOWNLOAD_VIA_S3", ""
).strip().lower() in ("1", "true", "yes", "on")
# Markdown エディタ。実 API は /procuretech-editor/* プロキシ。
PROCURETECH_EDITOR_APP_URL = os.environ.get(
    "PROCURETECH_EDITOR_APP_URL", "http://procuretech-editor-app:8015/invoke"
)
# Web SSH（Compose profiles: ["ssh"]）。実 API は /ssh/* と /ssh/ws。
SSH_APP_URL = os.environ.get("SSH_APP_URL", "http://ssh-app:8018/invoke")
# Web ブラウザ（Compose profiles: ["browser"]）。実 API は /browser/* と /browser/ws と /browser/audio。
BROWSER_APP_URL = os.environ.get("BROWSER_APP_URL", "http://browser-app:8024/invoke")

# ワールドモニター（Compose profiles: ["worldmonitor"]）。UI は /worldmonitor。
# 実体は別コンテナ。/health は無いので到達確認は sidecar。endpoint の /invoke は導出用。
WORLDMONITOR_UPSTREAM = os.environ.get(
    "WORLDMONITOR_UPSTREAM", "http://worldmonitor:8080"
).rstrip("/")
# オフィス（Compose profiles: ["office"]）。UI は /office。実体は静的なブラウザー版。
# endpoint の /invoke はヘルスチェック導出用（実体なし）。到達確認は /health。
OFFICE_UPSTREAM = os.environ.get("OFFICE_UPSTREAM", "http://office:8080").rstrip("/")
# 文書生成（procuretech-generate-app）。チャットの PowerPoint 書き出しが /compose を使う。
# /invoke はヘルスチェック導出用。到達確認は /health。
GENERATE_APP_URL = os.environ.get(
    "PROCURETECH_GENERATE_APP_URL", "http://procuretech-generate-app:8016"
).rstrip("/")
GENERATE_APP_API_KEY = os.environ.get("EDITOR_COMPOSE_API_KEY") or os.environ.get(
    "GENERATE_API_KEY", ""
)
# 戦国国取り（Compose profiles: ["sengoku"] でオプション起動。お遊びのシミュレーションゲーム）。
# 実 API は /sengoku/* プロキシ。endpoint 末尾の /invoke はヘルスチェック導出用（実体なし可）。
SENGOKU_APP_URL = os.environ.get("SENGOKU_APP_URL", "http://sengoku-app:8019/invoke")

# 二週間の仕事（Compose profiles: ["nishukan"]）。画面は Tasklog の期枠ビューへ移した。
NISHUKAN_APP_URL = os.environ.get("NISHUKAN_APP_URL", "http://nishukan-app:8020/invoke")
# Tasklog（Compose profiles: ["tasklog"]）。実 API は /tasklog/*。期枠の受付 URL /nishukan/arrivals/ もここへ届く。
TASKLOG_APP_URL = os.environ.get("TASKLOG_APP_URL", "http://tasklog-app:8024/invoke")
# 研修 LMS（Compose profiles: ["lms"]）。実 API は /lms/* プロキシ。
LMS_APP_URL = os.environ.get("LMS_APP_URL", "http://lms-app:8021/invoke")
# 自治体予算（Compose profiles: ["budget"]）。実 API は /budget/* プロキシ。
BUDGET_APP_URL = os.environ.get("BUDGET_APP_URL", "http://budget-app:8022/invoke")
# メール（Compose profiles: ["mail"]）。実 API は /mail/* プロキシ。
MAIL_APP_URL = os.environ.get("MAIL_APP_URL", "http://mail-app:8025/invoke")
# トーク（Compose profiles: ["talk"]）。実 API は /talk/* プロキシ。
TALK_APP_URL = os.environ.get("TALK_APP_URL", "http://talk-app:8026/invoke")
# 文書比較（Compose profiles: ["docdiff"]）。実 API は /docdiff/* プロキシ。
DOC_DIFF_APP_URL = os.environ.get("DOC_DIFF_APP_URL", "http://docdiff-app:8027/invoke")
# 保育所入所選考（Compose profiles: ["hoiku"]）。実 API は /hoiku/* プロキシ。
HOIKU_APP_URL = os.environ.get("HOIKU_APP_URL", "http://hoiku-app:8030/invoke")
# カレンダー（Compose profiles: ["calendar"]）。実 API は /calendar/* プロキシ。
CALENDAR_APP_URL = os.environ.get("CALENDAR_APP_URL", "http://calendar-app:8028/invoke")
CALENDAR_PUBLIC_ENDPOINT = (os.environ.get("CALENDAR_PUBLIC_ENDPOINT") or "").rstrip("/")
# 公用文点検（Compose profiles: ["kouyoubun"]）。実 API は /kouyoubun/* プロキシ。
KOYOUBUN_APP_URL = os.environ.get("KOYOUBUN_APP_URL", "http://kouyoubun-app:8029/invoke")

# ノートブック。実 API は /notebook/* プロキシ（旧 /procuretech-hearing/* はエイリアス）。
NOTEBOOK_APP_URL = (
    os.environ.get("NOTEBOOK_APP_URL")
    or os.environ.get("PROCURETECH_HEARING_APP_URL")
    or "http://notebook-app:8017/invoke"
)
PROCURETECH_HEARING_APP_URL = NOTEBOOK_APP_URL
PATCHFORM_SERVICE_USER = "service"
_PATCHFORM_SERVICE_PATHS = re.compile(
    r"^/patchform/(?:procedures(?:/[^/]+(?:/(?:applications|export))?)?|applications/[^/]+(?:/export)?)$"
)

# 管理者(SystemAdminGroup)のみに一覧表示・実行を許可する exApp
# （共有ナレッジの管理系は共通チーム上だが管理者限定）
ADMIN_ONLY_EXAPP_IDS = {
    "audit",
    "usermgmt",
    "modelpolicy",
    "ngword",
    "rag-manage",  # 旧統合管理（移行後も残っていれば制限）
    "rag-tags",
    "rag-register",
    "rag-maintain",
}

COMMON_TEAM_ID = teams_store.COMMON_TEAM_ID
# 管理者向けアプリ（監査/利用者一括/モデル制御/入力制限/RAGナレッジ管理）専用チーム
ADMIN_TEAM_ID = teams_store.ADMIN_TEAM_ID

# RAG の検索/管理フォームは rag-app の /schema で動的生成する（タグ/ドキュメントを
# 選択式に）。そのため exApp の placeholder は空、config に dynamic_schema/rag_role を持たせる。


# 共通チームに既定で登録する RAG「検索」アプリ（全員向け・検索専用）
RAG_SEED: dict[str, Any] = {
    "exAppId": "rag",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "ナレッジ検索",
    "endpoint": RAG_APP_URL,
    "apiKey": RAG_API_KEY,
    "config": '{"dynamic_schema": true, "rag_role": "search"}',
    "placeholder": "",
    "description": "共有ナレッジを検索し、根拠となるドキュメントとともに回答します（検索専用）。",
    "howToUse": (
        "## このアプリでできること\n\n"
        "組織で共有しているナレッジ（登録済みの資料・URL）を検索し、"
        "根拠となる該当箇所を引用しながら回答します。一般的なチャットと違い、"
        "**登録済みの資料に基づいた回答**が得られます。\n\n"
        "## 操作手順\n\n"
        "1. 「質問」に知りたいことを入力します（例:「育児休業の申請期限は？」）。\n"
        "2. 必要に応じて「タグ」で対象を絞り込みます（後述）。\n"
        "3. 「参照件数」で根拠として参照する件数を調整します（既定4件）。\n"
        "4. 「実行」を押すと、回答と根拠ドキュメントが表示されます。\n\n"
        "## 各項目\n\n"
        "- **質問**: 自然文で入力できます。具体的に書くほど精度が上がります。\n"
        "- **タグ**: 指定するとそのタグの資料だけを検索します"
        "（複数選択可・未指定なら**タグ付き資料全体**。タグ未付与は対象外）。\n"
        "- **検索方式**: 手動選択はありません。"
        "対象資料の全文がコンテキストに収まる場合は全文、"
        "すべて構造化済みならハイブリッド、非構造化を含む場合はベクトルを自動選択します。\n"
        "- **参照件数**: 多いほど広く探します（1〜10。全文モードでは文書単位）。\n\n"
        "## こんなときは\n\n"
        "- ヒットしない: タグ付きで登録されているか、「ナレッジ管理」で確認。\n"
        "- 資料の追加・分類・一覧・削除・タグ付け替え: アカウントメニューの"
        "**「ナレッジ管理」**（専用ページ）で行います。\n"
    ),
    "copyable": False,
    "status": "published",
}

# 注: 共有ナレッジのタグ管理・ドキュメント登録・ドキュメント管理は、汎用 exApp を廃止し
# 専用ページ /knowledge に統合済み（旧 rag-tags / rag-register / rag-maintain）。


def _builtin_seed(
    ex_app_id: str,
    name: str,
    description: str,
    how_to_use: str,
    route: str,
) -> dict[str, Any]:
    """源内の汎用／専用ページを、共通アプリ編集のカタログとして登録する。"""
    return {
        "exAppId": ex_app_id,
        "teamId": COMMON_TEAM_ID,
        "exAppName": name,
        "endpoint": f"http://127.0.0.1/builtin/{ex_app_id}",
        "apiKey": "",
        "config": json.dumps({"builtin": True, "route": route}, ensure_ascii=False),
        "placeholder": "",
        "description": description,
        "howToUse": how_to_use,
        "copyable": False,
        "status": "published",
    }


CHAT_SEED = _builtin_seed(
    "chat",
    "チャット",
    "着想や整理のための壁打ち",
    (
        "## このアプリでできること\n\n"
        "着想や整理のための壁打ちに使います。質問やメモを入力すると、"
        "生成AIが返答します。\n\n"
        "## 操作手順\n\n"
        "1. 下部の入力欄に質問や整理したい内容を書きます。\n"
        "2. 必要ならファイルを添付します。\n"
        "3. 送信すると会話が始まります。続きも同じ画面で聞けます。\n"
    ),
    "/chat",
)
GENERATE_SEED = _builtin_seed(
    "generate",
    "文章を生成",
    "手元の情報をもとに文章を作成",
    (
        "## 想定用途\n\n"
        "ビジネスメールや記事などの文章をAIが代行して作成できます。"
        "文書のドラフティングに役立ちます。\n\n"
        "## 操作方法\n\n"
        "文章の元になる情報と、文章の形式を入力して実行します。"
        "利用するAIモデルは画面上部で選べます。\n"
    ),
    "/generate",
)
TRANSLATE_SEED = _builtin_seed(
    "translate",
    "翻訳",
    "手元の文章を他の言語に翻訳",
    (
        "## 想定用途\n\n"
        "文章を英語／日本語／中国語／韓国語／フランス語／スペイン語／ドイツ語の"
        "いずれかに翻訳できます。カジュアルな文体などの指定もできます。\n\n"
        "## 操作方法\n\n"
        "翻訳したい文章だけを入力し、言語を選んで実行します。"
        "「翻訳して」といった指示は不要です。\n"
    ),
    "/translate",
)
IMAGE_SEED = _builtin_seed(
    "image",
    "画像を生成",
    "プロンプトから資料用の挿絵やイメージ案を作成",
    (
        "## このアプリでできること\n\n"
        "プロンプト（文章）から画像を生成します。資料の挿絵やイメージ案、"
        "たたき台づくりに役立ちます。画像生成サーバが止まっているときは"
        "メニューに出ません。\n\n"
        "## 操作方法\n\n"
        "入力欄に生成したい画像の内容を書いて送信します（英語推奨・具体的に）。\n"
    ),
    "/image",
)
DIAGRAM_SEED = _builtin_seed(
    "diagram",
    "ダイアグラムを生成",
    "テキストからフローチャートやマインドマップを作成",
    (
        "## 想定用途\n\n"
        "文章を元に、フローチャート／円グラフ／マインドマップなどの"
        "ダイアグラムを生成できます。\n\n"
        "## 操作方法\n\n"
        "図にしたい文章を入力して実行します。生成された図の正確性は"
        "利用者が確認してください。\n"
    ),
    "/diagram",
)
KNOWLEDGE_SEED = _builtin_seed(
    "knowledge",
    "ナレッジ管理",
    "共有・所属チームの資料を登録／管理（検索は「ナレッジ検索」）",
    (
        "## このアプリでできること\n\n"
        "共有ナレッジや所属チームの資料を登録・分類・管理します。"
        "検索は「ナレッジ検索」アプリから行います。\n\n"
        "## 操作方法\n\n"
        "対象スコープを選び、ドキュメント管理／登録／タグ管理のタブで操作します。\n"
    ),
    "/knowledge",
)


# 文字起こし(Whisper) AI アプリ
WHISPER_APP_URL = os.environ.get("WHISPER_APP_URL", "http://whisper-app:8002/invoke")
# 受け付けてすぐ返し、本体はバックグラウンドで待つ。前段が応答待ちを数十秒で切るため。
WHISPER_JOB_TIMEOUT = 3600.0
WHISPER_PROGRESS = "文字起こしを実行しています。完了まで数分かかることがあります。"
WHISPER_ACCEPTED_MESSAGE = (
    "文字起こしを開始しました。この案件のまま待つか、あとで案件一覧から開いてください。"
)
WHISPER_INTERRUPTED_MESSAGE = "処理が中断されました。再度実行してください。"
_whisper_tasks: set[asyncio.Task[None]] = set()
_async_exapp_tasks: set[asyncio.Task[None]] = set()
# アップロード欄の表示は audio/* / video/* で代表的な案内に縮約する。
# 拡張子は使い方の表にある形式を落とさないためのフォールバック。
_WHISPER_ACCEPT = (
    "audio/*,video/*,"
    ".mp3,.wav,.m4a,.aac,.flac,.ogg,.mp4,.webm,"
    ".opus,.wma,.aiff,.aif,.amr,.3gp,.mkv,.mov,.avi,.mpeg,.mpg"
)
_WHISPER_FORM = (
    '{'
    '"audio":{"type":"file","title":"音声・動画ファイル",'
    '"desc":"文字起こしする音声または動画を添付してください。動画は音声だけを送ります（送るデータは目安180MBまで）。'
    '代表例: mp3 / wav / m4a / mp4 / webm。対応形式の一覧は使い方を参照。",'
    f'"accept":"{_WHISPER_ACCEPT}","multiple":false,"required":true}},'
    '"language":{"type":"select","title":"言語",'
    '"items":[{"title":"自動判定","value":"auto"},{"title":"日本語","value":"ja"},'
    '{"title":"英語","value":"en"}],"default_value":"auto"}'
    '}'
)
WHISPER_SEED: dict[str, Any] = {
    "exAppId": "whisper",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "文字起こし",
    "endpoint": WHISPER_APP_URL,
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": _WHISPER_FORM,
    "description": "音声・動画ファイル、またはマイクの音声をテキストに書き起こします。",
    "howToUse": (
        "## このアプリでできること\n\n"
        "会議やインタビューの録音などの音声・動画をテキストに書き起こします。"
        "画面では、使える方式だけを選べます。\n\n"
        "- ファイルから（ローカル処理）: このサーバーの中で処理します。添付した音声はクラウドに送りません。\n"
        "- ファイルから（クラウド処理）: 棟の管理で許可され、OpenAI の API キーがあるときだけ選べます。"
        "選んだときだけ、添付した音声を OpenAI（gpt-transcribe）へ送ります。\n"
        "- マイクから（リアルタイム処理）: API キーがあり、棟の管理で許可しているときだけ選べます。"
        "マイクの音声はクラウドAI（海外リージョン）へ送信されます。\n\n"
        "実際に読める形式は、PyAV の同梱 FFmpeg がデコードできるものが上限です。"
        "実務上は次が通ります。\n\n"
        "### 音声\n\n"
        "| 形式 | 拡張子の例 | 備考 |\n"
        "| --- | --- | --- |\n"
        "| MP3 | `.mp3` | 問題なく読める |\n"
        "| WAV / PCM | `.wav` | 問題なく読める |\n"
        "| FLAC | `.flac` | 問題なく読める |\n"
        "| AAC | `.aac` | 問題なく読める |\n"
        "| M4A / MP4音声 | `.m4a`, `.mp4` | AAC / ALAC が多い |\n"
        "| Ogg Vorbis | `.ogg` | 問題なく読める |\n"
        "| Opus | `.opus`, `.ogg` | 問題なく読める |\n"
        "| WMA | `.wma` | だいたい読める |\n"
        "| AIFF | `.aiff`, `.aif` | だいたい読める |\n"
        "| AMR | `.amr`, `.3gp` | 電話音声。読めることが多い |\n\n"
        "### 動画（音声トラックを抽出）\n\n"
        "| 形式 | 拡張子の例 |\n"
        "| --- | --- |\n"
        "| MP4 | `.mp4` |\n"
        "| WebM | `.webm` |\n"
        "| MKV | `.mkv` |\n"
        "| MOV | `.mov` |\n"
        "| AVI | `.avi` |\n"
        "| MPEG | `.mpeg`, `.mpg` |\n\n"
        "動画でも、中に音声があれば文字起こしできます。\n\n"
        "## 操作手順\n\n"
        "1. 「案件一覧」で名前を付けて案件を作成します。\n"
        "2. 開いた案件で方式を選びます。選択肢が1つのときは、そのまま音声を入れます。\n"
        "3. 言語を選び、ファイルを読み込むか、マイクで開始します"
        "（代表例: mp3 / wav / m4a / mp4 / webm。対応形式の一覧は上記）。\n"
        "4. 結果はその案件の中に残ります。画面を離れても、一覧から開き直せます。\n\n"
        "ローカル処理の結果にはタイムスタンプが付きます。"
        "クラウド処理とマイクには、発話ごとの時刻と話者分離はありません。"
        "クラウドで録音を分割したときは、区間の見出しだけが付きます。\n\n"
        "マイクは「停止」すると結果が利用履歴に残ります。\n\n"
        "## コツ・注意\n\n"
        "- 長い音声は処理に時間がかかります。区切って投入すると安定します。\n"
        "- 送るデータは 180MB までです。動画は音声だけを送るので、映像が大きくても受けられます。音声そのものが 180MB を超えるときや、音声を取り出せない形式のときは、分割してください。\n"
        "- 雑音が少なくクリアな音声ほど精度が上がります。\n"
        "- 固有名詞や専門用語は誤変換されることがあります。結果は必ず確認してください。\n"
        "- 文字起こし結果はコピーして、そのままチャットで要約・議事録化に使えます。"
    ),
    "copyable": False,
    "status": "published",
}

# 監査ログ参照(Audit) AI アプリ（管理者限定）
# 「使い方」はページ上部の howToUse に統一（操作プルダウンには含めない）。検索専用フォーム。
_AUDIT_FORM = (
    '{'
    '"userId":{"type":"text","title":"ユーザーID（任意）",'
    '"desc":"特定ユーザー(sub または email)で絞り込み。"},'
    '"action_filter":{"type":"select","title":"アクション種別（任意）",'
    '"items":[{"title":"すべて","value":"all"},'
    '{"title":"チャットメッセージ","value":"chat.message"},'
    '{"title":"推論ストリーム","value":"predict.stream"},'
    '{"title":"AIアプリ実行","value":"exapp.invoke"},'
    '{"title":"ログイン","value":"auth.login"},'
    '{"title":"APIアクセス","value":"api.access"}],'
    '"default_value":"all"},'
    '"q":{"type":"text","title":"キーワード（任意）",'
    '"desc":"入力/出力内容の部分一致。"},'
    '"from_date":{"type":"text","title":"開始日（任意）","desc":"YYYY-MM-DD（UTC）"},'
    '"to_date":{"type":"text","title":"終了日（任意）","desc":"YYYY-MM-DD（UTC）"},'
    '"limit":{"type":"number","title":"表示件数","default_value":50,"min":1,"max":500}'
    '}'
)
AUDIT_SEED: dict[str, Any] = {
    "exAppId": "audit",
    "teamId": ADMIN_TEAM_ID,
    "exAppName": "監査ログ参照（管理者限定）",
    "endpoint": AUDIT_APP_URL,
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": _AUDIT_FORM,
    "description": "利用状況/内容の監査ログを検索します（システム管理者のみ）。",
    "howToUse": (
        "## このアプリでできること（管理者）\n\n"
        "誰が・いつ・どの機能を使ったか（チャット送信、推論、AIアプリ実行、ログイン、"
        "APIアクセス等）の監査ログを検索します。読み取り専用で、ログは改変されません。\n\n"
        "## 操作手順\n\n"
        "1. 必要な条件を入力します（すべて任意。未入力なら直近の全件を新しい順に表示）。\n"
        "2. 「実行」を押すと、条件に一致するログが一覧表示されます。\n\n"
        "## 絞り込み条件\n\n"
        "- **ユーザーID**: 特定利用者（メール または sub）で絞り込み。\n"
        "- **アクション種別**: チャットメッセージ／推論ストリーム／AIアプリ実行／ログイン／APIアクセス。\n"
        "- **キーワード**: 入力・出力内容の部分一致。\n"
        "- **開始日／終了日**: `YYYY-MM-DD`（UTC）で期間を指定。\n"
        "- **表示件数**: 1〜500件（既定50）。\n\n"
        "## 注意\n\n"
        "- 監査ログには入力・出力の本文が含まれる場合があります。取り扱いに注意してください。\n"
        "- 全文取得やCSVエクスポートは管理API `GET /admin/audit-logs`(/export) を利用します。"
    ),
    "copyable": False,
    "status": "published",
}

# 利用者一括管理(User Management) AI アプリ（管理者限定）
_USERMGMT_FORM = (
    "{\"operation\":{\"type\":\"select\",\"title\":\"操作\",\"desc\":\"一覧表示、または CSV のドライラン／適用。まずドライランで内容を確認してく"
    "ださい。\",\"items\":[{\"title\":\"ユーザ一覧（表示のみ）\",\"value\":\"list\"},{\"title\":\"ドライラン（変更しない）\",\"value\":\"dry"
    "_run\"},{\"title\":\"適用（Keycloakに反映）\",\"value\":\"apply\",\"confirm\":\"CSVの内容をKeycloakに反映します（利用者の作成・"
    "更新・削除を含む）。削除は元に戻せません。ドライランで確認済みですか？\"}],\"default_value\":\"list\"},\"search\":{\"type\":\"text\",\"ti"
    "tle\":\"検索（一覧用・任意）\",\"desc\":\"ユーザ一覧時のみ有効。username / email / 氏名の部分一致。\"},\"limit\":{\"type\":\"number"
    "\",\"title\":\"表示件数（一覧用）\",\"default_value\":200,\"min\":1,\"max\":1000},\"files\":{\"type\":\"file\",\"titl"
    "e\":\"CSVファイル\",\"desc\":\"見出し: action,username,email,firstName,lastName,name,password,groups,en"
    "abled（一覧表示時は不要）\",\"accept\":\".csv,.txt\",\"multiple\":false},\"csv_text\":{\"type\":\"textarea\",\"tit"
    "le\":\"CSV（貼り付け・任意）\",\"desc\":\"ファイルの代わりにCSVを直接貼り付けても可（一覧表示時は不要）。\"}}"
)
USERMGMT_SEED: dict[str, Any] = {
    "exAppId": "usermgmt",
    "teamId": ADMIN_TEAM_ID,
    "exAppName": "利用者一括管理（管理者限定）",
    "endpoint": USERMGMT_APP_URL,
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": _USERMGMT_FORM,
    "description": "利用者の一覧、登録、変更、および CSV による一括処理ができます。",
    "howToUse": (
        "## この画面でできること\n\n"
        "利用者を一覧し、登録・変更できます。CSV での一括処理もできます。\n\n"
        "## 原則\n\n"
        "1. **人はメールアドレスで一人です。** ログイン名は入り方、氏名は表示名です。\n"
        "2. **メールアドレスとログイン名は、登録後は変えません。** アドレスを変えるときは、新しい人として登録します。\n"
        "3. **所属は、主所属が一つで、ほかの棟は招待です。** 管理者にするかどうかは、棟ごとに付けます。\n"
        "4. **変更できるのは、氏名、権限、有効か無効か、パスワードです。** いま開いている棟の所属者だけを、この画面で扱います。\n\n"
        "## 利用者一覧\n\n"
        "1. 検索と表示件数を指定します。\n"
        "2. 各行の「変更」から、姓・名・権限グループ・有効状態を更新できます。"
        "初期パスワードは、入力したときだけ変わります。\n"
        "3. ログイン名とメールアドレスは表示だけです。\n\n"
        "## 利用者登録\n\n"
        "ユーザー名、メールアドレス、姓は必須です。名は空でも登録できます。\n\n"
        "## CSV\n\n"
        "見出し例:\n\n"
        "```\n"
        "action,username,email,lastName,firstName,password,groups,enabled\n"
        "create,yamada,yamada@example.com,山田,太郎,Passw0rd!,UserGroup,true\n"
        "```\n\n"
        "- **action**: `create` / `update` / `delete` / `upsert`（既定）。\n"
        "- **username**: 必須。ログイン名。登録後は変えません。\n"
        "- **email**: 必須。人を指すキーです。既存の人の行では、今のメールアドレスをそのまま書きます。違うアドレスの行は拒否されます。\n"
        "- **lastName / firstName**: 姓・名。`name` に「山田 太郎」と書いても分けられます。\n"
        "- **password**: 新規の初期パスワード。更新時は変えたいときだけ。\n"
        "- **groups**: `UserGroup` など。`;` か `,` 区切り。画面の「変更」だけ権限グループを入れ替えます。"
        "CSV はグループを足すだけで、外しません。\n"
        "- **enabled**: `true` / `false`。\n\n"
        "削除は元に戻せません。先にドライランで確認してください。"
        "パスワード列を含む CSV の保管には注意してください。"
    ),
    "copyable": False,
    "status": "published",
}

# モデル利用制御(Model Policy) AI アプリ（管理者限定）
# 構造化フォームは modelpolicy-app の /schema が現在ポリシーをプレフィルして生成する。
# 利用可能モデルID一覧は backend が x-available-models で渡す。placeholder は空・dynamic_schema。
MODELPOLICY_SEED: dict[str, Any] = {
    "exAppId": "modelpolicy",
    "teamId": ADMIN_TEAM_ID,
    "exAppName": "モデル利用制御（管理者限定）",
    "endpoint": MODELPOLICY_APP_URL,
    "apiKey": RAG_API_KEY,
    "config": '{"dynamic_schema": true}',
    "placeholder": "",
    "description": "チームごとに使用可能な LLM を管理者が設定します（システム管理者のみ）。",
    "howToUse": (
        "## 使い方\n\n"
        "利用可能な LLM をチーム単位で制御します（backend が推論時に、利用者の所属チームで強制）。\n\n"
        "- 「操作」で「設定を保存」を選ぶと、現在の設定が入力欄にプレフィルされます。\n"
        "- 「全ユーザー共通で許可するモデル」は1行に1つのモデルIDで入力します。\n"
        "- 「チーム別の追加許可」は「チーム名: モデルID,モデルID」を1行に1チームで入力します。\n"
        "- 利用者は所属する各チームの許可モデルの和集合を使えます。\n"
        "- 保存時に確認ダイアログが表示されます。システム管理者は常に全モデル利用可能です。\n"
    ),
    "copyable": False,
    "status": "published",
}

# 禁止ワード/機密情報 入力制限(NG-Word) AI アプリ（管理者限定）
# 構造化フォームは ngword-app の /schema が現在ルールをプレフィルして生成する。
# そのため placeholder は空、config で動的スキーマを有効化する。
NGWORD_SEED: dict[str, Any] = {
    "exAppId": "ngword",
    "teamId": ADMIN_TEAM_ID,
    "exAppName": "入力制限（禁止ワード・機密情報／管理者限定）",
    "endpoint": NGWORD_APP_URL,
    "apiKey": RAG_API_KEY,
    "config": '{"dynamic_schema": true}',
    "placeholder": "",
    "description": "禁止ワード・機密情報の入力制限ルールを管理者が設定します（システム管理者のみ）。",
    "howToUse": (
        "## 使い方\n\n"
        "入力（チャット/AIアプリ）に対する禁止ワード・機密情報の制限を設定します。\n"
        "backend が推論前段で入力を検査し、該当時はブロックします。\n\n"
        "- 「操作」で「設定を保存」を選ぶと、現在の設定が入力欄にプレフィルされます。\n"
        "- **マイナンバー検査**: 検査用数字が一致する12桁のみブロック"
        "（単なる12桁数字や UUID では止めません）。\n"
        "- 禁止ワード・その他の機密パターンは1行に1件で入力します。\n"
        "- 保存時に確認ダイアログが表示されます。\n\n"
        "> 管理系アプリ（本アプリ等）の実行は制限対象外です。\n"
    ),
    "copyable": False,
    "status": "published",
}

# プロンプトテンプレート(Prompt) AI アプリ（全ユーザー利用可）
# OpenGENAI exApp Form Spec v1 に対応。フォームは prompt-app の /schema・/resolve が
# リアクティブに生成する（操作に応じた項目の出し分け・テンプレの選択式・変数入力欄の
# 自動生成・組み上がりプレビュー）。そのため placeholder は空、config で動的スキーマを有効化。
PROMPT_SEED: dict[str, Any] = {
    "exAppId": "prompt",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "プロンプトテンプレート",
    "endpoint": PROMPT_APP_URL,
    "apiKey": RAG_API_KEY,
    "config": '{"dynamic_schema": true}',
    "placeholder": "",
    "description": "標準テンプレートの利用や、個人/チーム共有テンプレートの作成ができます。選ぶとチャットへ流し込めます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 「操作」で「使う／一覧／作成／削除」を選ぶと、それに応じた項目だけが表示されます。\n"
        "- 「使う」ではテンプレートを一覧から選ぶと、本文の `{{変数}}` に応じた入力欄が自動で出ます。"
        "入力するとプレビューに組み上がったプロンプトが表示され、そのまま**チャットで開く**ことができます。\n"
        "- 「作成」で個人／チーム共有／全体公開のテンプレートを追加できます（標準は管理者のみ）。\n"
        "- 「共有範囲」の「チーム共有」は自分の所属チームから選べます。全体公開は全利用者に見えます。\n"
    ),
    "copyable": False,
    "status": "published",
}

# 日程調整（共通アプリ）。UI は専用ページ /chosei。Compose profile `chosei` 未起動時は
# /health 失敗で一覧非表示。endpoint はヘルスチェック用（実 API は /chosei/* プロキシ）。
CHOSEI_SEED: dict[str, Any] = {
    "exAppId": "chosei",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "日程調整",
    "endpoint": (
        CHOSEI_APP_URL
        if CHOSEI_APP_URL.endswith("/invoke")
        else CHOSEI_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "庁内利用者と外部参加者の日程を調整します。共有 URL からログインなしで回答できます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 「新しいイベント」を押し、集まりの名前と候補の日時を入れます。"
        "説明、作成者名、暗証番号は、必要なときだけ入れてください。\n"
        "- 「来週の火曜の午後」のように書くと、候補の日時を下書きできます。"
        "出た候補は、確認して直してから作ります。\n"
        "- できたリンクを、出欠を聞きたい人へ送ります。"
        "相手はログインせず、候補ごとに ○（参加できる）、△（検討中）、×（難しい）で答えられます。\n"
        "- 一覧の「開く」から、ログインしたまま自分の予定を答えることもできます。"
        "誰が来られるかは、イベントを開くと表で見られます。\n"
        "- リンクを開けない相手には、イベント画面のリンクファイルを渡してください。別の端末で開けます。\n"
        "- 作ってから 90 日たつと、そのイベントは自動で消えます。\n"
    ),
    "copyable": False,
    "status": "published",
}

# 二週間の仕事（共通アプリ）。UI は専用ページ /nishukan。未起動時は /health 失敗で一覧非表示。
NISHUKAN_SEED: dict[str, Any] = {
    "exAppId": "nishukan",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "二週間の仕事",
    "endpoint": (
        NISHUKAN_APP_URL
        if NISHUKAN_APP_URL.endswith("/invoke")
        else NISHUKAN_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "チームの仕事を２週間単位で区切り、その中で何をどこまでやるかを管理します。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「二週間の仕事」で、チームの所属長・事業・定型を登録します。\n"
        "- 計画の課題を期枠へ入れるのは所属長です。完了は確認項目が揃ったときか、所属長の判定です。\n"
        "- 定常は定型のボタンを一つ押すと今期枠に入ります。外部システムは受付鍵で同じ API を呼びます。\n"
        "- 有効化: `docker compose --profile nishukan up -d` または `COMPOSE_PROFILES=nishukan`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# Tasklog（共通アプリ）。UI は専用ページ /tasklog。期枠ビューが二週間の仕事。
TASKLOG_SEED: dict[str, Any] = {
    "exAppId": "tasklog",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "課題管理",
    "endpoint": (
        TASKLOG_APP_URL
        if TASKLOG_APP_URL.endswith("/invoke")
        else TASKLOG_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "課題を掲げ、ボードとガントで進め、今期の作業としてスプリントに入れます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「課題管理」でプロジェクトを登録し、開きます。\n"
        "- タブで課題、ボード、ガント、Wiki、スプリントを切り替えます。チームはプロジェクト一覧で選んだものをスプリントでも使います。\n"
        "- 課題は表です。キーを開くと、状態、担当者、優先度、開始日、期限日、詳細、コメントを変えます。\n"
        "- 「今期の作業にする」で、その課題を解く作業をチームの今期の箱へ入れます。課題はボードに残ります。\n"
        "- ボードではカードを列へドラッグして状態を変えます。ガントの棒は開始日と期限日です。\n"
        "- Wiki は左に本文、右に検索とタグとページ一覧です。スプリントはチームの14日の箱です。\n"
        "- 件名、詳細、完了条件、Wiki の本文で迷ったときは「案を出す」を押します。欄に入るだけで、保存は別に押します。\n"
        "- 外部システムは、これまでどおり受付鍵で `POST /api/nishukan/arrivals/{定型ID}` を呼びます。\n"
        "- 有効化: `docker compose --profile tasklog up -d` または `COMPOSE_PROFILES=tasklog`。\n"
        "- ファイル、GitHub 連携、ノートブックのエージェントからの操作は、この版にはまだありません。\n"
    ),
    "copyable": False,
    "status": "published",
}

# 研修 LMS（共通アプリ）。UI は専用ページ /lms。未起動時は /health 失敗で一覧非表示。
LMS_SEED: dict[str, Any] = {
    "exAppId": "lms",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "研修",
    "endpoint": (
        LMS_APP_URL
        if LMS_APP_URL.endswith("/invoke")
        else LMS_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "研修動画とテキストをコースにし、受講と実技認定の記録を残します。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「研修」でコースを作り、教材庫へ動画か PDF を置きます。\n"
        "- 教材の本文は「本文」から作ります。PDF はページごと、動画は発話ごとに直して確定します。\n"
        "- 公開したコースを個人またはチームに割り当てます。修了は教材と実技の両方です。\n"
        "- 有効化: `docker compose --profile lms up -d` または `COMPOSE_PROFILES=lms`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# 書類領域分割チェック（共通アプリ）。UI は専用ページ /doccheck。
DOCCHECK_SEED: dict[str, Any] = {
    "exAppId": "doccheck",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "書類読取とチェック",
    "endpoint": (
        DOCCHECK_APP_URL
        if DOCCHECK_APP_URL.endswith("/invoke")
        else DOCCHECK_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "申請書類の領域分割 OCR と分散チェック。専用画面で投入・配信・合意形成できます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「書類読取とチェック」から帳票テンプレートとスキャンを登録します。\n"
        "- 領域ごとに OCR 候補を出し、庁内・外部へチェックを配信します。\n"
        "- 有効化: `docker compose --profile doccheck up -d` または `COMPOSE_PROFILES=doccheck`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# 文書比較（共通アプリ）。UI は専用ページ /docdiff。未起動時は /health 失敗で一覧非表示。
DOC_DIFF_SEED: dict[str, Any] = {
    "exAppId": "docdiff",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "文書比較",
    "endpoint": (
        DOC_DIFF_APP_URL
        if DOC_DIFF_APP_URL.endswith("/invoke")
        else DOC_DIFF_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "新旧の文書を並べ、見出し・段落・表などの差分を確認します。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「文書比較」で、旧版と新版を選びます。左右は Word と PDF のどちらでも構いません。\n"
        "- 差分を選ぶと、該当箇所へ移ります。出力では残す差分を選び、改版履歴を Excel に書き出します。\n"
        "- スキャン画像の PDF は対象外です。文字が取れない PDF は比較を止めます。\n"
        "- 有効化: `docker compose --profile docdiff up -d` または `COMPOSE_PROFILES=docdiff`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# 保育所入所選考（共通アプリ）。UI は専用ページ /hoiku。未起動時は /health 失敗で一覧非表示。
HOIKU_SEED: dict[str, Any] = {
    "exAppId": "hoiku",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "保育所入所選考",
    "endpoint": (
        HOIKU_APP_URL
        if HOIKU_APP_URL.endswith("/invoke")
        else HOIKU_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "申込者データと保育所データから、点数・転園・きょうだい条件を守って入所先を割り当てます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「保育所入所選考」で案件を作り、申込者データと保育所データを入れます。\n"
        "- 申込者は1行が児童1人です。年齢は0〜5、点数は大きいほど優先、希望は保育所IDで書きます。\n"
        "- 転園は在籍保育所IDに今の園を書き、その園は希望に入れません。きょうだいは同じ世帯番号にし、パターン1〜7を揃えます。\n"
        "- データ確認のあと選考し、結果を Excel で保存します。デモデータでも試せます。画面の「データ」に列の意味があります。\n"
        "- 計算は ChilmAI をベースにしています。最終判断は担当者が行います。\n"
        "- 有効化: `docker compose --profile hoiku up -d` または `COMPOSE_PROFILES=hoiku`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# 公用文点検（共通アプリ）。UI は専用ページ /kouyoubun。未起動時は /health 失敗で一覧非表示。
KOYOUBUN_SEED: dict[str, Any] = {
    "exAppId": "kouyoubun",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "公用文点検",
    "endpoint": (
        KOYOUBUN_APP_URL
        if KOYOUBUN_APP_URL.endswith("/invoke")
        else KOYOUBUN_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "公用文の表記を機械で点検し、一意に決まる直しだけを当てます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「公用文点検」の「案件一覧」で案件名を付けて作ります。\n"
        "- 「点検」で本文を貼るか、txt / Markdown / Word / 文字入り PDF を入れ、型を選んで点検します。\n"
        "- 「結果」で指摘を見ます。候補であり、最終判断は人が行います。\n"
        "- 「出力」で一意に決まる表記だけを機械修正し、直した全文を保存します。\n"
        "- この機能は非公式の補助です。自団体の公用文規程を優先してください。\n"
        "- 有効化: `docker compose --profile kouyoubun up -d` または `COMPOSE_PROFILES=kouyoubun`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# フォーム（共通アプリ）。UI は専用ページ /patchform。Compose profile `patchform` 未起動時は
# /health 失敗で一覧非表示。endpoint はヘルスチェック用（実 API は /patchform/* プロキシ）。
PATCHFORM_SEED: dict[str, Any] = {
    "exAppId": "patchform",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "フォーム",
    "endpoint": (
        PATCHFORM_APP_URL
        if PATCHFORM_APP_URL.endswith("/invoke")
        else PATCHFORM_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "庁内・外部向けのオンラインフォーム。専用画面で作成・回答・集計できます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「フォーム」から定義を作成し、共有 URL を配布します。\n"
        "- 庁内利用者はログインしたまま回答できます。外部は公開 URL から回答します。\n"
        "- 有効化: `docker compose --profile patchform up -d` または `COMPOSE_PROFILES=patchform`。\n"
    ),
    "copyable": False,
    "status": "published",
}

LEDGER_SEED: dict[str, Any] = {
    "exAppId": "ledger",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "台帳",
    "endpoint": (
        LEDGER_APP_URL
        if LEDGER_APP_URL.endswith("/invoke")
        else LEDGER_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "作成文書や手続受付などあらゆる情報を管理できる汎用台帳です。管理項目は台帳ごとに自由に設定できます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 「台帳選択」で台帳を作り、開きます。台帳のオーナーは、作った人の所属チームです。\n"
        "- 「アクセス権設定」で、読み書きを許すチームと、読み取りだけ許すチームを選びます。\n"
        "- 定義に無い項目は、その行の追加項目として残せます。\n"
        "- 有効化: `docker compose --profile ledger up -d` または `COMPOSE_PROFILES=ledger`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# マイ手続き（docmaker）。UI は専用ページ /docmaker。patchform-app を共有するため、
# 同じ /health で出し分ける（フォームと同時に表示/非表示になる）。
DOCMAKER_SEED: dict[str, Any] = {
    "exAppId": "docmaker",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "マイ手続き",
    "endpoint": (
        PATCHFORM_APP_URL
        if PATCHFORM_APP_URL.endswith("/invoke")
        else PATCHFORM_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "自分の手続き（案件）を一覧で管理します。公開中の手続きを選んで始め、案内に答えると提出書類一覧ができ、記入や添付を少しずつ進められます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「マイ手続き」から新しい手続きを始めます。\n"
        "- 始めると案内（ナビ）に答えるだけで提出書類一覧ができ、記入・添付を進められます。\n"
        "- 案件ごとに状態・担当・期限を管理できます。\n"
        "- 有効化: `docker compose --profile patchform up -d` または `COMPOSE_PROFILES=patchform`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# procureTech Navigator（共通アプリ）。UI は専用ページ /procuretech-navigator。
# Compose profile `procuretech-navigator` 未起動時は /health 失敗で一覧非表示。
PROCURETECH_SEED: dict[str, Any] = {
    "exAppId": "procuretech-navigator",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "情報化企画書ナビ",
    "endpoint": (
        PROCURETECH_APP_URL
        if PROCURETECH_APP_URL.endswith("/invoke")
        else PROCURETECH_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "情報化企画書（Excel）を読み込み、4分野をAIとの対話で整理して各欄へ書き出します。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「情報化企画書ナビ」から情報化企画書（.xlsx）を読み込みます。\n"
        "- 事業の背景・業務の状況・現行システム・目標の4分野をタブで切り替えて対話します。\n"
        "- 各分野で「まとめて」または書き出しボタンを押すと該当欄へ反映し、更新版を取得できます。\n"
        "- 有効化: `docker compose --profile procuretech-navigator up -d` または `COMPOSE_PROFILES=procuretech-navigator`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# Markdown エディタ（共通アプリ）。UI は専用ページ /procuretech-editor。
# 未起動時は /config 失敗で一覧・ナビ非表示。
PROCURETECH_EDITOR_SEED: dict[str, Any] = {
    "exAppId": "procuretech-editor",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "Markdown エディタ",
    "endpoint": (
        PROCURETECH_EDITOR_APP_URL
        if PROCURETECH_EDITOR_APP_URL.endswith("/invoke")
        else PROCURETECH_EDITOR_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "プロジェクト内の文書（Markdown）を編集・校正し、Word 文書へ統合する準備を行います。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「Markdown エディタ」でプロジェクトを選択します。\n"
        "- ファイル管理から Markdown を作成・アップロード・リネーム・削除できます。\n"
        "- 「ヒアリングシートから生成」でテーマを選び、必要な Excel を取り込んで章別 Markdown を生成できます。\n"
        "- エディタで内容を編集・保存し、「書き出し・統合」で出力ファイルごとに章を並べて Word へ合成します。\n"
        "- 見積総括表・一次審査表は生成時に作られる Excel をそのまま同梱します（Word 合成とまとめて 1 つの zip）。\n"
        "- `docker compose up -d` で標準起動します。\n"
    ),
    "copyable": False,
    "status": "published",
}

# ノートブック（共通アプリ）。UI は専用ページ /notebook。実装は notebook-app。
# 未起動時は /config 失敗で一覧・ナビ非表示。
PROCURETECH_HEARING_SEED: dict[str, Any] = {
    "exAppId": "notebook",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "ノートブック",
    "endpoint": (
        PROCURETECH_HEARING_APP_URL
        if PROCURETECH_HEARING_APP_URL.endswith("/invoke")
        else PROCURETECH_HEARING_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": (
        "参考資料を集めて調べ、残したい回答はクリップに置きます。"
        "Markdown エディタの編集画面へ渡せます。"
    ),
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「ノートブック」でノートを作成します。\n"
        "- 参考ファイルや既存ナレッジをソースに追加します。入った資料は「参考資料」に出ます。\n"
        "- 「エージェント」で調べます。残したい回答は「クリップ」を押します。\n"
        "- 文書を作る依頼では、エージェントがクリップへ章を書くことがあります。\n"
        "- 章が揃うと、そのゴールを生成指示として Markdown エディタを開きます。\n"
        "- `docker compose up -d` で標準起動します。\n"
    ),
    "copyable": False,
    "status": "published",
}

# Web SSH（共通アプリ）。UI は専用ページ /ssh。Compose profile `ssh` 未起動時は
# /health 失敗で一覧非表示。endpoint はヘルスチェック用（実 API は /ssh/* プロキシ）。
SSH_SEED: dict[str, Any] = {
    "exAppId": "ssh",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "SSH 端末",
    "endpoint": (
        SSH_APP_URL
        if SSH_APP_URL.endswith("/invoke")
        else SSH_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": (
        "管理者が登録した接続先へ、ブラウザから SSH でログインします。"
        "メンテナンスや SSH 上のサービス操作に使います。"
    ),
    "howToUse": (
        "## 使い方\n\n"
        "- 一覧から接続先を選び、ユーザー名とパスワードを入力して接続します。\n"
        "- 接続先の追加・変更はシステム管理者だけが行えます。\n"
        "- パスワードはサーバに保存しません。接続が切れたら再入力してください。\n"
        "- 有効化するには `docker compose --profile ssh up -d` "
        "または `.env` に `COMPOSE_PROFILES=ssh` を設定します。\n"
    ),
    "copyable": False,
    "status": "published",
}

# Web ブラウザ（共通アプリ）。UI は専用ページ /browser。Compose profile `browser`
# 未起動時は /health 失敗で一覧非表示。endpoint はヘルスチェック用。
BROWSER_SEED: dict[str, Any] = {
    "exAppId": "browser",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "Web ブラウザ",
    "endpoint": (
        BROWSER_APP_URL
        if BROWSER_APP_URL.endswith("/invoke")
        else BROWSER_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": (
        "コンテナ型のセキュアブラウザです。"
        "ファイルの入出力は制御されています。"
    ),
    "howToUse": (
        "## 使い方\n\n"
        "- 「ブラウザを開く」で Chromium が起動します。アドレスバーは Chromium のものです。\n"
        "- 開けるのは公開 Web の 80 番と 443 番だけです。庁内のアドレスには届きません。\n"
        "- ログイン状態は残しません。閉じるか、操作がないまま時間がたつと消えます。\n"
        "- 有効化するには `docker compose --profile browser up -d` "
        "または `.env` に `COMPOSE_PROFILES=browser` を設定します。\n"
    ),
    "copyable": False,
    "status": "published",
}

# 戦国国取り（共通アプリ・お遊び）。UI は専用ページ /sengoku。Compose profile `sengoku`
# 未起動時は /health 失敗で一覧非表示。endpoint はヘルスチェック用（実 API は /sengoku/* プロキシ）。
SENGOKU_SEED: dict[str, Any] = {
    "exAppId": "sengoku",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "戦国国取り",
    "endpoint": (
        SENGOKU_APP_URL
        if SENGOKU_APP_URL.endswith("/invoke")
        else SENGOKU_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "戦国時代を題材にしたターン制の国取りシミュレーション。敵対大名は AI が動かします。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「戦国国取り」で大名家を選んで開始します。\n"
        "- 1 ターンに 1 つ命令（開墾・徴兵・侵攻・外交）を出すと、敵対大名も動きます。\n"
        "- 全土を統一すれば勝ち、所領を失うと負けです。「新規」でやり直せます。\n"
        "- 有効化: `docker compose --profile sengoku up -d` または `COMPOSE_PROFILES=sengoku`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# 自治体予算（共通アプリ）。UI は専用ページ /budget。未起動時は /health 失敗で一覧非表示。
BUDGET_SEED: dict[str, Any] = {
    "exAppId": "budget",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "自治体予算",
    "endpoint": (
        BUDGET_APP_URL
        if BUDGET_APP_URL.endswith("/invoke")
        else BUDGET_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "市区町村の普通会計決算を、歳入から歳出への流れで見ます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「自治体予算」で自治体名を選びます。\n"
        "- 左は歳入、中央は普通会計、右は目的別または性質別の歳出です。\n"
        "- 目的別と性質別は同じ歳出の別の分け方です。右の列を切り替えて見ます。\n"
        "- 金額は総額と住民1人あたりを切り替えられます。\n"
        "- 有効化: `docker compose --profile budget up -d` または `COMPOSE_PROFILES=budget`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# メール（共通アプリ）。UI は専用ページ /mail。未起動時は /health 失敗で一覧非表示。
MAIL_SEED: dict[str, Any] = {
    "exAppId": "mail",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "メール",
    "endpoint": (
        MAIL_APP_URL
        if MAIL_APP_URL.endswith("/invoke")
        else MAIL_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "IMAP でメールを読み、SMTP で送ります。右側のチャットが要約、翻訳、返信案を手伝います。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「メール」で、自分の IMAP / SMTP アカウントを登録します。\n"
        "- 左がフォルダ、中央が一覧と本文、右がチャットです。\n"
        "- 「要約する」「日本語に翻訳」「返信案を書く」から頼めます。返信案は作成画面へ渡せます。\n"
        "- パスワードは暗号化して保存し、画面と監査ログには出しません。\n"
        "- 有効化: `docker compose --profile mail up -d` または `COMPOSE_PROFILES=mail`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# トーク（共通アプリ）。UI は専用ページ /talk。未起動時は /health 失敗で一覧非表示。
TALK_SEED: dict[str, Any] = {
    "exAppId": "talk",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "トーク",
    "endpoint": (
        TALK_APP_URL
        if TALK_APP_URL.endswith("/invoke")
        else TALK_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "部屋を作り、発言とスタンプを残します。エージェントへの指示で日程調整、台帳、課題、ノートを提案できます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「トーク」で部屋を作り、メンバーを追加します。\n"
        "- 部屋はチームに属しません。見えるのは、自分がメンバーの部屋だけです。\n"
        "- 宛先にエージェントを入れると、要約や、日程調整・台帳・課題・ノートへの提案ができます。\n"
        "- 登録はカードの「登録する」を押した人の権限で行います。押すまで各アプリには書きません。\n"
        "- 有効化: `docker compose --profile talk up -d` または `COMPOSE_PROFILES=talk`。\n"
    ),
    "copyable": False,
    "status": "published",
}

# カレンダー（共通アプリ）。UI は専用ページ /calendar。未起動時は /health 失敗で一覧非表示。
CALENDAR_SEED: dict[str, Any] = {
    "exAppId": "calendar",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "カレンダー",
    "endpoint": (
        CALENDAR_APP_URL
        if CALENDAR_APP_URL.endswith("/invoke")
        else CALENDAR_APP_URL.rstrip("/") + "/invoke"
    ),
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "Google や Outlook の予定と、庁内の日時を重ねて見ます。公開 ICS を普段のカレンダーへ渡せます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「カレンダー」で、普段の Google / Outlook の ICS を登録します。\n"
        "- 公開 ICS の URL を、普段のカレンダーに「URL で追加」します。\n"
        "- 右端のチャットが、表示中の予定について答えます。\n"
        "- 有効化: `docker compose --profile calendar up -d` または `COMPOSE_PROFILES=calendar`。\n"
    ),
    "copyable": False,
    "status": "published",
}

WORLDMONITOR_SEED: dict[str, Any] = {
    "exAppId": "worldmonitor",
    "teamId": COMMON_TEAM_ID,
    "exAppName": "ワールドモニター",
    "endpoint": f"{WORLDMONITOR_UPSTREAM}/invoke",
    "apiKey": RAG_API_KEY,
    "config": "",
    "placeholder": "",
    "description": "ニュース、地政学、市場、インフラを一画面の地図で見ます。",
    "howToUse": (
        "## 使い方\n\n"
        "- 専用ページ「ワールドモニター」で地図とパネルを開きます。\n"
        "- 有効化: `docker compose --profile worldmonitor up -d` "
        "または `COMPOSE_PROFILES=worldmonitor`。\n"
        "- 地震や気象など公開データは鍵なしで取れます。"
        "市場・航空・船舶は環境変数の鍵を足すと増えます。\n"
    ),
    "copyable": False,
    "status": "published",
}

def _office_seed(ex_app_id: str, name: str, description: str, focus: str) -> dict[str, Any]:
    return {
        "exAppId": ex_app_id,
        "teamId": COMMON_TEAM_ID,
        "exAppName": name,
        "endpoint": f"{OFFICE_UPSTREAM}/invoke",
        "apiKey": RAG_API_KEY,
        "config": "",
        "placeholder": "",
        "description": description,
        "howToUse": (
            "## 使い方\n\n"
            f"- 専用ページ「{name}」で{focus}を開きます。\n"
            "- ファイルメニューから手元のファイルを開けます。編集はブラウザの中で行います。\n"
            "- 右上のダウンロードは、成果物の配信設定に従います。\n"
            "  直接ダウンロードできる環境では、今の内容を端末へ保存します。中身はサーバへ送りません。\n"
            "  リンクファイルの環境では、中身を保存領域へ書き、案内ファイルを端末へ渡します。"
            "案内ファイルをインターネット接続端末で開くと本体を取得できます。\n"
            "- WebGPU に対応したブラウザ（新しい Chrome、Edge、Safari）が必要です。\n"
            "- 有効化: `docker compose --profile office up -d --build` "
            "または `COMPOSE_PROFILES=office`。\n"
            "- 本体は ibisOffice のブラウザー版（AGPL-3.0-only）を、改変せず配信しています。\n"
        ),
        "copyable": False,
        "status": "published",
    }


OFFICE_WORD_SEED = _office_seed(
    "office-word",
    "文書",
    "Word 形式の文書を、ブラウザの中で開いて編集します。",
    "文書",
)
OFFICE_EXCEL_SEED = _office_seed(
    "office-excel",
    "表計算",
    "Excel 形式のブックを、ブラウザの中で開いて編集します。",
    "ブック",
)
OFFICE_POWERPOINT_SEED = _office_seed(
    "office-powerpoint",
    "スライド",
    "PowerPoint 形式のスライドを、ブラウザの中で開いて編集します。",
    "スライド",
)


def _team_rag_search_app(team_name: str) -> dict[str, Any]:
    return {
        "exAppName": f"{team_name}のナレッジ検索",
        "endpoint": RAG_APP_URL,
        "apiKey": RAG_API_KEY,
        "config": '{"dynamic_schema": true, "rag_role": "search"}',
        "placeholder": "",
        "description": f"「{team_name}」チームのナレッジ検索です（他チームと分離）。",
        "howToUse": RAG_SEED["howToUse"],
        "copyable": False,
        "status": "published",
    }


def _is_knowledge_search_app(app: dict[str, Any]) -> bool:
    if app.get("exAppId") == "rag":
        return True
    return _rag_role_of(app) == "search"


def _feature_id_of(app: dict[str, Any]) -> str:
    """棟の機能フラグ用 ID。チーム別ナレッジ検索は rag に寄せる。"""
    if _is_knowledge_search_app(app):
        return "rag"
    return app.get("exAppId") or ""


def _rag_role_of(app: dict[str, Any]) -> str | None:
    try:
        cfg = json.loads(app.get("config") or "{}")
    except (json.JSONDecodeError, TypeError):
        return None
    return cfg.get("rag_role")


# 専用ページ /knowledge へ統合したため削除する旧管理系 RAG ロール。
# 独自 exApp（未知ロール・rag_role なし）は誤削除しない。
_RETIRED_RAG_ROLES = frozenset({"tags", "register", "maintain", "manage"})


def _ensure_team_rag_search() -> None:
    """各チームに「ナレッジ検索」を1つだけ用意する（冪等）。

    タグ管理・ドキュメント登録・ドキュメント管理は専用ページ /knowledge に統合したため、
    既知の旧管理系ロール（tags/register/maintain/旧 manage）のみ削除する。
    同じ RAG endpoint を指す独自 exApp は残す。
    """
    for team in teams_store.list_teams():
        team_id = team["teamId"]
        if team_id in (COMMON_TEAM_ID, ADMIN_TEAM_ID):
            continue
        tname = team["teamName"]
        apps = [
            a
            for a in teams_store.list_team_exapps(team_id)
            if a.get("endpoint") == RAG_APP_URL
        ]

        search_apps = [a for a in apps if _rag_role_of(a) == "search"]
        retired = [a for a in apps if _rag_role_of(a) in _RETIRED_RAG_ROLES]

        if search_apps:
            # 配線だけ最新化。名前・紹介・使い方は管理者が編集していることがある。
            current = search_apps[0]
            payload = _team_rag_search_app(tname)
            if (current.get("exAppName") or "").strip():
                payload["exAppName"] = current["exAppName"]
            if (current.get("description") or "").strip():
                payload["description"] = current["description"]
            if (current.get("howToUse") or "").strip():
                payload["howToUse"] = current["howToUse"]
            teams_store.update_exapp(team_id, current["exAppId"], payload)
            for extra in search_apps[1:]:
                teams_store.delete_exapp(team_id, extra["exAppId"])
        else:
            # 検索が無ければ新規作成（独自/旧管理アプリを転用しない）
            teams_store.create_exapp(team_id, _team_rag_search_app(tname))

        for a in retired:
            teams_store.delete_exapp(team_id, a["exAppId"])


EXAPP_SEEDS = [
    CHAT_SEED,
    GENERATE_SEED,
    TRANSLATE_SEED,
    IMAGE_SEED,
    DIAGRAM_SEED,
    KNOWLEDGE_SEED,
    RAG_SEED,
    WHISPER_SEED,
    AUDIT_SEED,
    USERMGMT_SEED,
    MODELPOLICY_SEED,
    NGWORD_SEED,
    PROMPT_SEED,
    CHOSEI_SEED,
    TASKLOG_SEED,
    LMS_SEED,
    DOCCHECK_SEED,
    DOC_DIFF_SEED,
    HOIKU_SEED,
    KOYOUBUN_SEED,
    PATCHFORM_SEED,
    DOCMAKER_SEED,
    LEDGER_SEED,
    PROCURETECH_SEED,
    PROCURETECH_EDITOR_SEED,
    PROCURETECH_HEARING_SEED,
    SSH_SEED,
    BROWSER_SEED,
    SENGOKU_SEED,
    BUDGET_SEED,
    MAIL_SEED,
    TALK_SEED,
    CALENDAR_SEED,
    WORLDMONITOR_SEED,
    OFFICE_WORD_SEED,
    OFFICE_EXCEL_SEED,
    OFFICE_POWERPOINT_SEED,
]

# 源内 Web の汎用ページ／専用ページに統合したため exApp 登録を廃止した ID。
# ナレッジのタグ管理・登録・管理は専用ページ /knowledge に統合済み（検索 rag は維持）。
# shimen（紙面）は実験のまま終了したので、登録ごとやめる。
RETIRED_SEED_EXAPP_IDS = [
    "sd",
    "rag-manage",
    "rag-tags",
    "rag-register",
    "rag-maintain",
    "procuretech",
    "procuretech-hearing",
    "office",
    "shimen",
]


# リネーム前の既定シード文言（未編集で DB に残っている場合のみ現行シードへ揃える移行に使う）。
# 管理者が意図的に変更した文言は上書きしない（旧文言に完全一致する場合だけ更新）。
_STALE_SEED_LABEL_MIGRATIONS: list[dict[str, Any]] = [
    {
        "seed": CHOSEI_SEED,
        # 名前・紹介は触らない。未編集の旧使い方だけ、利用者向けの文へ差し替える。
        "old_name": "日程調整（旧）",
        "old_description": "日程調整（旧説明）",
        "old_howto_markers": (
            "専用ページ「日程調整」",
            "docker compose --profile chosei",
            "庁内用ページと外部共有 URL",
        ),
    },
    {
        "seed": LMS_SEED,
        "old_name": "研修",
        "old_description": "研修動画とスライドをコースにし、受講と実技認定の記録を残します。",
        "old_howto_markers": (),
    },
    {
        "seed": USERMGMT_SEED,
        "old_name": "利用者一括管理（管理者限定）",
        "old_description": "利用者一覧の表示、および CSV による一括登録/更新/削除（システム管理者のみ）。",
        "old_howto_markers": ("変更はされません", "メール・姓・名"),
    },
    {
        "seed": WHISPER_SEED,
        "old_name": "文字起こし",
        "old_description": "音声ファイルをテキストに書き起こします（タイムスタンプ付き）。",
        # 旧使い方は対応形式を mp3/wav 等に限定して書いていた。未編集なら新表へ差し替える。
        "old_howto_markers": ("（mp3 / wav / m4a / aac / flac / ogg）",),
    },
    {
        "seed": PROCURETECH_EDITOR_SEED,
        "old_name": "情報化企画書エディタ",
        "old_description": (
            "案件フォルダ内の生成文書（Markdown）を編集・校正し、"
            "Word 文書へ統合する準備を行います。"
        ),
        # 使い方は旧文言（「情報化企画書エディタ」「案件フォルダ」）を含む場合のみ差し替える。
        "old_howto_markers": ("情報化企画書エディタ", "案件フォルダ"),
    },
    {
        "seed": PROCURETECH_HEARING_SEED,
        "old_name": "ナビゲーションシート",
        "old_description": (
            "複数の参考資料から項目と値を整理し、文書生成用のナビゲーションシート（Excel）を作ります。"
        ),
        "old_howto_markers": ("ナビゲーションシート",),
    },
    {
        "seed": PROCURETECH_HEARING_SEED,
        "old_name": "ヒアリングシート",
        "old_description": (
            "複数の参考資料から項目と値を整理し、文書生成用のヒアリングシート（Excel）を作ります。"
        ),
        "old_howto_markers": ("専用ページ「ヒアリングシート」",),
    },
    {
        "seed": PROCURETECH_HEARING_SEED,
        "old_name": "ノートブック",
        "old_description": (
            "参考資料を集めて調べ、項目として整理します。"
            "必要なら文書生成用のヒアリングシート（Excel）も作れます。"
        ),
        "old_howto_markers": ("対話でも同じソースを使えます",),
    },
    {
        "seed": PROCURETECH_HEARING_SEED,
        "old_name": "ノートブック",
        "old_description": (
            "参考資料を集めて調べ、項目として整理します。"
            "Markdown エディタに読み込ませるヒアリングシートも作成できます。"
        ),
        "old_howto_markers": ("項目（設問）ごとに値を手入力",),
    },
    {
        "seed": WHISPER_SEED,
        "old_name": "文字起こし（クラウド非送信の旧説明）",
        "old_description": "音声・動画ファイルをテキストに書き起こします（タイムスタンプ付き・旧説明）。",
        "old_howto_markers": (
            "書き起こします。音声はクラウドに送信されないため",
            "表示されます。\nマイクで文字にする場合は",
            "OpenAI の API キーを設定した環境だけで表示されます。",
            "OpenAI の API キーがある環境に「マイクで開始」が出ます。",
        ),
    },
    {
        "seed": TASKLOG_SEED,
        "old_name": "Tasklog",
        "old_description": "課題、ボード、二週間の期枠でチームの仕事を管理します。",
        "old_howto_markers": (
            "ガント、Wiki、ファイル、GitHub 連携は、この版にはまだありません。",
        ),
    },
    {
        "seed": TASKLOG_SEED,
        "old_name": "Tasklog",
        "old_description": "課題、ボード、ガント、Wiki、二週間の期枠でチームの仕事を管理します。",
        "old_howto_markers": (
            "専用ページ「Tasklog」",
            "期枠は二週間の仕事で",
        ),
    },
    {
        "seed": TASKLOG_SEED,
        "old_name": "（スプリントへ改名する前のタブ名）",
        "old_description": "課題を掲げ、ボードとガントで進め、今期の作業として期枠に入れます。",
        "old_howto_markers": (
            "タブで課題、ボード、ガント、Wiki、期枠を切り替えます。",
        ),
    },
    {
        "seed": LEDGER_SEED,
        "old_name": "台帳",
        "old_description": "手続きの確定後や、直接の登録で行を管理します。項目は後から足せます。",
        "old_howto_markers": (),
    },
]


def _reconcile_stale_seed_labels() -> None:
    """リネーム前の未編集シード文言が残っていれば現行シード値へ揃える（冪等・保守的）。

    表示名・説明・使い方はハードコードせずレジストリ（＝「AIアプリの編集」）へ一本化したため、
    既存 DB に古い既定文言が残っていると全画面で古い名称が表示されてしまう。旧文言に完全一致
    （使い方は旧マーカーを含む）する場合だけ、現行シードの値に更新する。
    """
    for mig in _STALE_SEED_LABEL_MIGRATIONS:
        seed = mig["seed"]
        team_id = seed.get("teamId", COMMON_TEAM_ID)
        app = teams_store.get_exapp(team_id, seed["exAppId"])
        if not app:
            continue
        updates: dict[str, Any] = {}
        if (app.get("exAppName") or "").strip() == mig["old_name"]:
            updates["exAppName"] = seed.get("exAppName")
        if (app.get("description") or "").strip() == mig["old_description"]:
            updates["description"] = seed.get("description")
        howto = app.get("howToUse") or ""
        if any(marker in howto for marker in mig["old_howto_markers"]):
            updates["howToUse"] = seed.get("howToUse")
        if updates:
            teams_store.update_exapp(team_id, seed["exAppId"], updates)


def _migrate_procuretech_exapp_id() -> None:
    """情報化企画書ナビの exAppId を procuretech → procuretech-navigator へ付け替える。"""
    old_id = "procuretech"
    new_id = PROCURETECH_SEED["exAppId"]
    old = teams_store.get_exapp(COMMON_TEAM_ID, old_id)
    if not old:
        return
    new = teams_store.get_exapp(COMMON_TEAM_ID, new_id)
    if new:
        teams_store.update_exapp(
            COMMON_TEAM_ID,
            new_id,
            {
                "exAppName": old.get("exAppName"),
                "description": old.get("description"),
                "howToUse": old.get("howToUse"),
            },
        )
    teams_store.reassign_exapp_refs(COMMON_TEAM_ID, old_id, new_id)


def _migrate_nishukan_catalog_to_tasklog() -> None:
    """カタログの二週間の仕事を Tasklog へ付け替える。台帳データは移さない。"""
    old_id = "nishukan"
    new_id = TASKLOG_SEED["exAppId"]
    old = teams_store.get_exapp(COMMON_TEAM_ID, old_id)
    if not old:
        return
    teams_store.reassign_exapp_refs(COMMON_TEAM_ID, old_id, new_id)
    teams_store.delete_exapp(COMMON_TEAM_ID, old_id, allow_builtin=True)


def _migrate_jigyo_exapp_id() -> None:
    """登録 ID を jigyo から nishukan へ付け替える。台帳データは引き継がない。"""
    old_id = "jigyo"
    new_id = TASKLOG_SEED["exAppId"]
    old = teams_store.get_exapp(COMMON_TEAM_ID, old_id)
    if not old:
        return
    if teams_store.get_exapp(COMMON_TEAM_ID, new_id):
        teams_store.update_exapp(
            COMMON_TEAM_ID,
            new_id,
            {
                "exAppName": old.get("exAppName"),
                "description": old.get("description"),
                "howToUse": old.get("howToUse"),
            },
        )
    teams_store.reassign_exapp_refs(COMMON_TEAM_ID, old_id, new_id)
    teams_store.delete_exapp(COMMON_TEAM_ID, old_id)


def _migrate_hearing_to_notebook() -> None:
    """ヒアリングシートの exAppId を procuretech-hearing → notebook へ付け替える。"""
    old_id = "procuretech-hearing"
    new_id = PROCURETECH_HEARING_SEED["exAppId"]
    old = teams_store.get_exapp(COMMON_TEAM_ID, old_id)
    if not old:
        return
    stale_names = {"ヒアリングシート", "ナビゲーションシート"}
    new = teams_store.get_exapp(COMMON_TEAM_ID, new_id)
    if new and (old.get("exAppName") or "") not in stale_names:
        teams_store.update_exapp(
            COMMON_TEAM_ID,
            new_id,
            {
                "exAppName": old.get("exAppName"),
                "description": old.get("description"),
                "howToUse": old.get("howToUse"),
            },
        )
    teams_store.reassign_exapp_refs(COMMON_TEAM_ID, old_id, new_id)
    teams_store.delete_exapp(COMMON_TEAM_ID, old_id)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 認可ヘルパ（JWT クレームから現在ユーザーを取得）
# ---------------------------------------------------------------------------
def _claims_from_request(request: Request) -> dict[str, Any]:
    authz = request.headers.get("authorization", "")
    if authz.startswith("Bearer "):
        try:
            return auth.verify_token(authz[7:])
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _user_id(claims: dict[str, Any]) -> str:
    return claims.get("sub") or claims.get("email") or ""


def _is_system_admin(claims: dict[str, Any]) -> bool:
    return "SystemAdminGroup" in (claims.get("groups") or [])


def _is_team_or_system_admin(claims: dict[str, Any]) -> bool:
    groups = claims.get("groups") or []
    return "SystemAdminGroup" in groups or "TeamAdminGroup" in groups


_MODELS_CACHE: dict[str, Any] = {"ts": 0.0, "models": []}


async def _available_models_cached(ttl: float = 60.0) -> list[str]:
    """利用可能モデルID一覧（短時間キャッシュ）。modelpolicy の /schema 用。"""
    now = time.time()
    if _MODELS_CACHE["models"] and (now - _MODELS_CACHE["ts"] < ttl):
        return _MODELS_CACHE["models"]
    try:
        models = await llm.list_models()
    except Exception:  # noqa: BLE001
        models = _MODELS_CACHE["models"]
    _MODELS_CACHE["ts"] = now
    _MODELS_CACHE["models"] = models
    return models


def _all_teams_header() -> str:
    """全チーム(id+name)を Base64 化した JSON。modelpolicy のチーム別設定 UI 用。

    固定チーム(共通/管理者ツール)は設定対象外のため除外。日本語チーム名を含むため
    HTTP ヘッダに載せられるよう Base64 する。
    """
    try:
        teams = [
            t
            for t in teams_store.list_teams()
            if t["teamId"] not in (COMMON_TEAM_ID, ADMIN_TEAM_ID)
        ]
    except Exception:  # noqa: BLE001
        teams = []
    payload = json.dumps(
        [{"id": t["teamId"], "name": t["teamName"]} for t in teams], ensure_ascii=False
    )
    return base64.b64encode(payload.encode("utf-8")).decode("ascii")


def _member_teams(user_id: str) -> list[dict[str, Any]]:
    try:
        return teams_store.list_teams_for_member(user_id)
    except Exception:  # noqa: BLE001
        return []


def _active_tenant_id(user_id: str, claims: dict[str, Any] | None = None) -> str:
    """活性棟。システム管理者は鍵が無くても保存した棟へ切替できる。"""
    try:
        return teams_store.get_active_tenant_id(
            user_id, allow_any=_is_system_admin(claims or {})
        )
    except Exception:  # noqa: BLE001
        return teams_store.NO_TENANT_ID


def _request_scope(request: Request) -> tuple[str, str, dict[str, Any]]:
    """(user_id, active_tenant_id, claims)。履歴など棟で分ける操作の共通入口。"""
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    return user_id, _active_tenant_id(user_id, claims), claims


def _has_no_tenant(tenant_id: str) -> bool:
    """活性棟が無い（どの棟にも所属していない）か。"""
    return not tenant_id or tenant_id == teams_store.NO_TENANT_ID


_NO_TENANT_MESSAGE = "所属する棟がありません。管理者に連絡してください。"


def _effective_team_ids(user_id: str, claims: dict[str, Any] | None = None) -> list[str]:
    """読取用チームID。明示所属 + 主所属の子孫。活性棟で絞る。"""
    try:
        ids = teams_store.list_effective_team_ids_for_user(user_id)
        active = _active_tenant_id(user_id, claims)
        return teams_store.filter_team_ids_for_tenant(ids, active)
    except Exception:  # noqa: BLE001
        return []


def _user_team_ids_str(user_id: str) -> str:
    """読取用チームID(カンマ区切り)。共有資産(プロンプト等)の可視判定に使う。

    明示所属に加え、主所属の配下課を加算する。書込・共有先の検証は
    `_member_teams`（明示所属）側。backend が信頼の根として解決し、
    `x-user-tags`(署名スロット)として exApp へ署名付与する。
    """
    return ",".join(_effective_team_ids(user_id))


def _user_teams_header(user_id: str) -> str:
    """表示用の所属チーム(JSON: [{id,name}])を Base64 化して返す。ラベル表示専用。

    チーム名は日本語を含むため、HTTP ヘッダ(latin-1 制約)に載せられるよう Base64 する。
    可視判定・作成検証は署名済みチームID(x-user-tags)で行うため本ヘッダは非署名でよい
    （改ざんしても表示ラベルが変わるだけでアクセスは得られない）。
    """
    payload = json.dumps(
        [{"id": t["teamId"], "name": t["teamName"]} for t in _member_teams(user_id)],
        ensure_ascii=False,
    )
    return base64.b64encode(payload.encode("utf-8")).decode("ascii")


def _forbidden(msg: str = "この操作を行う権限がありません") -> JSONResponse:
    return JSONResponse(status_code=403, content={"error": msg})


def _last_user_text(messages: list[dict[str, Any]]) -> str:
    """監査ログ用に、メッセージ列から最後のユーザー発話のテキストを取り出す。"""
    for m in reversed(messages or []):
        if m.get("role") == "user":
            content = m.get("content", "")
            return content if isinstance(content, str) else str(content)
    return ""


def _masked_messages(
    messages: list[dict[str, Any]], tenant_id: str | None
) -> list[dict[str, Any]]:
    """プロンプト本文の個人情報を置き換える。禁止語判定より後、保存とモデル呼び出しの前。"""
    from shared.pii_scan import mask_chat_messages

    return mask_chat_messages(messages, tenant_id)


def _masked_prompt(text: str, tenant_id: str | None) -> str:
    from shared.pii_scan import mask_prompt_text

    return mask_prompt_text(text or "", tenant_id)


def _user_scope_ids(claims: dict[str, Any]) -> list[str]:
    """モデル利用ポリシー判定に使う利用者スコープ = 開いている棟の所属チームID。"""
    try:
        user_id = _user_id(claims)
        ids = teams_store.list_team_ids_for_user(user_id)
        active = _active_tenant_id(user_id, claims)
        return teams_store.filter_team_ids_for_tenant(ids, active)
    except Exception:  # noqa: BLE001
        return []


def _model_denied(claims: dict[str, Any], model: Any) -> str | None:
    """利用ポリシー上、指定モデルが不許可なら理由メッセージを返す（許可なら None）。

    判定は開いている棟（活性棟）のモデル利用ポリシーで行う。
    """
    model_id = llm.resolve_model(model if isinstance(model, dict) else None)
    scopes = _user_scope_ids(claims)
    tenant_id = _active_tenant_id(_user_id(claims), claims)
    if policy.is_model_allowed(
        scopes, _is_system_admin(claims), model_id, tenant_id
    ):
        return None
    return f"モデル「{model_id}」の利用は許可されていません（管理者にお問い合わせください）。"


def _ngword_denied(request: Request, text: str, *, usecase: str = "/chat") -> str | None:
    """入力が禁止ワード/機密情報に該当すればブロック理由を返し、監査ログに記録する。

    判定は開いている棟（活性棟）の入力制限ルールで行う。
    """
    claims = _claims_from_request(request)
    tenant_id = _active_tenant_id(_user_id(claims), claims)
    blocked, reason = ngwords.check(text or "", tenant_id)
    if not blocked:
        return None
    try:
        audit.record(
            request,
            action="input.blocked",
            usecase=usecase,
            status=403,
            input_text=text,
            output_text=reason or "",
        )
    except Exception:  # noqa: BLE001
        pass
    return reason or "入力に使用できない語句が含まれています。"


def _texts_from_inputs(inputs: dict[str, Any]) -> str:
    """AI アプリの inputs から文字列値を連結する（禁止ワード検査用）。"""
    parts: list[str] = []
    for v in (inputs or {}).values():
        if isinstance(v, str):
            parts.append(v)
    return "\n".join(parts)


# 監査ログに残してはいけない機微フィールド（部分一致・小文字比較）。
# 例: usermgmt の csv_text / password（利用者一括登録の資格情報）。
_AUDIT_SENSITIVE_KEYS = ("password", "csv_text", "secret", "token", "api_key", "apikey")


def _redact_for_audit(inputs: Any) -> Any:
    """監査ログ用に inputs から機微情報を除去する。

    - password/csv_text 等はマスク。
    - files(base64) は内容を保存せずファイル名のみに置換（資格情報混入・肥大化を防ぐ）。
    """
    if not isinstance(inputs, dict):
        return inputs
    out: dict[str, Any] = {}
    for k, v in inputs.items():
        kl = str(k).lower()
        if any(s in kl for s in _AUDIT_SENSITIVE_KEYS):
            out[k] = "***"
            continue
        if k == "files":
            names: list[str] = []
            try:
                for entry in v or []:
                    for f in entry.get("files", []):
                        names.append(f.get("filename", "file"))
            except (AttributeError, TypeError):
                pass
            out[k] = f"[files: {', '.join(names)}]" if names else "[files]"
            continue
        out[k] = v
    return out


def _is_http_url(url: Any) -> bool:
    return isinstance(url, str) and (
        url.startswith("http://") or url.startswith("https://")
    )


_MD_SPECIAL = ("\\", "`", "*", "_", "[", "]", "(", ")", "!", "<", ">", "|")


def _md_escape(text: Any) -> str:
    """Markdown/HTML の特殊文字を無効化する（リンク注入・フィッシング防止）。"""
    s = str(text or "").replace("\r", " ").replace("\n", " ")
    for ch in _MD_SPECIAL:
        s = s.replace(ch, "\\" + ch)
    return s


def _header_config_value(config: str | None) -> str:
    """AI アプリ config を HTTP ヘッダ(x-app-config)に載せられる1行文字列へ正規化する。

    UI で整形された JSON（改行入り）をそのままヘッダに入れると httpx が拒否し、
    /exapps/schema・/exapps/invoke が 502 相当で失敗する。
    """
    raw = (config or "").strip()
    if not raw:
        return ""
    try:
        return json.dumps(json.loads(raw), ensure_ascii=False, separators=(",", ":"))
    except (json.JSONDecodeError, TypeError):
        return raw.replace("\r", " ").replace("\n", " ")


# 成果物取得（SSRF 対策）の設定
# - ARTIFACT_FETCH_ALLOWED_HOSTS が指定されていれば、そのホストのみ取得を許可（推奨）。
# - allowlist に載せたホストは、ローカル/セルフホスト Dify 向けに private/loopback
#   解決を許可する（未掲載ホストや allowlist 空の場合は公開アドレスのみ）。
# - リンクローカル（クラウドメタデータ等）は allowlist でも拒否。
# - 取得は shared.ssrfguard 経由（DNS リバインディング対策・リダイレクト都度検証つき）。
_ARTIFACT_ALLOWED_HOSTS = {
    h.strip().lower()
    for h in os.environ.get("ARTIFACT_FETCH_ALLOWED_HOSTS", "").split(",")
    if h.strip()
}
_ARTIFACT_MAX_BYTES = int(os.environ.get("ARTIFACT_MAX_BYTES", str(50 * 1024 * 1024)))

# 成果物の配信方式（LGWAN 対応）。
# - "open"    : 常に署名付き URL を直接リンク（開発・直接 DL 可能な環境向け）。
# - "carrier" : 常に「リンクファイル(.txt/.html)」で持ち出させる。
# - "auto"    : Host が *.lgwan.jp なら carrier、それ以外は open。
ARTIFACT_DELIVERY_MODE = artifact_delivery.normalize_mode(
    os.environ.get("ARTIFACT_DELIVERY_MODE", "open")
)
# キャリアファイルの既定形式（"txt" / "html" / "both"）。"both" は UI からの format 指定で切替。
ARTIFACT_CARRIER_FORMAT = (os.environ.get("ARTIFACT_CARRIER_FORMAT", "txt").strip().lower())
if ARTIFACT_CARRIER_FORMAT not in ("txt", "html", "both"):
    ARTIFACT_CARRIER_FORMAT = "txt"


async def _fetch_artifact(file_url: str) -> tuple[bytes | None, str]:
    """SSRF 対策付きで成果物を取得する。(data, mime) を返す（失敗時 data=None）。"""
    try:
        return await ssrfguard.fetch(
            file_url,
            allowed_hosts=_ARTIFACT_ALLOWED_HOSTS or None,
            max_bytes=_ARTIFACT_MAX_BYTES,
            timeout=120.0,
        )
    except ssrfguard.SsrfBlocked as e:
        print(f"[exapps] 成果物 URL を拒否({e}): {file_url}")
        return None, ""
    except httpx.HTTPError as e:
        print(f"[exapps] 成果物の取得に失敗: {e}")
        return None, ""


async def _rehost_artifacts(
    request: Request | None,
    user_id: str,
    outputs: Any,
    artifacts: Any,
    *,
    delivery: str | None = None,
    audit_user: dict[str, Any] | None = None,
) -> tuple[Any, Any]:
    """AI アプリの成果物ファイルを自前オブジェクトストレージへ再ホストする。

    - `content`(base64) かつ画像（または mime 未設定の従来互換）はインラインのまま。
    - `content`(base64) かつ非画像（例: xlsx 書き戻し）はデコードして SeaweedFS へ再ホスト。
    - `file_url`(外部参照, 例: Dify 署名URL) は実体を取得し、S3 互換(SeaweedFS)へ
      アップロードして**自前の署名付き URL**へ差し替え、`outputs` に DL リンクを付す。
    - オブジェクトストレージ未設定時は、取得元 URL をそのままリンクとして提示（フォールバック）。
      content のみの非画像でストレージ未設定のときは content を残す（フロントは非対応のため非推奨）。
    - リクエストの無いバックグラウンド処理では、配信方式と監査ログの利用者を
      `delivery` と `audit_user` で渡す。
    """
    if not artifacts or not isinstance(artifacts, list):
        return outputs, artifacts

    # 非同期の carrier では保存失敗時も取得元のリンクを生成しない。
    hide_source = delivery == "carrier"
    links: list[tuple[str, str, str]] = []
    # carrier モードで UI に生 URL を出さず「リンクファイル」で持ち出させる成果物の表示名
    carrier_names: list[str] = []
    new_arts: list[Any] = []
    for a in artifacts:
        if not isinstance(a, dict):
            new_arts.append(a)
            continue

        name = a.get("display_name") or "file"
        mime = (a.get("mime_type") or "").split(";")[0].strip()
        content_b64 = a.get("content") or ""
        file_url = a.get("file_url") or ""

        # 画像（または mime 未設定の content）は従来どおりインライン
        if content_b64 and (not mime or mime.startswith("image/")):
            new_arts.append(a)
            continue

        data: bytes | None = None
        if content_b64 and mime and not mime.startswith("image/"):
            try:
                raw = content_b64
                if isinstance(raw, str) and raw.startswith("data:"):
                    comma = raw.find(",")
                    if comma != -1:
                        raw = raw[comma + 1 :]
                data = base64.b64decode(raw)
            except Exception:  # noqa: BLE001
                data = None
                new_arts.append(a)
                continue
        elif file_url.startswith("http://") or file_url.startswith("https://"):
            data, fetched_mime = await _fetch_artifact(file_url)
            if data is not None:
                mime = mime or fetched_mime
        elif not file_url:
            new_arts.append(a)
            continue

        if data is None and file_url:
            # 取得失敗時は元 URL を残す
            safe_url = file_url if _is_http_url(file_url) else ""
            art_out = {**a, "file_url": safe_url}
            if mime:
                art_out["mime_type"] = mime
            new_arts.append(art_out)
            if safe_url and not hide_source:
                links.append((name, safe_url, mime))
            continue

        if data is None:
            new_arts.append(a)
            continue

        presigned = None
        object_key = None
        if objstore.is_configured():
            presigned, object_key = objstore.put_and_presign(
                data, filename=name, content_type=mime, user_id=user_id
            )

        final_url = presigned or (file_url if _is_http_url(file_url) else "")
        # http(s) 以外(javascript:/data:/相対 等)はリンク化・成果物化しない（注入防止）
        safe_url = final_url if _is_http_url(final_url) else ""
        # carrier では自前ストレージに保存できた成果物の署名 URL を UI から隠し、
        # object_key 経由で別途「リンクファイル」を発行させる（LGWAN 端末は本体へ直接届かない）。
        carrier = (
            delivery or artifact_delivery.resolve_delivery(ARTIFACT_DELIVERY_MODE, request)
        ) == "carrier" and bool(object_key)
        art_out = {
            **a,
            "file_url": "" if carrier else safe_url,
            # 再ホストできた非画像 content は UI を URL/carrier に寄せる
            "content": "" if (object_key or (safe_url and not hide_source)) else a.get("content"),
        }
        if object_key:
            art_out["object_key"] = object_key
        if mime:
            art_out["mime_type"] = mime
        new_arts.append(art_out)
        if carrier:
            carrier_names.append(name)
        elif safe_url and not hide_source:
            links.append((name, safe_url, mime))
        try:
            audit.record(
                request,
                action="file.output",
                usecase="exapp",
                output_text=(
                    f"{name} -> {'objstore' if presigned else 'source-url'}"
                ),
                **(audit_user or {}),
            )
        except Exception:  # noqa: BLE001
            pass

    if isinstance(outputs, str) and (links or carrier_names):
        lines = ["", "## 生成されたファイル", ""]
        for name, url, mime in links:
            # 表示名は Markdown/HTML を無効化（リンク注入・フィッシング防止）
            suffix = f"（{_md_escape(mime)}）" if mime else ""
            lines.append(f"- [{_md_escape(name)}]({url})" + suffix)
        if carrier_names:
            for name in carrier_names:
                lines.append(f"- {_md_escape(name)}")
            lines.append("")
            lines.append(
                "LGWAN 端末からは上記ファイルを直接ダウンロードできません。"
                "下の「リンクファイル」ボタンから取得し、"
                "データ持ち出し経路でインターネット接続端末へ移してから開いてください。"
            )
        outputs = outputs + "\n" + "\n".join(lines)
    return outputs, new_arts


# ---------------------------------------------------------------------------
# キャリアファイル（LGWAN 持ち出し用のダウンロード URL 記載ファイル）生成
# ---------------------------------------------------------------------------
_JST = timezone(timedelta(hours=9))


def _carrier_expiry_text() -> str:
    """キャリア内に記載する URL 有効期限（署名発行時点から S3_PRESIGN_EXPIRY 秒後）。"""
    dt = datetime.now(_JST) + timedelta(seconds=objstore.S3_PRESIGN_EXPIRY)
    return dt.strftime("%Y-%m-%d %H:%M (JST)")


def _carrier_txt(display_name: str, url: str, expiry: str) -> str:
    return (
        "成果物ダウンロード情報\n"
        "====================\n"
        f"ファイル名: {display_name}\n"
        f"有効期限: {expiry}\n"
        "ダウンロードURL:\n"
        f"{url}\n"
        "\n"
        "【手順】\n"
        "1. インターネット接続端末のブラウザで上記 URL を開く\n"
        "2. 表示されたファイルを保存する\n"
        "※ この URL を知っていれば期限内は誰でもダウンロードできます。第三者に共有しないでください。\n"
    )


def _carrier_html(display_name: str, url: str, expiry: str) -> str:
    """外部リソース・スクリプトを含まない単一の静的 HTML を返す。"""
    name = html.escape(display_name)
    href = html.escape(url, quote=True)
    text = html.escape(url)
    exp = html.escape(expiry)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="ja">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>成果物ダウンロード: {name}</title>\n"
        "<style>body{font-family:sans-serif;max-width:720px;margin:40px auto;padding:0 16px;"
        "line-height:1.7;color:#1a1a1a}h1{font-size:1.3rem}"
        ".url{width:100%;box-sizing:border-box;padding:8px;font-family:monospace;font-size:.9rem}"
        ".btn{display:inline-block;margin:12px 0;padding:10px 20px;background:#1a3aad;color:#fff;"
        "text-decoration:none;border-radius:6px}.note{color:#555;font-size:.9rem}</style>\n"
        "</head>\n<body>\n"
        "<h1>成果物ダウンロード情報</h1>\n"
        f"<p>ファイル名: <strong>{name}</strong><br>有効期限: {exp}</p>\n"
        f'<p><a class="btn" href="{href}">インターネット接続端末でダウンロード</a></p>\n'
        "<p>上のボタンが使えない場合は、次の URL をコピーしてブラウザで開いてください。</p>\n"
        f'<textarea class="url" rows="4" readonly>{text}</textarea>\n'
        '<p class="note">※ この URL を知っていれば期限内は誰でもダウンロードできます。'
        "第三者に共有しないでください。</p>\n"
        "</body>\n</html>\n"
    )


app = FastAPI(title="Open GENAI Local Backend", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup() -> None:
    security_warn.warn_insecure_defaults()
    storage.init_db()
    teams_store.init_db(seed_exapps=EXAPP_SEEDS)
    try:
        n = teams_store.fail_in_progress_exapp_histories(
            "whisper", WHISPER_INTERRUPTED_MESSAGE
        )
        if n:
            print(f"[startup] 中断した文字起こしをエラーにしました: {n}")
    except Exception as e:  # noqa: BLE001
        print(f"[startup] 中断した文字起こしの整理に失敗: {e}")
    # リネーム前の未編集シード文言（例: 旧「情報化企画書エディタ」）を現行シードへ揃える。
    try:
        _reconcile_stale_seed_labels()
    except Exception as e:  # noqa: BLE001
        print(f"[startup] 旧シード文言の整理に失敗: {e}")
    try:
        _migrate_procuretech_exapp_id()
    except Exception as e:  # noqa: BLE001
        print(f"[startup] 情報化企画書ナビ ID の移行に失敗: {e}")
    try:
        _migrate_jigyo_exapp_id()
    except Exception as e:  # noqa: BLE001
        print(f"[startup] 二週間の仕事 ID の移行に失敗: {e}")
    try:
        _migrate_nishukan_catalog_to_tasklog()
    except Exception as e:  # noqa: BLE001
        print(f"[startup] Tasklog へのカタログ移行に失敗: {e}")
    try:
        _migrate_hearing_to_notebook()
    except Exception as e:  # noqa: BLE001
        print(f"[startup] ノートブック ID の移行に失敗: {e}")
    for ex_app_id in RETIRED_SEED_EXAPP_IDS:
        teams_store.delete_exapp(COMMON_TEAM_ID, ex_app_id, allow_builtin=True)
    # 各チームに「ナレッジ検索」を1つだけ用意し、旧管理系 RAG アプリは削除（冪等）。
    # 管理は専用ページ /knowledge に統合済み。
    try:
        _ensure_team_rag_search()
    except Exception as e:  # noqa: BLE001
        print(f"[startup] チーム RAG の整理に失敗: {e}")
    audit.start()
    objstore.start_retention_scheduler()
    os.makedirs(FILES_DIR, exist_ok=True)
    # 氏名判定の GiNZA は初回ロードが重い。起動時に背後で温めて、
    # 最初の添付でモデル読込を待たせない（未導入なら pii_scan 側で無効化される）。
    def _warm_pii_ner() -> None:
        try:
            from shared.pii_scan import _get_nlp

            _get_nlp()
        except Exception as e:  # noqa: BLE001 - 温め失敗で起動は止めない
            print(f"[startup] 氏名判定モデルの事前読込をスキップ: {e}")

    import threading as _threading

    _threading.Thread(target=_warm_pii_ner, name="pii-ner-warmup", daemon=True).start()


def _account_rate_response(claims: dict[str, Any]) -> JSONResponse | None:
    """同じアカウントの短い時間の API が上限を超えていたら 429。"""
    gate = account_rate.limiter()
    key = account_rate.account_key(claims)
    if gate.allow(key):
        return None
    return JSONResponse(
        status_code=429,
        content={"error": "too many requests"},
        headers={
            "Retry-After": str(gate.retry_after(key)),
            "Access-Control-Allow-Origin": "*",
        },
    )


# ---------------------------------------------------------------------------
# 認証ミドルウェア（ブラウザ向け API を JWT で保護）
# ---------------------------------------------------------------------------
@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if request.method == "OPTIONS" or _is_public_path(path):
        return await call_next(request)

    authz = request.headers.get("authorization", "")
    if authz.startswith("Bearer "):
        try:
            claims = auth.verify_token(authz[7:])
        except Exception:  # noqa: BLE001 - トークン不正は 401 に集約
            pass
        else:
            # トークン検証のあとで起きた例外は 401 にしない。
            # ここに含めると、プロフィール取得の失敗がログアウトになる。
            # 画面の HTTP 中継は WebSocket の代わりに短い間隔で往復する。
            # アカウント回数に含めると、操作中に他の API ごと 429 になる。
            # マイクの HTTP 中継も、音声の POST と取り出しが短時間に繰り返される。
            if not browser_relay.is_relay_path(path) and not whisper_live_http.is_live_http_path(
                path
            ):
                limited = _account_rate_response(claims)
                if limited is not None:
                    return limited
            return await call_next(request)

    if _patchform_service_request(request):
        return await call_next(request)

    return JSONResponse(
        status_code=401,
        content={"error": "unauthorized"},
        headers={"Access-Control-Allow-Origin": "*"},
    )


# ---------------------------------------------------------------------------
# 監査アクセスログ（全 API 共通）。auth_middleware より後に登録 = 外側で動作。
# ---------------------------------------------------------------------------
@app.middleware("http")
async def audit_access_middleware(request: Request, call_next):
    if (
        request.method == "OPTIONS"
        or browser_relay.is_relay_path(request.url.path)
        or whisper_live_http.is_live_http_path(request.url.path)
        or request.url.path
        in {
            "/ssh/ws",
            "/browser/ws",
            "/browser/audio",
            "/worldmonitor/gate",
            "/office/gate",
        }
    ):
        return await call_next(request)
    started = time.monotonic()
    response = await call_next(request)
    try:
        audit.record_access(
            request,
            status=response.status_code,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
    except Exception:  # noqa: BLE001 - ログ失敗は本処理に影響させない
        pass
    return response


# ---------------------------------------------------------------------------
# SAML 認証 (backend = SAML SP)
# ---------------------------------------------------------------------------
async def _prepare_saml_request(request: Request) -> dict[str, Any]:
    form: dict[str, Any] = {}
    if request.method == "POST":
        raw = await request.form()
        form = {k: v for k, v in raw.items()}
    # リバースプロキシ配下では request.url.scheme が http のままになるため、
    # X-Forwarded-* を優先して Recipient 検証用の公開 URL を組み立てる。
    # 前面プロキシがオリジンへ運用者 Host で来る場合は、PUBLIC_URL のホストで検証する。
    forwarded_proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    host = request.headers.get("x-forwarded-host") or request.headers.get(
        "host", "localhost:8000"
    )
    if ops_login.from_saml_source(request):
        public = ops_login.public_frontend()
        parsed = urlparse(public) if public else None
        if parsed and parsed.hostname:
            host = parsed.hostname
            if parsed.scheme in ("http", "https"):
                forwarded_proto = parsed.scheme
    forwarded_port = request.headers.get("x-forwarded-port")
    if forwarded_port:
        server_port = forwarded_port
    elif ":" in host:
        server_port = host.split(":", 1)[1]
    else:
        server_port = "443" if forwarded_proto == "https" else "80"
    return {
        "https": "on" if forwarded_proto == "https" else "off",
        "http_host": host,
        "server_port": server_port,
        "script_name": _saml_script_name(request),
        "get_data": dict(request.query_params),
        "post_data": form,
    }


def _saml_script_name(request: Request) -> str:
    """proxy 経由で /api が除去された path を、SAML 検証用に復元する。"""
    path = request.url.path
    prefix = request.headers.get("x-forwarded-prefix", "").rstrip("/")
    if not prefix:
        prefix = PUBLIC_API_PATH_PREFIX
    if prefix and not path.startswith(f"{prefix}/"):
        return f"{prefix}{path}"
    return path


@app.get("/auth/login")
async def auth_login(request: Request) -> Response:
    dest = access_split.login_destination(request)
    if dest.kind == "portal_and_saml":
        return HTMLResponse(content=portal_login.combined_login_form(request))
    if dest.kind == "portal":
        return HTMLResponse(content=portal_login.login_form(request))
    if dest.kind == "ops" or ops_login.enabled(request):
        return HTMLResponse(content=ops_login.login_form(request))
    if dest.kind == "redirect" and dest.url:
        return RedirectResponse(dest.url, status_code=302)
    if dest.kind == "blank":
        return HTMLResponse(content="", status_code=200)
    relay = request.query_params.get("redirect") or dest.relay or access_split.lgwan_public() or FRONTEND_URL
    try:
        req = await _prepare_saml_request(request)
        saml_auth = auth.build_saml_auth(req)
        sso_url = saml_auth.login(return_to=relay)
    except Exception as e:  # noqa: BLE001
        auth.reset_settings_cache()
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "IdP(Keycloak) に接続できません。起動直後の可能性があります。"
                    f"少し待って再試行してください: {e}"
                )
            },
        )
    return RedirectResponse(sso_url, status_code=303)


@app.post("/auth/saml/acs")
async def auth_acs(request: Request) -> Response:
    req = await _prepare_saml_request(request)
    saml_auth = auth.build_saml_auth(req)
    saml_home = access_split.lgwan_public() or FRONTEND_URL
    relay = req["post_data"].get("RelayState") or saml_home
    target = relay if str(relay).startswith("http") else saml_home

    try:
        saml_auth.process_response()
    except Exception as exc:  # noqa: BLE001 — IdP 応答の検証例外をログイン失敗へ落とす
        reason = str(exc) or type(exc).__name__
        print(f"[auth] SAML 検証例外: {reason}")
        audit.record(
            request, action="auth.login", status=401, output_text=f"SAML検証例外: {reason}"
        )
        # Keycloak 再構成後の古い IdP メタデータ/証明書キャッシュを次回で刷新する
        auth.reset_settings_cache()
        return RedirectResponse(f"{saml_home}/auth-error", status_code=303)

    errors = saml_auth.get_errors()
    if errors or not saml_auth.is_authenticated():
        reason = saml_auth.get_last_error_reason() or ",".join(errors)
        print(f"[auth] SAML 検証失敗: {reason}")
        audit.record(
            request, action="auth.login", status=401, output_text=f"SAML検証失敗: {reason}"
        )
        # Keycloak 再構成後の古い IdP メタデータ/証明書キャッシュを次回で刷新する
        auth.reset_settings_cache()
        return RedirectResponse(f"{saml_home}/auth-error", status_code=303)

    attrs = saml_auth.get_attributes()
    # 識別子(メール)は表記ゆれで別人物扱いにならないよう正規化して用いる
    nameid = teams_store.normalize_email(saml_auth.get_nameid())
    email = teams_store.normalize_email((attrs.get("email") or [nameid])[0])
    name = (attrs.get("name") or [email])[0]
    groups = list(attrs.get("groups") or [])
    session_index = saml_auth.get_session_index()

    audit.record(
        request,
        action="auth.login",
        status=200,
        user_id=nameid,
        user_email=email,
        user_name=name,
        groups=groups,
    )

    # ローカル DB 上でいずれかのチームの管理者なら TeamAdminGroup を付与
    # （Keycloak 側でグループを手動設定しなくてもチーム管理 UI が使えるようにする）
    if teams_store.user_admins_any_team(nameid) and "TeamAdminGroup" not in groups:
        groups.append("TeamAdminGroup")

    token = auth.mint_token(
        sub=nameid,
        email=email,
        name=name,
        groups=groups,
        session_index=session_index,
    )
    return RedirectResponse(f"{target.rstrip('/')}/#token={token}", status_code=303)


@app.get("/auth/saml/metadata")
async def auth_metadata() -> Response:
    try:
        metadata = auth.get_sp_metadata()
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=500, content={"error": str(e)})
    return Response(content=metadata, media_type="text/xml")


def _bearer_claims(authorization: str | None) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    if not authorization or not authorization.startswith("Bearer "):
        return None, JSONResponse(status_code=401, content={"error": "unauthorized"})
    try:
        return auth.verify_token(authorization[7:]), None
    except Exception:  # noqa: BLE001
        return None, JSONResponse(status_code=401, content={"error": "unauthorized"})


def _session_idents(claims: dict[str, Any]) -> list[str]:
    return [str(claims.get("sub") or ""), str(claims.get("email") or "")]


async def _end_keycloak_sessions(*idents: str) -> str:
    """庁内アカウントの SSO を終わらせる。ended / skipped / error。"""
    try:
        found = await portal_login.logout_sessions(*idents)
    except Exception as exc:  # noqa: BLE001
        print(f"[auth] Keycloak のセッション終了に失敗: {exc}")
        return "error"
    return "ended" if found else "skipped"


@app.get("/auth/me")
async def auth_me(authorization: str | None = Header(default=None)) -> JSONResponse:
    claims, err = _bearer_claims(authorization)
    if err or claims is None:
        return err or JSONResponse(status_code=401, content={"error": "unauthorized"})
    return JSONResponse(content=claims)


@app.get("/auth/session")
async def auth_session(authorization: str | None = Header(default=None)) -> JSONResponse:
    """今のログインの絶対期限。画面が「いつ再ログインか」を出すために使う。"""
    claims, err = _bearer_claims(authorization)
    if err or claims is None:
        return err or JSONResponse(status_code=401, content={"error": "unauthorized"})
    row = sessions.get(str(claims.get("sid") or ""))
    if row is None:
        return JSONResponse(status_code=401, content={"error": "unauthorized"})
    auth_time = int(row["auth_time"])
    return JSONResponse(
        content={
            "authTime": auth_time,
            "absoluteExpiresAt": sessions.deadline(auth_time),
            "expiresAt": claims.get("exp"),
        }
    )


@app.post("/auth/refresh")
async def auth_refresh(
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """作業中のアプリ JWT を同じログインのまま再発行する（Keycloak 再認証なし）。

    JWT の期限が切れていても、サーバ側セッションが生きていてリセット時刻の前なら新しい JWT を返す。
    失効・リセット時刻の超過・署名不正は 401（フロントはログイン画面へ誘導する）。
    """
    if not authorization or not authorization.startswith("Bearer "):
        return JSONResponse(status_code=401, content={"error": "unauthorized"})
    try:
        token = auth.refresh_token(authorization[7:])
    except Exception:  # noqa: BLE001 - トークン不正/猶予超過は 401 に集約
        return JSONResponse(status_code=401, content={"error": "unauthorized"})
    return JSONResponse(content={"token": token})


async def _revoke_login_sessions(
    request: Request,
    claims: dict[str, Any],
    *,
    keep_sid: str | None,
) -> JSONResponse:
    """この利用者のアプリログインを切り、庁内アカウントの SSO も終わらせる。"""
    idents = _session_idents(claims)
    revoked = sessions.revoke_matching(idents, keep_sid=keep_sid)
    identity_provider = await _end_keycloak_sessions(*idents)
    groups = claims.get("groups")
    audit.record(
        request,
        action="auth.session.revoke",
        status=200,
        user_id=str(claims.get("sub") or ""),
        user_email=str(claims.get("email") or ""),
        user_name=str(claims.get("name") or ""),
        groups=list(groups) if isinstance(groups, list) else [],
        output_text=f"revoked={revoked} keep_current={bool(keep_sid)} idp={identity_provider}",
    )
    return JSONResponse(
        content={"revoked": revoked, "identityProvider": identity_provider}
    )


@app.post("/auth/sessions/revoke-others")
async def auth_revoke_other_sessions(
    request: Request,
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """今のブラウザ以外のログインを切る。コピーされた JWT もここで死ぬ。"""
    claims, err = _bearer_claims(authorization)
    if err or claims is None:
        return err or JSONResponse(status_code=401, content={"error": "unauthorized"})
    sid = claims.get("sid")
    keep = sid if isinstance(sid, str) else None
    return await _revoke_login_sessions(request, claims, keep_sid=keep)


@app.post("/auth/sessions/revoke-all")
async def auth_revoke_all_sessions(
    request: Request,
    authorization: str | None = Header(default=None),
) -> JSONResponse:
    """すべての端末のログインを切る。呼び出し元の JWT も同時に無効になる。"""
    claims, err = _bearer_claims(authorization)
    if err or claims is None:
        return err or JSONResponse(status_code=401, content={"error": "unauthorized"})
    return await _revoke_login_sessions(request, claims, keep_sid=None)


@app.get("/auth/logout")
async def auth_logout(
    request: Request, token: str | None = Query(default=None)
) -> Response:
    """SAML シングルログアウト(SLO) を開始し、Keycloak のセッションも終了させる。

    token(JWT) から nameid / session_index を取り出して LogoutRequest を組み立てる。
    運用者ログイン（sidx なし）と失敗時はローカルのみのログアウト。
    戻り先はリクエストの Host（運用者ホストを FRONTEND_URL へ飛ばさない）。
    """
    claims: dict | None = None
    if token:
        try:
            # 期限切れや、すでに切ったセッションでも NameID は読んで SLO する。
            claims = auth.read_token(token, allow_expired=True)
        except Exception:  # noqa: BLE001
            claims = None
    if claims:
        sid = claims.get("sid")
        if isinstance(sid, str) and sid:
            sessions.revoke(sid)
        groups = claims.get("groups")
        audit.record(
            request,
            action="auth.logout",
            status=200,
            user_id=str(claims.get("sub") or ""),
            user_email=str(claims.get("email") or ""),
            user_name=str(claims.get("name") or ""),
            groups=list(groups) if isinstance(groups, list) else [],
        )
    return_to = ops_login.signed_out_url(request, claims)
    if token and claims and claims.get("sidx"):
        try:
            req = await _prepare_saml_request(request)
            saml_auth = auth.build_saml_auth(req)
            slo_url = saml_auth.logout(
                return_to=return_to,
                name_id=claims.get("sub"),
                session_index=claims.get("sidx"),
                name_id_format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress",
            )
            return RedirectResponse(slo_url, status_code=303)
        except Exception as e:  # noqa: BLE001
            print(f"[auth] SLO 開始に失敗、ローカルログアウトにフォールバック: {e}")
    return RedirectResponse(return_to, status_code=303)


@app.post("/auth/ops")
async def auth_ops(request: Request) -> Response:
    """運用者ホスト専用の ID/PW ログイン。Host 不一致または SAML 出口 IP からは 404。"""
    if not ops_login.enabled(request):
        return JSONResponse(status_code=404, content={"error": "not found"})
    error, location, _user = await ops_login.handle_post(
        request, mint_token=auth.mint_token, audit=audit
    )
    if error or not location:
        body = ops_login.login_form(request, error=error or "ログインに失敗しました。")
        return HTMLResponse(status_code=401, content=body)
    return RedirectResponse(location, status_code=303)


@app.post("/auth/portal")
async def auth_portal(request: Request) -> Response:
    """インターネット入口、または庁内ホストの ID/パスワード。Host 不一致は 404。"""
    on_lgwan = portal_login.lgwan_portal_enabled() and access_split.is_lgwan_request(request)
    if not portal_login.enabled(request) and not on_lgwan:
        return JSONResponse(status_code=404, content={"error": "not found"})
    error, location, _user, ident = await portal_login.handle_post(
        request, mint_token=auth.mint_token, audit=audit
    )
    if error or not location:
        form = portal_login.combined_login_form if on_lgwan else portal_login.login_form
        body = form(
            request, error=error or "ログインに失敗しました。", ident=ident
        )
        return HTMLResponse(status_code=401, content=body)
    return RedirectResponse(location, status_code=303)


@app.get("/auth/saml/sls")
async def auth_sls(request: Request) -> Response:
    """IdP からの SLO 応答/要求を処理し、サインアウト完了画面へ戻す。"""
    req = await _prepare_saml_request(request)
    saml_auth = auth.build_saml_auth(req)
    try:
        saml_auth.process_slo(delete_session_cb=lambda: None)
    except Exception as e:  # noqa: BLE001
        print(f"[auth] SLO 応答処理エラー: {e}")
    return RedirectResponse(f"{FRONTEND_URL}/signed-out", status_code=303)


# ---------------------------------------------------------------------------
# ヘルス / メタ
# ---------------------------------------------------------------------------
@app.get("/health")
async def health() -> dict[str, Any]:
    """無認証向け。モデル一覧など内部情報は含めない。"""
    return {"status": "ok"}


@app.get("/health/details")
async def health_details() -> dict[str, Any]:
    """認証必須。利用可能モデル一覧などを返す。"""
    return {"status": "ok", "models": await llm.list_models()}


# ---------------------------------------------------------------------------
# チャット履歴 (genU API)
# ---------------------------------------------------------------------------
@app.post("/chats", response_model=None)
async def create_chat(request: Request) -> dict[str, Any] | JSONResponse:
    user_id, tenant_id, _ = _request_scope(request)
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - body 省略時はデフォルト usecase
        body = {}
    usecase = body.get("usecase") or "/chat"
    return {"chat": storage.create_chat(user_id, usecase, tenant_id)}


@app.get("/chats")
async def list_chats(request: Request) -> dict[str, Any]:
    user_id, tenant_id, _ = _request_scope(request)
    return {"data": storage.list_chats(user_id, tenant_id), "lastEvaluatedKey": None}


@app.get("/chats/{chat_id}")
async def find_chat(chat_id: str, request: Request) -> JSONResponse:
    user_id, tenant_id, _ = _request_scope(request)
    chat = storage.find_chat(chat_id, user_id, tenant_id)
    if not chat:
        return JSONResponse(status_code=404, content={"message": "chat not found"})
    return JSONResponse(content={"chat": chat})


@app.delete("/chats/{chat_id}")
async def delete_chat(chat_id: str, request: Request) -> JSONResponse:
    user_id, tenant_id, _ = _request_scope(request)
    ok = storage.delete_chat(chat_id, user_id, tenant_id)
    if not ok:
        return JSONResponse(status_code=404, content={"message": "chat not found"})
    return JSONResponse(content={})


@app.put("/chats/{chat_id}/title")
async def update_title(chat_id: str, request: Request) -> JSONResponse:
    user_id, tenant_id, _ = _request_scope(request)
    body = await request.json()
    chat = storage.update_title(chat_id, user_id, body.get("title", ""), tenant_id)
    if not chat:
        return JSONResponse(status_code=404, content={"message": "chat not found"})
    return JSONResponse(content={"chat": chat})


# ---------------------------------------------------------------------------
# 保存した図（draw.io）。チャット履歴とは別に、利用者と棟で分ける。
# ---------------------------------------------------------------------------
_DIAGRAM_TITLE_MAX = 200
_DIAGRAM_MERMAID_MAX = 200_000
_DIAGRAM_XML_MAX = 2_000_000
_DIAGRAM_INSTRUCTION_MAX = 200_000
_DIAGRAM_TYPES = frozenset(
    {
        "AI",
        "flowchart",
        "piechart",
        "mindmap",
        "quadrantchart",
        "sequencediagram",
        "timeline",
        "gitgraph",
        "erdiagram",
        "classdiagram",
        "statediagram",
        "xychart",
        "blockdiagram",
        "architecture",
        "ganttchart",
        "userjourney",
        "sankeychart",
        "requirementdiagram",
        "networkpacket",
    }
)


def _diagram_text(value: Any, *, limit: int, field: str) -> str | JSONResponse:
    if value is None:
        return ""
    if not isinstance(value, str):
        return JSONResponse(
            status_code=400, content={"message": f"{field} は文字列で指定してください"}
        )
    if len(value) > limit:
        return JSONResponse(
            status_code=400, content={"message": f"{field} が長すぎます"}
        )
    return value


def _diagram_title(value: Any, *, default: str = "無題の図") -> str | JSONResponse:
    text = _diagram_text(
        value if value is not None else "", limit=_DIAGRAM_TITLE_MAX, field="title"
    )
    if isinstance(text, JSONResponse):
        return text
    stripped = text.strip()
    return stripped or default


def _diagram_type(value: Any) -> str | JSONResponse:
    text = _diagram_text(value, limit=40, field="diagramType")
    if isinstance(text, JSONResponse):
        return text
    if text and text not in _DIAGRAM_TYPES:
        return JSONResponse(
            status_code=400, content={"message": "図の種類が正しくありません"}
        )
    return text


@app.get("/diagrams", response_model=None)
async def list_saved_diagrams(request: Request) -> dict[str, Any] | JSONResponse:
    user_id, tenant_id, _ = _request_scope(request)
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    return {"diagrams": storage.list_diagrams(user_id, tenant_id)}


@app.post("/diagrams")
async def create_saved_diagram(request: Request) -> JSONResponse:
    user_id, tenant_id, _ = _request_scope(request)
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    body = await request.json()
    title = _diagram_title(body.get("title"))
    if isinstance(title, JSONResponse):
        return title
    mermaid_source = _diagram_text(
        body.get("mermaidSource"), limit=_DIAGRAM_MERMAID_MAX, field="mermaidSource"
    )
    if isinstance(mermaid_source, JSONResponse):
        return mermaid_source
    drawio_xml = _diagram_text(
        body.get("drawioXml"), limit=_DIAGRAM_XML_MAX, field="drawioXml"
    )
    if isinstance(drawio_xml, JSONResponse):
        return drawio_xml
    instruction = _diagram_text(
        body.get("instruction"), limit=_DIAGRAM_INSTRUCTION_MAX, field="instruction"
    )
    if isinstance(instruction, JSONResponse):
        return instruction
    diagram_type = _diagram_type(body.get("diagramType"))
    if isinstance(diagram_type, JSONResponse):
        return diagram_type
    diagram = storage.create_diagram(
        user_id,
        tenant_id,
        title,
        mermaid_source,
        drawio_xml,
        instruction,
        diagram_type,
    )
    return JSONResponse(status_code=201, content={"diagram": diagram})


@app.get("/diagrams/{diagram_id}")
async def find_saved_diagram(diagram_id: str, request: Request) -> JSONResponse:
    user_id, tenant_id, _ = _request_scope(request)
    diagram = storage.find_diagram(diagram_id, user_id, tenant_id)
    if not diagram:
        return JSONResponse(status_code=404, content={"message": "diagram not found"})
    return JSONResponse(content={"diagram": diagram})


@app.put("/diagrams/{diagram_id}")
async def update_saved_diagram(diagram_id: str, request: Request) -> JSONResponse:
    user_id, tenant_id, _ = _request_scope(request)
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    body = await request.json()
    title: str | None = None
    mermaid_source: str | None = None
    drawio_xml: str | None = None
    instruction: str | None = None
    diagram_type: str | None = None
    if "title" in body:
        parsed = _diagram_title(body.get("title"), default="")
        if isinstance(parsed, JSONResponse):
            return parsed
        if not parsed:
            return JSONResponse(
                status_code=400, content={"message": "title を空にはできません"}
            )
        title = parsed
    if "mermaidSource" in body:
        parsed_mermaid = _diagram_text(
            body.get("mermaidSource"), limit=_DIAGRAM_MERMAID_MAX, field="mermaidSource"
        )
        if isinstance(parsed_mermaid, JSONResponse):
            return parsed_mermaid
        mermaid_source = parsed_mermaid
    if "drawioXml" in body:
        parsed_xml = _diagram_text(
            body.get("drawioXml"), limit=_DIAGRAM_XML_MAX, field="drawioXml"
        )
        if isinstance(parsed_xml, JSONResponse):
            return parsed_xml
        drawio_xml = parsed_xml
    if "instruction" in body:
        parsed_instruction = _diagram_text(
            body.get("instruction"),
            limit=_DIAGRAM_INSTRUCTION_MAX,
            field="instruction",
        )
        if isinstance(parsed_instruction, JSONResponse):
            return parsed_instruction
        instruction = parsed_instruction
    if "diagramType" in body:
        parsed_type = _diagram_type(body.get("diagramType"))
        if isinstance(parsed_type, JSONResponse):
            return parsed_type
        diagram_type = parsed_type
    if (
        title is None
        and mermaid_source is None
        and drawio_xml is None
        and instruction is None
        and diagram_type is None
    ):
        return JSONResponse(
            status_code=400, content={"message": "更新する項目がありません"}
        )
    diagram = storage.update_diagram(
        diagram_id,
        user_id,
        tenant_id,
        title=title,
        mermaid_source=mermaid_source,
        drawio_xml=drawio_xml,
        instruction=instruction,
        diagram_type=diagram_type,
    )
    if not diagram:
        return JSONResponse(status_code=404, content={"message": "diagram not found"})
    return JSONResponse(content={"diagram": diagram})


@app.delete("/diagrams/{diagram_id}")
async def delete_saved_diagram(diagram_id: str, request: Request) -> JSONResponse:
    user_id, tenant_id, _ = _request_scope(request)
    ok = storage.delete_diagram(diagram_id, user_id, tenant_id)
    if not ok:
        return JSONResponse(status_code=404, content={"message": "diagram not found"})
    return JSONResponse(content={})


@app.get("/chats/{chat_id}/messages")
async def list_messages(chat_id: str, request: Request) -> dict[str, Any]:
    user_id, tenant_id, _ = _request_scope(request)
    messages = storage.list_messages(chat_id, user_id, tenant_id)
    return {"messages": filesig.refresh_image_result_urls(messages)}


@app.post("/chats/{chat_id}/messages")
async def create_messages(chat_id: str, request: Request) -> JSONResponse:
    user_id, tenant_id, _ = _request_scope(request)
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    body = await request.json()
    messages = _masked_messages(body.get("messages", []), tenant_id)
    recorded = storage.create_messages(chat_id, user_id, messages, tenant_id)
    if recorded is None:
        return JSONResponse(status_code=404, content={"message": "chat not found"})
    # 監査ログ（内容ログ）: 確定メッセージを証跡として記録（messages テーブルとは独立）
    for m in messages:
        audit.record(
            request,
            action="chat.message",
            usecase=m.get("usecase") or "/chat",
            chatId=chat_id,
            input_text=m.get("content", "") if m.get("role") == "user" else "",
            output_text=m.get("content", "") if m.get("role") == "assistant" else "",
            model=m.get("llmType"),
        )
    return JSONResponse(content={"messages": recorded})


IMAGE_RESULT_EXTRA_NAME = "open-genai-generated-image"


@app.put("/chats/{chat_id}/messages/{message_id}/image-result")
async def save_image_result(
    chat_id: str, message_id: str, request: Request
) -> JSONResponse:
    """画像生成結果を assistant メッセージの extraData に永続化する。"""
    user_id, tenant_id, _ = _request_scope(request)
    body = await request.json()
    images_b64 = body.get("images") or []
    meta = dict(body.get("meta") or {})
    source_b64 = body.get("sourceImage") or ""

    stored_images: list[dict[str, str]] = []
    for b64 in images_b64:
        if not b64:
            continue
        raw_str = b64.split(",", 1)[1] if isinstance(b64, str) and "," in b64 else b64
        try:
            raw = base64.b64decode(raw_str)
        except (ValueError, TypeError):
            continue
        key = f"image-gen/{chat_id}/{message_id}/{uuid.uuid4().hex}.png"
        full = _safe_path(key)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(raw)
        stored_images.append(
            {"fileUrl": filesig.build_signed_path(key, "GET")}
        )

    if source_b64:
        raw_src = (
            source_b64.split(",", 1)[1]
            if isinstance(source_b64, str) and "," in source_b64
            else source_b64
        )
        try:
            src = base64.b64decode(raw_src)
        except (ValueError, TypeError):
            src = b""
        if src:
            src_key = f"image-gen/{chat_id}/{message_id}/{uuid.uuid4().hex}-source.png"
            src_full = _safe_path(src_key)
            os.makedirs(os.path.dirname(src_full), exist_ok=True)
            with open(src_full, "wb") as f:
                f.write(src)
            meta["sourceImage"] = {
                "fileUrl": filesig.build_signed_path(src_key, "GET")
            }

    if not stored_images:
        return JSONResponse(status_code=400, content={"message": "images are empty"})

    payload = {"version": 1, **meta, "images": stored_images}
    extra_data = [
        {
            "type": "json",
            "name": IMAGE_RESULT_EXTRA_NAME,
            "source": {
                "type": "json",
                "mediaType": "application/json",
                "data": json.dumps(payload, ensure_ascii=False),
            },
        }
    ]
    updated = storage.update_message_extra_data(
        chat_id, user_id, message_id, extra_data, tenant_id
    )
    if not updated:
        return JSONResponse(status_code=404, content={"message": "message not found"})
    return JSONResponse(content={"message": updated})


@app.post("/chats/{chat_id}/messages/{message_id}/diagram")
async def create_message_diagram(
    chat_id: str, message_id: str, request: Request
) -> JSONResponse:
    """回答の補足図を、ボタン操作のタイミングで作って返す。

    クリックが図の要求なので、要不要は判断しない。
    同じ回答への再表示は、今の作り方で保存済みの結果を返す。回答を保存し直すと結果は消える。
    """
    user_id, tenant_id, claims = _request_scope(request)
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    answer = storage.get_assistant_answer(chat_id, user_id, message_id, tenant_id)
    if not answer:
        return JSONResponse(status_code=404, content={"error": "回答が見つかりません"})

    cached = storage.get_message_diagram(chat_id, message_id)
    if cached:
        return JSONResponse(content=cached)

    body: dict[str, Any] = {}
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            parsed = await request.json()
        except json.JSONDecodeError:
            parsed = {}
        if isinstance(parsed, dict):
            body = parsed
    model = body.get("model") if isinstance(body.get("model"), dict) else None
    if not model and answer.get("llmType"):
        model = {"modelId": answer["llmType"], "type": "bedrock"}
    denied = _model_denied(claims, model)
    if denied:
        return JSONResponse(status_code=403, content={"error": denied})

    try:
        result = await diagram_supplement.build_diagram(
            answer.get("content") or "",
            answer.get("userContent") or "",
            model,
        )
    except Exception as exc:  # noqa: BLE001 - 図が作れなくても回答自体は残す
        return JSONResponse(
            status_code=502,
            content={"error": f"図を用意できませんでした（{type(exc).__name__}）"},
        )

    stored = storage.save_message_diagram(chat_id, user_id, message_id, result)
    try:
        audit.record(
            request,
            action="chat.diagram",
            usecase="/chat",
            chatId=chat_id,
            model=llm.resolve_model(model if isinstance(model, dict) else None),
            input_text=answer.get("content") or "",
            output_text=stored.get("mermaid") or stored.get("status", ""),
        )
    except Exception:  # noqa: BLE001
        pass
    return JSONResponse(content=stored)


@app.post("/chats/{chat_id}/messages/{message_id}/image")
async def create_message_image(
    chat_id: str, message_id: str, request: Request
) -> JSONResponse:
    """回答の補足画像を、リンクを押したときに作って返す。"""
    user_id, tenant_id, claims = _request_scope(request)
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    answer = storage.get_assistant_answer(chat_id, user_id, message_id, tenant_id)
    if not answer:
        return JSONResponse(status_code=404, content={"error": "回答が見つかりません"})

    if not teams_store.builtin_feature_enabled(tenant_id, "image"):
        return JSONResponse(
            status_code=403,
            content={"error": "画像生成はこの棟では無効です。"},
        )
    if not await image_gen.is_image_available():
        return JSONResponse(
            status_code=503,
            content={"error": "画像生成のモデルが利用できません。"},
        )

    cached = storage.get_message_image(chat_id, message_id)
    if cached:
        return JSONResponse(content=_image_supplement_body(cached))

    body: dict[str, Any] = {}
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            parsed = await request.json()
        except json.JSONDecodeError:
            parsed = {}
        if isinstance(parsed, dict):
            body = parsed
    model = body.get("model") if isinstance(body.get("model"), dict) else None
    if not model and answer.get("llmType"):
        model = {"modelId": answer["llmType"], "type": "bedrock"}
    denied = _model_denied(claims, model)
    if denied:
        return JSONResponse(status_code=403, content={"error": denied})

    try:
        result = await image_supplement.build_image(
            answer.get("content") or "",
            answer.get("userContent") or "",
            chat_id,
            message_id,
            model,
        )
    except image_gen.ImageGenError as exc:
        return JSONResponse(
            status_code=exc.status,
            content={"error": str(exc)},
        )
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=502,
            content={"error": f"画像を用意できませんでした（{type(exc).__name__}）"},
        )

    stored = storage.save_message_image(chat_id, user_id, message_id, result)
    try:
        audit.record(
            request,
            action="chat.image",
            usecase="/chat",
            chatId=chat_id,
            model=llm.resolve_model(model if isinstance(model, dict) else None),
            input_text=answer.get("content") or "",
            output_text=stored.get("prompt") or stored.get("status", ""),
        )
    except Exception:  # noqa: BLE001
        pass
    return JSONResponse(content=_image_supplement_body(stored))


def _image_supplement_body(stored: dict[str, str]) -> dict[str, str]:
    body = {"status": stored.get("status") or "none"}
    if body["status"] != "ready":
        return body
    data_url = image_supplement.read_image_data_url(stored.get("fileKey") or "")
    if not data_url:
        return {"status": "none"}
    body["image"] = data_url
    return body


# ---------------------------------------------------------------------------
# 推論 (genU API / Lambda ストリーム代替)
# ---------------------------------------------------------------------------
@app.get("/image/health")
async def image_health() -> JSONResponse:
    """画像生成が使えるか。ローカル SD の到達、またはクラウド画像プロバイダの登録。"""
    ok = await image_gen.is_image_available()
    return JSONResponse(content={"ok": ok})


@app.post("/image/generate")
async def generate_image(request: Request) -> Response:
    """源内 Web「画像を生成」ページ向け API（Bedrock Lambda 代替）。"""
    body = await request.json()
    params = body.get("params") or {}
    try:
        image_base64 = await image_gen.generate_image_base64(params, body.get("model"))
    except image_gen.ImageGenError as exc:
        content: dict[str, str] = {"message": str(exc)}
        if exc.code:
            content["code"] = exc.code
        return JSONResponse(status_code=exc.status, content=content)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"message": str(exc)})
    except RuntimeError as exc:
        return JSONResponse(status_code=502, content={"message": str(exc)})
    return Response(content=image_base64, media_type="text/plain")


@app.post("/pii/prompt-warn")
async def pii_prompt_warn(request: Request) -> JSONResponse:
    """入力中のプロンプトについて、氏名と住所だけ警告する。送信は止めない。"""
    _user_id, tenant_id, _claims = _request_scope(request)
    body = await request.json()
    text = str(body.get("text") or "")
    from shared.pii_scan import prompt_name_address_warning

    return JSONResponse(content=prompt_name_address_warning(text, tenant_id))


@app.post("/predict")
async def predict(request: Request) -> Response:
    body = await request.json()
    messages = body.get("messages", [])
    denied = _model_denied(_claims_from_request(request), body.get("model"))
    if denied:
        return JSONResponse(status_code=403, content={"error": denied})
    ng = _ngword_denied(request, _last_user_text(messages))
    if ng:
        return JSONResponse(status_code=403, content={"error": ng})
    _user_id, tenant_id, _claims = _request_scope(request)
    messages = _masked_messages(messages, tenant_id)
    text = await llm.chat_once(
        messages, body.get("model"), request_id=body.get("id")
    )
    return JSONResponse(content=text)


@app.post("/predict/title")
async def predict_title(request: Request) -> str:
    user_id, tenant_id, claims = _request_scope(request)
    body = await request.json()
    prompt = _masked_prompt(body.get("prompt", ""), tenant_id)

    if TITLE_MODE == "llm":
        # 許可外モデルではタイトル生成もしない（空タイトルを返す）
        if _model_denied(claims, body.get("model")):
            return ""
        messages = [{"role": "user", "content": prompt}]
        raw = await llm.chat_once(messages, body.get("model"))
        title = titlegen.clean_title(raw)
        # LLM が拒否・空応答のときはユーザー発話から題名を復元する
        if not title:
            title = titlegen.fallback_title_from_prompt(prompt)
    else:
        # 既定: LLM を使わずユーザー発話から決定的に題名を作る
        title = titlegen.fallback_title_from_prompt(prompt)

    # クラウド版同様、生成したタイトルをサーバ側でチャットに保存する
    # （所有者のチャットのみ。update_title が所有者一致を強制する）
    chat = body.get("chat") or {}
    chat_id_raw = chat.get("chatId", "")
    chat_id = chat_id_raw.split("#")[1] if "#" in chat_id_raw else chat_id_raw
    if chat_id and title:
        storage.update_title(chat_id, user_id, title, tenant_id)

    return title


# ---------------------------------------------------------------------------
# システムプロンプト保存 (systemcontexts) — DynamoDB を SQLite で代替
# ---------------------------------------------------------------------------
@app.get("/systemcontexts")
async def list_system_contexts(request: Request) -> list[Any]:
    user_id, tenant_id, claims = _request_scope(request)
    # 本人 ＋ 全体公開 ＋ 所属/配下チーム共有（読取は effective tags）
    return storage.list_system_contexts(
        user_id, _effective_team_ids(user_id, claims), tenant_id
    )


@app.post("/systemcontexts")
async def create_system_context(request: Request) -> JSONResponse:
    user_id, tenant_id, claims = _request_scope(request)
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    body = await request.json()
    shared_teams, is_public = _resolve_share_teams(user_id, claims, body)
    sc = storage.create_system_context(
        user_id,
        _masked_prompt(body.get("systemContextTitle", ""), tenant_id),
        _masked_prompt(body.get("systemContext", ""), tenant_id),
        shared_tags=shared_teams,
        is_public=is_public,
        tenant_id=tenant_id,
    )
    return JSONResponse(content={"systemContext": sc})


def _resolve_share_teams(
    user_id: str, claims: dict[str, Any], body: dict[str, Any]
) -> tuple[list[str], bool]:
    """保存プロンプトの共有設定を検証して (共有先チームID, 全体公開) を返す。

    チーム共有は自分の所属チームのみ許可（システム管理者は例外）。
    """
    is_public = bool(body.get("isPublic", False))
    requested = body.get("sharedTeams") or []
    if not isinstance(requested, list):
        requested = []
    requested = [str(t).strip() for t in requested if str(t).strip()]
    if not requested:
        return [], is_public
    if _is_system_admin(claims):
        return requested, is_public
    owned = {t["teamId"] for t in _member_teams(user_id)}
    allowed = [t for t in requested if t in owned]
    return allowed, is_public


@app.put("/systemcontexts/{sc_id}/title")
async def update_system_context_title(sc_id: str, request: Request) -> JSONResponse:
    user_id, tenant_id, _ = _request_scope(request)
    body = await request.json()
    sc = storage.update_system_context_title(
        user_id, sc_id, _masked_prompt(body.get("title", ""), tenant_id), tenant_id
    )
    if not sc:
        return JSONResponse(status_code=404, content={"error": "見つかりません"})
    return JSONResponse(content={"systemContext": sc})


@app.put("/systemcontexts/{sc_id}")
async def update_system_context(sc_id: str, request: Request) -> JSONResponse:
    """保存プロンプトの本文・タイトル・共有設定を更新する（所有者のみ）。"""
    user_id, tenant_id, claims = _request_scope(request)
    body = await request.json()
    shared_teams = None
    is_public = None
    if "sharedTeams" in body or "isPublic" in body:
        shared_teams, is_public = _resolve_share_teams(user_id, claims, body)
    title = body.get("systemContextTitle")
    system_context = body.get("systemContext")
    sc = storage.update_system_context(
        user_id,
        sc_id,
        title=_masked_prompt(title, tenant_id) if isinstance(title, str) else title,
        system_context=(
            _masked_prompt(system_context, tenant_id)
            if isinstance(system_context, str)
            else system_context
        ),
        shared_tags=shared_teams,
        is_public=is_public,
        tenant_id=tenant_id,
    )
    if not sc:
        return JSONResponse(status_code=404, content={"error": "見つかりません"})
    return JSONResponse(content={"systemContext": sc})


@app.delete("/systemcontexts/{sc_id}")
async def delete_system_context(sc_id: str, request: Request) -> dict[str, Any]:
    user_id, tenant_id, _ = _request_scope(request)
    storage.delete_system_context(user_id, sc_id, tenant_id)
    return {}


@app.post("/predict/stream")
async def predict_stream(request: Request) -> StreamingResponse:
    body = await request.json()
    messages = body.get("messages", [])
    model = body.get("model")

    # 利用ポリシーで許可されていないモデルはブロック（エラー行を1件流して終了）
    denied = _model_denied(_claims_from_request(request), model)
    if not denied:
        denied = _ngword_denied(request, _last_user_text(messages))
    if denied:
        async def _blocked():
            yield json.dumps({"text": denied, "stopReason": "error"}, ensure_ascii=False) + "\n"

        return StreamingResponse(_blocked(), media_type="application/x-ndjson")

    _user_id, tenant_id, _claims = _request_scope(request)
    messages = _masked_messages(messages, tenant_id)
    generator = llm.chat_stream(messages, model, request_id=body.get("id"))
    # 監査ログ（内容ログ）: 置き換え後の入力と、集約した出力を1件記録
    audited = audit.wrap_stream(
        generator,
        request,
        action="predict.stream",
        usecase="/chat",
        input_text=_last_user_text(messages),
        model=(model or {}).get("modelId") if isinstance(model, dict) else None,
    )
    return StreamingResponse(audited, media_type="application/x-ndjson")


# ---------------------------------------------------------------------------
# 監査ログ参照（システム管理者＋個別許可された閲覧者） — 8-(1)
# 棟では分けない。閲覧できるのはシステム管理者と、システム管理者が個別に許可した
# 利用者だけ（いずれも全棟のログを閲覧する）。
# ---------------------------------------------------------------------------
def _parse_int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def _can_view_audit(claims: dict[str, Any]) -> bool:
    """監査ログを閲覧してよいか（システム管理者、または個別許可された利用者）。"""
    if _is_system_admin(claims):
        return True
    try:
        return teams_store.is_audit_viewer(_user_id(claims))
    except Exception:  # noqa: BLE001
        return False


@app.get("/admin/audit-logs")
async def list_audit_logs(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_view_audit(claims):
        return _forbidden("監査ログの閲覧には管理者権限が必要です")
    qp = request.query_params
    result = audit.query(
        user_id=qp.get("userId") or None,
        action=qp.get("action") or None,
        ts_from=_parse_int(qp.get("from")),
        ts_to=_parse_int(qp.get("to")),
        q=qp.get("q") or None,
        limit=_parse_int(qp.get("limit")) or 100,
        offset=_parse_int(qp.get("offset")) or 0,
    )
    return JSONResponse(content=result)


def _notice_email(claims: dict[str, Any]) -> str:
    return str(claims.get("email") or claims.get("sub") or "").strip().lower()


def _can_post_tenant_notice(user_id: str, tenant_id: str, is_sys: bool) -> bool:
    if _has_no_tenant(tenant_id):
        return False
    tenant = teams_store.get_tenant(tenant_id)
    if not tenant or tenant.get("kind") not in (
        teams_store.TENANT_KIND_ORG,
        teams_store.TENANT_KIND_SHARED,
    ):
        return False
    if is_sys:
        return True
    return bool(teams_store.is_tenant_admin(tenant_id, user_id))


@app.get("/notices")
async def list_notices(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "unauthorized"})
    tenant_id = _active_tenant_id(user_id, claims)
    is_sys = _is_system_admin(claims)
    try:
        items = notices.list_visible(tenant_id, _notice_email(claims) or user_id)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(status_code=500, content={"error": f"お知らせを読めませんでした: {exc}"})
    return JSONResponse(
        content={
            "items": items,
            "canPostAll": is_sys,
            "canPostTenant": _can_post_tenant_notice(user_id, tenant_id, is_sys),
        }
    )


@app.post("/notices")
async def create_notice(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "unauthorized"})
    body = await request.json()
    scope = str((body or {}).get("scope") or "").strip()
    title = str((body or {}).get("title") or "")
    text = str((body or {}).get("body") or "")
    tenant_id = _active_tenant_id(user_id, claims)
    is_sys = _is_system_admin(claims)
    if scope == "all":
        if not is_sys:
            return JSONResponse(status_code=403, content={"error": "全体へのお知らせはシステム管理者だけが書けます"})
    elif scope == "tenant":
        if not _can_post_tenant_notice(user_id, tenant_id, is_sys):
            return JSONResponse(status_code=403, content={"error": "この棟へのお知らせは書けません"})
    else:
        return JSONResponse(status_code=400, content={"error": "お知らせの宛先が不正です"})
    try:
        created = notices.create_notice(
            scope=scope,
            tenant_id=tenant_id if scope == "tenant" else "",
            title=title,
            body=text,
            author_id=user_id,
        )
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(content=created)


def _may_change_notice(current: dict[str, Any], user_id: str, claims: dict[str, Any]) -> bool:
    is_sys = _is_system_admin(claims)
    tenant_id = _active_tenant_id(user_id, claims)
    if current["scope"] == "all":
        return is_sys
    return bool(
        current["tenantId"] == tenant_id
        and _can_post_tenant_notice(user_id, tenant_id, is_sys)
    )


@app.put("/notices/{notice_id}")
async def update_notice(notice_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "unauthorized"})
    current = notices.get_notice(notice_id)
    if not current:
        return JSONResponse(status_code=404, content={"error": "お知らせが見つかりません"})
    if not _may_change_notice(current, user_id, claims):
        return JSONResponse(status_code=403, content={"error": "このお知らせは変更できません"})
    body = await request.json()
    title = str((body or {}).get("title") or "")
    text = str((body or {}).get("body") or "")
    try:
        updated = notices.update_notice(notice_id, title, text)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    if not updated:
        return JSONResponse(status_code=404, content={"error": "お知らせが見つかりません"})
    return JSONResponse(content=updated)


@app.delete("/notices/{notice_id}")
async def delete_notice(notice_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "unauthorized"})
    current = notices.get_notice(notice_id)
    if not current:
        return JSONResponse(status_code=404, content={"error": "お知らせが見つかりません"})
    if not _may_change_notice(current, user_id, claims):
        return JSONResponse(status_code=403, content={"error": "このお知らせは削除できません"})
    notices.delete_notice(notice_id)
    return JSONResponse(content={"ok": True})


@app.get("/models/allowed")
async def list_allowed_models(request: Request) -> JSONResponse:
    """現在のユーザーが利用可能なモデル ID を返す（unrestricted=true は無制限）。"""
    claims = _claims_from_request(request)
    tenant_id = _active_tenant_id(_user_id(claims), claims)
    allowed = policy.allowed_models(
        _user_scope_ids(claims), _is_system_admin(claims), tenant_id
    )
    if allowed is None:
        return JSONResponse(content={"unrestricted": True, "models": []})
    return JSONResponse(content={"unrestricted": False, "models": sorted(allowed)})


# ---------------------------------------------------------------------------
# 管理者限定サービス（modelpolicy / ngword）への書き込みプロキシ共通ヘルパ
#
# 読み取りは backend が読み取り専用で直接参照する。書き込みは各サービスが単一ライター
# のため、管理者権限を検証（403）のうえ内部署名を付けて転送する。
# ---------------------------------------------------------------------------
def _admin_app_url(base_url: str, path: str) -> str:
    if base_url.endswith("/invoke"):
        base = base_url[: -len("/invoke")]
    else:
        base = base_url.rstrip("/")
    return base + path


def _resolve_admin_tool_tenant(
    request: Request, claims: dict[str, Any], requested: str | None, forbid_msg: str
) -> tuple[str | None, bool, JSONResponse | None]:
    """棟別管理ツール（モデル利用制御／入力制限）の対象棟を決める。

    戻り値 (tenant_id, is_tenant_admin_only, error)。
    - システム管理者: requested（なければ活性棟／既定の棟）を対象にできる。
    - 棟の管理者: いま開いている棟だけ。別の棟を指定したら 403。
    """
    user_id = _user_id(claims)
    is_sys = _is_system_admin(claims)
    active = _active_tenant_id(user_id, claims)
    req = (requested or "").strip()
    org_shared = (teams_store.TENANT_KIND_ORG, teams_store.TENANT_KIND_SHARED)
    if is_sys:
        tid = req or (active if not _has_no_tenant(active) else teams_store.DEFAULT_TENANT_ID)
        tenant = teams_store.get_tenant(tid)
        if not tenant or tenant.get("kind") not in org_shared:
            return None, False, _forbidden("対象の棟が見つかりません")
        return tid, False, None
    # 棟の管理者
    if _has_no_tenant(active):
        return None, False, _forbidden(forbid_msg)
    tenant = teams_store.get_tenant(active)
    if not tenant or tenant.get("kind") not in org_shared:
        return None, False, _forbidden(forbid_msg)
    if not teams_store.is_tenant_admin(active, user_id):
        return None, False, _forbidden(forbid_msg)
    if req and req != active:
        return None, False, _forbidden("ほかの棟の設定は変更できません")
    return active, True, None


def _admin_app_headers(
    request: Request,
    *,
    tenant_id: str,
    tenant_admin_only: bool,
) -> dict[str, str]:
    """管理者限定サービスへ送る署名付きヘッダ。

    棟の管理者のときだけ、署名対象のグループに TenantScopeAdmin マーカーを足す。
    対象棟は x-tenant-id で渡す（内部サービスはこの棟の行だけを読み書きする）。
    """
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    groups = [
        g
        for g in (claims.get("groups") or [])
        if g and g != teams_store.TENANT_SCOPE_ADMIN_GROUP
    ]
    if tenant_admin_only:
        groups.append(teams_store.TENANT_SCOPE_ADMIN_GROUP)
    groups_str = ",".join(groups)
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    return {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": ADMIN_TEAM_ID,
        "x-tenant-id": tenant_id,
        **intauth.signed_headers(user_id, groups_str, ADMIN_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }


async def _proxy_admin_app(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None,
    label: str,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=502, content={"error": f"{label}に接続できませんでした: {e}"}
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": f"{label}から不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


def _tenant_team_ids(tenant_id: str) -> set[str]:
    """その棟に属するチームID集合（固定の共通/管理者ツールを除く）。"""
    try:
        return {
            t["teamId"]
            for t in teams_store.list_teams()
            if t.get("tenantId") == tenant_id
            and t["teamId"] not in (COMMON_TEAM_ID, ADMIN_TEAM_ID)
        }
    except Exception:  # noqa: BLE001
        return set()


def _admin_teams_list(tenant_id: str) -> list[dict[str, str]]:
    """設定対象チーム(id+name)の一覧。対象棟のチームだけ（固定チームは除外）。"""
    try:
        teams = [
            t
            for t in teams_store.list_teams()
            if t.get("tenantId") == tenant_id
            and t["teamId"] not in (COMMON_TEAM_ID, ADMIN_TEAM_ID)
        ]
    except Exception:  # noqa: BLE001
        teams = []
    return [{"id": t["teamId"], "name": t["teamName"]} for t in teams]


def _manageable_tenants(claims: dict[str, Any]) -> list[dict[str, str]]:
    """この利用者が棟別管理ツールを操作できる棟の一覧（画面の棟セレクタ用）。"""
    user_id = _user_id(claims)
    org_shared = (teams_store.TENANT_KIND_ORG, teams_store.TENANT_KIND_SHARED)
    try:
        if _is_system_admin(claims):
            tenants = teams_store.list_tenants()
        else:
            tenants = teams_store.list_tenants_for_user(user_id)
            tenants = [t for t in tenants if t.get("isAdmin")]
    except Exception:  # noqa: BLE001
        tenants = []
    return [
        {"id": t["tenantId"], "name": t["tenantName"]}
        for t in tenants
        if t.get("kind") in org_shared
    ]


@app.get("/admin/model-policy")
async def get_model_policy(request: Request) -> JSONResponse:
    """モデル利用ポリシーの現在値＋設定に必要な選択肢を返す（棟別・管理者限定）。

    書き込みは管理者限定サービス（modelpolicy-app）が担う。backend は読み取り専用で
    ポリシーを参照し、専用ページ用に利用可能モデルID一覧と設定対象チームも併せて返す。
    """
    claims = _claims_from_request(request)
    tenant_id, _tadmin, err = _resolve_admin_tool_tenant(
        request, claims, request.query_params.get("tenantId"),
        "モデル利用ポリシーの閲覧には管理者権限が必要です",
    )
    if err:
        return err
    return JSONResponse(
        content={
            "tenantId": tenant_id,
            "tenants": _manageable_tenants(claims),
            "policy": policy.get_policy(tenant_id),
            "availableModels": await _available_models_cached(),
            "teams": _admin_teams_list(tenant_id or ""),
        }
    )


@app.post("/admin/model-policy")
async def set_model_policy(request: Request) -> JSONResponse:
    """モデル利用ポリシーを保存する（単一ライターの modelpolicy-app へプロキシ）。"""
    claims = _claims_from_request(request)
    body = await request.json()
    tenant_id, tadmin, err = _resolve_admin_tool_tenant(
        request, claims, (body or {}).get("tenantId"),
        "モデル利用ポリシーの変更には管理者権限が必要です",
    )
    if err:
        return err
    # チーム別許可は、その棟のチームに限る（他棟のチームへ許可を漏らさない）。
    teams = ((body or {}).get("policy") or {}).get("teams") or {}
    if isinstance(teams, dict) and teams:
        allowed_team_ids = _tenant_team_ids(tenant_id or "")
        foreign = [tid for tid in teams if tid not in allowed_team_ids]
        if foreign:
            return JSONResponse(
                status_code=400,
                content={"error": "この棟に属さないチームには設定できません"},
            )
    headers = _admin_app_headers(
        request, tenant_id=tenant_id or "", tenant_admin_only=tadmin
    )
    return await _proxy_admin_app(
        "POST", _admin_app_url(MODELPOLICY_APP_URL, "/policy"), headers, body, "モデル利用制御サービス"
    )


@app.get("/admin/ngword")
async def get_ngword_rules(request: Request) -> JSONResponse:
    """入力制限ルールの現在値を返す（棟別・管理者限定・参照のみ）。"""
    claims = _claims_from_request(request)
    tenant_id, _tadmin, err = _resolve_admin_tool_tenant(
        request, claims, request.query_params.get("tenantId"),
        "入力制限ルールの閲覧には管理者権限が必要です",
    )
    if err:
        return err
    return JSONResponse(
        content={
            "tenantId": tenant_id,
            "tenants": _manageable_tenants(claims),
            "rules": ngwords.get_rules(tenant_id),
        }
    )


@app.post("/admin/ngword")
async def set_ngword_rules(request: Request) -> JSONResponse:
    """入力制限ルールを保存する（単一ライターの ngword-app へプロキシ）。"""
    claims = _claims_from_request(request)
    body = await request.json()
    tenant_id, tadmin, err = _resolve_admin_tool_tenant(
        request, claims, (body or {}).get("tenantId"),
        "入力制限ルールの変更には管理者権限が必要です",
    )
    if err:
        return err
    headers = _admin_app_headers(
        request, tenant_id=tenant_id or "", tenant_admin_only=tadmin
    )
    return await _proxy_admin_app(
        "POST", _admin_app_url(NGWORD_APP_URL, "/rules"), headers, body, "入力制限サービス"
    )


@app.get("/admin/audit-logs/export")
async def export_audit_logs(request: Request) -> Response:
    claims = _claims_from_request(request)
    if not _can_view_audit(claims):
        return _forbidden("監査ログのエクスポートには管理者権限が必要です")
    qp = request.query_params
    ts_from = _parse_int(qp.get("from"))
    ts_to = _parse_int(qp.get("to"))

    def _gen():
        yield from audit.iter_export(ts_from, ts_to)

    return StreamingResponse(
        _gen(),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": "attachment; filename=audit-logs.jsonl"},
    )


# ---------------------------------------------------------------------------
# 監査ログの閲覧許可（システム管理者のみが付与・取消できる）
# 棟では分けない。許可された利用者は全棟のログ（本文を含む）を閲覧できる。
# ---------------------------------------------------------------------------
@app.get("/admin/audit-viewers")
async def list_audit_viewers(request: Request) -> JSONResponse:
    """監査ログの個別閲覧者の一覧（システム管理者限定）。"""
    claims = _claims_from_request(request)
    if not _is_system_admin(claims):
        return _forbidden("監査ログの閲覧者の管理には管理者権限が必要です")
    return JSONResponse(content={"viewers": teams_store.list_audit_viewers()})


@app.post("/admin/audit-viewers")
async def add_audit_viewer(request: Request) -> JSONResponse:
    """監査ログの閲覧者を追加する（システム管理者限定）。body: {userId}。"""
    claims = _claims_from_request(request)
    if not _is_system_admin(claims):
        return _forbidden("監査ログの閲覧者の管理には管理者権限が必要です")
    body = await request.json()
    uid = teams_store.add_audit_viewer((body or {}).get("userId") or "")
    if not uid:
        return JSONResponse(
            status_code=400, content={"error": "利用者ID（メール）を指定してください"}
        )
    return JSONResponse(content={"viewers": teams_store.list_audit_viewers()})


@app.delete("/admin/audit-viewers/{user_id:path}")
async def remove_audit_viewer(user_id: str, request: Request) -> JSONResponse:
    """監査ログの閲覧者を取り消す（システム管理者限定）。"""
    claims = _claims_from_request(request)
    if not _is_system_admin(claims):
        return _forbidden("監査ログの閲覧者の管理には管理者権限が必要です")
    teams_store.remove_audit_viewer(user_id)
    return JSONResponse(content={"viewers": teams_store.list_audit_viewers()})


@app.get("/admin/audit-viewer-candidates")
async def list_audit_viewer_candidates(request: Request) -> JSONResponse:
    """閲覧者に指定できる利用者を検索する（システム管理者限定・棟で絞らない）。

    利用者一括管理サービス(usermgmt-app)の全件一覧をそのまま使う。棟のフィルタは
    かけない（監査ログは棟で分けないため、全棟の利用者から選べる）。
    """
    claims = _claims_from_request(request)
    if not _is_system_admin(claims):
        return _forbidden("監査ログの閲覧者の管理には管理者権限が必要です")
    user_id = _user_id(claims)
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-scope": ADMIN_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, ADMIN_TEAM_ID, team_ids),
    }
    qp = request.query_params
    status, payload = await _request_usermgmt(
        "GET",
        _usermgmt_app_url("/users"),
        headers,
        params={"search": qp.get("search") or "", "limit": qp.get("limit") or 50},
    )
    return JSONResponse(status_code=status, content=payload)


# ---------------------------------------------------------------------------
# ナレッジ管理 専用ページ（/knowledge）用プロキシ
# rag-app の構造化 REST へ、セッション認証 + スコープ別認可のうえプロキシする。
# 認可: 共有(common)スコープの書込は管理者のみ、チームスコープはメンバー(or 管理者)。
# refresh/clear は共有/チームとも管理者のみ（rag-app 側と整合）。
# ---------------------------------------------------------------------------
def _rag_base() -> str:
    return RAG_APP_URL.rsplit("/invoke", 1)[0]


def _knowledge_headers(claims: dict[str, Any], scope: str) -> dict[str, str]:
    user_id = _user_id(claims)
    # 棟の管理者は、その棟の共有ナレッジを登録・管理できる。
    # rag-app は SystemAdminGroup しか見ないため、署名付きの管理印を足す。
    groups_str = teams_store.knowledge_proxy_groups(
        claims.get("groups") or [], user_id, scope
    )
    team_ids = _user_team_ids_str(user_id)
    # ナレッジ本文の個人情報検知を、登録先スコープの棟のルールで行わせる。
    # 共通スコープは既定の棟、チームスコープはそのチームの棟。
    if scope == COMMON_TEAM_ID:
        tenant_id = teams_store.DEFAULT_TENANT_ID
    else:
        tenant_id = teams_store.tenant_id_of_team(scope) or teams_store.DEFAULT_TENANT_ID
    return {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-scope": scope,
        "x-tenant-id": tenant_id,
        **intauth.signed_headers(user_id, groups_str, scope, team_ids),
        "Content-Type": "application/json",
    }


def _knowledge_authz(
    claims: dict[str, Any], scope: str, *, write: bool = False, admin_only: bool = False
) -> JSONResponse | None:
    """スコープ別の認可。None なら許可、JSONResponse ならエラー。"""
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    scope = (scope or "").strip()
    if not scope:
        return JSONResponse(status_code=400, content={"error": "scope（teamId）が必要です"})
    is_admin = _is_system_admin(claims)
    tenant_admin = teams_store.is_tenant_admin_of_team(user_id, scope)
    if scope == COMMON_TEAM_ID:
        # デフォルト棟の共通ナレッジ。書込はスーパー管理者またはその棟の管理者。
        if (write or admin_only) and not is_admin and not tenant_admin:
            return _forbidden("共有ナレッジの管理には管理者権限が必要です")
        if not is_admin:
            active = _active_tenant_id(user_id, claims)
            if not teams_store.team_visible_in_tenant(scope, active):
                return _forbidden("この棟ではそのナレッジを扱えません")
        return None
    # チームスコープ: 読取は配下継承、書込は明示メンバー／棟管理者／スーパー管理者
    if write or admin_only:
        if (
            not is_admin
            and not tenant_admin
            and not teams_store.is_team_member(scope, user_id)
        ):
            return _forbidden("このチームのナレッジを操作する権限がありません")
    elif (
        not is_admin
        and not tenant_admin
        and not teams_store.can_read_team(scope, user_id)
    ):
        return _forbidden("このチームのナレッジを操作する権限がありません")
    if admin_only and not is_admin and not tenant_admin:
        return _forbidden("この操作には管理者権限が必要です")
    if not is_admin:
        active = _active_tenant_id(user_id, claims)
        if not teams_store.team_visible_in_tenant(scope, active):
            return _forbidden("この棟ではそのナレッジを扱えません")
    return None


async def _knowledge_get(
    path: str, claims: dict[str, Any], scope: str, params: dict[str, str] | None = None
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            res = await client.get(
                f"{_rag_base()}{path}",
                params=params or {},
                headers=_knowledge_headers(claims, scope),
            )
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=502, content={"error": f"ナレッジサービスに接続できませんでした: {e}"}
        )
    try:
        data = res.json()
    except Exception:  # noqa: BLE001
        data = {"error": "invalid response"}
    return JSONResponse(status_code=res.status_code, content=data)


async def _knowledge_post(
    path: str, claims: dict[str, Any], scope: str, json_body: dict[str, Any]
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=600) as client:
            res = await client.post(
                f"{_rag_base()}{path}",
                json=json_body,
                headers=_knowledge_headers(claims, scope),
            )
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=502, content={"error": f"ナレッジサービスに接続できませんでした: {e}"}
        )
    try:
        data = res.json()
    except Exception:  # noqa: BLE001
        data = {"error": "invalid response"}
    return JSONResponse(status_code=res.status_code, content=data)


@app.get("/knowledge/scopes")
async def knowledge_scopes(request: Request) -> JSONResponse:
    """操作可能なスコープ一覧（共有 + 所属チーム）。canManage で書込可否を示す。"""
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    is_admin = _is_system_admin(claims)
    active = _active_tenant_id(user_id, claims)
    try:
        scopes = teams_store.list_knowledge_scopes(user_id, is_admin, active)
    except Exception:  # noqa: BLE001
        scopes = []
    return JSONResponse(content={"scopes": scopes, "isSystemAdmin": is_admin})


@app.get("/knowledge/tags")
async def knowledge_list_tags(request: Request, scope: str = Query(default="")) -> JSONResponse:
    claims = _claims_from_request(request)
    err = _knowledge_authz(claims, scope)
    if err:
        return err
    return await _knowledge_get("/knowledge/tags", claims, scope, {"scope": scope})


@app.get("/knowledge/docs")
async def knowledge_list_docs(
    request: Request, scope: str = Query(default=""), tags: str = Query(default="")
) -> JSONResponse:
    claims = _claims_from_request(request)
    err = _knowledge_authz(claims, scope)
    if err:
        return err
    params = {"scope": scope}
    if tags:
        params["tags"] = tags
    return await _knowledge_get("/knowledge/docs", claims, scope, params)


@app.post("/knowledge/search")
async def knowledge_search(request: Request) -> JSONResponse:
    """チャット用。参照できるスコープの、指定タグが付いた文書だけを検索する。"""
    claims = _claims_from_request(request)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        body = {}
    question = str(body.get("question") or "").strip()
    if not question:
        return JSONResponse(status_code=400, content={"error": "質問を入力してください"})
    question = question[:8000]
    raw = body.get("selections")
    if not isinstance(raw, list) or not raw:
        return JSONResponse(status_code=400, content={"error": "ナレッジのタグを選んでください"})
    by_scope: dict[str, list[str]] = {}
    for item in raw[:40]:
        if not isinstance(item, dict):
            continue
        scope = str(item.get("scope") or "").strip()
        tag = str(item.get("tag") or "").strip()
        if not scope or not tag or len(tag) > 80:
            continue
        chosen = by_scope.setdefault(scope, [])
        if tag not in chosen and len(chosen) < 20:
            chosen.append(tag)
    if not by_scope:
        return JSONResponse(status_code=400, content={"error": "ナレッジのタグを選んでください"})
    passages: list[dict[str, str]] = []
    for scope, tags in by_scope.items():
        err = _knowledge_authz(claims, scope)
        if err:
            return err
        try:
            async with httpx.AsyncClient(timeout=60) as client:
                res = await client.post(
                    f"{_rag_base()}/retrieve",
                    json={"question": question, "mode": "auto", "top_k": 4, "tags": tags},
                    headers=_knowledge_headers(claims, scope),
                )
        except httpx.HTTPError as e:
            return JSONResponse(
                status_code=502, content={"error": f"ナレッジの検索に失敗しました: {e}"}
            )
        try:
            data = res.json()
        except Exception:  # noqa: BLE001
            data = {}
        if res.status_code >= 400:
            message = data.get("error") if isinstance(data, dict) else None
            return JSONResponse(
                status_code=502,
                content={"error": message or "ナレッジの検索に失敗しました"},
            )
        nodes = data.get("nodes") if isinstance(data, dict) else []
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            text = str(node.get("text") or "").strip()
            if not text:
                continue
            passages.append(
                {
                    "scope": scope,
                    "source": str(node.get("source") or ""),
                    "title": str(node.get("title") or ""),
                    "text": text[:1500],
                }
            )
            if len(passages) >= 12:
                break
        if len(passages) >= 12:
            break
    return JSONResponse(content={"passages": passages})


# ---------------------------------------------------------------------------
# Web 検索（Firecrawl Local）。FIRECRAWL_URL が空なら無効。
# チャットのスイッチがオンのときだけ、送信前に呼ぶ。検索クエリは Firecrawl Cloud に出る。
# 閉域（LGWAN 等）では FIRECRAWL_URL を空にし、config が無効を返してスイッチも出さない。
# ---------------------------------------------------------------------------
@app.get("/web-search/config")
async def web_search_config(request: Request) -> JSONResponse:
    """チャットが Web 検索スイッチを出すかどうか。"""
    return JSONResponse(content={"enabled": websearch.enabled()})


async def _web_search_rewrite(history: list[dict[str, Any]], query: str) -> str:
    """直近の会話を踏まえ、追い質問（「もっと詳しく」等）を単独で通じる検索クエリに言い換える。

    言い換えはローカル LLM で行い、外部（Firecrawl Cloud）へは言い換え後のクエリだけが出る。
    LLM が前置きや拒否文などを返した場合はサニタイズ・検証し、怪しければ
    非 LLM のヒューリスティック（直前のユーザー発話を前置）にフォールバックする。
    """
    msgs: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "あなたは Web 検索クエリ作成の補助です。"
                "これまでの会話の文脈を踏まえ、利用者の最後の要求に答えるための"
                "検索クエリを日本語で1つだけ作ります。"
                "必ず <q></q> で囲んだ検索語だけを出力し、説明・前置き・引用符・箇条書きは書かないでください。\n"
                "例:\n"
                "直前の要求「もっと詳しく」(話題: 量子コンピュータ) → <q>量子コンピュータ 仕組み 詳細</q>\n"
                "直前の要求「最新情報は？」(話題: 為替) → <q>為替 最新 相場 2026</q>"
            ),
        }
    ]
    for item in history[-6:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = str(item.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            msgs.append({"role": role, "content": content[:2000]})
    msgs.append(
        {
            "role": "user",
            "content": (
                f"直前の要求:「{query}」\n"
                "上の会話を踏まえ、この要求に答えるための検索クエリを <q></q> で囲んで出力してください。"
            ),
        }
    )
    try:
        out = await llm.chat_once(msgs, None)
    except Exception:  # noqa: BLE001
        return websearch.heuristic_query(history, query)
    candidate = websearch.sanitize_query(out or "")
    # 妥当性チェック: 空 / 長すぎ / 拒否・説明文の混入 なら非 LLM の安全網へ。
    if websearch.is_bad_query(candidate):
        return websearch.heuristic_query(history, query)
    return candidate[:2000]


@app.post("/web-search")
async def web_search(request: Request) -> JSONResponse:
    """チャット用。利用者の発話をクエリに Web を検索し、抜粋を返す。"""
    if not websearch.enabled():
        return JSONResponse(status_code=404, content={"error": "Web 検索は無効です"})
    _user_id, tenant_id, _claims = _request_scope(request)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        body = {}
    query = str(body.get("query") or "").strip()
    if not query:
        return JSONResponse(status_code=400, content={"error": "検索する内容を入力してください"})
    query = query[:2000]
    # 会話履歴があれば、文脈を踏まえた検索クエリに言い換える（追い質問対応）。
    history = body.get("history")
    if isinstance(history, list) and history:
        query = await _web_search_rewrite(history, query)
    # 外に出す前に、入力制限（禁止ワード/機密情報）に該当すれば止める（監査も記録される）。
    denied = _ngword_denied(request, query, usecase="/web-search")
    if denied:
        return JSONResponse(status_code=403, content={"error": denied})
    # クエリの個人情報を置き換えてから外部へ送る。
    query = _masked_prompt(query, tenant_id)
    # 監査: クエリが外部（Firecrawl Cloud）へ出ることを残す。
    try:
        audit.record(
            request,
            action="web_search",
            usecase="/web-search",
            input_text=query,
        )
    except Exception:  # noqa: BLE001
        pass
    try:
        passages = await websearch.search(query)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=502, content={"error": f"Web 検索に失敗しました: {e}"}
        )
    except Exception as e:  # noqa: BLE001
        return JSONResponse(
            status_code=502, content={"error": f"Web 検索に失敗しました: {e}"}
        )
    return JSONResponse(content={"passages": passages, "query": query})


@app.get("/knowledge/docs/{doc_id}/toc")
async def knowledge_doc_toc(
    doc_id: str, request: Request, scope: str = Query(default="")
) -> JSONResponse:
    claims = _claims_from_request(request)
    err = _knowledge_authz(claims, scope)
    if err:
        return err
    return await _knowledge_get(f"/knowledge/docs/{doc_id}/toc", claims, scope)


@app.post("/knowledge/docs/{doc_id}/nodes")
async def knowledge_doc_nodes(doc_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope)
    if err:
        return err
    return await _knowledge_post(f"/knowledge/docs/{doc_id}/nodes", claims, scope, body)


def _knowledge_scope_from_body(body: dict[str, Any]) -> str:
    return (body.get("scope") or "").strip()


@app.post("/knowledge/tags")
async def knowledge_create_tag(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope, write=True)
    if err:
        return err
    return await _knowledge_post("/knowledge/tags", claims, scope, body)


@app.post("/knowledge/tags/rename")
async def knowledge_rename_tag(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope, write=True)
    if err:
        return err
    return await _knowledge_post("/knowledge/tags/rename", claims, scope, body)


@app.post("/knowledge/tags/delete")
async def knowledge_delete_tag(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope, write=True)
    if err:
        return err
    return await _knowledge_post("/knowledge/tags/delete", claims, scope, body)


@app.post("/knowledge/tags/description")
async def knowledge_describe_tag(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope, write=True)
    if err:
        return err
    return await _knowledge_post("/knowledge/tags/description", claims, scope, body)


@app.post("/knowledge/register")
async def knowledge_register(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope, write=True)
    if err:
        return err
    return await _knowledge_post("/knowledge/register", claims, scope, body)


@app.post("/knowledge/urls")
async def knowledge_add_url(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope, write=True)
    if err:
        return err
    return await _knowledge_post("/knowledge/urls", claims, scope, body)


@app.post("/knowledge/urls/delete")
async def knowledge_delete_url(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope, write=True)
    if err:
        return err
    return await _knowledge_post("/knowledge/urls/delete", claims, scope, body)


@app.post("/knowledge/urls/refresh")
async def knowledge_refresh_urls(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope, admin_only=True)
    if err:
        return err
    return await _knowledge_post("/knowledge/urls/refresh", claims, scope, body)


@app.post("/knowledge/docs/delete")
async def knowledge_delete_doc(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope, write=True)
    if err:
        return err
    return await _knowledge_post("/knowledge/docs/delete", claims, scope, body)


@app.post("/knowledge/docs/retag")
async def knowledge_retag_doc(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope, write=True)
    if err:
        return err
    return await _knowledge_post("/knowledge/docs/retag", claims, scope, body)


@app.post("/knowledge/clear")
async def knowledge_clear(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    body = await request.json()
    scope = _knowledge_scope_from_body(body)
    err = _knowledge_authz(claims, scope, admin_only=True)
    if err:
        return err
    return await _knowledge_post("/knowledge/clear", claims, scope, body)


# ---------------------------------------------------------------------------
# ファイル添付（クラウド版は S3 署名付き URL。ローカルではバックエンドに保存）
# ---------------------------------------------------------------------------
def _safe_path(key: str) -> str:
    """FILES_DIR 配下に収まる安全な絶対パスへ解決する（パストラバーサル防止）。"""
    full = os.path.normpath(os.path.join(FILES_DIR, key))
    if not full.startswith(os.path.abspath(FILES_DIR) + os.sep) and full != os.path.abspath(
        FILES_DIR
    ):
        raise ValueError("invalid path")
    return full


_FILE_OPS = {
    "upload": "PUT",
    "download": "GET",
    "delete": "DELETE",
}


def _normalize_file_key(key: str) -> str:
    """pathname 全体や先頭スラッシュをオブジェクトキーへ正規化する。"""
    key = (key or "").lstrip("/")
    for prefix in ("api/files/", "files/"):
        if key.startswith(prefix):
            key = key[len(prefix) :]
            break
    return key


def _require_file_sig(request: Request, key: str, method: str) -> JSONResponse | None:
    """HMAC が無効なら 403 レスポンスを返す。有効なら None。"""
    exp = request.query_params.get("exp")
    sig = request.query_params.get("sig")
    if not filesig.verify(method, key, exp, sig):
        return JSONResponse(
            status_code=403,
            content={"error": "invalid or missing file signature"},
        )
    return None


@app.post("/file/url")
async def get_upload_url(request: Request) -> str:
    """署名付きファイル URL を発行する（upload / download / delete）。

    body:
      - operation: upload（既定）| download | delete
      - filename / mediaFormat: upload 時のファイル名
      - key: download/delete 時のオブジェクトキー（`<uuid>/<name>`）
    """
    body = await request.json()
    operation = str(body.get("operation") or "upload").strip().lower()
    method = _FILE_OPS.get(operation)
    if not method:
        raise HTTPException(
            status_code=400, detail="operation must be upload|download|delete"
        )

    if operation == "upload":
        filename = body.get("filename") or f"file.{body.get('mediaFormat', 'bin')}"
        safe_name = os.path.basename(str(filename)) or "file.bin"
        key = f"{uuid.uuid4()}/{safe_name}"
    else:
        key = _normalize_file_key(str(body.get("key") or body.get("filename") or ""))
        if not key or key != os.path.normpath(key) or key.startswith(".."):
            raise HTTPException(status_code=400, detail="key is required")
        try:
            _safe_path(key)
        except ValueError as e:
            raise HTTPException(status_code=400, detail="invalid key") from e

    return filesig.build_signed_url(PUBLIC_BASE_URL, key, method)


def _guess_media_type(filename: str) -> str:
    """拡張子からおおまかな mediaType を推定する（添付検査用）。"""
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    return {
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "txt": "text/plain",
        "md": "text/markdown",
        "csv": "text/csv",
        "tsv": "text/tab-separated-values",
        "html": "text/html",
        "htm": "text/html",
        "json": "application/json",
        "log": "text/plain",
    }.get(ext, "")


# 氏名(GiNZA NER)判定は重く、同期実行すると添付のたびにイベントループが止まり、
# ログインなど他の要求まで遅くなる。保存と正規表現検知だけで即返し、氏名判定は
# 背後のスレッドで走らせて、フロントは下の /files-pii/{key} で後から取りにくる。
_FILE_PII_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_FILE_PII_TTL = int(os.environ.get("FILES_PII_TTL", "3600"))


def _file_pii_cache_put(key: str, value: dict[str, Any]) -> None:
    now = time.time()
    # 期限切れを間引く（添付のたびに無限に溜めない）。
    for k, (exp, _v) in list(_FILE_PII_CACHE.items()):
        if exp < now:
            _FILE_PII_CACHE.pop(k, None)
    _FILE_PII_CACHE[_normalize_file_key(key)] = (now + _FILE_PII_TTL, value)


def _file_pii_cache_get(key: str) -> dict[str, Any] | None:
    entry = _FILE_PII_CACHE.get(_normalize_file_key(key))
    if not entry:
        return None
    exp, value = entry
    if exp < time.time():
        _FILE_PII_CACHE.pop(_normalize_file_key(key), None)
        return None
    return value


def _extract_and_regex_scan(
    filename: str, media_type: str, data: bytes, check_mynumber: bool
) -> tuple[str, dict[str, Any]]:
    """本文抽出と正規表現検知（氏名 NER なし）。重いのでスレッドで回す。"""
    from shared.pii_scan import format_warning_message, scan
    from shared.docextract import extract_doc_text_full
    import base64 as _b64

    b64 = _b64.b64encode(data).decode("ascii")
    text = extract_doc_text_full(filename, media_type, b64)
    if not text or text.startswith("(添付ファイル"):
        return "", {"warned": False, "categories": []}
    scanned = scan(text, enable_ner=False, check_mynumber=check_mynumber)
    cats = list(scanned.get("categories") or [])
    hits = list(scanned.get("hits") or [])
    return text, {
        "warned": bool(cats),
        "categories": cats,
        "hits": hits,
        "message": format_warning_message(scanned) if cats else "",
    }


def _run_attachment_ner(
    key: str,
    text: str,
    *,
    ner_max_chars: int,
    check_mynumber: bool,
) -> None:
    """氏名を含む全種別の検知（GiNZA NER あり）を行い、結果をキャッシュに置く。"""
    from shared.pii_scan import format_warning_message, scan

    try:
        scanned = scan(
            text,
            enable_ner=True,
            ner_max_chars=ner_max_chars,
            check_mynumber=check_mynumber,
        )
        cats = list(scanned.get("categories") or [])
        hits = list(scanned.get("hits") or [])
        _file_pii_cache_put(
            key,
            {
                "ready": True,
                "warned": bool(cats),
                "categories": cats,
                "hits": hits,
                "message": format_warning_message(scanned) if cats else "",
            },
        )
    except Exception as e:  # noqa: BLE001 - 失敗しても添付自体は成立させる
        print(f"[files] 氏名判定に失敗: {e}")
        # ready を立てて、フロントのポーリングを終わらせる（正規表現分は即時応答済み）。
        _file_pii_cache_put(
            key,
            {"ready": True, "warned": False, "categories": [], "hits": [], "message": ""},
        )


@app.put("/files/{key:path}")
async def put_file(key: str, request: Request) -> dict[str, Any]:
    """添付を保存し、抽出可能な本文があれば個人情報を警告検知する（ブロックしない）。

    保存と正規表現検知（電話・マイナンバー・住所）までを同期で返す。
    氏名(GiNZA NER)は重いので背後のスレッドで走らせ、`pii_pending` を立てる。
    フロントは `pii_poll_url` を叩いて氏名判定の結果を後から取り込む。
    """
    denied = _require_file_sig(request, key, "PUT")
    if denied:
        return denied  # type: ignore[return-value]

    full = _safe_path(key)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    data = await request.body()
    with open(full, "wb") as f:
        f.write(data)

    result: dict[str, Any] = {"warned": False, "categories": []}
    try:
        from shared.pii_scan import load_pii_settings

        # 添付の個人情報警告は、アップロードした利用者が開いている棟のルールで判定する。
        claims = _claims_from_request(request)
        tenant_id = _active_tenant_id(_user_id(claims), claims)
        settings = load_pii_settings(tenant_id)
        if not settings.get("warn_attachments", True):
            return result
        filename = os.path.basename(key) or "file"
        media_type = _guess_media_type(filename)
        check_mynumber = bool(settings.get("check_mynumber", True))
        # 本文抽出と正規表現検知はスレッドで。イベントループ（ログイン等）を止めない。
        loop = asyncio.get_running_loop()
        text, result = await loop.run_in_executor(
            None,
            lambda: _extract_and_regex_scan(filename, media_type, data, check_mynumber),
        )
        if not text:
            return result
        # 氏名判定は設定で有効なときだけ、背後のスレッドへ。
        if settings.get("check_pii_ner", True):
            ner_max_chars = int(os.environ.get("PII_NER_MAX_CHARS", "8000"))
            norm_key = _normalize_file_key(key)
            # GET 署名（method+key のみ署名するので、/files-pii でも同じ sig で検証できる）。
            q = filesig.sign_query("GET", norm_key)
            result["pii_pending"] = True
            result["pii_poll_url"] = f"/api/files-pii/{norm_key}?exp={q['exp']}&sig={q['sig']}"
            loop.run_in_executor(
                None,
                lambda: _run_attachment_ner(
                    key, text, ner_max_chars=ner_max_chars, check_mynumber=check_mynumber
                ),
            )
    except Exception as e:  # noqa: BLE001 - 保存自体は成功させる
        print(f"[files] 個人情報検査をスキップ: {e}")
    return result


@app.get("/files-pii/{key:path}")
async def get_file_pii(key: str, request: Request) -> dict[str, Any]:
    """氏名判定（背後で実行）の結果を返す。未完了なら `ready: False`。"""
    denied = _require_file_sig(request, key, "GET")
    if denied:
        return denied  # type: ignore[return-value]
    cached = _file_pii_cache_get(key)
    if cached is None:
        return {"ready": False}
    return cached


@app.get("/files/{key:path}")
async def get_file(key: str, request: Request) -> FileResponse:
    denied = _require_file_sig(request, key, "GET")
    if denied:
        return denied  # type: ignore[return-value]
    full = _safe_path(key)
    if not os.path.isfile(full):
        return JSONResponse(status_code=404, content={"message": "file not found"})
    return FileResponse(full)


def _delete_stored_file(key: str) -> None:
    """FILES_DIR 配下のオブジェクトを削除する（存在しなければ何もしない）。"""
    key = _normalize_file_key(key)
    try:
        full = _safe_path(key)
        if os.path.isfile(full):
            os.remove(full)
    except ValueError:
        pass


@app.delete("/files/{key:path}")
async def delete_file_public(key: str, request: Request) -> dict[str, Any]:
    """添付ファイル削除（署名付きクエリ必須。Authorization 不要）。"""
    denied = _require_file_sig(request, key, "DELETE")
    if denied:
        return denied  # type: ignore[return-value]
    _delete_stored_file(key)
    return {}


@app.delete("/file/{file_name:path}")
async def delete_file(file_name: str) -> dict[str, Any]:
    """互換: 旧フロントの /file/<pathname> 削除（JWT 必須。署名付き /files 削除を推奨）。"""
    _delete_stored_file(file_name)
    return {}


# ---------------------------------------------------------------------------
# AI アプリ一覧 / 実行（横断, Team Access Control API）
# ---------------------------------------------------------------------------
def _health_url(endpoint: str) -> str:
    """AI アプリの endpoint(.../invoke) から /health の URL を導出する。"""
    base = endpoint[: -len("/invoke")] if endpoint.endswith("/invoke") else endpoint.rstrip("/")
    # World Monitor に /health は無い。sidecar が応答するまで起動済みにしない。
    if base == WORLDMONITOR_UPSTREAM:
        return f"{WORLDMONITOR_UPSTREAM}/api/sidecar-health"
    if endpoint.endswith("/invoke"):
        return endpoint[: -len("/invoke")] + "/health"
    return endpoint.rstrip("/") + "/health"


async def _is_app_up(endpoint: str) -> bool:
    """AI アプリのマイクロサービスが起動・到達可能かを確認する。"""
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            res = await client.get(_health_url(endpoint))
        return res.status_code == 200
    except httpx.HTTPError:
        return False


def _as_invoke_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    return raw if raw.endswith("/invoke") else raw.rstrip("/") + "/invoke"


def _official_service_endpoints() -> list[tuple[str, str]]:
    """公式の任意起動アプリとヘルスチェック用 endpoint。"""
    return [
        ("whisper", _as_invoke_url(WHISPER_APP_URL)),
        ("prompt", _as_invoke_url(PROMPT_APP_URL)),
        ("rag", _as_invoke_url(RAG_APP_URL)),
        ("chosei", _as_invoke_url(CHOSEI_APP_URL)),
        ("doccheck", _as_invoke_url(DOCCHECK_APP_URL)),
        ("docdiff", _as_invoke_url(DOC_DIFF_APP_URL)),
        ("hoiku", _as_invoke_url(HOIKU_APP_URL)),
        ("kouyoubun", _as_invoke_url(KOYOUBUN_APP_URL)),
        ("patchform", _as_invoke_url(PATCHFORM_APP_URL)),
        ("docmaker", _as_invoke_url(PATCHFORM_APP_URL)),
        ("ledger", _as_invoke_url(LEDGER_APP_URL)),
        ("procuretech-navigator", _as_invoke_url(PROCURETECH_APP_URL)),
        ("procuretech-editor", _as_invoke_url(PROCURETECH_EDITOR_APP_URL)),
        ("notebook", _as_invoke_url(NOTEBOOK_APP_URL)),
        ("ssh", _as_invoke_url(SSH_APP_URL)),
        ("browser", _as_invoke_url(BROWSER_APP_URL)),
        ("sengoku", _as_invoke_url(SENGOKU_APP_URL)),
        ("budget", _as_invoke_url(BUDGET_APP_URL)),
        ("mail", _as_invoke_url(MAIL_APP_URL)),
        ("talk", _as_invoke_url(TALK_APP_URL)),
        ("calendar", _as_invoke_url(CALENDAR_APP_URL)),
        ("worldmonitor", f"{WORLDMONITOR_UPSTREAM}/invoke"),
        ("office-word", f"{OFFICE_UPSTREAM}/invoke"),
        ("office-excel", f"{OFFICE_UPSTREAM}/invoke"),
        ("office-powerpoint", f"{OFFICE_UPSTREAM}/invoke"),
        ("lms", _as_invoke_url(LMS_APP_URL)),
        ("tasklog", _as_invoke_url(TASKLOG_APP_URL)),
    ]


async def _running_official_app_ids() -> list[str]:
    """起動中の公式アプリ。棟の features は見ない。"""
    services = [(app_id, ep) for app_id, ep in _official_service_endpoints() if ep]
    image_ok, *service_oks = await asyncio.gather(
        image_gen.is_image_available(),
        *[_is_app_up(ep) for _, ep in services],
        return_exceptions=True,
    )
    return teams_store.select_running_official_exapp_ids(
        image_up=image_ok is True,
        service_up={
            app_id: ok is True for (app_id, _), ok in zip(services, service_oks)
        },
    )


@app.get("/exapps")
async def list_exapps(request: Request) -> list[Any]:
    # ListExAppsResponse = Array<ExApp & { teamName }>
    # 起動していない(ヘルスチェック不通の) AI アプリは一覧から隠す。
    claims = _claims_from_request(request)
    is_admin = _is_system_admin(claims)
    user_id = _user_id(claims)
    active = _active_tenant_id(user_id, claims) if user_id else None
    # 棟に所属していない一般利用者にはカタログを出さない（棟の指定が先）。
    if not is_admin and _has_no_tenant(active or ""):
        return []
    candidates = teams_store.list_visible_exapps(user_id, is_admin, active)
    # /knowledge へ集約済みの旧管理系は起動時削除するが、残存しても一覧に出さない
    candidates = [
        a for a in candidates if a.get("exAppId") not in RETIRED_SEED_EXAPP_IDS
    ]
    # 管理者限定 exApp（監査ログ参照 等）は非管理者の一覧から隠す。
    # ただし次は例外として非システム管理者にも見せる:
    #  - 利用者一括管理 / モデル利用制御 / 入力制限: いま開いている棟の管理者
    #  - 監査ログ参照: システム管理者が個別に許可した閲覧者
    if not is_admin:
        candidates = [
            a for a in candidates if a.get("exAppId") not in ADMIN_ONLY_EXAPP_IDS
        ]
        extra_admin_app_ids: list[str] = []
        active_tenant = (
            teams_store.get_tenant(active)
            if user_id and active and not _has_no_tenant(active)
            else None
        )
        # 組織棟または共有棟の管理者には、棟別の管理ツールを見せる。
        if (
            active_tenant
            and active_tenant.get("kind")
            in (teams_store.TENANT_KIND_ORG, teams_store.TENANT_KIND_SHARED)
            and teams_store.is_tenant_admin(active, user_id)
        ):
            extra_admin_app_ids.extend(["usermgmt", "modelpolicy", "ngword"])
        # 監査ログは棟で分けない。個別に許可された閲覧者にだけ見せる。
        if user_id and teams_store.is_audit_viewer(user_id):
            extra_admin_app_ids.append("audit")
        if extra_admin_app_ids:
            team = teams_store.get_team(ADMIN_TEAM_ID)
            team_name = (team or {}).get("teamName") or ""
            for ex_app_id in extra_admin_app_ids:
                app = teams_store.get_exapp(ADMIN_TEAM_ID, ex_app_id)
                if app and app.get("status") == "published":
                    candidates.append({**app, "teamName": team_name})
    # 組み込みカタログは下書きも含めて返す（メニュー表示の判定用。ヘルス不要）
    seen = {(a["teamId"], a["exAppId"]) for a in candidates}
    for builtin in teams_store.list_builtin_exapps():
        if builtin.get("exAppId") in RETIRED_SEED_EXAPP_IDS:
            continue
        key = (builtin["teamId"], builtin["exAppId"])
        if key not in seen:
            candidates.append(builtin)
            seen.add(key)
    service_apps = [a for a in candidates if not teams_store.is_builtin_exapp(a)]
    builtin_apps = [a for a in candidates if teams_store.is_builtin_exapp(a)]
    # ナレッジ検索は既定スタック。ヘルス不通でも一覧から消さない。
    core_search = [a for a in service_apps if _is_knowledge_search_app(a)]
    health_apps = [a for a in service_apps if not _is_knowledge_search_app(a)]
    checks = await asyncio.gather(
        *[_is_app_up(a["endpoint"]) for a in health_apps], return_exceptions=True
    )
    visible = (
        [a for a, ok in zip(health_apps, checks) if ok is True]
        + core_search
        + builtin_apps
    )
    if not await image_gen.is_image_available():
        visible = [a for a in visible if a.get("exAppId") != "image"]
    visible = [
        a
        for a in visible
        if teams_store.builtin_feature_enabled(active, _feature_id_of(a))
    ]
    return teams_store.sort_exapps_for_display(visible)


@app.get("/my/app-pins")
async def list_my_app_pins(request: Request) -> JSONResponse:
    """本人の AI アプリ ピン留め一覧。"""
    user_id, tenant_id, _ = _request_scope(request)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    return JSONResponse(
        content={"pins": teams_store.list_user_app_pins(user_id, tenant_id)}
    )


@app.post("/my/app-pins")
async def add_my_app_pin(request: Request) -> JSONResponse:
    """AI アプリをピン留めする（本人のみ・上限あり）。"""
    user_id, tenant_id, claims = _request_scope(request)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    body = await request.json()
    team_id = body.get("teamId", "")
    item_id = body.get("itemId", "")
    if not team_id or not item_id:
        return JSONResponse(
            status_code=400, content={"error": "teamId と itemId は必須です"}
        )
    pins, error = teams_store.add_user_app_pin(
        user_id, team_id, item_id, _is_system_admin(claims), tenant_id
    )
    if error:
        return JSONResponse(status_code=400, content={"error": error})
    return JSONResponse(content={"pins": pins})


@app.delete("/my/app-pins/{team_id}/{item_id}")
async def remove_my_app_pin(team_id: str, item_id: str, request: Request) -> JSONResponse:
    """ピン留めを解除する（本人のみ）。"""
    user_id, tenant_id, _ = _request_scope(request)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    pins = teams_store.remove_user_app_pin(user_id, team_id, item_id, tenant_id)
    return JSONResponse(content={"pins": pins})


# AI アプリ（dify-app 等）由来エラーのユーザ向け固定文言。
# 生のプロバイダ詳細（モデル名・リージョン等）はここへ載せない。
_EXAPP_ERROR_MESSAGES: dict[str, str] = {
    "RATE_LIMIT": (
        "現在リクエストが集中しています。"
        "しばらく時間をおいてから再度お試しください。"
    ),
    "UPLOAD_FAILED": (
        "ファイルのアップロードに失敗しました。"
        "形式・サイズを確認してから再度お試しください。"
    ),
    "CONNECTION": (
        "サービスに接続できませんでした。時間をおいて再度お試しください。"
    ),
    "INVALID_INPUT": "入力内容を確認してから再度お試しください。",
    "CONTEXT_TOO_LARGE": (
        "入力内容が大きすぎて処理できませんでした。"
        "指示を具体にするか、対象範囲を絞って再度お試しください。"
    ),
    "WORKFLOW_ERROR": (
        "処理中にエラーが発生しました。時間をおいて再度お試しください。"
        "解消しない場合は管理者にお問い合わせください。"
    ),
}
_EXAPP_ERROR_STATUS: dict[str, int] = {
    "RATE_LIMIT": 429,
    "UPLOAD_FAILED": 502,
    "CONNECTION": 502,
    "INVALID_INPUT": 400,
    "CONTEXT_TOO_LARGE": 413,
    "WORKFLOW_ERROR": 502,
}


def _normalize_exapp_error(
    error_code: Any,
    *,
    http_status: int | None = None,
) -> tuple[int, str, str]:
    """既知 error_code のみ信頼し、(status, message, code) を返す。"""
    code = str(error_code or "")
    if http_status == 429:
        code = "RATE_LIMIT"
    if code not in _EXAPP_ERROR_MESSAGES:
        code = "WORKFLOW_ERROR"
    return _EXAPP_ERROR_STATUS[code], _EXAPP_ERROR_MESSAGES[code], code


def _feature_disabled(
    user_id: str, claims: dict[str, Any], app_def: dict[str, Any]
) -> JSONResponse | None:
    """棟の機能設定でオフのアプリは、実行もフォーム取得も止める。"""
    active = _active_tenant_id(user_id, claims) if user_id else ""
    if _has_no_tenant(active):
        return None
    if teams_store.builtin_feature_enabled(active, _feature_id_of(app_def)):
        return None
    return JSONResponse(
        status_code=403,
        content={"error": "この棟ではこのアプリを利用できません。"},
    )


def _spawn_whisper_task(coro: Any) -> None:
    """バックグラウンドの文字起こしを、応答後も回収されないように保持する。"""
    task = asyncio.create_task(coro)
    _whisper_tasks.add(task)
    task.add_done_callback(_whisper_tasks.discard)


async def _finish_whisper_job(
    *,
    endpoint: str,
    headers: dict[str, str],
    inputs: dict[str, Any],
    team_id: str,
    ex_app_id: str,
    created: str,
    user_id: str,
    tenant_id: str,
    session_id: str,
    started: str,
    audit_input: str,
    audit_user: dict[str, Any],
) -> None:
    """文字起こしの完了を待ち、同じ履歴行を完了またはエラーへ更新する。"""
    outputs = ""
    status_code = 502
    try:
        async with httpx.AsyncClient(timeout=WHISPER_JOB_TIMEOUT) as client:
            res = await client.post(
                endpoint, json={"inputs": inputs}, headers=headers
            )
        if res.status_code != 200:
            data: dict[str, Any] = {}
            raw_body = ""
            try:
                parsed = res.json()
                if isinstance(parsed, dict):
                    data = parsed
            except Exception:  # noqa: BLE001
                raw_body = (res.text or "")[:1000]
            print(
                f"[whisper] 文字起こし呼び出し失敗 status={res.status_code} "
                f"error_code={data.get('error_code')} body={raw_body or data}"
            )
            if res.status_code == 409 and data.get("error"):
                status_code = 409
                outputs = str(data.get("error"))
                job_status = "ERROR"
            else:
                status_code, outputs, _error_code = _normalize_exapp_error(
                    data.get("error_code"), http_status=res.status_code
                )
                job_status = "ERROR"
        else:
            data = res.json()
            raw_outputs = data.get("outputs", "")
            outputs = (
                raw_outputs
                if isinstance(raw_outputs, str)
                else json.dumps(raw_outputs, ensure_ascii=False)
            )
            status_code = 200
            job_status = "COMPLETED"
            if "ファイルが添付されていません" in outputs:
                status_code = 400
                job_status = "ERROR"
    except httpx.HTTPError as e:
        print(f"[whisper] 文字起こし接続失敗: {e!r}")
        status_code, outputs, _error_code = _normalize_exapp_error("CONNECTION")
        job_status = "ERROR"
    except Exception as e:  # noqa: BLE001
        print(f"[whisper] 文字起こしの完了処理に失敗: {e}")
        status_code, outputs, _error_code = _normalize_exapp_error("WORKFLOW_ERROR")
        job_status = "ERROR"

    try:
        teams_store.update_exapp_history(
            team_id,
            ex_app_id,
            created,
            user_id=user_id,
            tenant_id=tenant_id,
            outputs=outputs,
            status=job_status,
            progress="",
        )
    except Exception as e:  # noqa: BLE001
        print(f"[whisper] 履歴の更新に失敗: {e}")
    try:
        audit.record(
            None,
            action="exapp.invoke",
            teamId=team_id,
            exAppId=ex_app_id,
            session_id=session_id or None,
            status=status_code,
            input_text=audit_input,
            output_text=outputs,
            user_id=audit_user.get("user_id") or "",
            user_email=audit_user.get("user_email") or "",
            user_name=audit_user.get("user_name") or "",
            groups=audit_user.get("groups") or [],
        )
    except Exception as e:  # noqa: BLE001
        print(f"[whisper] 監査ログの記録に失敗: {e}")
    ended = _now_iso()
    print(
        f"[whisper] 文字起こし終了 status={job_status} "
        f"started={started} ended={ended} createdDate={created}"
    )



def _whisper_service_root() -> str:
    url = WHISPER_APP_URL
    if url.endswith("/invoke"):
        return url[: -len("/invoke")]
    return url.rstrip("/")


def _first_audio_probe(inputs: dict[str, Any]) -> tuple[int, bytes] | None:
    """最初の添付音声の全体サイズと、ビットレート判定用の先頭だけを返す。"""
    for entry in inputs.get("files") or []:
        if not isinstance(entry, dict):
            continue
        for item in entry.get("files") or []:
            if not isinstance(item, dict):
                continue
            content = item.get("content") or ""
            if not isinstance(content, str) or not content:
                continue
            try:
                raw = base64.b64decode(content)
            except Exception:  # noqa: BLE001
                continue
            if raw:
                return len(raw), raw[:65536]
    return None


async def _whisper_queue_view(
    *,
    api_key: str,
    nbytes: int = 0,
    head: bytes = b"",
    audio_seconds: float = 0,
) -> dict[str, Any] | JSONResponse:
    """文字起こしサーバの待ち見積もり。失敗時は応答を返す。"""
    body = {
        "nbytes": nbytes,
        "headB64": base64.b64encode(head).decode("ascii") if head else "",
        "audioSeconds": audio_seconds,
    }
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            res = await client.post(
                _whisper_service_root() + "/queue",
                json=body,
                headers={"x-api-key": api_key},
            )
    except httpx.HTTPError as e:
        print(f"[whisper] 待ち状況の確認に失敗: {e!r}")
        return JSONResponse(
            status_code=503,
            content={"error": "待ち状況を確認できませんでした。時間をおいて再度実行してください。"},
        )
    try:
        data = res.json()
    except Exception:  # noqa: BLE001
        data = None
    if res.status_code != 200 or not isinstance(data, dict):
        return JSONResponse(
            status_code=503,
            content={"error": "待ち状況を確認できませんでした。時間をおいて再度実行してください。"},
        )
    return data


async def _accept_whisper_invoke(
    *,
    user_id: str,
    claims: dict[str, Any],
    team_id: str,
    ex_app_id: str,
    app_def: dict[str, Any],
    inputs: dict[str, Any],
    session_id: str,
    started: str,
    invoke_headers: dict[str, str],
) -> JSONResponse:
    """文字起こしを履歴へ受け付け、応答を返してから本体を走らせる。

    結果が返る60分に収まらない見込みのときは、履歴を作らず受け付けない。
    クラウドを選んだときは、その待ち見積もりは使わない。
    """
    active = _active_tenant_id(user_id, claims)
    engine = whisper_file.file_engine(inputs)
    endpoint = app_def["endpoint"]
    headers = invoke_headers
    if engine == whisper_file.CLOUD:
        tenant = teams_store.get_tenant(active) if active and not _has_no_tenant(active) else None
        features = tenant.get("features") if isinstance(tenant, dict) else None
        api_key = whisper_live.resolve_api_key(os.environ)
        if not whisper_file.cloud_allowed(features if isinstance(features, dict) else None, api_key):
            return JSONResponse(
                status_code=403,
                content={"error": "この棟ではファイルから（クラウド処理）を利用できません。"},
            )
        endpoint = _whisper_service_root() + "/invoke-cloud"
        headers = {**invoke_headers, "x-openai-key": api_key or ""}
    else:
        probed = _first_audio_probe(inputs)
        given_seconds = 0.0
        try:
            given_seconds = float(inputs.get("audioSeconds") or 0)
        except (TypeError, ValueError):
            given_seconds = 0.0
        if probed is not None or given_seconds > 0:
            nbytes, head = probed if probed is not None else (0, b"")
            view = await _whisper_queue_view(
                api_key=str(app_def.get("apiKey") or ""),
                nbytes=nbytes,
                head=head,
                audio_seconds=given_seconds,
            )
            if isinstance(view, JSONResponse):
                return view
            if view.get("canStart") is False:
                return JSONResponse(
                    status_code=409,
                    content={"error": str(view.get("message") or "今は文字起こしを受け付けできません。")},
                )
    team = teams_store.get_team(team_id)
    try:
        if _has_no_tenant(active):
            raise ValueError("棟が指定されていません")
        saved = teams_store.create_exapp_history(
            {
                "teamId": team_id,
                "teamName": team["teamName"] if team else "",
                "exAppId": ex_app_id,
                "exAppName": app_def.get("exAppName", ""),
                "userId": user_id,
                "tenantId": active,
                "inputs": history_inputs(inputs),
                "outputs": "",
                "status": "IN_PROGRESS",
                "progress": WHISPER_PROGRESS,
                "sessionId": session_id or None,
            }
        )
    except Exception as e:  # noqa: BLE001
        print(f"[whisper] 履歴の受付に失敗: {e}")
        return JSONResponse(
            status_code=500,
            content={"error": "文字起こしの受付に失敗しました。時間をおいて再度お試しください。"},
        )

    created = str(saved["createdDate"])
    audit_input = (
        json.dumps(_redact_for_audit(inputs), ensure_ascii=False) if inputs else ""
    )
    _spawn_whisper_task(
        _finish_whisper_job(
            endpoint=endpoint,
            headers=headers,
            inputs=inputs if isinstance(inputs, dict) else {},
            team_id=team_id,
            ex_app_id=ex_app_id,
            created=created,
            user_id=user_id,
            tenant_id=active,
            session_id=session_id,
            started=started,
            audit_input=audit_input,
            audit_user={
                "user_id": user_id,
                "user_email": claims.get("email") or "",
                "user_name": claims.get("name") or "",
                "groups": list(claims.get("groups") or []),
            },
        )
    )
    print(f"[whisper] 文字起こしを受け付けました createdDate={created}")
    return JSONResponse(
        content={
            "outputs": WHISPER_ACCEPTED_MESSAGE,
            "status": "IN_PROGRESS",
            "createdDate": created,
            "timestamps": {
                "processingStartedAt": started,
                "processingEndedAt": started,
            },
        }
    )


def _whisper_live_block_message(user_id: str, claims: dict[str, Any]) -> str | None:
    """マイク文字起こしを止める理由。使えるときは None。"""
    app_def = teams_store.get_exapp(COMMON_TEAM_ID, "whisper")
    if not app_def:
        return "文字起こしが見つかりません。"
    active = _active_tenant_id(user_id, claims) if user_id else ""
    if not _has_no_tenant(active) and not teams_store.builtin_feature_enabled(active, "whisper"):
        return "この棟ではこのアプリを利用できません。"
    if not _has_no_tenant(active) and not teams_store.builtin_feature_enabled(
        active, "whisper-live"
    ):
        return "この棟ではマイクの文字起こしを利用できません。"
    return None


def _save_whisper_live(
    *,
    claims: dict[str, Any],
    user_id: str,
    language: str,
    transcript: str,
    started: float,
    case_title: str = "",
) -> tuple[str | None, str | None]:
    """確定した文字起こしを利用履歴と監査ログへ残す。

    戻り値は (createdDate, 禁止ワードで止めた理由)。空の文字起こしは保存しない。
    """
    text = transcript.strip()
    if not text:
        return None, None
    app_def = teams_store.get_exapp(COMMON_TEAM_ID, "whisper") or {}
    team = teams_store.get_team(COMMON_TEAM_ID)
    tenant_id = _active_tenant_id(user_id, claims)
    blocked, reason = ngwords.check(text, tenant_id)
    if blocked:
        outputs = reason or "入力に使用できない語句が含まれています。"
        status = "ERROR"
        audit_action = "input.blocked"
        audit_status = 403
    else:
        outputs = whisper_live.format_output(text)
        status = "COMPLETED"
        audit_action = "exapp.invoke"
        audit_status = 200
    try:
        saved = teams_store.create_exapp_history(
            {
                "teamId": COMMON_TEAM_ID,
                "teamName": team["teamName"] if team else "",
                "exAppId": "whisper",
                "exAppName": app_def.get("exAppName") or "文字起こし",
                "userId": user_id,
                "tenantId": tenant_id,
                "inputs": {
                    "source": "microphone",
                    "language": language,
                    "destination": "api.openai.com",
                    **({"caseTitle": case_title} if case_title else {}),
                },
                "outputs": outputs,
                "status": status,
            }
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[whisper-live] 履歴の保存に失敗: {exc}")
        return None, reason if blocked else "利用履歴の保存に失敗しました。"
    try:
        audit.record(
            None,
            action=audit_action,
            usecase="exapp:whisper",
            teamId=COMMON_TEAM_ID,
            exAppId="whisper",
            model=whisper_live.LIVE_MODEL,
            status=audit_status,
            input_text=(
                text
                if blocked
                else f"microphone language={language} destination=api.openai.com"
            ),
            output_text=outputs,
            latency_ms=int((time.monotonic() - started) * 1000),
            user_id=user_id,
            user_email=claims.get("email") or "",
            user_name=claims.get("name") or "",
            groups=list(claims.get("groups") or []),
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[whisper-live] 監査ログの記録に失敗: {exc}")
    created = str(saved.get("createdDate") or "")
    return created or None, reason if blocked else None



@app.get("/whisper/queue")
async def whisper_queue(
    request: Request,
    nbytes: int = 0,
    audioSeconds: float = 0,
) -> JSONResponse:
    """実行前の待ち順と開始見込み。他の依頼のファイル名は返さない。"""
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    app_def = teams_store.get_exapp(COMMON_TEAM_ID, "whisper")
    if not app_def:
        return JSONResponse(status_code=404, content={"error": "文字起こしが見つかりません。"})
    denied = _feature_disabled(user_id, claims, app_def)
    if denied:
        return denied
    view = await _whisper_queue_view(
        api_key=str(app_def.get("apiKey") or ""),
        nbytes=max(0, nbytes),
        audio_seconds=max(0.0, audioSeconds),
    )
    if isinstance(view, JSONResponse):
        return view
    return JSONResponse(content=view)


@app.get("/whisper/file/config")
async def whisper_file_config(request: Request) -> JSONResponse:
    """ファイルのクラウド処理を選べるか。キーの有無以外は返さない。"""
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    active = _active_tenant_id(user_id, claims)
    tenant = teams_store.get_tenant(active) if active and not _has_no_tenant(active) else None
    features = tenant.get("features") if isinstance(tenant, dict) else None
    allowed = whisper_file.cloud_allowed(
        features if isinstance(features, dict) else None,
        whisper_live.resolve_api_key(os.environ),
    )
    return JSONResponse(content={"cloud": allowed})


@app.get("/whisper/live/config")
async def whisper_live_config(request: Request) -> JSONResponse:
    """マイク文字起こしを出してよいか。キーの有無以外は返さない。"""
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    enabled = (
        _whisper_live_block_message(user_id, claims) is None
        and whisper_live.resolve_api_key(os.environ) is not None
    )
    return JSONResponse(content={"enabled": enabled})


@app.websocket("/whisper/live")
async def whisper_live_ws(websocket: WebSocket) -> None:
    """ブラウザのマイク音声を OpenAI のリアルタイム文字起こしへ中継する。"""
    await websocket.accept()
    started = time.monotonic()
    claims: dict[str, Any] = {}
    language = "auto"
    first: dict[str, Any] = {}
    try:
        raw = await asyncio.wait_for(websocket.receive_text(), 15)
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("payload")
        first = parsed
        claims = auth.verify_token(str(first.get("token") or ""))
    except Exception:  # noqa: BLE001
        await _send_ws_json(websocket, {"type": "error", "message": "認証が必要です"})
        await _close_ws(websocket, 4401)
        return

    user_id = _user_id(claims)
    blocked = _whisper_live_block_message(user_id, claims)
    if blocked:
        await _send_ws_json(websocket, {"type": "error", "message": blocked})
        await _close_ws(websocket, 4403)
        return
    api_key = whisper_live.resolve_api_key(os.environ)
    if not api_key:
        await _send_ws_json(
            websocket,
            {"type": "error", "message": "この環境ではマイク文字起こしを利用できません。"},
        )
        await _close_ws(websocket, 4403)
        return
    language = whisper_live.normalize_language(first.get("language") if isinstance(first, dict) else "auto")
    live_case_title = whisper_live.case_title(first.get("caseTitle") if isinstance(first, dict) else "")

    transcript = ""
    error_message = ""
    try:
        transcript = await whisper_live.run_live_session(
            websocket, api_key, language=language
        )
    except whisper_live.WhisperLiveError as exc:
        error_message = exc.message
        transcript = exc.transcript or transcript
    except Exception as exc:  # noqa: BLE001
        print(f"[whisper-live] セッション失敗: {exc!r}")
        error_message = "マイクの文字起こしが中断されました。"

    created, block_reason = _save_whisper_live(
        claims=claims,
        user_id=user_id,
        language=language,
        transcript=transcript,
        started=started,
        case_title=live_case_title,
    )
    if block_reason:
        error_message = block_reason
    if error_message:
        await _send_ws_json(websocket, {"type": "error", "message": error_message})
    if created:
        await _send_ws_json(websocket, {"type": "saved", "createdDate": created})
    await _close_ws(websocket, 1000)


_WHISPER_LIVE_SESSION = re.compile(r"^[0-9a-f]{32}$")


async def _run_whisper_live_http(
    client: whisper_live_http.LiveHttpClient,
    *,
    claims: dict[str, Any],
    user_id: str,
    api_key: str,
    language: str,
    case_title: str,
) -> None:
    started = time.monotonic()
    transcript = ""
    error_message = ""
    try:
        transcript = await whisper_live.run_live_session(client, api_key, language=language)
    except whisper_live.WhisperLiveError as exc:
        error_message = exc.message
        transcript = exc.transcript or transcript
    except Exception as exc:  # noqa: BLE001
        print(f"[whisper-live] セッション失敗: {exc!r}")
        error_message = "マイクの文字起こしが中断されました。"
    created, block_reason = _save_whisper_live(
        claims=claims,
        user_id=user_id,
        language=language,
        transcript=transcript,
        started=started,
        case_title=case_title,
    )
    if block_reason:
        error_message = block_reason
    if error_message:
        await client.send_text(
            json.dumps({"type": "error", "message": error_message}, ensure_ascii=False)
        )
    if created:
        await client.send_text(
            json.dumps({"type": "saved", "createdDate": created}, ensure_ascii=False)
        )
    await client.close()


def _whisper_live_http_denied(user_id: str, claims: dict[str, Any]) -> JSONResponse | None:
    blocked = _whisper_live_block_message(user_id, claims)
    if blocked:
        return JSONResponse(status_code=403, content={"error": blocked})
    if whisper_live.resolve_api_key(os.environ) is None:
        return JSONResponse(
            status_code=403,
            content={"error": "この環境ではマイク文字起こしを利用できません。"},
        )
    return None


@app.post("/whisper/live/sessions")
async def whisper_live_http_open(request: Request) -> JSONResponse:
    """Upgrade が落ちたブラウザ向けに、マイク文字起こしのセッションを開く。"""
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    denied = _whisper_live_http_denied(user_id, claims)
    if denied is not None:
        return denied
    api_key = whisper_live.resolve_api_key(os.environ)
    if not api_key:
        return JSONResponse(
            status_code=403,
            content={"error": "この環境ではマイク文字起こしを利用できません。"},
        )
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        body = {}
    language = whisper_live.normalize_language(body.get("language"))
    live_case_title = whisper_live.case_title(body.get("caseTitle"))
    session_id = uuid.uuid4().hex
    client = await whisper_live_http.hub.open(user_id, session_id)
    client.start(
        _run_whisper_live_http(
            client,
            claims=claims,
            user_id=user_id,
            api_key=api_key,
            language=language,
            case_title=live_case_title,
        )
    )
    return JSONResponse(content={"sessionId": session_id})


def _whisper_live_http_client(
    request: Request, session_id: str
) -> tuple[JSONResponse | None, whisper_live_http.LiveHttpClient | None]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), None
    if not _WHISPER_LIVE_SESSION.fullmatch(session_id or ""):
        return JSONResponse(status_code=404, content={"error": "マイクの文字起こしが見つかりません"}), None
    client = whisper_live_http.hub.get(user_id, session_id)
    if client is None:
        return JSONResponse(status_code=410, content={"error": "マイクの文字起こしが切れました"}), None
    return None, client


@app.get("/whisper/live/sessions/{session_id}/stream")
async def whisper_live_http_stream(session_id: str, request: Request) -> Response:
    """文字起こしを、Upgrade なしの HTTP で一つ返す。"""
    failed, client = _whisper_live_http_client(request, session_id)
    if failed is not None or client is None:
        return failed or JSONResponse(status_code=410, content={"error": "マイクの文字起こしが切れました"})
    messages = await client.pull()
    if messages is None:
        return JSONResponse(status_code=410, content={"error": "マイクの文字起こしが切れました"})
    if not messages:
        return Response(status_code=204)
    parsed: list[Any] = []
    for raw in messages:
        try:
            item = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            parsed.append(item)
    return JSONResponse(content={"messages": parsed})


@app.post("/whisper/live/sessions/{session_id}/input")
async def whisper_live_http_input(session_id: str, request: Request) -> Response:
    failed, client = _whisper_live_http_client(request, session_id)
    if failed is not None or client is None:
        return failed or JSONResponse(status_code=410, content={"error": "マイクの文字起こしが切れました"})
    try:
        messages = whisper_live_http.messages_from_body(await request.body())
    except whisper_live_http.LiveHttpError as exc:
        return JSONResponse(status_code=exc.status, content={"error": exc.message})
    try:
        for message in messages:
            client.push(message)
    except whisper_live_http.LiveClosed:
        return JSONResponse(status_code=410, content={"error": "マイクの文字起こしが切れました"})
    return Response(status_code=204)


async def _send_ws_json(websocket: WebSocket, payload: dict[str, str]) -> None:
    try:
        await websocket.send_text(json.dumps(payload, ensure_ascii=False))
    except Exception:  # noqa: BLE001
        return


async def _close_ws(websocket: WebSocket, code: int) -> None:
    try:
        await websocket.close(code=code)
    except Exception:  # noqa: BLE001
        return


def _spawn_async_exapp_task(coro: Any) -> None:
    """バックグラウンドの問い合わせを、応答後も回収されないように保持する。"""
    task = asyncio.create_task(coro)
    _async_exapp_tasks.add(task)
    task.add_done_callback(_async_exapp_tasks.discard)


def _record_async_invoke(
    job: dict[str, Any],
    audit_user: dict[str, Any],
    *,
    status: int,
    outputs: str,
) -> None:
    """非同期の実行の監査ログ。確定したときに 1 件だけ残す。"""
    inputs = job.get("inputs")
    try:
        audit.record(
            None,
            action="exapp.invoke",
            teamId=job["teamId"],
            exAppId=job["exAppId"],
            session_id=job.get("sessionId") or None,
            status=status,
            input_text=(
                json.dumps(_redact_for_audit(inputs), ensure_ascii=False)
                if inputs
                else ""
            ),
            output_text=outputs,
            **audit_user,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[exapps-async] 監査ログの記録に失敗: {e}")


async def _prepare_async_result(
    job: dict[str, Any], result: exapp_async.PollResult, audit_user: dict[str, Any]
) -> tuple[str, Any]:
    raw_outputs = result.data.get("outputs")
    if raw_outputs is None:
        raw_outputs = ""
    outputs = (
        think_text.strip_think_tags(raw_outputs)
        if isinstance(raw_outputs, str)
        else json.dumps(raw_outputs, ensure_ascii=False)
    )
    outputs = exapp_async.safe_text(outputs)
    artifacts = exapp_async.normalize_artifacts(result.data.get("artifacts"))
    delivery = artifact_delivery.resolve_saved_delivery(ARTIFACT_DELIVERY_MODE, job["delivery"])
    try:
        outputs, artifacts = await _rehost_artifacts(
            None, job["userId"], outputs, artifacts, delivery=delivery, audit_user=audit_user
        )
    except Exception as e:  # noqa: BLE001
        print(
            f"[exapps-async] exAppId={job['exAppId']} createdDate={job['createdDate']} "
            f"成果物の再ホストに失敗: {e}"
        )
    if delivery == "carrier":
        missing = False
        for art in artifacts or []:
            if art.get("file_url") and not art.get("object_key") and not art.get("content"):
                missing = True
            art["file_url"] = ""
        if missing:
            outputs += "\n\nファイルを保存できませんでした。"
    return outputs, artifacts


async def _finish_async_invoke(
    job: dict[str, Any], audit_user: dict[str, Any]
) -> None:
    """AI アプリの完了まで問い合わせ、同じ履歴行を完了またはエラーへ更新する。

    job は履歴の行に statusUrl / statusOrigin / delivery を足したもの。
    """
    team_id = job["teamId"]
    ex_app_id = job["exAppId"]
    created = job["createdDate"]
    user_id = job["userId"]
    tenant_id = job["tenantId"]
    label = f"exAppId={ex_app_id} createdDate={created}"

    def _update(**fields: Any) -> bool:
        return (
            teams_store.update_exapp_history(
                team_id,
                ex_app_id,
                created,
                user_id=user_id,
                tenant_id=tenant_id,
                pending_only=True,
                **fields,
            )
            is not None
        )

    def _is_alive() -> bool:
        return teams_store.has_pending_async_exapp_history(
            team_id, ex_app_id, created, user_id, tenant_id
        )

    def _load_app() -> dict[str, Any] | None:
        return teams_store.get_exapp(team_id, ex_app_id)

    def _cleanup() -> None:
        # 今回の保存で発行したキーだけを回収する。外部の file_url は参照しない。
        keys = [art["object_key"] for art in artifacts or [] if art.get("object_key")]
        if keys:
            objstore.delete_keys(keys)

    def _deleted() -> None:
        _cleanup()
        _record_async_invoke(job, audit_user, status=499, outputs="履歴の削除により中止しました。")

    origin = job["statusOrigin"] or ""
    artifacts: Any = None
    try:
        result = await exapp_async.poll_until_done(
            status_url=job["statusUrl"],
            origin=origin,
            user_id=user_id,
            accepted_at=int(created) / 1000,
            label=label,
            load_app=_load_app,
            is_alive=_is_alive,
            report=lambda status, progress: _update(status=status, progress=progress),
        )
    except Exception as e:  # noqa: BLE001
        print(f"[exapps-async] {label} 問い合わせに失敗: {e!r}")
        result = exapp_async.PollResult("ERROR", error_code="WORKFLOW_ERROR")
    if result.status == "DELETED":
        _deleted()
        return

    # 確定の再試行では取得済みの結果を使い、外部への再送や二重保存を避ける。
    prepared = False
    interval = exapp_async.POLL_INTERVAL_SECONDS
    while True:
        try:
            if not _is_alive():
                _deleted()
                return
            if result.status == "COMPLETED":
                try:
                    exapp_async.check_origin(_load_app(), origin)
                    if not prepared:
                        outputs, artifacts = await _prepare_async_result(job, result, audit_user)
                        prepared = True
                        # 成果物取得中にアプリが変更された場合は旧結果を破棄する。
                        exapp_async.check_origin(_load_app(), origin)
                except exapp_async.StatusUrlError as e:
                    print(f"[exapps-async] {label} 結果を破棄します: {e}")
                    _cleanup()
                    artifacts = None
                    result = exapp_async.PollResult("ERROR", error_code="WORKFLOW_ERROR")
            job_status = result.status
            if job_status == "COMPLETED":
                status_code = 200
            else:
                status_code, outputs, _error_code = _normalize_exapp_error(result.error_code)
            saved = _update(
                outputs=outputs,
                status=job_status,
                progress="",
                artifacts=artifacts,
                update_artifacts=True,
            )
            break
        except sqlite3.OperationalError as e:
            print(f"[exapps-async] {label} 履歴の確定に失敗: {e}")
            await asyncio.sleep(interval)
            interval = min(interval * exapp_async.POLL_INTERVAL_FACTOR, exapp_async.POLL_INTERVAL_MAX_SECONDS)
        except Exception as e:  # noqa: BLE001
            print(f"[exapps-async] {label} 履歴の確定に失敗: {e}")
            _cleanup()
            artifacts = None
            if result.status == "ERROR":
                # エラーの保存にも失敗した場合は未確定のまま次の起動に任せる。
                return
            result = exapp_async.PollResult("ERROR", error_code="WORKFLOW_ERROR")
    if not saved:
        _deleted()
        return
    _record_async_invoke(job, audit_user, status=status_code, outputs=outputs)
    print(f"[exapps-async] {label} 処理終了 status={job_status}")


def _accept_async_invoke(
    *,
    request: Request,
    data: Any,
    user_id: str,
    claims: dict[str, Any],
    tenant_id: str,
    team_id: str,
    ex_app_id: str,
    app_def: dict[str, Any],
    inputs: Any,
    session_id: str,
    started: str,
) -> JSONResponse | None:
    """202 を返した AI アプリの処理を履歴へ受け付け、問い合わせを始める。

    status_url が使えないときは None を返し、呼び出し側でエラーにする。
    """
    if not isinstance(data, dict):
        return None
    status_url = data.get("status_url")
    try:
        exapp_async.resolve_status_url(status_url, app_def["endpoint"])
        origin = exapp_async.endpoint_origin(app_def["endpoint"])
    except exapp_async.StatusUrlError as e:
        print(f"[exapps-async] 受付の応答を拒否: {e}")
        return None

    message = exapp_async.accepted_message(data)
    audit_user = {
        "user_id": user_id,
        "user_email": claims.get("email") or "",
        "user_name": claims.get("name") or "",
        "groups": list(claims.get("groups") or []),
    }
    job: dict[str, Any] = {
        "teamId": team_id,
        "teamName": "",
        "exAppId": ex_app_id,
        "exAppName": app_def.get("exAppName", ""),
        "userId": user_id,
        "inputs": {},
        "outputs": "",
        "status": "ACCEPTED",
        "progress": message,
        "sessionId": session_id or None,
        "statusUrl": status_url,
        "statusOrigin": origin,
        # 完了時にはリクエストが無いので、配信方式は受付時の Host で決めておく
        "delivery": artifact_delivery.resolve_delivery(ARTIFACT_DELIVERY_MODE, request),
    }
    try:
        if _has_no_tenant(tenant_id):
            raise ValueError("棟が指定されていません")
        job["inputs"] = async_history_inputs(inputs)
        team = teams_store.get_team(team_id)
        job["teamName"] = team["teamName"] if team else ""
        job["tenantId"] = tenant_id
        job["createdDate"] = teams_store.create_exapp_history(job)["createdDate"]
    except Exception as e:  # noqa: BLE001 - 履歴が無いと結果を渡せない
        print(f"[exapps-async] 履歴の受付に失敗: {e}")
        error = "処理の受付に失敗しました。時間をおいて再度お試しください。"
        _record_async_invoke(job, audit_user, status=500, outputs=error)
        return JSONResponse(status_code=500, content={"error": error})

    _spawn_async_exapp_task(_finish_async_invoke(job, audit_user))
    print(f"[exapps-async] 処理を受け付けました createdDate={job['createdDate']}")
    return JSONResponse(
        content={
            "outputs": message,
            "status": "ACCEPTED",
            "createdDate": job["createdDate"],
            "timestamps": {
                "processingStartedAt": started,
                "processingEndedAt": started,
            },
        }
    )


@app.on_event("startup")
async def _resume_async_exapps() -> None:
    """再起動で途切れた問い合わせを再開する。処理は AI アプリ側で続いている。"""
    try:
        jobs = teams_store.list_pending_async_exapp_histories()
    except Exception as e:  # noqa: BLE001
        print(f"[startup] 未完了の AI アプリの確認に失敗: {e}")
        return
    for job in jobs:
        # メール・氏名・グループは履歴に残していないので、監査ログは ID だけになる
        audit_user = {
            "user_id": job["userId"],
            "user_email": "",
            "user_name": "",
            "groups": [],
        }
        _spawn_async_exapp_task(_finish_async_invoke(job, audit_user))
    if jobs:
        print(f"[startup] AI アプリへの問い合わせを再開しました: {len(jobs)}")


@app.post("/exapps/invoke")
async def invoke_exapp(request: Request) -> JSONResponse:
    """実行要求を、登録された AI アプリの endpoint へプロキシする。"""
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    body = await request.json()
    team_id = body.get("teamId", "")
    ex_app_id = body.get("exAppId", "")
    inputs = body.get("inputs", {})
    session_id = body.get("sessionId", "")

    app_def = teams_store.get_exapp(team_id, ex_app_id)
    if not app_def:
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})
    if teams_store.is_builtin_exapp(app_def):
        return JSONResponse(
            status_code=400,
            content={"error": "組み込みアプリは専用ページから利用してください"},
        )

    # 管理者限定 exApp（監査ログ参照 等）は非管理者の実行を拒否
    if ex_app_id in ADMIN_ONLY_EXAPP_IDS and not _is_system_admin(claims):
        return _forbidden("このアプリの実行には管理者権限が必要です")

    # 認可: 共通チーム or システム管理者 or 所属/配下の閲覧権限
    if (
        team_id != COMMON_TEAM_ID
        and not _is_system_admin(claims)
        and not teams_store.can_read_team(team_id, user_id)
    ):
        return _forbidden("このアプリを実行する権限がありません")

    denied = _feature_disabled(user_id, claims, app_def)
    if denied:
        return denied

    # 禁止ワード/機密情報の入力制限（管理系 exApp はルール設定で語を含むため除外）
    if ex_app_id not in ADMIN_ONLY_EXAPP_IDS:
        ng = _ngword_denied(request, _texts_from_inputs(inputs), usecase=f"exapp:{ex_app_id}")
        if ng:
            return JSONResponse(status_code=403, content={"error": ng})

    started = _now_iso()
    _groups_str = ",".join(claims.get("groups") or [])
    _team_ids = _user_team_ids_str(user_id)
    _teams_hdr = _user_teams_header(user_id)
    _invoke_headers = {
        "x-api-key": app_def.get("apiKey", ""),
        "x-user-id": user_id,
        # AI アプリ側で管理操作の権限判定に使う
        "x-user-groups": _groups_str,
        # 所属チームID(署名対象)。チーム共有資産の可視判定に使う
        "x-user-tags": _team_ids,
        # 所属チーム(id+name, 表示専用・非署名)。共有先の選択肢ラベルに使う
        "x-user-teams": _teams_hdr,
        # ナレッジのスコープ = AI アプリを所有するチーム(teamId)
        "x-scope": team_id,
        # AI アプリ固有の設定(JSON)。Dify 連携等で接続先の判別に使う
        "x-app-config": _header_config_value(app_def.get("config")),
        # 会話継続(疑似チャット)用のセッション ID
        "x-session-id": session_id,
        # 内部サービス間の署名（x-user-*・x-scope の偽装を防ぐ）
        **intauth.signed_headers(user_id, _groups_str, team_id, _team_ids),
        "Content-Type": "application/json",
    }
    # モデル制御は保存時にチーム名→IDの解決・表示に全チーム(id+name)を使う
    if ex_app_id == "modelpolicy":
        _invoke_headers["x-teams"] = _all_teams_header()

    # 文字起こしは完了まで数分〜十数分かかる。応答を待たずに受け付ける。
    if ex_app_id == "whisper":
        return await _accept_whisper_invoke(
            user_id=user_id,
            claims=claims,
            team_id=team_id,
            ex_app_id=ex_app_id,
            app_def=app_def,
            inputs=inputs if isinstance(inputs, dict) else {},
            session_id=session_id,
            started=started,
            invoke_headers=_invoke_headers,
        )

    def _persist_invoke(
        *,
        outputs: str,
        status: str,
        artifacts: Any = None,
        audit_status: int,
        rejected_202: bool = False,
    ) -> None:
        try:
            team = teams_store.get_team(team_id)
            active = async_tenant_id if rejected_202 else _active_tenant_id(user_id, claims)
            if _has_no_tenant(active):
                raise ValueError("棟が指定されていません")
            teams_store.create_exapp_history(
                {
                    "teamId": team_id,
                    "teamName": team["teamName"] if team else "",
                    "exAppId": ex_app_id,
                    "exAppName": app_def.get("exAppName", ""),
                    "userId": user_id,
                    "tenantId": active,
                    "inputs": async_history_inputs(inputs) if rejected_202 else history_inputs(inputs),
                    "outputs": outputs,
                    "status": status,
                    "progress": "",
                    "artifacts": artifacts,
                    "sessionId": session_id or None,
                }
            )
        except Exception as e:  # noqa: BLE001 - 履歴保存失敗で実行結果は返す
            print(f"[exapps] 履歴の保存に失敗: {e}")
        try:
            audit.record(
                request,
                action="exapp.invoke",
                teamId=team_id,
                exAppId=ex_app_id,
                session_id=session_id or None,
                status=audit_status,
                input_text=(
                    json.dumps(_redact_for_audit(inputs), ensure_ascii=False)
                    if inputs
                    else ""
                ),
                output_text=outputs if isinstance(outputs, str) else json.dumps(
                    outputs, ensure_ascii=False
                ),
            )
        except Exception as e:  # noqa: BLE001
            print(f"[exapps] 監査ログの記録に失敗: {e}")

    # 初回の応答待ち中に棟を切り替えても、非同期の履歴は実行時の棟に残す。
    async_tenant_id = _active_tenant_id(user_id, claims)
    try:
        async with httpx.AsyncClient(timeout=600) as client:
            res = await client.post(
                app_def["endpoint"],
                json={"inputs": inputs},
                headers=_invoke_headers,
            )
    except httpx.HTTPError as e:
        print(f"[exapps] AI アプリ接続失敗: {e}")
        ended = _now_iso()
        status_code, message, error_code = _normalize_exapp_error("CONNECTION")
        _persist_invoke(outputs=message, status="ERROR", audit_status=status_code)
        return JSONResponse(
            status_code=status_code,
            content={
                "error": message,
                "error_code": error_code,
                "timestamps": {
                    "processingStartedAt": started,
                    "processingEndedAt": ended,
                },
            },
        )
    ended = _now_iso()

    if res.status_code == 202:
        try:
            accepted_body = res.json()
        except Exception:  # noqa: BLE001
            accepted_body = None
        accepted = _accept_async_invoke(
            request=request,
            data=accepted_body,
            tenant_id=async_tenant_id,
            user_id=user_id,
            claims=claims,
            team_id=team_id,
            ex_app_id=ex_app_id,
            app_def=app_def,
            inputs=inputs,
            session_id=session_id,
            started=started,
        )
        if accepted is not None:
            return accepted

    if res.status_code != 200:
        raw_body = ""
        data: dict[str, Any] = {}
        try:
            data = res.json()
            if not isinstance(data, dict):
                data = {}
        except Exception:  # noqa: BLE001
            raw_body = (res.text or "")[:1000]
            data = {}
        print(
            f"[exapps] AI アプリ呼び出し失敗 status={res.status_code} "
            f"error_code={data.get('error_code')} body={raw_body or data}"
        )
        status_code, message, error_code = _normalize_exapp_error(
            "WORKFLOW_ERROR" if res.status_code == 202 else data.get("error_code"),
            http_status=res.status_code,
        )
        _persist_invoke(
            outputs=message, status="ERROR", audit_status=status_code,
            rejected_202=res.status_code == 202,
        )
        return JSONResponse(
            status_code=status_code,
            content={
                "error": message,
                "error_code": error_code,
                "timestamps": {
                    "processingStartedAt": started,
                    "processingEndedAt": ended,
                },
            },
        )

    data = res.json()
    outputs = data.get("outputs", "")
    artifacts = data.get("artifacts")
    if isinstance(outputs, str):
        outputs = think_text.strip_think_tags(outputs)

    # 成果物ファイルを自前オブジェクトストレージへ再ホスト（署名付き URL 化）
    try:
        outputs, artifacts = await _rehost_artifacts(request, user_id, outputs, artifacts)
    except Exception as e:  # noqa: BLE001 - 失敗時は元の結果を返す
        print(f"[exapps] 成果物の再ホストに失敗: {e}")

    _persist_invoke(
        outputs=outputs if isinstance(outputs, str) else json.dumps(
            outputs, ensure_ascii=False
        ),
        status="COMPLETED",
        artifacts=artifacts,
        audit_status=200,
    )

    return JSONResponse(
        content={
            "outputs": outputs,
            "artifacts": artifacts,
            "timestamps": {"processingStartedAt": started, "processingEndedAt": ended},
        }
    )


def _derive_stream_endpoint(endpoint: str) -> str:
    """同期 invoke の endpoint URL から、ストリーミング用 URL を導出する。

    例: http://dify-app:8004/invoke -> http://dify-app:8004/invoke/stream
    """
    base = (endpoint or "").rstrip("/")
    if base.endswith("/invoke"):
        return base + "/stream"
    return base + "/invoke/stream"


@app.post("/exapps/invoke/stream")
async def invoke_exapp_stream(request: Request) -> Any:
    """AI アプリ実行を NDJSON でストリーミング中継する（Dify chat 種別専用）。

    dify-app の /invoke/stream からの NDJSON をそのままクライアントへ流し、
    `done` 到達時に成果物を自前ストレージへ再ホストして差し替える。履歴・監査は
    ストリーム完了時に 1 件記録する。chat 以外や未対応 endpoint は 400 を返す。
    """
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    body = await request.json()
    team_id = body.get("teamId", "")
    ex_app_id = body.get("exAppId", "")
    inputs = body.get("inputs", {})
    session_id = body.get("sessionId", "")

    app_def = teams_store.get_exapp(team_id, ex_app_id)
    if not app_def:
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})
    if teams_store.is_builtin_exapp(app_def):
        return JSONResponse(
            status_code=400,
            content={"error": "組み込みアプリは専用ページから利用してください"},
        )

    if ex_app_id in ADMIN_ONLY_EXAPP_IDS and not _is_system_admin(claims):
        return _forbidden("このアプリの実行には管理者権限が必要です")

    if (
        team_id != COMMON_TEAM_ID
        and not _is_system_admin(claims)
        and not teams_store.can_read_team(team_id, user_id)
    ):
        return _forbidden("このアプリを実行する権限がありません")

    denied = _feature_disabled(user_id, claims, app_def)
    if denied:
        return denied

    if ex_app_id not in ADMIN_ONLY_EXAPP_IDS:
        ng = _ngword_denied(request, _texts_from_inputs(inputs), usecase=f"exapp:{ex_app_id}")
        if ng:
            return JSONResponse(status_code=403, content={"error": ng})

    # ストリーミングは Dify chat 種別のみ対応（フォーム型 workflow は同期 /exapps/invoke）
    try:
        _cfg = json.loads(app_def.get("config") or "{}")
    except (json.JSONDecodeError, TypeError):
        _cfg = {}
    if not isinstance(_cfg, dict) or (
        str(_cfg.get("dify_app_type") or "").strip().lower() != "chat"
    ):
        return JSONResponse(
            status_code=400,
            content={
                "error": "このアプリはストリーミングに対応していません。",
                "error_code": "INVALID_INPUT",
            },
        )

    stream_endpoint = _derive_stream_endpoint(app_def["endpoint"])

    started = _now_iso()
    _groups_str = ",".join(claims.get("groups") or [])
    _team_ids = _user_team_ids_str(user_id)
    _teams_hdr = _user_teams_header(user_id)
    _invoke_headers = {
        "x-api-key": app_def.get("apiKey", ""),
        "x-user-id": user_id,
        "x-user-groups": _groups_str,
        "x-user-tags": _team_ids,
        "x-user-teams": _teams_hdr,
        "x-scope": team_id,
        "x-app-config": _header_config_value(app_def.get("config")),
        "x-session-id": session_id,
        **intauth.signed_headers(user_id, _groups_str, team_id, _team_ids),
        "Content-Type": "application/json",
    }

    def _persist_invoke(
        *,
        outputs: str,
        status: str,
        artifacts: Any = None,
        audit_status: int,
    ) -> None:
        team = teams_store.get_team(team_id)
        try:
            active = _active_tenant_id(user_id, claims)
            if _has_no_tenant(active):
                raise ValueError("棟が指定されていません")
            teams_store.create_exapp_history(
                {
                    "teamId": team_id,
                    "teamName": team["teamName"] if team else "",
                    "exAppId": ex_app_id,
                    "exAppName": app_def.get("exAppName", ""),
                    "userId": user_id,
                    "tenantId": active,
                    "inputs": history_inputs(inputs),
                    "outputs": outputs,
                    "status": status,
                    "progress": "",
                    "artifacts": artifacts,
                    "sessionId": session_id or None,
                }
            )
        except Exception as e:  # noqa: BLE001 - 履歴保存失敗で実行結果は返す
            print(f"[exapps] 履歴の保存に失敗(stream): {e}")
        try:
            audit.record(
                request,
                action="exapp.invoke",
                teamId=team_id,
                exAppId=ex_app_id,
                session_id=session_id or None,
                status=audit_status,
                input_text=(
                    json.dumps(_redact_for_audit(inputs), ensure_ascii=False)
                    if inputs
                    else ""
                ),
                output_text=outputs if isinstance(outputs, str) else json.dumps(
                    outputs, ensure_ascii=False
                ),
            )
        except Exception as e:  # noqa: BLE001
            print(f"[exapps] 監査ログの記録に失敗(stream): {e}")

    async def _gen():
        def _line(obj: dict[str, Any]) -> str:
            return json.dumps(obj, ensure_ascii=False) + "\n"

        parts: list[str] = []
        final_outputs: Any = ""
        final_artifacts: Any = None
        status = "COMPLETED"
        audit_status = 200
        got_done = False
        terminal = False  # done または error を送出済み
        think_splitter = think_text.ThinkTagSplitter()
        try:
            async with httpx.AsyncClient(timeout=600) as client:
                async with client.stream(
                    "POST",
                    stream_endpoint,
                    json={"inputs": inputs},
                    headers=_invoke_headers,
                ) as res:
                    if res.status_code != 200:
                        raw = (await res.aread()).decode("utf-8", "replace")
                        try:
                            data = json.loads(raw)
                            if not isinstance(data, dict):
                                data = {}
                        except (json.JSONDecodeError, TypeError):
                            data = {}
                        sc, message, code = _normalize_exapp_error(
                            data.get("error_code"), http_status=res.status_code
                        )
                        status = "ERROR"
                        audit_status = sc
                        final_outputs = message
                        terminal = True
                        yield _line(
                            {"event": "error", "error": message, "error_code": code}
                        )
                        return
                    async for line in res.aiter_lines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            obj = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        event = obj.get("event")
                        if event == "delta":
                            visible = think_splitter.feed(str(obj.get("text") or ""))
                            if not visible:
                                continue
                            parts.append(visible)
                            yield _line({"event": "delta", "text": visible})
                        elif event == "done":
                            got_done = True
                            outputs = obj.get("outputs", "")
                            if isinstance(outputs, str):
                                outputs = think_text.strip_think_tags(outputs)
                            artifacts = obj.get("artifacts")
                            try:
                                outputs, artifacts = await _rehost_artifacts(
                                    request, user_id, outputs, artifacts
                                )
                            except Exception as e:  # noqa: BLE001
                                print(f"[exapps] 成果物の再ホストに失敗(stream): {e}")
                            final_outputs = outputs
                            final_artifacts = artifacts
                            done: dict[str, Any] = {"event": "done", "outputs": outputs}
                            if artifacts:
                                done["artifacts"] = artifacts
                            terminal = True
                            yield _line(done)
                        elif event == "error":
                            status = "ERROR"
                            audit_status = 502
                            final_outputs = obj.get("error", "")
                            terminal = True
                            yield line + "\n"
        except httpx.HTTPError as e:
            print(f"[exapps] AI アプリ接続失敗(stream): {e}")
            sc, message, code = _normalize_exapp_error("CONNECTION")
            status = "ERROR"
            audit_status = sc
            final_outputs = message
            if not terminal:
                terminal = True
                yield _line({"event": "error", "error": message, "error_code": code})
        except Exception as e:  # noqa: BLE001
            print(f"[exapps] ストリーム中継で予期せぬエラー: {e}")
            sc, message, code = _normalize_exapp_error("WORKFLOW_ERROR")
            status = "ERROR"
            audit_status = sc
            final_outputs = message
            if not terminal:
                terminal = True
                yield _line({"event": "error", "error": message, "error_code": code})
        finally:
            # done が来ずに接続が途切れた場合は、受信済みの断片を成果として残す
            if status == "COMPLETED" and not got_done:
                final_outputs = think_text.strip_think_tags(
                    "".join(parts) + think_splitter.finish()
                )
            _persist_invoke(
                outputs=(
                    final_outputs
                    if isinstance(final_outputs, str)
                    else json.dumps(final_outputs, ensure_ascii=False)
                ),
                status=status,
                artifacts=final_artifacts,
                audit_status=audit_status,
            )

    return StreamingResponse(_gen(), media_type="application/x-ndjson")


@app.post("/exapps/schema")
async def get_exapp_schema(request: Request) -> JSONResponse:
    """AI アプリの入力フォーム定義(placeholder)を取得する。

    Dify 連携アプリ等で、endpoint の `/schema` から入力スキーマを動的取得する。
    """
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    body = await request.json()
    team_id = body.get("teamId", "")
    ex_app_id = body.get("exAppId", "")

    app_def = teams_store.get_exapp(team_id, ex_app_id)
    if not app_def:
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})
    if teams_store.is_builtin_exapp(app_def):
        return JSONResponse(
            status_code=400,
            content={"error": "組み込みアプリは専用ページから利用してください"},
        )

    # 管理者限定アプリのフォーム定義は非管理者に返さない
    if ex_app_id in ADMIN_ONLY_EXAPP_IDS and not _is_system_admin(claims):
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})

    if (
        team_id != COMMON_TEAM_ID
        and not _is_system_admin(claims)
        and not teams_store.can_read_team(team_id, user_id)
    ):
        return _forbidden("このアプリを参照する権限がありません")

    denied = _feature_disabled(user_id, claims, app_def)
    if denied:
        return denied

    endpoint = app_def.get("endpoint", "")
    if endpoint.endswith("/invoke"):
        schema_url = endpoint[: -len("/invoke")] + "/schema"
    else:
        schema_url = endpoint.rstrip("/") + "/schema"

    _groups_str = ",".join(claims.get("groups") or [])
    _team_ids = _user_team_ids_str(user_id)
    _teams_hdr = _user_teams_header(user_id)
    _headers = {
        "x-api-key": app_def.get("apiKey", ""),
        "x-app-config": _header_config_value(app_def.get("config")),
        # ローカル AI アプリがスコープ/権限に応じて動的フォームを作れるよう連携
        "x-scope": team_id,
        "x-user-id": user_id,
        "x-user-groups": _groups_str,
        "x-user-tags": _team_ids,
        "x-user-teams": _teams_hdr,
        # 内部サービス間の署名（x-user-*・x-scope の偽装を防ぐ）
        **intauth.signed_headers(user_id, _groups_str, team_id, _team_ids),
    }
    # モデル制御の構造化フォーム用に、利用可能モデルID一覧と全チーム(id+name)を渡す
    if ex_app_id == "modelpolicy":
        _headers["x-available-models"] = ",".join(await _available_models_cached())
        _headers["x-teams"] = _all_teams_header()
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            res = await client.get(schema_url, headers=_headers)
        if res.status_code != 200:
            return JSONResponse(content={"placeholder": {}})
        return JSONResponse(content=res.json())
    except httpx.HTTPError:
        return JSONResponse(content={"placeholder": {}})


@app.post("/exapps/resolve")
async def resolve_exapp_schema(request: Request) -> JSONResponse:
    """OpenGENAI exApp Form Spec v1: リアクティブなフォーム再計算。

    現在のフォーム入力値(inputs)を exApp の `/resolve` へ転送し、再計算された
    フォーム定義(placeholder)を返す。`/exapps/schema` と同じ認可・署名ヘッダを踏襲。
    """
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    body = await request.json()
    team_id = body.get("teamId", "")
    ex_app_id = body.get("exAppId", "")
    inputs = body.get("inputs", {})

    app_def = teams_store.get_exapp(team_id, ex_app_id)
    if not app_def:
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})
    if teams_store.is_builtin_exapp(app_def):
        return JSONResponse(
            status_code=400,
            content={"error": "組み込みアプリは専用ページから利用してください"},
        )

    if ex_app_id in ADMIN_ONLY_EXAPP_IDS and not _is_system_admin(claims):
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})

    if (
        team_id != COMMON_TEAM_ID
        and not _is_system_admin(claims)
        and not teams_store.can_read_team(team_id, user_id)
    ):
        return _forbidden("このアプリを参照する権限がありません")

    denied = _feature_disabled(user_id, claims, app_def)
    if denied:
        return denied

    endpoint = app_def.get("endpoint", "")
    if endpoint.endswith("/invoke"):
        resolve_url = endpoint[: -len("/invoke")] + "/resolve"
    else:
        resolve_url = endpoint.rstrip("/") + "/resolve"

    _groups_str = ",".join(claims.get("groups") or [])
    _team_ids = _user_team_ids_str(user_id)
    _teams_hdr = _user_teams_header(user_id)
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            res = await client.post(
                resolve_url,
                json={"inputs": inputs},
                headers={
                    "x-api-key": app_def.get("apiKey", ""),
                    "x-app-config": _header_config_value(app_def.get("config")),
                    "x-scope": team_id,
                    "x-user-id": user_id,
                    "x-user-groups": _groups_str,
                    "x-user-tags": _team_ids,
                    "x-user-teams": _teams_hdr,
                    **intauth.signed_headers(user_id, _groups_str, team_id, _team_ids),
                    "Content-Type": "application/json",
                },
            )
        if res.status_code != 200:
            return JSONResponse(content={"placeholder": {}})
        return JSONResponse(content=res.json())
    except httpx.HTTPError:
        return JSONResponse(content={"placeholder": {}})


# ---------------------------------------------------------------------------
# プロンプトテンプレート専用ページ(/prompts) 用プロキシ
#
# 源内の汎用 exApp フォームでは操作が直感的でないため、専用ページを設ける。
# 認証済み利用者の JWT を検証し、prompt-app の構造化 REST へ HMAC 署名付きで転送する。
# スコープは共通チーム(COMMON_TEAM_ID)固定（プロンプトは全ユーザー利用可）。
# ---------------------------------------------------------------------------
def _prompt_app_url(path: str) -> str:
    if PROMPT_APP_URL.endswith("/invoke"):
        base = PROMPT_APP_URL[: -len("/invoke")]
    else:
        base = PROMPT_APP_URL.rstrip("/")
    return base + path


def _prompt_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": COMMON_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, COMMON_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers


async def _proxy_prompt(
    method: str, url: str, headers: dict[str, str], json_body: Any | None = None
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=502,
            content={"error": f"プロンプトテンプレートサービスに接続できませんでした: {e}"},
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "プロンプトテンプレートサービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.get("/prompts/templates")
async def list_prompt_templates(request: Request) -> JSONResponse:
    err, headers = _prompt_headers(request)
    if err:
        return err
    return await _proxy_prompt("GET", _prompt_app_url("/templates"), headers)


@app.post("/prompts/templates")
async def create_prompt_template(request: Request) -> JSONResponse:
    err, headers = _prompt_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_prompt("POST", _prompt_app_url("/templates"), headers, body)


@app.delete("/prompts/templates/{template_id}")
async def delete_prompt_template(template_id: str, request: Request) -> JSONResponse:
    err, headers = _prompt_headers(request)
    if err:
        return err
    return await _proxy_prompt(
        "DELETE", _prompt_app_url(f"/templates/{template_id}"), headers
    )


@app.post("/prompts/templates/{template_id}/render")
async def render_prompt_template(template_id: str, request: Request) -> JSONResponse:
    err, headers = _prompt_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_prompt(
        "POST", _prompt_app_url(f"/templates/{template_id}/render"), headers, body
    )


# ---------------------------------------------------------------------------
# 日程調整専用ページ(/chosei) 用プロキシ
#
# Compose profiles: ["chosei"] 未起動時は接続失敗 → 専用ページが有効化案内を表示する。
# スコープは共通チーム(COMMON_TEAM_ID)固定。
# ---------------------------------------------------------------------------
def _chosei_app_url(path: str) -> str:
    if CHOSEI_APP_URL.endswith("/invoke"):
        base = CHOSEI_APP_URL[: -len("/invoke")]
    else:
        base = CHOSEI_APP_URL.rstrip("/")
    return base + path


def _chosei_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": COMMON_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, COMMON_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers


async def _proxy_chosei(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    *,
    timeout: float = 30,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "日程調整サービスに接続できませんでした。"
                    "有効化するには `docker compose --profile chosei up -d` "
                    "または `COMPOSE_PROFILES=chosei` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "日程調整サービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


def _tasklog_app_url(path: str) -> str:
    if TASKLOG_APP_URL.endswith("/invoke"):
        base = TASKLOG_APP_URL[: -len("/invoke")]
    else:
        base = TASKLOG_APP_URL.rstrip("/")
    return base + path


def _nishukan_app_url(path: str) -> str:
    """期枠の受付 URL も Tasklog の台帳へ届ける。"""
    return _tasklog_app_url(path)


def _tasklog_members(team_id: str) -> list[dict[str, str]]:
    return [
        {
            "userId": row["userId"],
            "userName": row.get("username") or row["userId"],
        }
        for row in teams_store.list_team_users(team_id)
    ]


def _nishukan_access_payload(user_id: str, claims: dict[str, Any]) -> dict[str, Any]:
    """活性棟のチームとメンバーを、Tasklog へ渡す。"""
    tenant_id = _active_tenant_id(user_id, claims)
    teams: list[dict[str, Any]] = []
    if _is_system_admin(claims):
        for team in teams_store.list_teams_in_tenant(tenant_id):
            if team["teamId"] in (teams_store.COMMON_TEAM_ID, teams_store.ADMIN_TEAM_ID):
                continue
            teams.append(
                {
                    "teamId": team["teamId"],
                    "teamName": team["teamName"],
                    "admin": True,
                    "member": True,
                    "inherited": False,
                    "members": _tasklog_members(team["teamId"]),
                }
            )
        return {"userId": user_id, "tenantId": tenant_id, "teams": teams}
    member_ids = {t["teamId"] for t in teams_store.list_teams_for_member(user_id)}
    for team in teams_store.list_teams_for_member(user_id):
        full = teams_store.get_team(team["teamId"])
        if not full or full.get("tenantId") != tenant_id:
            continue
        teams.append(
            {
                "teamId": team["teamId"],
                "teamName": team["teamName"],
                "admin": teams_store.is_team_admin(team["teamId"], user_id),
                "member": True,
                "inherited": False,
                "members": _tasklog_members(team["teamId"]),
            }
        )
    for team in teams_store.list_inherited_teams_for_user(user_id):
        if team["teamId"] in member_ids:
            continue
        full = teams_store.get_team(team["teamId"])
        if not full or full.get("tenantId") != tenant_id:
            continue
        teams.append(
            {
                "teamId": team["teamId"],
                "teamName": team["teamName"],
                "admin": False,
                "member": True,
                "inherited": True,
                "members": _tasklog_members(team["teamId"]),
            }
        )
    return {"userId": user_id, "tenantId": tenant_id, "teams": teams}


async def _apply_member_display_names(payload: dict[str, Any], claims: dict[str, Any]) -> None:
    """担当者は姓名で出す。同じ Keycloak 利用者は一つにまとめ、スーパーユーザは管理者の画面にだけ残す。"""
    idents: list[str] = [str(claims.get("sub") or claims.get("email") or "")]
    for team in payload.get("teams") or []:
        for member in team.get("members") or []:
            user_id = str(member.get("userId") or "").strip()
            if user_id:
                idents.append(user_id)
    profiles = await portal_login.member_profiles(idents)
    operator_admin = _is_system_admin(claims)
    for team in payload.get("teams") or []:
        show_super = operator_admin or bool(team.get("admin"))
        kept: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for member in team.get("members") or []:
            key = str(member.get("userId") or "").strip().lower()
            profile = profiles.get(key) or {}
            kc_id = str(profile.get("kcId") or "")
            if kc_id:
                if kc_id in seen_ids:
                    continue
                seen_ids.add(kc_id)
            name = str(profile.get("name") or "")
            if name:
                member["userName"] = name
            if profile.get("systemAdmin") and not show_super:
                continue
            kept.append(member)
        team["members"] = kept
    operator = str(claims.get("sub") or claims.get("email") or "").strip().lower()
    payload["userName"] = str((profiles.get(operator) or {}).get("name") or "")


async def _nishukan_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    payload = _nishukan_access_payload(user_id, claims)
    await _apply_member_display_names(payload, claims)
    raw = base64.b64encode(
        json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    ).decode("ascii")
    scope = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-scope": scope,
        "x-tasklog-access": raw,
        **intauth.signed_headers(user_id, groups_str, scope, team_ids),
    }
    return None, headers


async def _proxy_nishukan(
    method: str, url: str, headers: dict[str, str], body: bytes | None
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.request(
                method, url, headers=headers, content=body if body else None
            )
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "課題管理に接続できませんでした。"
                    "有効化するには `docker compose --profile tasklog up -d` "
                    "または `COMPOSE_PROFILES=tasklog` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "課題管理から不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.post("/tasklog/draft")
async def tasklog_draft(request: Request) -> JSONResponse:
    """空欄の案を一回のチャット補完で返す。課題管理の台帳には書かない。"""
    _user_id, tenant_id, claims = _request_scope(request)
    body = await request.json()
    kind = str(body.get("kind") or "")
    title = str(body.get("title") or "")[:200]
    hint = str(body.get("hint") or "")[:500]
    note = str(body.get("body") or "")[:2000]
    source = "\n".join(part for part in (title, hint, note) if part.strip())
    if kind not in {"completion", "detail", "titles", "wiki"}:
        return JSONResponse(status_code=400, content={"error": "どの案を出すか指定してください。"})
    if not source.strip():
        return JSONResponse(status_code=400, content={"error": "件名かメモを書いてから、案を出します。"})
    denied = _model_denied(claims, None)
    if denied:
        return JSONResponse(status_code=403, content={"error": denied})
    ng = _ngword_denied(request, source)
    if ng:
        return JSONResponse(status_code=403, content={"error": ng})
    from app.tasklog_draft import DraftError, build_draft

    try:
        result = await build_draft(
            kind,
            _masked_prompt(title, tenant_id),
            _masked_prompt(hint, tenant_id),
            _masked_prompt(note, tenant_id),
        )
    except DraftError as e:
        return JSONResponse(status_code=502, content={"error": e.message})
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=502, content={"error": "案を出せませんでした。"})
    return JSONResponse(content=result)


@app.api_route(
    "/nishukan/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
)
@app.api_route(
    "/tasklog/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
)
async def nishukan_proxy(path: str, request: Request) -> JSONResponse:
    url = _nishukan_app_url("/" + path)
    if request.url.query:
        url += "?" + str(request.url.query)
    body = await request.body()
    if path.startswith("arrivals/"):
        headers = {
            "x-api-key": RAG_API_KEY,
            "x-receipt-key": request.headers.get("x-receipt-key", ""),
            "content-type": "application/json",
        }
        return await _proxy_nishukan(request.method, url, headers, body)
    err, headers = await _nishukan_headers(request)
    if err:
        return err
    headers["content-type"] = "application/json"
    return await _proxy_nishukan(request.method, url, headers, body)


def _lms_app_url(path: str) -> str:
    if LMS_APP_URL.endswith("/invoke"):
        base = LMS_APP_URL[: -len("/invoke")]
    else:
        base = LMS_APP_URL.rstrip("/")
    return base + path


def _lms_access_payload(user_id: str, claims: dict[str, Any]) -> dict[str, Any] | None:
    """活性棟の所属者とチームを、研修 LMS へ渡す。"""
    tenant_id = _active_tenant_id(user_id, claims)
    if _has_no_tenant(tenant_id):
        return None
    member = teams_store.get_tenant_membership(tenant_id, user_id) is not None or _is_system_admin(
        claims
    )
    teams: list[dict[str, Any]] = []
    names: dict[str, str] = {}
    for team in teams_store.list_teams_in_tenant(tenant_id):
        if team["teamId"] in (teams_store.COMMON_TEAM_ID, teams_store.ADMIN_TEAM_ID):
            continue
        members = teams_store.list_team_users(team["teamId"])
        teams.append(
            {
                "teamId": team["teamId"],
                "teamName": team["teamName"],
                "memberIds": [row["userId"] for row in members],
            }
        )
        for row in members:
            if row.get("username"):
                names[row["userId"]] = row["username"]
    users = [
        {"userId": row["userId"], "userName": names.get(row["userId"]) or row["userId"]}
        for row in teams_store.list_tenant_memberships(tenant_id)
    ]
    return {
        "userId": user_id,
        "userName": claims.get("name") or user_id,
        "tenantId": tenant_id,
        "member": member,
        "teams": teams,
        "users": users,
    }


def _lms_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    payload = _lms_access_payload(user_id, claims)
    if payload is None:
        return JSONResponse(status_code=400, content={"error": "所属する棟がありません"}), {}
    raw = base64.b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).decode("ascii")
    scope = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-scope": scope,
        "x-lms-access": raw,
        **intauth.signed_headers(user_id, groups_str, scope, team_ids),
    }
    return None, headers


async def _proxy_lms(method: str, url: str, headers: dict[str, str], body: bytes | None) -> Response:
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            res = await client.request(method, url, headers=headers, content=body if body else None)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "研修に接続できませんでした。"
                    "有効化するには `docker compose --profile lms up -d` "
                    "または `COMPOSE_PROFILES=lms` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    content_type = res.headers.get("content-type", "")
    if "text/csv" in content_type:
        disposition = res.headers.get("content-disposition")
        extra = {"content-disposition": disposition} if disposition else {}
        return Response(content=res.content, status_code=res.status_code, media_type=content_type, headers=extra)
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "研修から不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.api_route(
    "/lms/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
)
async def lms_proxy(path: str, request: Request) -> Response:
    url = _lms_app_url("/" + path)
    if request.url.query:
        url += "?" + str(request.url.query)
    body = await request.body()
    err, headers = _lms_headers(request)
    if err:
        return err
    incoming = request.headers.get("content-type")
    if incoming:
        headers["content-type"] = incoming
    part = request.headers.get("x-part-index")
    if part:
        headers["x-part-index"] = part
    return await _proxy_lms(request.method, url, headers, body)


@app.get("/chosei/config")
async def chosei_config(request: Request) -> JSONResponse:
    err, headers = _chosei_headers(request)
    if err:
        return err
    res = await _proxy_chosei("GET", _chosei_app_url("/config"), headers)
    # サービス側の public_endpoint が空でも、backend 側の env を補完して返す
    if res.status_code == 200:
        try:
            data = json.loads(res.body)
            if isinstance(data, dict) and CHOSEI_PUBLIC_ENDPOINT:
                data["public_endpoint"] = (
                    data.get("public_endpoint") or CHOSEI_PUBLIC_ENDPOINT
                )
            return JSONResponse(status_code=200, content=data)
        except Exception:  # noqa: BLE001
            pass
    return res


@app.get("/chosei/events")
async def chosei_list_events(request: Request) -> JSONResponse:
    err, headers = _chosei_headers(request)
    if err:
        return err
    return await _proxy_chosei("GET", _chosei_app_url("/events"), headers)


@app.post("/chosei/events")
async def chosei_create_event(request: Request) -> JSONResponse:
    err, headers = _chosei_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_chosei("POST", _chosei_app_url("/events"), headers, body)


@app.get("/chosei/events/{event_id}")
async def chosei_get_event(event_id: str, request: Request) -> JSONResponse:
    err, headers = _chosei_headers(request)
    if err:
        return err
    return await _proxy_chosei(
        "GET", _chosei_app_url(f"/events/{event_id}"), headers
    )


@app.put("/chosei/events/{event_id}")
async def chosei_update_event(event_id: str, request: Request) -> JSONResponse:
    err, headers = _chosei_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_chosei(
        "PUT", _chosei_app_url(f"/events/{event_id}"), headers, body
    )


@app.delete("/chosei/events/{event_id}")
async def chosei_delete_event(event_id: str, request: Request) -> JSONResponse:
    err, headers = _chosei_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_chosei(
        "DELETE", _chosei_app_url(f"/events/{event_id}"), headers, body
    )


@app.post("/chosei/events/{event_id}/responses")
async def chosei_submit_response(event_id: str, request: Request) -> JSONResponse:
    err, headers = _chosei_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_chosei(
        "POST", _chosei_app_url(f"/events/{event_id}/responses"), headers, body
    )


@app.delete("/chosei/events/{event_id}/participants/{participant_name}")
async def chosei_delete_participant(
    event_id: str, participant_name: str, request: Request
) -> JSONResponse:
    err, headers = _chosei_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_chosei(
        "DELETE",
        _chosei_app_url(
            f"/events/{event_id}/participants/{quote(participant_name, safe='')}"
        ),
        headers,
        body,
    )


@app.post("/chosei/assist/parse-dates")
async def chosei_assist_parse_dates(request: Request) -> JSONResponse:
    """自然文から日程候補を抽出（LLM）。"""
    err, headers = _chosei_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_chosei(
        "POST",
        _chosei_app_url("/assist/parse-dates"),
        headers,
        body,
        timeout=120,
    )


@app.post("/chosei/events/{event_id}/assist/recommend")
async def chosei_assist_recommend(event_id: str, request: Request) -> JSONResponse:
    """回答マトリクスから最適日を提案（LLM、失敗時は簡易集計）。"""
    err, headers = _chosei_headers(request)
    if err:
        return err
    return await _proxy_chosei(
        "POST",
        _chosei_app_url(f"/events/{event_id}/assist/recommend"),
        headers,
        {},
        timeout=120,
    )


@app.post("/chosei/events/{event_id}/assist/invite")
async def chosei_assist_invite(event_id: str, request: Request) -> JSONResponse:
    """外部共有向けの案内文を下書き（LLM）。"""
    err, headers = _chosei_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_chosei(
        "POST",
        _chosei_app_url(f"/events/{event_id}/assist/invite"),
        headers,
        body,
        timeout=120,
    )


@app.get("/chosei/events/{event_id}/carrier")
async def chosei_event_carrier(
    event_id: str, request: Request, format: str = Query(default="txt")
) -> Response:
    """外部共有 URL のリンクファイルをダウンロードさせる（LGWAN carrier）。"""
    err, headers = _chosei_headers(request)
    if err:
        return err
    res = await _proxy_chosei(
        "GET",
        _chosei_app_url(f"/events/{event_id}/carrier") + f"?format={quote(format)}",
        headers,
    )
    if res.status_code != 200:
        return res
    try:
        data = json.loads(res.body)
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=502, content={"error": "不正な応答です"})
    content = data.get("content") or ""
    filename = data.get("filename") or "chosei_link.txt"
    fmt = (data.get("format") or format or "txt").lower()
    media = "text/html; charset=utf-8" if fmt == "html" else "text/plain; charset=utf-8"
    ascii_name = "".join(c if c.isascii() and c not in '"\\' else "_" for c in filename)
    disposition = (
        f'attachment; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(filename)}"
    )
    return Response(
        content=content.encode("utf-8"),
        media_type=media,
        headers={"Content-Disposition": disposition},
    )


# ---------------------------------------------------------------------------
# ワールドモニター専用ページ(/worldmonitor)
#
# 到達確認と入場クッキーだけを出す。地図と API は nginx が /worldmonitor-ui/ で中継する。
# /worldmonitor/gate は auth_request 用。Authorization を付けられないので公開パスにし、
# クッキーだけで判定する。
# ---------------------------------------------------------------------------
def _wm_secret() -> str:
    return os.environ.get("INTERNAL_SIGNING_SECRET") or "dev-internal-secret-change-me"


@app.get("/worldmonitor/config")
async def worldmonitor_config(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    enabled = await _is_app_up(f"{WORLDMONITOR_UPSTREAM}/invoke")
    body: dict[str, Any] = {"enabled": enabled}
    if not enabled:
        body["error"] = (
            "ワールドモニターに接続できませんでした。"
            "有効化するには `docker compose --profile worldmonitor up -d` "
            "または `COMPOSE_PROFILES=worldmonitor` を設定してください。"
        )
    response = JSONResponse(content=body)
    sid = str(claims.get("sid") or "")
    if enabled and sid:
        token = wm_gate.sign(_wm_secret(), sid)
        response.set_cookie(
            key=wm_gate.COOKIE,
            value=token,
            max_age=wm_gate.TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=request.headers.get("x-forwarded-proto", "").lower() == "https",
            path="/worldmonitor-ui/",
        )
    return response


@app.get("/worldmonitor/gate")
async def worldmonitor_gate(request: Request) -> Response:
    token = request.cookies.get(wm_gate.COOKIE, "")
    sid = wm_gate.session_id_from_token(_wm_secret(), token)
    if sid and sessions.is_active(sid):
        return Response(status_code=200)
    # 403 にする。上流 API の 401 と nginx の error_page がぶつからないようにする。
    return Response(status_code=403)


# ---------------------------------------------------------------------------
# オフィス専用ページ(/office)
#
# 到達確認と入場クッキーだけを出す。エディターは nginx が /office-ui/ で中継する。
# /office/gate は auth_request 用。Authorization を付けられないので公開パスにし、
# クッキーだけで判定する。署名はワールドモニターと同じで、クッキー名と path だけ分ける。
# ---------------------------------------------------------------------------
OFFICE_GATE_COOKIE = "og_office"


@app.get("/office/config")
async def office_config(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    enabled = await _is_app_up(f"{OFFICE_UPSTREAM}/invoke")
    body: dict[str, Any] = {
        "enabled": enabled,
        "delivery": artifact_delivery.resolve_delivery(ARTIFACT_DELIVERY_MODE, request),
    }
    if not enabled:
        body["error"] = (
            "オフィスに接続できませんでした。"
            "有効化するには `docker compose --profile office up -d --build` "
            "または `COMPOSE_PROFILES=office` を設定してください。"
        )
    response = JSONResponse(content=body)
    sid = str(claims.get("sid") or "")
    if enabled and sid:
        token = wm_gate.sign(_wm_secret(), sid)
        response.set_cookie(
            key=OFFICE_GATE_COOKIE,
            value=token,
            max_age=wm_gate.TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=request.headers.get("x-forwarded-proto", "").lower() == "https",
            path="/office-ui/",
        )
    return response


@app.post("/office/copilot")
async def office_copilot_turn(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _user_id(claims):
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"error": "JSON を読めませんでした"})
    if not isinstance(body, dict):
        return JSONResponse(status_code=400, content={"error": "JSON を読めませんでした"})
    try:
        result = await office_copilot.step(body)
    except office_copilot.CopilotError as err:
        return JSONResponse(status_code=400, content={"error": str(err)})
    except Exception as err:
        print(f"[office-copilot] {type(err).__name__}: {err}")
        return JSONResponse(status_code=502, content={"error": "モデルに接続できませんでした"})
    return JSONResponse(content=result)


@app.post("/office/image")
async def office_image_turn(request: Request) -> JSONResponse:
    """画像の対話。モデルが返事か画像かを決め、画像にするときは説明を返す。生成と挿入はページが行う。"""
    claims = _claims_from_request(request)
    if not _user_id(claims):
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"error": "JSON を読めませんでした"})
    try:
        result = await office_image.dialogue_turn(body if isinstance(body, dict) else {})
    except office_image.ImageError as err:
        return JSONResponse(status_code=400, content={"error": str(err)})
    except Exception as err:
        print(f"[office-image] {type(err).__name__}: {err}")
        return JSONResponse(status_code=502, content={"error": "画像を用意できませんでした"})
    return JSONResponse(content=result)


@app.post("/office/diagram")
async def office_diagram(request: Request) -> JSONResponse:
    """図の対話。モデルが返事か図かを決め、図にするときは渡した種類の図を返す。描画と挿入はページが行う。"""
    claims = _claims_from_request(request)
    if not _user_id(claims):
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"error": "JSON を読めませんでした"})
    try:
        result = await diagram_supplement.dialogue_turn(body if isinstance(body, dict) else {})
    except diagram_supplement.DiagramError as err:
        return JSONResponse(status_code=400, content={"error": str(err)})
    except Exception as err:
        print(f"[office-diagram] {type(err).__name__}: {err}")
        return JSONResponse(status_code=502, content={"error": "図を用意できませんでした"})
    return JSONResponse(content=result)


@app.get("/office/gate")
async def office_gate(request: Request) -> Response:
    token = request.cookies.get(OFFICE_GATE_COOKIE, "")
    sid = wm_gate.session_id_from_token(_wm_secret(), token)
    if sid and sessions.is_active(sid):
        return Response(status_code=200)
    return Response(status_code=403)


_OFFICE_EXPORT_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "doc": "application/msword",
    "dotx": "application/vnd.openxmlformats-officedocument.wordprocessingml.template",
    "docm": "application/vnd.ms-word.document.macroEnabled.12",
    "rtf": "application/rtf",
    "odt": "application/vnd.oasis.opendocument.text",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel",
    "xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "csv": "text/csv",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "ppt": "application/vnd.ms-powerpoint",
    "ppsx": "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
    "potx": "application/vnd.openxmlformats-officedocument.presentationml.template",
    "pptm": "application/vnd.ms-powerpoint.presentation.macroEnabled.12",
    "odp": "application/vnd.oasis.opendocument.presentation",
    "pdf": "application/pdf",
}


def _office_export_name(raw: str) -> tuple[str, str] | None:
    name = (raw or "").replace("\\", "/").split("/")[-1].strip()
    if not name or len(name) > 180 or "\x00" in name or "." not in name:
        return None
    ext = name.rsplit(".", 1)[-1].lower()
    mime = _OFFICE_EXPORT_TYPES.get(ext)
    if not mime:
        return None
    return name, mime


@app.put("/office/export")
async def office_export(request: Request, name: str = Query(default="")) -> JSONResponse:
    """編集中のファイルを成果物の配信設定で渡す。

    open のときは保存しない（呼び出し側が手元のバイト列をそのまま保存する）。
    carrier のときは SeaweedFS へ書き、案内ファイル用の object_key を返す。
    """
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    parsed = _office_export_name(name)
    if not parsed:
        return JSONResponse(status_code=400, content={"error": "ファイル名が不正です"})
    filename, mime = parsed
    data = await request.body()
    if not data:
        return JSONResponse(status_code=400, content={"error": "ファイルが空です"})
    if len(data) > _ARTIFACT_MAX_BYTES:
        return JSONResponse(status_code=413, content={"error": "ファイルが大きすぎます"})
    if not artifact_delivery.use_carrier(ARTIFACT_DELIVERY_MODE, request):
        return JSONResponse(content={"delivery": "open", "display_name": filename})
    object_key = None
    if objstore.is_configured():
        _presigned, object_key = objstore.put_and_presign(
            data, filename=filename, content_type=mime, user_id=user_id
        )
    if not object_key:
        return JSONResponse(
            content={
                "delivery": "open",
                "display_name": filename,
                "error": "保存領域へ書けなかったため、ファイル本体を保存してください。",
            }
        )
    try:
        audit.record(
            request,
            action="file.output",
            usecase="office",
            output_text=f"{filename} -> objstore",
        )
    except Exception:  # noqa: BLE001
        pass
    return JSONResponse(
        content={
            "delivery": "carrier",
            "display_name": filename,
            "mime_type": mime,
            "file_url": "",
            "object_key": object_key,
        }
    )


# チャットの PowerPoint 書き出し。文書生成の合成ジョブを、ログイン利用者に紐づけて中継する。
_PPTX_JOBS: dict[str, str] = {}
_PPTX_JOB_ID = re.compile(r"^[0-9a-f]{32}$")
_PPTX_MARKDOWN_LIMIT = 300_000
_PPTX_ASSET_LIMIT = 40
_PPTX_ASSET_CHARS = 12_000_000


def _generate_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if GENERATE_APP_API_KEY:
        headers["X-API-Key"] = GENERATE_APP_API_KEY
    return headers


def _pptx_user(request: Request) -> str | JSONResponse:
    user_id = _user_id(_claims_from_request(request))
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    return user_id


def _pptx_assets(raw: Any) -> dict[str, str] | None:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or len(raw) > _PPTX_ASSET_LIMIT:
        return None
    assets: dict[str, str] = {}
    for key, value in raw.items():
        rel = str(key).replace("\\", "/").lstrip("./")
        if (
            not rel.startswith("images/")
            or ".." in rel
            or len(rel) > 180
            or not isinstance(value, str)
            or len(value) > _PPTX_ASSET_CHARS
        ):
            return None
        try:
            decoded = base64.b64decode(value, validate=False)
        except Exception:  # noqa: BLE001
            return None
        if not decoded:
            return None
        assets[rel] = value
    return assets


_COMPOSE_FORMATS: dict[str, str] = {}


def _remember_pptx_job(user_id: str, job_id: str, fmt: str = "pptx") -> None:
    _PPTX_JOBS[job_id] = user_id
    _COMPOSE_FORMATS[job_id] = fmt
    if len(_PPTX_JOBS) > 200:
        for old in list(_PPTX_JOBS)[:50]:
            _PPTX_JOBS.pop(old, None)
            _COMPOSE_FORMATS.pop(old, None)


def _pptx_title(raw: str) -> str:
    title = re.sub(r"[\r\n\t]+", " ", raw).strip()
    title = re.sub(r'[\\/:*?"<>|]', "", title)
    title = title[:80].strip()
    return title or "回答"


def _office_from_zip(data: bytes, ext: str) -> bytes | None:
    """合成結果の ZIP から文書かスライドを取り出す。中身自体がそのファイルならそれを返す。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            packed = [
                name
                for name in names
                if name.lower().endswith(f".{ext}") and not name.endswith("/")
            ]
            if packed:
                return archive.read(packed[0])
            if ext == "docx" and "word/document.xml" in names:
                return data
            if ext == "pptx" and "ppt/presentation.xml" in names:
                return data
    except zipfile.BadZipFile:
        return None
    return None


async def _generate_json(
    method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 30.0
) -> tuple[int, dict[str, Any]]:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(
                method, f"{GENERATE_APP_URL}{path}", json=body, headers=_generate_headers()
            )
    except httpx.HTTPError:
        return 503, {"error": "文書生成に接続できませんでした。"}
    try:
        payload = res.json() if res.content else {}
    except Exception:  # noqa: BLE001
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return res.status_code, payload


@app.get("/procuretech-generate/config")
async def procuretech_generate_config(request: Request) -> JSONResponse:
    user = _pptx_user(request)
    if isinstance(user, JSONResponse):
        return user
    enabled = await _is_app_up(f"{GENERATE_APP_URL}/invoke")
    return JSONResponse(content={"enabled": enabled})


@app.post("/procuretech-generate/compose")
async def procuretech_generate_compose(request: Request) -> JSONResponse:
    user = _pptx_user(request)
    if isinstance(user, JSONResponse):
        return user
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"error": "invalid json"})
    markdown = str((body or {}).get("markdown") or "")
    if not markdown.strip():
        return JSONResponse(status_code=400, content={"error": "原稿がありません"})
    if len(markdown) > _PPTX_MARKDOWN_LIMIT:
        return JSONResponse(status_code=400, content={"error": "原稿が長すぎます"})
    assets = _pptx_assets((body or {}).get("assets"))
    if assets is None:
        return JSONResponse(status_code=400, content={"error": "画像の指定が不正です"})
    title = _pptx_title(str((body or {}).get("title") or ""))
    instruction = str((body or {}).get("instruction") or "").strip()[:1000]
    fmt = str((body or {}).get("format") or "pptx").strip().lower()
    if fmt not in ("docx", "pptx"):
        return JSONResponse(status_code=400, content={"error": "文書かスライドだけ合成できます。"})
    plan = (body or {}).get("plan", True)
    if isinstance(plan, str):
        plan = plan.strip().lower() not in ("0", "false", "headings", "off")
    plan = bool(plan)
    kind = "文書" if fmt == "docx" else "スライド"
    status, payload = await _generate_json(
        "POST",
        "/compose/jobs",
        {
            "outputs": [
                {
                    "name": title,
                    "format": fmt,
                    "plan": plan,
                    "instruction": instruction,
                    "sections": [{"filename": "回答.md", "content": markdown}],
                }
            ],
            "assets": assets,
        },
    )
    job_id = str(payload.get("job_id") or "")
    if status not in (200, 202) or not _PPTX_JOB_ID.fullmatch(job_id):
        return JSONResponse(
            status_code=503 if status >= 500 or status == 0 else 502,
            content={"error": str(payload.get("error") or f"{kind}の作成を開始できませんでした。")},
        )
    _remember_pptx_job(user, job_id, fmt)
    return JSONResponse(status_code=202, content={"jobId": job_id})


def _pptx_job_for(request: Request, job_id: str) -> JSONResponse | None:
    if not _PPTX_JOB_ID.fullmatch(job_id):
        return JSONResponse(status_code=404, content={"error": "見つかりません"})
    user = _pptx_user(request)
    if isinstance(user, JSONResponse):
        return user
    if _PPTX_JOBS.get(job_id) != user:
        return JSONResponse(status_code=404, content={"error": "見つかりません"})
    return None


@app.get("/procuretech-generate/compose/{job_id}")
async def procuretech_generate_compose_status(request: Request, job_id: str) -> JSONResponse:
    denied = _pptx_job_for(request, job_id)
    if denied:
        return denied
    status, payload = await _generate_json("GET", f"/compose/jobs/{job_id}")
    if status == 404:
        return JSONResponse(status_code=404, content={"error": "見つかりません"})
    if status != 200:
        return JSONResponse(
            status_code=503 if status >= 500 else 502,
            content={"error": str(payload.get("error") or "スライドの状況を取得できませんでした。")},
        )
    body: dict[str, Any] = {
        "status": payload.get("status") or "",
        "progress": payload.get("progress") or 0,
        "step": payload.get("step") or "",
    }
    if payload.get("error"):
        body["error"] = payload["error"]
    mermaid = payload.get("mermaid")
    if isinstance(mermaid, list):
        body["mermaid"] = [
            {"path": item.get("path"), "code": item.get("code")}
            for item in mermaid
            if isinstance(item, dict)
        ]
    return JSONResponse(content=body)


@app.post("/procuretech-generate/compose/{job_id}/mermaid")
async def procuretech_generate_compose_mermaid(request: Request, job_id: str) -> JSONResponse:
    denied = _pptx_job_for(request, job_id)
    if denied:
        return denied
    try:
        incoming = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=400, content={"error": "invalid json"})
    assets = _pptx_assets((incoming or {}).get("assets"))
    if not assets:
        return JSONResponse(status_code=400, content={"error": "図の画像がありません"})
    status, payload = await _generate_json(
        "POST", f"/compose/jobs/{job_id}/mermaid", {"assets": assets}, timeout=120.0
    )
    if status not in (200, 202):
        return JSONResponse(
            status_code=503 if status >= 500 else 502,
            content={"error": str(payload.get("error") or "図をスライドへ入れられませんでした。")},
        )
    return JSONResponse(content={"status": payload.get("status") or "success"})


@app.get("/procuretech-generate/compose/{job_id}/file")
async def procuretech_generate_compose_file(request: Request, job_id: str) -> Response:
    denied = _pptx_job_for(request, job_id)
    if denied:
        return denied
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            res = await client.get(
                f"{GENERATE_APP_URL}/compose/jobs/{job_id}/result",
                headers=_generate_headers(),
            )
    except httpx.HTTPError:
        return JSONResponse(status_code=503, content={"error": "文書生成に接続できませんでした。"})
    fmt = _COMPOSE_FORMATS.get(job_id, "pptx")
    kind = "文書" if fmt == "docx" else "スライド"
    if res.status_code != 200:
        return JSONResponse(status_code=409, content={"error": f"{kind}はまだできていません。"})
    office = _office_from_zip(res.content, fmt)
    if not office:
        return JSONResponse(status_code=502, content={"error": f"{kind}を取り出せませんでした。"})
    return Response(
        content=office,
        media_type=_OFFICE_EXPORT_TYPES[fmt],
        headers={"Content-Disposition": f'attachment; filename="answer.{fmt}"'},
    )


# ---------------------------------------------------------------------------
# 自治体予算専用ページ(/budget) 用プロキシ
# ---------------------------------------------------------------------------
def _budget_app_url(path: str) -> str:
    if BUDGET_APP_URL.endswith("/invoke"):
        base = BUDGET_APP_URL[: -len("/invoke")]
    else:
        base = BUDGET_APP_URL.rstrip("/")
    return base + path


def _budget_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": COMMON_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, COMMON_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers


async def _proxy_budget(method: str, url: str, headers: dict[str, str]) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.request(method, url, headers=headers)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "自治体予算サービスに接続できませんでした。"
                    "有効化するには `docker compose --profile budget up -d` "
                    "または `COMPOSE_PROFILES=budget` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "自治体予算サービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.get("/budget/config")
async def budget_config(request: Request) -> JSONResponse:
    err, headers = _budget_headers(request)
    if err:
        return err
    return await _proxy_budget("GET", _budget_app_url("/config"), headers)


@app.get("/budget/data")
async def budget_data(request: Request) -> JSONResponse:
    err, headers = _budget_headers(request)
    if err:
        return err
    return await _proxy_budget("GET", _budget_app_url("/data"), headers)


# ---------------------------------------------------------------------------
# 戦国国取り専用ページ(/sengoku) 用プロキシ（お遊びのシミュレーションゲーム）
#
# Compose profiles: ["sengoku"] 未起動時は接続失敗 → 専用ページが有効化案内を表示する。
# スコープは共通チーム(COMMON_TEAM_ID)固定。ターンは LLM 待ちがあるためタイムアウト長め。
# ---------------------------------------------------------------------------
def _sengoku_app_url(path: str) -> str:
    if SENGOKU_APP_URL.endswith("/invoke"):
        base = SENGOKU_APP_URL[: -len("/invoke")]
    else:
        base = SENGOKU_APP_URL.rstrip("/")
    return base + path


def _sengoku_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": COMMON_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, COMMON_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers


async def _proxy_sengoku(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    *,
    timeout: float = 30,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "戦国国取りサービスに接続できませんでした。"
                    "有効化するには `docker compose --profile sengoku up -d` "
                    "または `COMPOSE_PROFILES=sengoku` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "戦国国取りサービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.get("/sengoku/config")
async def sengoku_config(request: Request) -> JSONResponse:
    err, headers = _sengoku_headers(request)
    if err:
        return err
    return await _proxy_sengoku("GET", _sengoku_app_url("/config"), headers)


@app.get("/sengoku/game")
async def sengoku_get_game(request: Request) -> JSONResponse:
    err, headers = _sengoku_headers(request)
    if err:
        return err
    return await _proxy_sengoku("GET", _sengoku_app_url("/game"), headers)


@app.post("/sengoku/game")
async def sengoku_new_game(request: Request) -> JSONResponse:
    err, headers = _sengoku_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_sengoku("POST", _sengoku_app_url("/game"), headers, body)


@app.delete("/sengoku/game")
async def sengoku_delete_game(request: Request) -> JSONResponse:
    err, headers = _sengoku_headers(request)
    if err:
        return err
    return await _proxy_sengoku("DELETE", _sengoku_app_url("/game"), headers)


@app.post("/sengoku/game/turn")
async def sengoku_play_turn(request: Request) -> JSONResponse:
    """1 ターン進める。敵対大名の思考に LLM を使うためタイムアウトを長めに取る。"""
    err, headers = _sengoku_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_sengoku(
        "POST", _sengoku_app_url("/game/turn"), headers, body, timeout=180
    )


# ---------------------------------------------------------------------------
# Web SSH 専用ページ(/ssh) 用プロキシ
#
# Compose profiles: ["ssh"] 未起動時は接続失敗 → 専用ページが有効化案内を表示する。
# スコープは共通チーム(COMMON_TEAM_ID)固定。パスワードは監査に残さない。
# ---------------------------------------------------------------------------
def _ssh_app_url(path: str) -> str:
    if SSH_APP_URL.endswith("/invoke"):
        base = SSH_APP_URL[: -len("/invoke")]
    else:
        base = SSH_APP_URL.rstrip("/")
    return base + path


def _ssh_ws_url() -> str:
    http_url = _ssh_app_url("/ws")
    if http_url.startswith("https://"):
        return "wss://" + http_url[len("https://") :]
    if http_url.startswith("http://"):
        return "ws://" + http_url[len("http://") :]
    return http_url


def _ssh_headers_from_claims(claims: dict[str, Any]) -> tuple[JSONResponse | None, dict[str, str]]:
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": COMMON_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, COMMON_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers


def _ssh_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    return _ssh_headers_from_claims(_claims_from_request(request))


async def _proxy_ssh(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    *,
    timeout: float = 30,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "SSH サービスに接続できませんでした。"
                    "有効化するには `docker compose --profile ssh up -d` "
                    "または `COMPOSE_PROFILES=ssh` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "SSH サービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


def _open_ssh_upstream(url: str, headers: dict[str, str]):
    import websockets

    try:
        return websockets.connect(url, additional_headers=headers)
    except TypeError:
        return websockets.connect(url, extra_headers=list(headers.items()))


@app.get("/ssh/config")
async def ssh_config(request: Request) -> JSONResponse:
    err, headers = _ssh_headers(request)
    if err:
        return err
    return await _proxy_ssh("GET", _ssh_app_url("/config"), headers)


@app.get("/ssh/hosts")
async def ssh_list_hosts(request: Request) -> JSONResponse:
    err, headers = _ssh_headers(request)
    if err:
        return err
    return await _proxy_ssh("GET", _ssh_app_url("/hosts"), headers)


@app.post("/ssh/hosts")
async def ssh_create_host(request: Request) -> JSONResponse:
    err, headers = _ssh_headers(request)
    if err:
        return err
    if not _is_system_admin(_claims_from_request(request)):
        return JSONResponse(status_code=403, content={"error": "管理者のみ接続先を登録できます"})
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_ssh("POST", _ssh_app_url("/hosts"), headers, body)


@app.put("/ssh/hosts/{host_id}")
async def ssh_update_host(host_id: str, request: Request) -> JSONResponse:
    err, headers = _ssh_headers(request)
    if err:
        return err
    if not _is_system_admin(_claims_from_request(request)):
        return JSONResponse(status_code=403, content={"error": "管理者のみ接続先を更新できます"})
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_ssh(
        "PUT", _ssh_app_url(f"/hosts/{quote(host_id)}"), headers, body
    )


@app.delete("/ssh/hosts/{host_id}")
async def ssh_delete_host(host_id: str, request: Request) -> JSONResponse:
    err, headers = _ssh_headers(request)
    if err:
        return err
    if not _is_system_admin(_claims_from_request(request)):
        return JSONResponse(status_code=403, content={"error": "管理者のみ接続先を削除できます"})
    return await _proxy_ssh("DELETE", _ssh_app_url(f"/hosts/{quote(host_id)}"), headers)


@app.websocket("/ssh/ws")
async def ssh_ws(websocket: WebSocket) -> None:
    """ブラウザ ↔ ssh-app の PTY 中継。最初の JSON で JWT を受け取る。"""
    await websocket.accept()
    started = time.monotonic()
    claims: dict[str, Any] = {}
    host_meta = ""
    try:
        raw = await websocket.receive_text()
        try:
            first = json.loads(raw)
        except json.JSONDecodeError:
            await websocket.send_text(
                json.dumps({"type": "error", "message": "接続パラメータが不正です"}, ensure_ascii=False)
            )
            await websocket.close(code=4400)
            return
        if not isinstance(first, dict):
            await websocket.send_text(
                json.dumps({"type": "error", "message": "接続パラメータが不正です"}, ensure_ascii=False)
            )
            await websocket.close(code=4400)
            return
        token = str(first.pop("token", "") or "")
        try:
            claims = auth.verify_token(token)
        except Exception:  # noqa: BLE001
            await websocket.send_text(
                json.dumps({"type": "error", "message": "認証が必要です"}, ensure_ascii=False)
            )
            await websocket.close(code=4401)
            return
        err, headers = _ssh_headers_from_claims(claims)
        if err:
            await websocket.send_text(err.body.decode("utf-8") if err.body else '{"error":"unauthorized"}')
            await websocket.close(code=4401)
            return
        host_id = str(first.get("hostId") or first.get("host_id") or "")
        username = str(first.get("username") or "")
        host_meta = f"hostId={host_id} user={username}"
        audit.record(
            action="ssh.connect",
            usecase="ssh",
            exAppId="ssh",
            teamId=COMMON_TEAM_ID,
            input_text=host_meta,
            status=200,
            user_id=_user_id(claims),
            user_email=claims.get("email"),
            user_name=claims.get("name"),
            groups=claims.get("groups") or [],
        )
        ws_headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
        async with _open_ssh_upstream(_ssh_ws_url(), ws_headers) as upstream:
            await upstream.send(json.dumps(first, ensure_ascii=False))

            async def browser_to_upstream() -> None:
                while True:
                    message = await websocket.receive()
                    if message.get("type") == "websocket.disconnect":
                        await upstream.close()
                        return
                    if message.get("bytes") is not None:
                        await upstream.send(message["bytes"])
                    elif message.get("text") is not None:
                        await upstream.send(message["text"])

            async def upstream_to_browser() -> None:
                async for message in upstream:
                    if isinstance(message, bytes):
                        await websocket.send_bytes(message)
                    else:
                        await websocket.send_text(message)

            done, pending = await asyncio.wait(
                {
                    asyncio.create_task(browser_to_upstream()),
                    asyncio.create_task(upstream_to_browser()),
                },
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            for task in done:
                exc = task.exception()
                if exc and not isinstance(exc, (WebSocketDisconnect, Exception)):
                    raise exc
    except WebSocketDisconnect:
        pass
    except Exception as e:  # noqa: BLE001
        try:
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "error",
                        "message": (
                            "SSH サービスに接続できませんでした。"
                            "有効化するには `docker compose --profile ssh up -d` "
                            "または `COMPOSE_PROFILES=ssh` を設定してください。"
                        ),
                    },
                    ensure_ascii=False,
                )
            )
        except Exception:  # noqa: BLE001
            pass
        print(f"[ssh] websocket error: {e}")
        try:
            await websocket.close(code=1011)
        except Exception:  # noqa: BLE001
            pass
    finally:
        if claims:
            audit.record(
                action="ssh.disconnect",
                usecase="ssh",
                exAppId="ssh",
                teamId=COMMON_TEAM_ID,
                input_text=host_meta,
                status=200,
                latency_ms=int((time.monotonic() - started) * 1000),
                user_id=_user_id(claims),
                user_email=claims.get("email"),
                user_name=claims.get("name"),
                groups=claims.get("groups") or [],
            )


# ---------------------------------------------------------------------------
# Web ブラウザ専用ページ(/browser) 用プロキシ
#
# Compose profiles: ["browser"] 未起動時は接続失敗 → 専用ページが有効化案内を表示する。
# スコープは共通チーム(COMMON_TEAM_ID)固定。ページ URL は監査に残さない。
# ---------------------------------------------------------------------------
def _browser_app_url(path: str) -> str:
    if BROWSER_APP_URL.endswith("/invoke"):
        base = BROWSER_APP_URL[: -len("/invoke")]
    else:
        base = BROWSER_APP_URL.rstrip("/")
    return base + path


def _browser_ws_url(path: str = "/ws") -> str:
    http_url = _browser_app_url(path)
    if http_url.startswith("https://"):
        return "wss://" + http_url[len("https://") :]
    if http_url.startswith("http://"):
        return "ws://" + http_url[len("http://") :]
    return http_url


def _browser_headers_from_claims(claims: dict[str, Any]) -> tuple[JSONResponse | None, dict[str, str]]:
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": COMMON_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, COMMON_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers


def _browser_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    return _browser_headers_from_claims(_claims_from_request(request))


async def _proxy_browser(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    *,
    timeout: float = 60,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "ブラウザサービスに接続できませんでした。"
                    "有効化するには `docker compose --profile browser up -d` "
                    "または `COMPOSE_PROFILES=browser` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "ブラウザサービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


def _open_browser_upstream(url: str, headers: dict[str, str]):
    import websockets

    try:
        return websockets.connect(url, additional_headers=headers)
    except TypeError:
        return websockets.connect(url, extra_headers=list(headers.items()))


_BROWSER_ID = re.compile(r"^[A-Za-z0-9_-]{8,80}$")


def _browser_export_name(raw: str) -> tuple[str, str] | None:
    import mimetypes

    name = (raw or "").replace("\\", "/").split("/")[-1].strip()
    if not name or name in {".", ".."} or len(name) > 180 or "\x00" in name:
        return None
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return name, mime


@app.get("/browser/config")
async def browser_config(request: Request) -> JSONResponse:
    err, headers = _browser_headers(request)
    if err:
        return err
    proxied = await _proxy_browser("GET", _browser_app_url("/config"), headers)
    if proxied.status_code != 200:
        return proxied
    try:
        payload = json.loads(proxied.body)
    except (TypeError, ValueError):
        return proxied
    if isinstance(payload, dict):
        payload["delivery"] = artifact_delivery.resolve_delivery(ARTIFACT_DELIVERY_MODE, request)
        return JSONResponse(content=payload)
    return proxied


def _browser_open_body(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    url = raw.get("url")
    if not isinstance(url, str):
        return {}
    text = url.strip()
    if not text or len(text) > 2000 or any(ch.isspace() for ch in text):
        return {}
    if not (text.startswith("https://") or text.startswith("http://")):
        return {}
    return {"url": text}


@app.post("/browser/sessions")
async def browser_create_session(request: Request) -> JSONResponse:
    err, headers = _browser_headers(request)
    if err:
        return err
    try:
        incoming = await request.json()
    except Exception:
        incoming = None
    return await _proxy_browser(
        "POST",
        _browser_app_url("/sessions"),
        headers,
        _browser_open_body(incoming),
        timeout=60,
    )


@app.post("/browser/sessions/{session_id}/open")
async def browser_open_url(session_id: str, request: Request) -> JSONResponse:
    err, headers = _browser_headers(request)
    if err:
        return err
    if not _BROWSER_ID.match(session_id):
        return JSONResponse(status_code=404, content={"error": "ブラウザセッションが見つかりません"})
    try:
        incoming = await request.json()
    except Exception:
        incoming = None
    body = _browser_open_body(incoming)
    if not body:
        return JSONResponse(status_code=400, content={"error": "開けるアドレスではありません"})
    return await _proxy_browser(
        "POST",
        _browser_app_url(f"/sessions/{quote(session_id)}/open"),
        headers,
        body,
    )


@app.post("/browser/sessions/{session_id}/touch")
async def browser_touch_session(session_id: str, request: Request) -> JSONResponse:
    err, headers = _browser_headers(request)
    if err:
        return err
    return await _proxy_browser(
        "POST", _browser_app_url(f"/sessions/{quote(session_id)}/touch"), headers, {}
    )


@app.delete("/browser/sessions/{session_id}")
async def browser_delete_session(session_id: str, request: Request) -> JSONResponse:
    err, headers = _browser_headers(request)
    if err:
        return err
    await browser_relay.hub.close_session(headers["x-user-id"], session_id)
    return await _proxy_browser(
        "DELETE", _browser_app_url(f"/sessions/{quote(session_id)}"), headers
    )


_BROWSER_DOWN = (
    "ブラウザサービスに接続できませんでした。"
    "有効化するには `docker compose --profile browser up -d` "
    "または `COMPOSE_PROFILES=browser` を設定してください。"
)


def _browser_relay_audit(claims: dict[str, Any], session_id: str, started: float, action: str) -> None:
    audit.record(
        action=action,
        usecase="browser",
        exAppId="browser",
        teamId=COMMON_TEAM_ID,
        input_text=f"sessionId={session_id}",
        status=200,
        latency_ms=int((time.monotonic() - started) * 1000) if action.endswith("_end") else None,
        user_id=_user_id(claims),
        user_email=claims.get("email"),
        user_name=claims.get("name"),
        groups=claims.get("groups") or [],
    )


async def _open_browser_relay(
    request: Request, session_id: str, channel: str
) -> tuple[JSONResponse | None, browser_relay.BrowserRelay | None]:
    err, headers = _browser_headers(request)
    if err:
        return err, None
    if not _BROWSER_ID.fullmatch(session_id or ""):
        return JSONResponse(status_code=404, content={"error": "ブラウザセッションが見つかりません"}), None
    claims = _claims_from_request(request)
    started = time.monotonic()

    def on_open() -> None:
        _browser_relay_audit(claims, session_id, started, "browser.session_start")

    def on_close() -> None:
        _browser_relay_audit(claims, session_id, started, "browser.session_end")

    ws_headers = {key: value for key, value in headers.items() if key.lower() != "content-type"}
    url = _browser_ws_url("/audio" if channel == "audio" else "/ws")
    try:
        opened = await browser_relay.hub.open(
            headers["x-user-id"],
            session_id,
            channel,
            url,
            ws_headers,
            on_open=on_open if channel == "screen" else None,
            on_close=on_close if channel == "screen" else None,
        )
    except browser_relay.RelayUnavailable as exc:
        print(f"[browser] http relay error: {exc}")
        return (
            JSONResponse(
                status_code=503,
                content={"error": _BROWSER_DOWN, "enabled": False},
            ),
            None,
        )
    return None, opened


async def _browser_relay_pull(relay: browser_relay.BrowserRelay, gone: str) -> Response:
    payload = await relay.pull()
    if payload is None:
        return JSONResponse(status_code=410, content={"error": gone})
    if not payload:
        return Response(status_code=204)
    return Response(content=payload, media_type="application/octet-stream")


async def _browser_relay_push(
    request: Request, relay: browser_relay.BrowserRelay, gone: str
) -> Response:
    body = await request.body()
    if len(body) > browser_relay.MAX_BODY:
        return JSONResponse(status_code=413, content={"error": "送信が大きすぎます"})
    try:
        frames = browser_relay.decode_frames(body)
    except ValueError:
        return JSONResponse(status_code=400, content={"error": "接続パラメータが不正です"})
    try:
        await relay.send_frames(frames)
    except browser_relay.RelayClosed:
        return JSONResponse(status_code=410, content={"error": gone})
    return Response(status_code=204)


@app.get("/browser/sessions/{session_id}/stream")
async def browser_session_stream(session_id: str, request: Request) -> Response:
    """画面のバイト列を、Upgrade なしの HTTP で一つ返す。"""
    failed, relay = await _open_browser_relay(request, session_id, "screen")
    if failed is not None or relay is None:
        return failed or JSONResponse(status_code=503, content={"error": _BROWSER_DOWN})
    return await _browser_relay_pull(relay, "画面の転送が切れました")


@app.post("/browser/sessions/{session_id}/input")
async def browser_session_input(session_id: str, request: Request) -> Response:
    failed, relay = await _open_browser_relay(request, session_id, "screen")
    if failed is not None or relay is None:
        return failed or JSONResponse(status_code=503, content={"error": _BROWSER_DOWN})
    return await _browser_relay_push(request, relay, "画面の転送が切れました")


@app.get("/browser/sessions/{session_id}/audio/stream")
async def browser_audio_stream(session_id: str, request: Request) -> Response:
    failed, relay = await _open_browser_relay(request, session_id, "audio")
    if failed is not None or relay is None:
        return failed or JSONResponse(status_code=503, content={"error": _BROWSER_DOWN})
    return await _browser_relay_pull(relay, "音声の転送が切れました")


@app.post("/browser/sessions/{session_id}/audio/input")
async def browser_audio_input(session_id: str, request: Request) -> Response:
    failed, relay = await _open_browser_relay(request, session_id, "audio")
    if failed is not None or relay is None:
        return failed or JSONResponse(status_code=503, content={"error": _BROWSER_DOWN})
    return await _browser_relay_push(request, relay, "音声の転送が切れました")


@app.get("/browser/sessions/{session_id}/downloads")
async def browser_list_downloads(session_id: str, request: Request) -> JSONResponse:
    err, headers = _browser_headers(request)
    if err:
        return err
    if not _BROWSER_ID.fullmatch(session_id or ""):
        return JSONResponse(status_code=404, content={"error": "ブラウザセッションが見つかりません"})
    return await _proxy_browser(
        "GET", _browser_app_url(f"/sessions/{quote(session_id)}/downloads"), headers
    )


async def _proxy_browser_file(url: str, headers: dict[str, str]) -> Response:
    forward = {key: value for key, value in headers.items() if key.lower() != "content-type"}
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            res = await client.get(url, headers=forward)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={"error": f"ブラウザサービスに接続できませんでした。（詳細: {e}）"},
        )
    if res.status_code != 200:
        try:
            payload = res.json()
        except ValueError:
            payload = {"error": "ファイルを受け取れませんでした"}
        return JSONResponse(status_code=res.status_code, content=payload)
    disposition = res.headers.get("content-disposition") or "attachment"
    return Response(
        content=res.content,
        media_type="application/octet-stream",
        headers={"Content-Disposition": disposition},
    )


@app.get("/browser/sessions/{session_id}/downloads/{file_id}")
async def browser_take_download(session_id: str, file_id: str, request: Request) -> Response:
    err, headers = _browser_headers(request)
    if err:
        return err
    if not _BROWSER_ID.fullmatch(session_id or "") or not _BROWSER_ID.fullmatch(file_id or ""):
        return JSONResponse(status_code=404, content={"error": "ファイルが見つかりません"})
    return await _proxy_browser_file(
        _browser_app_url(f"/sessions/{quote(session_id)}/downloads/{quote(file_id)}"),
        headers,
    )


@app.put("/browser/export")
async def browser_export(request: Request, name: str = Query(default="")) -> JSONResponse:
    """Chromium が受け取ったファイルを、成果物の配信設定で渡す。

    文書台帳には書かない。open のときは保存せず、呼び出し側が手元へ保存する。
    carrier のときは SeaweedFS へ書き、案内ファイル用の object_key を返す。
    """
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    parsed = _browser_export_name(name)
    if not parsed:
        return JSONResponse(status_code=400, content={"error": "ファイル名が不正です"})
    filename, mime = parsed
    data = await request.body()
    if len(data) > _ARTIFACT_MAX_BYTES:
        return JSONResponse(status_code=413, content={"error": "ファイルが大きすぎます"})
    if not artifact_delivery.use_carrier(ARTIFACT_DELIVERY_MODE, request):
        return JSONResponse(content={"delivery": "open", "display_name": filename})
    object_key = None
    if objstore.is_configured():
        _presigned, object_key = objstore.put_and_presign(
            data, filename=filename, content_type=mime, user_id=user_id
        )
    if not object_key:
        return JSONResponse(
            content={
                "delivery": "open",
                "display_name": filename,
                "error": "保存領域へ書けなかったため、ファイル本体を保存してください。",
            }
        )
    try:
        audit.record(
            request,
            action="file.output",
            usecase="browser",
            output_text=f"{filename} -> objstore",
        )
    except Exception:  # noqa: BLE001
        pass
    return JSONResponse(
        content={
            "delivery": "carrier",
            "display_name": filename,
            "mime_type": mime,
            "file_url": "",
            "object_key": object_key,
        }
        )


@app.websocket("/browser/audio")
async def browser_audio(websocket: WebSocket) -> None:
    """再生の PCM とマイクの PCM を中継する。セッションの開始と終了は画面側で記録する。"""
    await websocket.accept()
    try:
        raw = await websocket.receive_text()
        try:
            first = json.loads(raw)
        except json.JSONDecodeError:
            await websocket.send_text(
                json.dumps({"type": "error", "message": "接続パラメータが不正です"}, ensure_ascii=False)
            )
            await websocket.close(code=4400)
            return
        if not isinstance(first, dict):
            await websocket.send_text(
                json.dumps({"type": "error", "message": "接続パラメータが不正です"}, ensure_ascii=False)
            )
            await websocket.close(code=4400)
            return
        token = str(first.pop("token", "") or "")
        try:
            claims = auth.verify_token(token)
        except Exception:  # noqa: BLE001
            await websocket.send_text(
                json.dumps({"type": "error", "message": "認証が必要です"}, ensure_ascii=False)
            )
            await websocket.close(code=4401)
            return
        err, headers = _browser_headers_from_claims(claims)
        if err:
            await websocket.send_text(err.body.decode("utf-8") if err.body else '{"error":"unauthorized"}')
            await websocket.close(code=4401)
            return
        ws_headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
        async with _open_browser_upstream(_browser_ws_url("/audio"), ws_headers) as upstream:
            await upstream.send(json.dumps(first, ensure_ascii=False))

            async def browser_to_upstream() -> None:
                while True:
                    message = await websocket.receive()
                    if message.get("type") == "websocket.disconnect":
                        await upstream.close()
                        return
                    if message.get("bytes") is not None:
                        await upstream.send(message["bytes"])
                    elif message.get("text") is not None:
                        await upstream.send(message["text"])

            async def upstream_to_browser() -> None:
                async for message in upstream:
                    if isinstance(message, bytes):
                        await websocket.send_bytes(message)
                    else:
                        await websocket.send_text(message)

            done, pending = await asyncio.wait(
                {
                    asyncio.create_task(browser_to_upstream()),
                    asyncio.create_task(upstream_to_browser()),
                },
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            for task in done:
                exc = task.exception()
                if exc and not isinstance(exc, Exception):
                    raise exc
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        try:
            await websocket.send_text(
                json.dumps({"type": "error", "message": "音声の転送が切れました"}, ensure_ascii=False)
            )
        except Exception:  # noqa: BLE001
            pass
        try:
            await websocket.close(code=1011)
        except Exception:  # noqa: BLE001
            pass


@app.websocket("/browser/ws")
async def browser_ws(websocket: WebSocket) -> None:
    """ブラウザ ↔ browser-app の画面中継。最初の JSON で JWT を受け取る。"""
    await websocket.accept()
    started = time.monotonic()
    claims: dict[str, Any] = {}
    session_meta = ""
    try:
        raw = await websocket.receive_text()
        try:
            first = json.loads(raw)
        except json.JSONDecodeError:
            await websocket.send_text(
                json.dumps({"type": "error", "message": "接続パラメータが不正です"}, ensure_ascii=False)
            )
            await websocket.close(code=4400)
            return
        if not isinstance(first, dict):
            await websocket.send_text(
                json.dumps({"type": "error", "message": "接続パラメータが不正です"}, ensure_ascii=False)
            )
            await websocket.close(code=4400)
            return
        token = str(first.pop("token", "") or "")
        try:
            claims = auth.verify_token(token)
        except Exception:  # noqa: BLE001
            await websocket.send_text(
                json.dumps({"type": "error", "message": "認証が必要です"}, ensure_ascii=False)
            )
            await websocket.close(code=4401)
            return
        err, headers = _browser_headers_from_claims(claims)
        if err:
            await websocket.send_text(err.body.decode("utf-8") if err.body else '{"error":"unauthorized"}')
            await websocket.close(code=4401)
            return
        session_id = str(first.get("sessionId") or first.get("session_id") or "")
        session_meta = f"sessionId={session_id}"
        audit.record(
            action="browser.session_start",
            usecase="browser",
            exAppId="browser",
            teamId=COMMON_TEAM_ID,
            input_text=session_meta,
            status=200,
            user_id=_user_id(claims),
            user_email=claims.get("email"),
            user_name=claims.get("name"),
            groups=claims.get("groups") or [],
        )
        ws_headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
        async with _open_browser_upstream(_browser_ws_url(), ws_headers) as upstream:
            await upstream.send(json.dumps(first, ensure_ascii=False))

            async def browser_to_upstream() -> None:
                while True:
                    message = await websocket.receive()
                    if message.get("type") == "websocket.disconnect":
                        await upstream.close()
                        return
                    if message.get("bytes") is not None:
                        await upstream.send(message["bytes"])
                    elif message.get("text") is not None:
                        await upstream.send(message["text"])

            async def upstream_to_browser() -> None:
                async for message in upstream:
                    if isinstance(message, bytes):
                        await websocket.send_bytes(message)
                    else:
                        await websocket.send_text(message)

            done, pending = await asyncio.wait(
                {
                    asyncio.create_task(browser_to_upstream()),
                    asyncio.create_task(upstream_to_browser()),
                },
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            for task in done:
                exc = task.exception()
                if exc and not isinstance(exc, (WebSocketDisconnect, Exception)):
                    raise exc
    except WebSocketDisconnect:
        pass
    except Exception as e:  # noqa: BLE001
        try:
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "error",
                        "message": (
                            "ブラウザサービスに接続できませんでした。"
                            "有効化するには `docker compose --profile browser up -d` "
                            "または `COMPOSE_PROFILES=browser` を設定してください。"
                        ),
                    },
                    ensure_ascii=False,
                )
            )
        except Exception:  # noqa: BLE001
            pass
        print(f"[browser] websocket error: {e}")
        try:
            await websocket.close(code=1011)
        except Exception:  # noqa: BLE001
            pass
    finally:
        if claims:
            audit.record(
                action="browser.session_end",
                usecase="browser",
                exAppId="browser",
                teamId=COMMON_TEAM_ID,
                input_text=session_meta,
                status=200,
                latency_ms=int((time.monotonic() - started) * 1000),
                user_id=_user_id(claims),
                user_email=claims.get("email"),
                user_name=claims.get("name"),
                groups=claims.get("groups") or [],
            )


# ---------------------------------------------------------------------------
# 情報化企画書ナビ専用ページ(/procuretech-navigator) 用プロキシ
#
# Compose profiles: ["procuretech-navigator"] 未起動時は接続失敗 → 専用ページが有効化案内を表示する。
# スコープは共通チーム(COMMON_TEAM_ID)固定。
# ---------------------------------------------------------------------------
def _procuretech_app_url(path: str) -> str:
    if PROCURETECH_APP_URL.endswith("/invoke"):
        base = PROCURETECH_APP_URL[: -len("/invoke")]
    else:
        base = PROCURETECH_APP_URL.rstrip("/")
    return base + path


def _procuretech_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": COMMON_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, COMMON_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers


async def _proxy_procuretech(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    *,
    timeout: float = 240,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "情報化企画書ナビに接続できませんでした。"
                    "有効化するには `docker compose --profile procuretech-navigator up -d` "
                    "または `COMPOSE_PROFILES=procuretech-navigator` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "情報化企画書ナビから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


async def _proxy_procuretech_bytes(
    method: str,
    url: str,
    headers: dict[str, str],
    *,
    timeout: float = 60,
) -> Response:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(method, url, headers=headers)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "情報化企画書ナビに接続できませんでした。"
                    "有効化するには `docker compose --profile procuretech-navigator up -d` "
                    "または `COMPOSE_PROFILES=procuretech-navigator` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    ctype = (res.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype.startswith("application/vnd.openxmlformats") or ctype in (
        "application/octet-stream",
        "application/zip",
    ):
        disposition = res.headers.get("content-disposition") or "attachment"
        return Response(
            content=res.content,
            media_type=ctype
            or "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": disposition},
            status_code=res.status_code,
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "情報化企画書ナビから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


def _procuretech_stream(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    *,
    timeout: float = 600,
) -> StreamingResponse:
    """ExApp の NDJSON ストリーム応答をそのまま中継する（チャットの逐次表示用）。"""

    def _line(obj: dict[str, Any]) -> str:
        return json.dumps(obj, ensure_ascii=False) + "\n"

    async def _gen():
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    method, url, headers=headers, json=json_body
                ) as res:
                    if res.status_code != 200:
                        raw = (await res.aread()).decode("utf-8", "replace")
                        try:
                            data = json.loads(raw)
                            msg = (
                                data.get("error")
                                if isinstance(data, dict)
                                else None
                            )
                        except (json.JSONDecodeError, TypeError):
                            msg = None
                        yield _line(
                            {"event": "error", "error": msg or "情報化企画書ナビでエラーが発生しました"}
                        )
                        return
                    async for line in res.aiter_lines():
                        if line.strip():
                            yield line + "\n"
        except httpx.HTTPError as e:
            yield _line(
                {
                    "event": "error",
                    "error": (
                        "情報化企画書ナビに接続できませんでした。"
                        "有効化するには `docker compose --profile procuretech-navigator up -d` "
                        "または `COMPOSE_PROFILES=procuretech-navigator` を設定してください。"
                        f"（詳細: {e}）"
                    ),
                }
            )

    return StreamingResponse(_gen(), media_type="application/x-ndjson")


@app.get("/procuretech-navigator/config")
@app.get("/procuretech/config")
async def procuretech_config(request: Request) -> JSONResponse:
    err, headers = _procuretech_headers(request)
    if err:
        return err
    return await _proxy_procuretech("GET", _procuretech_app_url("/config"), headers)


@app.get("/procuretech-navigator/templates/{key}")
@app.get("/procuretech/templates/{key}")
async def procuretech_template(key: str, request: Request) -> Response:
    err, headers = _procuretech_headers(request)
    if err:
        return err
    return await _proxy_procuretech_bytes(
        "GET", _procuretech_app_url(f"/templates/{key}"), headers
    )


@app.get("/procuretech-navigator/sessions")
@app.get("/procuretech/sessions")
async def procuretech_list_sessions(request: Request) -> JSONResponse:
    err, headers = _procuretech_headers(request)
    if err:
        return err
    return await _proxy_procuretech("GET", _procuretech_app_url("/sessions"), headers)


@app.post("/procuretech-navigator/sessions")
@app.post("/procuretech/sessions")
async def procuretech_create_session(request: Request) -> JSONResponse:
    err, headers = _procuretech_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech(
        "POST", _procuretech_app_url("/sessions"), headers, body
    )


@app.get("/procuretech-navigator/sessions/{session_id}")
@app.get("/procuretech/sessions/{session_id}")
async def procuretech_get_session(session_id: str, request: Request) -> JSONResponse:
    err, headers = _procuretech_headers(request)
    if err:
        return err
    return await _proxy_procuretech(
        "GET", _procuretech_app_url(f"/sessions/{session_id}"), headers
    )


@app.delete("/procuretech-navigator/sessions/{session_id}")
@app.delete("/procuretech/sessions/{session_id}")
async def procuretech_delete_session(session_id: str, request: Request) -> JSONResponse:
    err, headers = _procuretech_headers(request)
    if err:
        return err
    return await _proxy_procuretech(
        "DELETE", _procuretech_app_url(f"/sessions/{session_id}"), headers
    )


@app.post("/procuretech-navigator/sessions/{session_id}/chat")
@app.post("/procuretech/sessions/{session_id}/chat")
async def procuretech_chat(session_id: str, request: Request) -> Response:
    err, headers = _procuretech_headers(request)
    if err:
        return err
    body = await request.json()
    return _procuretech_stream(
        "POST", _procuretech_app_url(f"/sessions/{session_id}/chat"), headers, body
    )


@app.post("/procuretech-navigator/sessions/{session_id}/finalize")
@app.post("/procuretech/sessions/{session_id}/finalize")
async def procuretech_finalize(session_id: str, request: Request) -> JSONResponse:
    err, headers = _procuretech_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech(
        "POST", _procuretech_app_url(f"/sessions/{session_id}/finalize"), headers, body
    )


@app.post("/procuretech-navigator/sessions/{session_id}/sections/{section_key}/clear")
@app.post("/procuretech/sessions/{session_id}/sections/{section_key}/clear")
async def procuretech_clear_section(
    session_id: str, section_key: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_headers(request)
    if err:
        return err
    return await _proxy_procuretech(
        "POST",
        _procuretech_app_url(f"/sessions/{session_id}/sections/{section_key}/clear"),
        headers,
    )


@app.get("/procuretech-navigator/sessions/{session_id}/download")
@app.get("/procuretech/sessions/{session_id}/download")
async def procuretech_download(session_id: str, request: Request) -> Response:
    """更新済み xlsx を base64 応答から復号し、添付ファイルとして返す。"""
    err, headers = _procuretech_headers(request)
    if err:
        return err
    res = await _proxy_procuretech(
        "GET", _procuretech_app_url(f"/sessions/{session_id}/download"), headers
    )
    if res.status_code != 200:
        return res
    try:
        data = json.loads(res.body)
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=502, content={"error": "不正な応答です"})
    filename = data.get("filename") or "systemplan.xlsx"
    mime = data.get("mime_type") or (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    try:
        raw = base64.b64decode(data.get("content") or "")
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=502, content={"error": "ファイルの復号に失敗しました"})

    # 設定で有効かつ objstore 構成済みなら SeaweedFS(S3) 経由の署名付き URL を返す。
    if PROCURETECH_DOWNLOAD_VIA_S3 and objstore.is_configured():
        claims = _claims_from_request(request)
        uid = _user_id(claims)
        presigned, _key = objstore.put_and_presign(
            raw, filename=filename, content_type=mime, user_id=uid
        )
        if presigned:
            return JSONResponse(content={"mode": "s3", "url": presigned, "filename": filename})
        # アップロード失敗時は直接ダウンロードにフォールバック

    ascii_name = "".join(c if c.isascii() and c not in '"\\' else "_" for c in filename)
    disposition = (
        f'attachment; filename="{ascii_name}"; ' f"filename*=UTF-8''{quote(filename)}"
    )
    return Response(
        content=raw,
        media_type=mime,
        headers={"Content-Disposition": disposition},
    )


# ---------------------------------------------------------------------------
# 情報化企画書エディタ専用ページ(/procuretech-editor) 用プロキシ
#
# Compose profiles: ["procuretech-editor"] 未起動時は接続失敗 → 専用ページが案内を表示する。
# スコープは共通チーム(COMMON_TEAM_ID)固定。
# ---------------------------------------------------------------------------
def _procuretech_editor_app_url(path: str) -> str:
    if PROCURETECH_EDITOR_APP_URL.endswith("/invoke"):
        base = PROCURETECH_EDITOR_APP_URL[: -len("/invoke")]
    else:
        base = PROCURETECH_EDITOR_APP_URL.rstrip("/")
    return base + path


def _procuretech_editor_headers(
    request: Request,
) -> tuple[JSONResponse | None, dict[str, str]]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": COMMON_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, COMMON_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers


async def _proxy_procuretech_editor(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    *,
    params: dict[str, Any] | None = None,
    timeout: float = 240,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(
                method, url, headers=headers, json=json_body, params=params
            )
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "情報化企画書エディタに接続できませんでした。"
                    "有効化するには `docker compose --profile procuretech-editor up -d` "
                    "または `COMPOSE_PROFILES=procuretech-editor` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "情報化企画書エディタから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


async def _proxy_procuretech_editor_bytes(
    method: str,
    url: str,
    headers: dict[str, str],
    *,
    params: dict[str, Any] | None = None,
    timeout: float = 240,
) -> Response:
    """待ち画像などバイナリ応答をそのまま返す。JSON エラーは JSON のまま返す。"""
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(method, url, headers=headers, params=params)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "情報化企画書エディタに接続できませんでした。"
                    "有効化するには `docker compose --profile procuretech-editor up -d` "
                    "または `COMPOSE_PROFILES=procuretech-editor` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    ctype = (res.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype.startswith("image/"):
        return Response(content=res.content, media_type=ctype, status_code=res.status_code)
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "情報化企画書エディタから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.get("/procuretech-editor/config")
async def procuretech_editor_config(request: Request) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    return await _proxy_procuretech_editor(
        "GET", _procuretech_editor_app_url("/config"), headers
    )


@app.get("/procuretech-editor/projects")
async def procuretech_editor_list_projects(request: Request) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    return await _proxy_procuretech_editor(
        "GET", _procuretech_editor_app_url("/projects"), headers
    )


@app.post("/procuretech-editor/projects")
async def procuretech_editor_create_project(request: Request) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_editor(
        "POST", _procuretech_editor_app_url("/projects"), headers, body
    )


@app.patch("/procuretech-editor/projects/{project_id}")
async def procuretech_editor_rename_project(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_editor(
        "PATCH", _procuretech_editor_app_url(f"/projects/{project_id}"), headers, body
    )


@app.get("/procuretech-editor/projects/{project_id}")
async def procuretech_editor_get_project(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    return await _proxy_procuretech_editor(
        "GET", _procuretech_editor_app_url(f"/projects/{project_id}"), headers
    )


@app.delete("/procuretech-editor/projects/{project_id}")
async def procuretech_editor_delete_project(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    return await _proxy_procuretech_editor(
        "DELETE", _procuretech_editor_app_url(f"/projects/{project_id}"), headers
    )


@app.get("/procuretech-editor/projects/{project_id}/files")
async def procuretech_editor_list_files(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    return await _proxy_procuretech_editor(
        "GET", _procuretech_editor_app_url(f"/projects/{project_id}/files"), headers
    )


@app.get("/procuretech-editor/projects/{project_id}/files/content")
async def procuretech_editor_file_content(
    project_id: str, path: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    return await _proxy_procuretech_editor(
        "GET",
        _procuretech_editor_app_url(f"/projects/{project_id}/files/content"),
        headers,
        params={"path": path},
    )


@app.post("/procuretech-editor/projects/{project_id}/files/save")
async def procuretech_editor_save_file(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_editor(
        "POST",
        _procuretech_editor_app_url(f"/projects/{project_id}/files/save"),
        headers,
        body,
    )


@app.post("/procuretech-editor/projects/{project_id}/files/upload")
async def procuretech_editor_upload_file(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_editor(
        "POST",
        _procuretech_editor_app_url(f"/projects/{project_id}/files/upload"),
        headers,
        body,
    )


@app.post("/procuretech-editor/projects/{project_id}/dir")
async def procuretech_editor_create_dir(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_editor(
        "POST",
        _procuretech_editor_app_url(f"/projects/{project_id}/dir"),
        headers,
        body,
    )


@app.post("/procuretech-editor/projects/{project_id}/files/rename")
async def procuretech_editor_rename_file(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_editor(
        "POST",
        _procuretech_editor_app_url(f"/projects/{project_id}/files/rename"),
        headers,
        body,
    )


@app.post("/procuretech-editor/projects/{project_id}/files/duplicate")
async def procuretech_editor_duplicate_file(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_editor(
        "POST",
        _procuretech_editor_app_url(f"/projects/{project_id}/files/duplicate"),
        headers,
        body,
    )


@app.post("/procuretech-editor/projects/{project_id}/files/delete")
async def procuretech_editor_delete_file(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_editor(
        "POST",
        _procuretech_editor_app_url(f"/projects/{project_id}/files/delete"),
        headers,
        body,
    )


@app.post("/procuretech-editor/projects/{project_id}/generate")
async def procuretech_editor_generate(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_editor(
        "POST",
        _procuretech_editor_app_url(f"/projects/{project_id}/generate"),
        headers,
        body,
    )


@app.get("/procuretech-editor/projects/{project_id}/generations/{request_id}")
async def procuretech_editor_generation_status(
    project_id: str, request_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    return await _proxy_procuretech_editor(
        "GET",
        _procuretech_editor_app_url(
            f"/projects/{project_id}/generations/{request_id}"
        ),
        headers,
    )


@app.get("/procuretech-editor/projects/{project_id}/generations/{request_id}/waiting")
async def procuretech_editor_generation_waiting(
    project_id: str, request_id: str, request: Request
) -> Response:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    return await _proxy_procuretech_editor_bytes(
        "GET",
        _procuretech_editor_app_url(
            f"/projects/{project_id}/generations/{request_id}/waiting"
        ),
        headers,
    )


@app.get("/procuretech-editor/projects/{project_id}/waiting-picture")
async def procuretech_editor_project_waiting_picture(
    project_id: str, request: Request, theme: str | None = None
) -> Response:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    params = {"theme": theme} if theme else None
    return await _proxy_procuretech_editor_bytes(
        "GET",
        _procuretech_editor_app_url(f"/projects/{project_id}/waiting-picture"),
        headers,
        params=params,
    )


@app.get("/procuretech-editor/themes/{theme_id}/waiting-picture")
async def procuretech_editor_theme_waiting_picture(
    theme_id: str, request: Request
) -> Response:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    return await _proxy_procuretech_editor_bytes(
        "GET",
        _procuretech_editor_app_url(f"/themes/{theme_id}/waiting-picture"),
        headers,
    )


@app.get("/procuretech-editor/themes/{theme_id}/inputs/{input_key}/template")
async def procuretech_editor_input_template(
    theme_id: str, input_key: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    return await _proxy_procuretech_editor(
        "GET",
        _procuretech_editor_app_url(f"/themes/{theme_id}/inputs/{input_key}/template"),
        headers,
    )


@app.get("/procuretech-editor/projects/{project_id}/composition")
async def procuretech_editor_get_composition(
    project_id: str, request: Request, theme: str | None = None
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    params = {"theme": theme} if theme else None
    return await _proxy_procuretech_editor(
        "GET",
        _procuretech_editor_app_url(f"/projects/{project_id}/composition"),
        headers,
        params=params,
    )


@app.put("/procuretech-editor/projects/{project_id}/composition")
async def procuretech_editor_put_composition(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_editor(
        "PUT",
        _procuretech_editor_app_url(f"/projects/{project_id}/composition"),
        headers,
        body,
    )


_EDITOR_EXPORT_MEDIA = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "html": "text/html; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
}


def _editor_export_media(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return _EDITOR_EXPORT_MEDIA.get(ext, "application/octet-stream")


def _apply_editor_delivery(
    payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    """成功した書き出し結果に、このリクエストの配信方式を載せる。"""
    if str(payload.get("status") or "") != "success":
        return payload
    # 個別ファイルは公開 URL を出さない。開く側が同じオリジンで中身を読む。
    if str(payload.get("pack") or "") == "files":
        payload["download_url"] = ""
        payload.pop("object_key", None)
        return payload
    key = str(payload.get("object_key") or "").strip()
    if (
        artifact_delivery.use_carrier(ARTIFACT_DELIVERY_MODE, request)
        and key
        and objstore.is_managed_key(key)
    ):
        payload["download_url"] = ""
        payload["delivery"] = "carrier"
    else:
        payload["delivery"] = "open"
    return payload


@app.get("/procuretech-editor/exports/content")
async def procuretech_editor_export_content(
    request: Request, objectKey: str = Query(default="")
) -> Response:
    """書き出した個別ファイルを、ログイン中の所有者へ内部ストレージから渡す。

    公開の署名 URL は使わない。オフィスで開く、HTML を別タブで開く、
    テキストを保存する、のいずれもこの応答のバイト列を使う。
    """
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    key = (objectKey or "").strip()
    if not objstore.is_managed_key(key):
        return JSONResponse(status_code=404, content={"error": "ファイルが見つかりません"})
    if not objstore.owns_key(key, user_id) and not _is_system_admin(claims):
        return JSONResponse(status_code=404, content={"error": "ファイルが見つかりません"})
    data = objstore.get_bytes(key)
    if data is None:
        return JSONResponse(status_code=404, content={"error": "ファイルが見つかりません"})
    filename = objstore.filename_from_key(key)
    ascii_name = "".join(c if c.isascii() and c not in '"\\' else "_" for c in filename)
    disposition = (
        f'attachment; filename="{ascii_name}"; ' f"filename*=UTF-8''{quote(filename)}"
    )
    return Response(
        content=data,
        media_type=_editor_export_media(filename),
        headers={
            "Content-Disposition": disposition,
            "Cache-Control": "no-store",
        },
    )


@app.post("/procuretech-editor/projects/{project_id}/compose")
async def procuretech_editor_compose(
    project_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    proxied = await _proxy_procuretech_editor(
        "POST",
        _procuretech_editor_app_url(f"/projects/{project_id}/compose"),
        headers,
        body,
    )
    if proxied.status_code != 200:
        return proxied
    try:
        payload = json.loads(proxied.body)
    except ValueError:
        return proxied
    if not isinstance(payload, dict):
        return proxied
    return JSONResponse(
        status_code=200, content=_apply_editor_delivery(payload, request)
    )


@app.get("/procuretech-editor/projects/{project_id}/composes/{request_id}")
async def procuretech_editor_compose_status(
    project_id: str, request_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    proxied = await _proxy_procuretech_editor(
        "GET",
        _procuretech_editor_app_url(f"/projects/{project_id}/composes/{request_id}"),
        headers,
    )
    if proxied.status_code != 200:
        return proxied
    try:
        payload = json.loads(proxied.body)
    except ValueError:
        return proxied
    if not isinstance(payload, dict):
        return proxied
    return JSONResponse(
        status_code=200, content=_apply_editor_delivery(payload, request)
    )


@app.post("/procuretech-editor/projects/{project_id}/composes/{request_id}/mermaid")
async def procuretech_editor_compose_mermaid(
    project_id: str, request_id: str, request: Request
) -> JSONResponse:
    """書き出し中の Mermaid→PNG を editor-app へ渡す。"""
    err, headers = _procuretech_editor_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_editor(
        "POST",
        _procuretech_editor_app_url(
            f"/projects/{project_id}/composes/{request_id}/mermaid"
        ),
        headers,
        body,
    )


# ---------------------------------------------------------------------------
# ノートブック専用ページ(/notebook) 用プロキシ
#
# 未起動時は接続失敗 → 専用ページが案内を表示する。
# スコープは共通チーム(COMMON_TEAM_ID)固定。
# 旧 /procuretech-hearing/* はエイリアス。
# ---------------------------------------------------------------------------
def _procuretech_hearing_app_url(path: str) -> str:
    if PROCURETECH_HEARING_APP_URL.endswith("/invoke"):
        base = PROCURETECH_HEARING_APP_URL[: -len("/invoke")]
    else:
        base = PROCURETECH_HEARING_APP_URL.rstrip("/")
    return base + path


def _procuretech_hearing_headers(
    request: Request,
) -> tuple[JSONResponse | None, dict[str, str]]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": COMMON_TEAM_ID,
        "x-tenant-id": _active_tenant_id(user_id, claims),
        **intauth.signed_headers(user_id, groups_str, COMMON_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers


async def _proxy_procuretech_hearing(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    *,
    timeout: float = 240,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "ノートブックに接続できませんでした。"
                    "`docker compose up -d` で起動してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "ノートブックから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


async def _proxy_procuretech_hearing_bytes(
    method: str,
    url: str,
    headers: dict[str, str],
    *,
    timeout: float = 240,
) -> Response:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(method, url, headers=headers)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "ノートブックに接続できませんでした。"
                    "`docker compose up -d` で起動してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    ctype = (res.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype.startswith("application/vnd.openxmlformats") or ctype in (
        "application/octet-stream",
        "application/zip",
    ):
        disposition = res.headers.get("content-disposition") or (
            'attachment; filename="hearing-sheet.xlsx"'
        )
        return Response(
            content=res.content,
            media_type=ctype
            or "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": disposition},
            status_code=res.status_code,
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "ノートブックから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.get("/notebook/config")
@app.get("/procuretech-hearing/config")
async def procuretech_hearing_config(request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "GET", _procuretech_hearing_app_url("/config"), headers
    )


@app.get("/notebook/template")
@app.get("/procuretech-hearing/template")
async def procuretech_hearing_template(request: Request) -> Response:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing_bytes(
        "GET", _procuretech_hearing_app_url("/template"), headers
    )


@app.get("/notebook/sessions")
@app.get("/procuretech-hearing/sessions")
async def procuretech_hearing_list_sessions(request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "GET", _procuretech_hearing_app_url("/sessions"), headers
    )


@app.post("/notebook/sessions")
@app.post("/procuretech-hearing/sessions")
async def procuretech_hearing_create_session(request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_procuretech_hearing(
        "POST", _procuretech_hearing_app_url("/sessions"), headers, body
    )


@app.get("/notebook/sessions/{session_id}")
@app.get("/procuretech-hearing/sessions/{session_id}")
async def procuretech_hearing_get_session(
    session_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "GET", _procuretech_hearing_app_url(f"/sessions/{session_id}"), headers
    )


@app.put("/notebook/sessions/{session_id}")
@app.put("/procuretech-hearing/sessions/{session_id}")
async def procuretech_hearing_put_session(
    session_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_hearing(
        "PUT", _procuretech_hearing_app_url(f"/sessions/{session_id}"), headers, body
    )


@app.post("/notebook/sessions/{session_id}/schedule")
@app.post("/procuretech-hearing/sessions/{session_id}/schedule")
async def notebook_create_schedule(session_id: str, request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "POST",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/schedule"),
        headers,
        {},
    )


@app.post("/notebook/sessions/{session_id}/schedule/dismiss")
@app.post("/procuretech-hearing/sessions/{session_id}/schedule/dismiss")
async def notebook_dismiss_schedule(session_id: str, request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "POST",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/schedule/dismiss"),
        headers,
        {},
    )


@app.delete("/notebook/sessions/{session_id}")
@app.delete("/procuretech-hearing/sessions/{session_id}")
async def procuretech_hearing_delete_session(
    session_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "DELETE", _procuretech_hearing_app_url(f"/sessions/{session_id}"), headers
    )


@app.post("/notebook/sessions/{session_id}/messages/{message_id}/clip")
@app.post("/procuretech-hearing/sessions/{session_id}/messages/{message_id}/clip")
async def notebook_clip_message(
    session_id: str, message_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "POST",
        _procuretech_hearing_app_url(
            f"/sessions/{session_id}/messages/{message_id}/clip"
        ),
        headers,
        {},
    )


@app.post("/notebook/sessions/{session_id}/items")
@app.post("/procuretech-hearing/sessions/{session_id}/items")
async def procuretech_hearing_add_item(
    session_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_procuretech_hearing(
        "POST",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/items"),
        headers,
        body,
    )


@app.patch("/notebook/sessions/{session_id}/items/{item_id}")
@app.patch("/procuretech-hearing/sessions/{session_id}/items/{item_id}")
async def procuretech_hearing_patch_item(
    session_id: str, item_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_hearing(
        "PATCH",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/items/{item_id}"),
        headers,
        body,
    )


@app.delete("/notebook/sessions/{session_id}/items/{item_id}")
@app.delete("/procuretech-hearing/sessions/{session_id}/items/{item_id}")
async def procuretech_hearing_delete_item(
    session_id: str, item_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "DELETE",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/items/{item_id}"),
        headers,
    )


@app.post("/notebook/sessions/{session_id}/files")
@app.post("/procuretech-hearing/sessions/{session_id}/files")
async def procuretech_hearing_add_file(
    session_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_procuretech_hearing(
        "POST",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/files"),
        headers,
        body,
        timeout=300,
    )


@app.get("/notebook/sessions/{session_id}/files/{file_id}/content")
@app.get("/procuretech-hearing/sessions/{session_id}/files/{file_id}/content")
async def notebook_file_content(
    session_id: str, file_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "GET",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/files/{file_id}/content"),
        headers,
    )


@app.get("/notebook/sessions/{session_id}/files/{file_id}/preview")
@app.get("/procuretech-hearing/sessions/{session_id}/files/{file_id}/preview")
async def notebook_file_preview(
    session_id: str, file_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "GET",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/files/{file_id}/preview"),
        headers,
    )


@app.delete("/notebook/sessions/{session_id}/files/{file_id}")
@app.delete("/procuretech-hearing/sessions/{session_id}/files/{file_id}")
async def procuretech_hearing_delete_file(
    session_id: str, file_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "DELETE",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/files/{file_id}"),
        headers,
    )


@app.post("/notebook/sessions/{session_id}/items/{item_id}/generate")
@app.post("/procuretech-hearing/sessions/{session_id}/items/{item_id}/generate")
async def procuretech_hearing_generate_item(
    session_id: str, item_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "POST",
        _procuretech_hearing_app_url(
            f"/sessions/{session_id}/items/{item_id}/generate"
        ),
        headers,
        {},
        timeout=240,
    )


@app.get("/notebook/sessions/{session_id}/download")
@app.get("/procuretech-hearing/sessions/{session_id}/download")
async def procuretech_hearing_download(
    session_id: str, request: Request
) -> Response:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing_bytes(
        "GET",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/download"),
        headers,
    )


@app.post("/notebook/sessions/{session_id}/open-editor")
async def notebook_open_editor(session_id: str, request: Request) -> JSONResponse:
    """採用済みの項目を、Markdown エディタのプロジェクト編集画面へ渡す。"""
    from .notebook_handoff import HandoffError, open_in_editor, place_manuscript

    err, notebook_headers = _procuretech_hearing_headers(request)
    if err:
        return err
    editor_err, editor_headers = _procuretech_editor_headers(request)
    if editor_err:
        return editor_err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        body = {}
    try:
        async with httpx.AsyncClient(timeout=240) as client:
            session_res = await client.get(
                _procuretech_hearing_app_url(f"/sessions/{session_id}"),
                headers=notebook_headers,
            )
            manuscript = ""
            manuscript_form = ""
            note_title = ""
            if session_res.status_code == 200:
                try:
                    payload = session_res.json()
                except Exception:  # noqa: BLE001
                    payload = {}
                raw = payload.get("manuscript") if isinstance(payload, dict) else None
                if isinstance(raw, dict):
                    manuscript = str(raw.get("markdown") or "")
                    manuscript_form = str(raw.get("form") or "")
                else:
                    manuscript_form = ""
                note_title = str(payload.get("title") or "") if isinstance(payload, dict) else ""
            handoff = {
                "editor_base": _procuretech_editor_app_url(""),
                "editor_headers": editor_headers,
                "mode": str(body.get("mode") or ""),
                "name": str(body.get("name") or ""),
                "project_id": str(body.get("project_id") or ""),
            }
            if manuscript.strip():
                opened = await place_manuscript(
                    client,
                    manuscript=manuscript,
                    form=manuscript_form,
                    title=note_title or str(body.get("name") or ""),
                    **handoff,
                )
            else:
                opened = await open_in_editor(
                    client,
                    download_url=_procuretech_hearing_app_url(
                        f"/sessions/{session_id}/download"
                    ),
                    notebook_headers=notebook_headers,
                    **handoff,
                )
    except HandoffError as e:
        content: dict[str, Any] = {"error": e.message}
        if e.project_id:
            content["project_id"] = e.project_id
        return JSONResponse(status_code=e.status, content=content)
    return JSONResponse(content=opened)


async def _snapshot_knowledge_doc(
    claims: dict[str, Any], scope: str, doc_id: str
) -> tuple[JSONResponse | None, dict[str, Any]]:
    toc_res = await _knowledge_get(f"/knowledge/docs/{doc_id}/toc", claims, scope)
    if toc_res.status_code != 200:
        return toc_res, {}
    toc = toc_res.body
    try:
        payload = json.loads(toc)
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=502, content={"error": "目次の取得に失敗しました"}), {}
    toc_nodes = payload.get("nodes") or []
    node_ids = [str(n.get("node_id") or "") for n in toc_nodes if n.get("node_id")]
    source = str(payload.get("source") or "")
    if not node_ids:
        return (
            JSONResponse(status_code=400, content={"error": "構造化されていない資料です"}),
            {},
        )
    nodes_res = await _knowledge_post(
        f"/knowledge/docs/{doc_id}/nodes",
        claims,
        scope,
        {"scope": scope, "node_ids": node_ids},
    )
    if nodes_res.status_code != 200:
        return nodes_res, {}
    try:
        node_payload = json.loads(nodes_res.body)
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=502, content={"error": "本文の取得に失敗しました"}), {}
    raw_nodes = node_payload.get("nodes") or []
    nodes = [
        {
            "title": n.get("title") or "",
            "text": n.get("text") or "",
            "summary": n.get("summary") or "",
            "page_start": n.get("page_start"),
            "page_end": n.get("page_end"),
            "source": source,
        }
        for n in raw_nodes
        if isinstance(n, dict)
    ]
    outline = [str(n.get("title") or "") for n in nodes if n.get("title")]
    briefing = {
        "summary": next((str(n.get("summary") or "") for n in nodes if n.get("summary")), source),
        "terms": [],
        "outline": outline[:40],
    }
    return None, {
        "scope": scope,
        "doc_id": doc_id,
        "source": source or doc_id,
        "title": source or doc_id,
        "nodes": nodes,
        "briefing": briefing,
    }


@app.post("/notebook/sessions/{session_id}/knowledge-refs")
@app.post("/procuretech-hearing/sessions/{session_id}/knowledge-refs")
async def procuretech_hearing_add_knowledge_ref(
    session_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    body = await request.json()
    scope = str(body.get("scope") or "").strip()
    doc_id = str(body.get("doc_id") or "").strip()
    claims = _claims_from_request(request)
    authz = _knowledge_authz(claims, scope)
    if authz:
        return authz
    snap_err, snap = await _snapshot_knowledge_doc(claims, scope, doc_id)
    if snap_err:
        return snap_err
    return await _proxy_procuretech_hearing(
        "POST",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/knowledge-refs"),
        headers,
        snap,
        timeout=120,
    )


@app.delete("/notebook/sessions/{session_id}/knowledge-refs/{ref_id}")
@app.delete("/procuretech-hearing/sessions/{session_id}/knowledge-refs/{ref_id}")
async def procuretech_hearing_delete_knowledge_ref(
    session_id: str, ref_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "DELETE",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/knowledge-refs/{ref_id}"),
        headers,
    )


@app.get("/notebook/skills")
@app.get("/procuretech-hearing/skills")
async def notebook_list_skills(request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "GET", _procuretech_hearing_app_url("/skills"), headers
    )


@app.post("/notebook/skills")
@app.post("/procuretech-hearing/skills")
async def notebook_create_skill(request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_procuretech_hearing(
        "POST", _procuretech_hearing_app_url("/skills"), headers, body
    )


@app.put("/notebook/skills/{skill_id}")
@app.put("/procuretech-hearing/skills/{skill_id}")
async def notebook_put_skill(skill_id: str, request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_procuretech_hearing(
        "PUT",
        _procuretech_hearing_app_url(f"/skills/{skill_id}"),
        headers,
        body,
    )


@app.delete("/notebook/skills/{skill_id}")
@app.delete("/procuretech-hearing/skills/{skill_id}")
async def notebook_delete_skill(skill_id: str, request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "DELETE",
        _procuretech_hearing_app_url(f"/skills/{skill_id}"),
        headers,
    )


@app.get("/notebook/mcps")
@app.get("/procuretech-hearing/mcps")
async def notebook_list_mcps(request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "GET", _procuretech_hearing_app_url("/mcps"), headers
    )


@app.post("/notebook/mcps")
@app.post("/procuretech-hearing/mcps")
async def notebook_create_mcp(request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_procuretech_hearing(
        "POST", _procuretech_hearing_app_url("/mcps"), headers, body
    )


@app.put("/notebook/mcps/{mcp_id}")
@app.put("/procuretech-hearing/mcps/{mcp_id}")
async def notebook_put_mcp(mcp_id: str, request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_procuretech_hearing(
        "PUT",
        _procuretech_hearing_app_url(f"/mcps/{mcp_id}"),
        headers,
        body,
    )


@app.delete("/notebook/mcps/{mcp_id}")
@app.delete("/procuretech-hearing/mcps/{mcp_id}")
async def notebook_delete_mcp(mcp_id: str, request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    return await _proxy_procuretech_hearing(
        "DELETE",
        _procuretech_hearing_app_url(f"/mcps/{mcp_id}"),
        headers,
    )


@app.get("/notebook/sessions/{session_id}/activity")
@app.get("/procuretech-hearing/sessions/{session_id}/activity")
async def notebook_session_activity(session_id: str, request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    turn = quote(str(request.query_params.get("turn") or ""), safe="")
    path = f"/sessions/{session_id}/activity"
    if turn:
        path += f"?turn={turn}"
    return await _proxy_procuretech_hearing(
        "GET",
        _procuretech_hearing_app_url(path),
        headers,
    )


@app.post("/notebook/sessions/{session_id}/chat")
@app.post("/procuretech-hearing/sessions/{session_id}/chat")
async def procuretech_hearing_chat(
    session_id: str, request: Request
) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_procuretech_hearing(
        "POST",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/chat"),
        headers,
        body,
        timeout=240,
    )


@app.post("/notebook/sessions/{session_id}/chat/retry")
@app.post("/procuretech-hearing/sessions/{session_id}/chat/retry")
async def notebook_retry_chat(session_id: str, request: Request) -> JSONResponse:
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_procuretech_hearing(
        "POST",
        _procuretech_hearing_app_url(f"/sessions/{session_id}/chat/retry"),
        headers,
        body if isinstance(body, dict) else {},
        timeout=240,
    )


def _notebook_cache_id(session_id: str) -> str:
    return f"notebook:{session_id}"


async def _notebook_answer(
    session_id: str, message_id: str, headers: dict[str, str]
) -> tuple[dict[str, str] | None, JSONResponse | None]:
    url = _procuretech_hearing_app_url(f"/sessions/{session_id}")
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.get(url, headers=headers)
    except httpx.HTTPError as e:
        return None, JSONResponse(
            status_code=503,
            content={"error": f"ノートブックに接続できませんでした（{e}）"},
        )
    try:
        detail = res.json()
    except ValueError:
        detail = {"error": "ノートブックから不正な応答を受け取りました"}
    if res.status_code != 200 or not isinstance(detail, dict):
        return None, JSONResponse(status_code=res.status_code, content=detail)
    messages = detail.get("messages") or []
    if not isinstance(messages, list):
        messages = []
    index = next(
        (
            i
            for i, item in enumerate(messages)
            if isinstance(item, dict)
            and item.get("id") == message_id
            and item.get("role") == "assistant"
        ),
        None,
    )
    if index is None:
        return None, JSONResponse(status_code=404, content={"error": "回答が見つかりません"})
    question = ""
    for prev in reversed(messages[:index]):
        if isinstance(prev, dict) and prev.get("role") == "user":
            question = str(prev.get("content") or "")
            break
    return {
        "content": str(messages[index].get("content") or ""),
        "userContent": question,
    }, None


async def _notebook_supplement_model(request: Request) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    body: dict[str, Any] = {}
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            parsed = await request.json()
        except json.JSONDecodeError:
            parsed = {}
        if isinstance(parsed, dict):
            body = parsed
    model = body.get("model") if isinstance(body.get("model"), dict) else None
    claims = _claims_from_request(request)
    denied = _model_denied(claims, model)
    if denied:
        return None, JSONResponse(status_code=403, content={"error": denied})
    return model, None


@app.post("/notebook/sessions/{session_id}/messages/{message_id}/diagram")
async def notebook_message_diagram(
    session_id: str, message_id: str, request: Request
) -> JSONResponse:
    """チャットの「図を見る」と同じ手順で、ノートの回答から補足図を作る。"""
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    user_id, tenant_id, _claims = _request_scope(request)
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    answer, missing = await _notebook_answer(session_id, message_id, headers)
    if missing:
        return missing
    cache_id = _notebook_cache_id(session_id)
    cached = storage.get_message_diagram(cache_id, message_id)
    if cached:
        return JSONResponse(content=cached)
    model, denied = await _notebook_supplement_model(request)
    if denied:
        return denied
    try:
        result = await diagram_supplement.build_diagram(
            (answer or {}).get("content") or "",
            (answer or {}).get("userContent") or "",
            model,
        )
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=502,
            content={"error": f"図を用意できませんでした（{type(exc).__name__}）"},
        )
    stored = storage.save_message_diagram(cache_id, user_id, message_id, result)
    return JSONResponse(content=stored)


@app.post("/notebook/sessions/{session_id}/messages/{message_id}/image")
async def notebook_message_image(
    session_id: str, message_id: str, request: Request
) -> JSONResponse:
    """チャットの「画像を見る」と同じ手順で、ノートの回答から補足画像を作る。"""
    err, headers = _procuretech_hearing_headers(request)
    if err:
        return err
    user_id, tenant_id, _claims = _request_scope(request)
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    answer, missing = await _notebook_answer(session_id, message_id, headers)
    if missing:
        return missing
    if not teams_store.builtin_feature_enabled(tenant_id, "image"):
        return JSONResponse(
            status_code=403,
            content={"error": "画像生成はこの棟では無効です。"},
        )
    if not await image_gen.is_image_available():
        return JSONResponse(
            status_code=503,
            content={"error": "画像生成のモデルが利用できません。"},
        )
    cache_id = _notebook_cache_id(session_id)
    cached = storage.get_message_image(cache_id, message_id)
    if cached:
        return JSONResponse(content=_image_supplement_body(cached))
    model, denied = await _notebook_supplement_model(request)
    if denied:
        return denied
    try:
        result = await image_supplement.build_image(
            (answer or {}).get("content") or "",
            (answer or {}).get("userContent") or "",
            cache_id,
            message_id,
            model,
        )
    except image_gen.ImageGenError as exc:
        return JSONResponse(status_code=exc.status, content={"error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse(
            status_code=502,
            content={"error": f"画像を用意できませんでした（{type(exc).__name__}）"},
        )
    stored = storage.save_message_image(cache_id, user_id, message_id, result)
    return JSONResponse(content=_image_supplement_body(stored))


# ---------------------------------------------------------------------------
# 書類領域分割チェック専用ページ(/doccheck) 用プロキシ
#
# Compose profiles: ["doccheck"] 未起動時は接続失敗 → 専用ページが有効化案内を表示する。
# スコープは共通チーム(COMMON_TEAM_ID)固定。
# ---------------------------------------------------------------------------
def _doccheck_app_url(path: str) -> str:
    if DOCCHECK_APP_URL.endswith("/invoke"):
        base = DOCCHECK_APP_URL[: -len("/invoke")]
    else:
        base = DOCCHECK_APP_URL.rstrip("/")
    return base + path


def _doccheck_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": COMMON_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, COMMON_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers


async def _proxy_doccheck(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    *,
    timeout: float = 120,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "書類読取とチェックサービスに接続できませんでした。"
                    "有効化するには `docker compose --profile doccheck up -d` "
                    "または `COMPOSE_PROFILES=doccheck` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "書類読取とチェックサービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.get("/doccheck/config")
async def doccheck_config(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    claims = _claims_from_request(request)
    res = await _proxy_doccheck("GET", _doccheck_app_url("/config"), headers)
    if res.status_code == 200:
        try:
            data = json.loads(res.body)
            if isinstance(data, dict):
                if DOCCHECK_PUBLIC_ENDPOINT:
                    data["public_endpoint"] = (
                        data.get("public_endpoint") or DOCCHECK_PUBLIC_ENDPOINT
                    )
                # JWT 側のグループ（チーム管理者付与含む）を優先
                data["can_arbitrate"] = _is_team_or_system_admin(claims)
            return JSONResponse(status_code=200, content=data)
        except Exception:  # noqa: BLE001
            pass
    return res


@app.post("/doccheck/demo/seed")
async def doccheck_demo_seed(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_doccheck(
        "POST", _doccheck_app_url("/demo/seed"), headers, body, timeout=300
    )


@app.get("/doccheck/templates")
async def doccheck_list_templates(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    return await _proxy_doccheck("GET", _doccheck_app_url("/templates"), headers)


@app.post("/doccheck/templates")
async def doccheck_create_template(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_doccheck("POST", _doccheck_app_url("/templates"), headers, body)


@app.put("/doccheck/templates/{template_id}")
async def doccheck_update_template(template_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_doccheck(
        "PUT", _doccheck_app_url(f"/templates/{template_id}"), headers, body
    )


@app.get("/doccheck/templates/{template_id}")
async def doccheck_get_template(template_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    include = request.query_params.get("include_sample", "")
    q = "?include_sample=true" if include in ("1", "true", "yes") else ""
    return await _proxy_doccheck(
        "GET", _doccheck_app_url(f"/templates/{template_id}{q}"), headers, timeout=180
    )


@app.post("/doccheck/templates/{template_id}/sample")
async def doccheck_upload_sample(template_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_doccheck(
        "POST",
        _doccheck_app_url(f"/templates/{template_id}/sample"),
        headers,
        body,
        timeout=180,
    )


@app.put("/doccheck/templates/{template_id}/regions")
async def doccheck_put_regions(template_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_doccheck(
        "PUT",
        _doccheck_app_url(f"/templates/{template_id}/regions"),
        headers,
        body,
    )


@app.delete("/doccheck/templates/{template_id}")
async def doccheck_delete_template(template_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    return await _proxy_doccheck(
        "DELETE", _doccheck_app_url(f"/templates/{template_id}"), headers
    )


@app.get("/doccheck/documents")
async def doccheck_list_documents(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    qs = request.url.query
    path = "/documents" + (f"?{qs}" if qs else "")
    return await _proxy_doccheck("GET", _doccheck_app_url(path), headers)


@app.get("/doccheck/batches")
async def doccheck_list_batches(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    return await _proxy_doccheck("GET", _doccheck_app_url("/batches"), headers)


@app.post("/doccheck/batches")
async def doccheck_create_batch(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_doccheck(
        "POST", _doccheck_app_url("/batches"), headers, body, timeout=600
    )


@app.get("/doccheck/batches/{batch_id}")
async def doccheck_get_batch(batch_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    return await _proxy_doccheck(
        "GET", _doccheck_app_url(f"/batches/{batch_id}"), headers
    )


@app.post("/doccheck/batches/{batch_id}/dispatch")
async def doccheck_dispatch_batch(batch_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_doccheck(
        "POST",
        _doccheck_app_url(f"/batches/{batch_id}/dispatch"),
        headers,
        body,
    )


@app.delete("/doccheck/batches/{batch_id}")
async def doccheck_delete_batch(batch_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    return await _proxy_doccheck(
        "DELETE", _doccheck_app_url(f"/batches/{batch_id}"), headers, timeout=120
    )


@app.get("/doccheck/batches/{batch_id}/export")
async def doccheck_export_batch(
    batch_id: str,
    request: Request,
    format: str = Query(default="csv"),
    status: str = Query(default="completed"),
) -> Response:
    """バッチ確定データのダウンロード（CSV / JSONL / JSON）。"""
    err, headers = _doccheck_headers(request)
    if err:
        return err
    qs = f"?format={quote(format)}&status={quote(status)}"
    res = await _proxy_doccheck(
        "GET",
        _doccheck_app_url(f"/batches/{batch_id}/export") + qs,
        headers,
        timeout=120,
    )
    if res.status_code != 200:
        return res
    try:
        data = json.loads(res.body)
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=502, content={"error": "不正な応答です"})
    content = data.get("content") or ""
    filename = data.get("filename") or "doccheck_export.csv"
    media = data.get("media_type") or "text/csv; charset=utf-8"
    ascii_name = "".join(c if c.isascii() and c not in '"\\' else "_" for c in filename)
    disposition = (
        f'attachment; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(filename)}"
    )
    return Response(
        content=content.encode("utf-8"),
        media_type=media,
        headers={"Content-Disposition": disposition},
    )


@app.post("/doccheck/documents")
async def doccheck_create_document(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_doccheck(
        "POST", _doccheck_app_url("/documents"), headers, body, timeout=300
    )


@app.get("/doccheck/documents/{doc_id}")
async def doccheck_get_document(doc_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    return await _proxy_doccheck(
        "GET", _doccheck_app_url(f"/documents/{doc_id}"), headers
    )


@app.post("/doccheck/documents/{doc_id}/dispatch")
async def doccheck_dispatch(doc_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_doccheck(
        "POST",
        _doccheck_app_url(f"/documents/{doc_id}/dispatch"),
        headers,
        body,
    )


@app.delete("/doccheck/documents/{doc_id}")
async def doccheck_delete_document(doc_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    return await _proxy_doccheck(
        "DELETE", _doccheck_app_url(f"/documents/{doc_id}"), headers
    )


@app.get("/doccheck/documents/{doc_id}/export")
async def doccheck_export(doc_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    return await _proxy_doccheck(
        "GET", _doccheck_app_url(f"/documents/{doc_id}/export"), headers
    )


@app.get("/doccheck/queue/next")
async def doccheck_queue_next(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    return await _proxy_doccheck("GET", _doccheck_app_url("/queue/next"), headers)


@app.post("/doccheck/tasks/{token}/answer")
async def doccheck_answer(token: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_doccheck(
        "POST",
        _doccheck_app_url(f"/tasks/{token}/answer"),
        headers,
        body,
    )


@app.get("/doccheck/arbitration")
async def doccheck_arbitration_list(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    claims = _claims_from_request(request)
    if not _is_team_or_system_admin(claims):
        return JSONResponse(
            status_code=403,
            content={
                "error": "裁定はチーム管理者またはシステム管理者のみ実行できます",
                "can_arbitrate": False,
            },
        )
    return await _proxy_doccheck("GET", _doccheck_app_url("/arbitration"), headers)


@app.post("/doccheck/arbitration/{region_id}")
async def doccheck_arbitration_post(region_id: str, request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    claims = _claims_from_request(request)
    if not _is_team_or_system_admin(claims):
        return JSONResponse(
            status_code=403,
            content={
                "error": "裁定はチーム管理者またはシステム管理者のみ実行できます",
                "can_arbitrate": False,
            },
        )
    body = await request.json()
    return await _proxy_doccheck(
        "POST",
        _doccheck_app_url(f"/arbitration/{region_id}"),
        headers,
        body,
    )


@app.get("/doccheck/scores/me")
async def doccheck_score_me(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    return await _proxy_doccheck("GET", _doccheck_app_url("/scores/me"), headers)


@app.get("/doccheck/scores/leaderboard")
async def doccheck_leaderboard(request: Request) -> JSONResponse:
    err, headers = _doccheck_headers(request)
    if err:
        return err
    return await _proxy_doccheck(
        "GET", _doccheck_app_url("/scores/leaderboard"), headers
    )


# ---------------------------------------------------------------------------
# フォーム専用ページ(/patchform) 用プロキシ
#
# Compose profiles: ["patchform"] 未起動時は接続失敗 → 専用ページが有効化案内を表示する。
# スコープは共通チーム(COMMON_TEAM_ID)固定。
# ---------------------------------------------------------------------------
def _patchform_app_url(path: str) -> str:
    if PATCHFORM_APP_URL.endswith("/invoke"):
        base = PATCHFORM_APP_URL[: -len("/invoke")]
    else:
        base = PATCHFORM_APP_URL.rstrip("/")
    return base + path


def _patchform_service_key() -> str:
    return (os.environ.get("PATCHFORM_SERVICE_KEY") or "").strip()


def _patchform_service_ok(request: Request) -> bool:
    expected = _patchform_service_key()
    offered = (request.headers.get("x-service-key") or "").strip()
    if not expected or not offered:
        return False
    return hmac.compare_digest(expected, offered)


def _patchform_service_request(request: Request) -> bool:
    if request.method != "GET":
        return False
    if not _PATCHFORM_SERVICE_PATHS.match(request.url.path):
        return False
    return _patchform_service_ok(request)


def _patchform_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    groups_str = ",".join(claims.get("groups") or [])
    if not user_id:
        if not _patchform_service_request(request):
            return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}
        user_id = PATCHFORM_SERVICE_USER
        groups_str = "SystemAdminGroup"
    team_ids = _user_team_ids_str(user_id) if user_id != PATCHFORM_SERVICE_USER else ""
    teams_hdr = _user_teams_header(user_id) if user_id != PATCHFORM_SERVICE_USER else ""
    scope = (
        COMMON_TEAM_ID
        if user_id == PATCHFORM_SERVICE_USER
        else _active_tenant_id(user_id, claims)
    )
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": scope,
        **intauth.signed_headers(user_id, groups_str, scope, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers


async def _proxy_patchform(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    *,
    timeout: float = 30,
) -> JSONResponse:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.request(method, url, headers=headers, json=json_body)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": (
                    "フォームサービスに接続できませんでした。"
                    "有効化するには `docker compose --profile patchform up -d` "
                    "または `COMPOSE_PROFILES=patchform` を設定してください。"
                    f"（詳細: {e}）"
                ),
                "enabled": False,
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "フォームサービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.get("/patchform/config")
async def patchform_config(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    res = await _proxy_patchform("GET", _patchform_app_url("/config"), headers)
    if res.status_code == 200:
        try:
            data = json.loads(res.body)
            if isinstance(data, dict) and PATCHFORM_PUBLIC_ENDPOINT:
                data["public_endpoint"] = (
                    data.get("public_endpoint") or PATCHFORM_PUBLIC_ENDPOINT
                )
            return JSONResponse(status_code=200, content=data)
        except Exception:  # noqa: BLE001
            pass
    return res


@app.get("/patchform/forms")
async def patchform_list_forms(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform("GET", _patchform_app_url("/forms"), headers)


@app.post("/patchform/forms")
async def patchform_create_form(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform("POST", _patchform_app_url("/forms"), headers, body)


@app.get("/patchform/forms/{form_id}")
async def patchform_get_form(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "GET", _patchform_app_url(f"/forms/{form_id}"), headers
    )


@app.put("/patchform/forms/{form_id}")
async def patchform_update_form(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "PUT", _patchform_app_url(f"/forms/{form_id}"), headers, body
    )


@app.delete("/patchform/forms/{form_id}")
async def patchform_delete_form(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "DELETE", _patchform_app_url(f"/forms/{form_id}"), headers
    )


@app.post("/patchform/forms/{form_id}/status")
async def patchform_set_status(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url(f"/forms/{form_id}/status"), headers, body
    )


@app.post("/patchform/forms/{form_id}/tags")
async def patchform_set_form_tags(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url(f"/forms/{form_id}/tags"), headers, body
    )


@app.get("/patchform/tags")
async def patchform_list_tags(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform("GET", _patchform_app_url("/tags"), headers)


@app.post("/patchform/tags/rename")
async def patchform_rename_tag(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url("/tags/rename"), headers, body
    )


@app.post("/patchform/tags/delete")
async def patchform_delete_tag(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url("/tags/delete"), headers, body
    )


@app.post("/patchform/forms/{form_id}/submissions")
async def patchform_submit(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url(f"/forms/{form_id}/submissions"), headers, body
    )


@app.get("/patchform/forms/{form_id}/submissions")
async def patchform_list_submissions(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "GET", _patchform_app_url(f"/forms/{form_id}/submissions"), headers
    )


@app.post("/patchform/forms/{form_id}/submissions/{submission_id}/withdraw")
async def patchform_withdraw_submission(
    form_id: str, submission_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/forms/{form_id}/submissions/{submission_id}/withdraw"),
        headers,
        body,
    )


@app.get("/patchform/forms/{form_id}/submissions/{submission_id}")
async def patchform_reveal_submission(
    form_id: str, submission_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "GET",
        _patchform_app_url(f"/forms/{form_id}/submissions/{submission_id}"),
        headers,
    )


@app.get("/patchform/forms/{form_id}/draft")
async def patchform_get_draft(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform("GET", _patchform_app_url(f"/forms/{form_id}/draft"), headers)


@app.post("/patchform/forms/{form_id}/files")
async def patchform_upload_file(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/forms/{form_id}/files"),
        headers,
        body,
        timeout=120,
    )


@app.get("/patchform/forms/{form_id}/files/{file_id}")
async def patchform_download_file(form_id: str, file_id: str, request: Request) -> Response:
    err, headers = _patchform_headers(request)
    if err:
        return err
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.get(
                _patchform_app_url(f"/forms/{form_id}/files/{file_id}"),
                headers=headers,
            )
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": f"フォームサービスに接続できませんでした: {e}",
                "enabled": False,
            },
        )
    ctype = res.headers.get("content-type", "")
    if res.status_code == 200 and ctype and not ctype.startswith("application/json"):
        return Response(
            content=res.content,
            media_type=ctype,
            headers={
                "Content-Disposition": res.headers.get(
                    "content-disposition",
                    f'attachment; filename="patchform_{file_id}"',
                )
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "フォームサービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.get("/patchform/lookup/postal")
async def patchform_lookup_postal(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    zipcode = (request.query_params.get("zip") or "").strip()
    return await _proxy_patchform(
        "GET",
        _patchform_app_url("/lookup/postal") + f"?zip={quote(zipcode)}",
        headers,
        timeout=15,
    )


@app.get("/patchform/lookup/corporate")
async def patchform_lookup_corporate(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    number = (request.query_params.get("number") or "").strip()
    return await _proxy_patchform(
        "GET",
        _patchform_app_url("/lookup/corporate") + f"?number={quote(number)}",
        headers,
        timeout=15,
    )


@app.post("/patchform/assist/generate")
async def patchform_assist_generate(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url("/assist/generate"),
        headers,
        body,
        timeout=120,
    )


@app.post("/patchform/extract")
async def patchform_extract(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url("/extract"),
        headers,
        body,
        timeout=120,
    )


@app.post("/patchform/assist/procedure")
async def patchform_assist_procedure(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url("/assist/procedure"),
        headers,
        body,
        timeout=180,
    )


@app.post("/patchform/assist/procedure/apply")
async def patchform_assist_procedure_apply(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url("/assist/procedure/apply"),
        headers,
        body,
        timeout=180,
    )


@app.post("/patchform/assist/invite")
async def patchform_assist_invite(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    return await _proxy_patchform(
        "POST",
        _patchform_app_url("/assist/invite"),
        headers,
        body,
        timeout=120,
    )


@app.get("/patchform/procedures")
async def patchform_list_procedures(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform("GET", _patchform_app_url("/procedures"), headers)


@app.post("/patchform/procedures")
async def patchform_create_procedure(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform("POST", _patchform_app_url("/procedures"), headers, body)


@app.get("/patchform/procedures/{procedure_id}")
async def patchform_get_procedure(procedure_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "GET", _patchform_app_url(f"/procedures/{procedure_id}"), headers
    )


@app.get("/patchform/procedures/{procedure_id}/share")
async def patchform_procedure_share(procedure_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    qs = request.url.query
    path = f"/procedures/{procedure_id}/share"
    if qs:
        path = f"{path}?{qs}"
    return await _proxy_patchform("GET", _patchform_app_url(path), headers)


@app.put("/patchform/procedures/{procedure_id}")
async def patchform_update_procedure(procedure_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "PUT", _patchform_app_url(f"/procedures/{procedure_id}"), headers, body
    )


@app.post("/patchform/procedures/{procedure_id}/status")
async def patchform_set_procedure_status(
    procedure_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/procedures/{procedure_id}/status"),
        headers,
        body,
    )


@app.post("/patchform/procedures/{procedure_id}/visibility")
async def patchform_set_procedure_visibility(
    procedure_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/procedures/{procedure_id}/visibility"),
        headers,
        body,
    )


@app.delete("/patchform/procedures/{procedure_id}")
async def patchform_delete_procedure(procedure_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "DELETE", _patchform_app_url(f"/procedures/{procedure_id}"), headers
    )


@app.get("/patchform/inbox")
async def patchform_inbox(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    qs = request.url.query
    path = f"/inbox?{qs}" if qs else "/inbox"
    return await _proxy_patchform("GET", _patchform_app_url(path), headers)


@app.get("/patchform/procedures/{procedure_id}/applications")
async def patchform_list_applications(
    procedure_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    qs = request.url.query
    path = f"/procedures/{procedure_id}/applications"
    if qs:
        path += f"?{qs}"
    return await _proxy_patchform("GET", _patchform_app_url(path), headers)


@app.get("/patchform/applications/mine")
async def patchform_list_my_applications(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform("GET", _patchform_app_url("/applications/mine"), headers)


@app.post("/patchform/applications")
async def patchform_create_project(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url("/applications"), headers, body
    )


@app.post("/patchform/applications/{application_id}/status")
async def patchform_set_application_status(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url(f"/applications/{application_id}/status"), headers, body
    )


@app.post("/patchform/applications/bulk-reception")
async def patchform_bulk_set_reception_status(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url("/applications/bulk-reception"), headers, body
    )


@app.post("/patchform/applications/bulk-delete")
async def patchform_bulk_delete_applications(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url("/applications/bulk-delete"), headers, body
    )


@app.post("/patchform/applications/{application_id}/reception")
async def patchform_set_reception_status(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url(f"/applications/{application_id}/reception"), headers, body
    )


@app.post("/patchform/applications/{application_id}/route")
async def patchform_move_application_route(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/applications/{application_id}/route"),
        headers,
        body,
        timeout=40,
    )


@app.post("/patchform/applications/{application_id}/delivery")
async def patchform_resend_application_delivery(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/applications/{application_id}/delivery"),
        headers,
        None,
        timeout=40,
    )


@app.post("/patchform/applications/{application_id}/review-finding")
async def patchform_set_review_finding(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/applications/{application_id}/review-finding"),
        headers,
        body,
    )


@app.post("/patchform/applications/{application_id}/review-findings")
async def patchform_generate_review_findings(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/applications/{application_id}/review-findings"),
        headers,
        timeout=150,
    )


@app.patch("/patchform/applications/{application_id}")
async def patchform_rename_application(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "PATCH", _patchform_app_url(f"/applications/{application_id}"), headers, body
    )


@app.delete("/patchform/applications/{application_id}")
async def patchform_delete_application(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "DELETE", _patchform_app_url(f"/applications/{application_id}"), headers
    )


@app.get("/patchform/applications/{application_id}/imi-sources")
async def patchform_application_imi_sources(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "GET",
        _patchform_app_url(f"/applications/{application_id}/imi-sources"),
        headers,
    )


@app.get("/patchform/applications/{application_id}")
async def patchform_get_application(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "GET", _patchform_app_url(f"/applications/{application_id}"), headers
    )


@app.get("/patchform/procedures/{procedure_id}/catalog")
async def patchform_procedure_catalog(
    procedure_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "GET", _patchform_app_url(f"/procedures/{procedure_id}/catalog"), headers
    )


@app.post("/patchform/procedures/{procedure_id}/resolve")
async def patchform_resolve_procedure(
    procedure_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url(f"/procedures/{procedure_id}/resolve"), headers, body
    )


async def _patchform_binary_get(path: str, request: Request, fallback_name: str) -> Response:
    err, headers = _patchform_headers(request)
    if err:
        return err
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.get(_patchform_app_url(path), headers=headers)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={"error": f"フォームサービスに接続できませんでした: {e}", "enabled": False},
        )
    ctype = res.headers.get("content-type", "")
    if res.status_code == 200 and ctype and not ctype.startswith("application/json"):
        return Response(
            content=res.content,
            media_type=ctype,
            headers={
                "Content-Disposition": res.headers.get(
                    "content-disposition", f'attachment; filename="{fallback_name}"'
                )
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "フォームサービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.post("/patchform/forms/{form_id}/template")
async def patchform_set_form_template(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/forms/{form_id}/template"),
        headers,
        body,
        timeout=60,
    )


@app.delete("/patchform/forms/{form_id}/template")
async def patchform_delete_form_template(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "DELETE", _patchform_app_url(f"/forms/{form_id}/template"), headers
    )


@app.get("/patchform/forms/{form_id}/templates/{file_id}/download")
async def patchform_download_form_template(
    form_id: str, file_id: str, request: Request
) -> Response:
    return await _patchform_binary_get(
        f"/forms/{form_id}/templates/{file_id}/download", request, f"patchform_{file_id}"
    )


@app.get("/patchform/applications/{application_id}/items/{item_id}/template")
async def patchform_download_item_template(
    application_id: str, item_id: str, request: Request
) -> Response:
    return await _patchform_binary_get(
        f"/applications/{application_id}/items/{item_id}/template",
        request,
        f"patchform_{item_id}",
    )


def _filename_from_disposition(disposition: str | None, fallback: str) -> str:
    if not disposition:
        return fallback
    m = re.search(r"filename\*=UTF-8''([^;]+)", disposition, re.IGNORECASE)
    if m:
        try:
            return unquote(m.group(1)) or fallback
        except Exception:  # noqa: BLE001
            return m.group(1) or fallback
    m = re.search(r'filename="?([^";]+)"?', disposition, re.IGNORECASE)
    if m:
        return m.group(1) or fallback
    return fallback


@app.get("/patchform/applications/{application_id}/items/{item_id}/file")
async def patchform_download_item_file(
    application_id: str, item_id: str, request: Request
) -> Response:
    """申請束アイテムの添付ダウンロード。

    庁外(external)由来の添付は庁内でローカル実体を直接ストリームせず、
    SeaweedFS へ再ホストして署名付き URL（LGWAN では carrier）で受け渡す。
    庁内由来・ストレージ未設定時は従来どおりバイナリをストリームする。
    """
    err, headers = _patchform_headers(request)
    if err:
        return err
    path = f"/applications/{application_id}/items/{item_id}/file"
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            res = await client.get(_patchform_app_url(path), headers=headers)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={"error": f"フォームサービスに接続できませんでした: {e}", "enabled": False},
        )
    ctype = res.headers.get("content-type", "")
    if res.status_code != 200 or (ctype and ctype.startswith("application/json")):
        try:
            payload = res.json()
        except ValueError:
            payload = {"error": "フォームサービスから不正な応答を受け取りました"}
        return JSONResponse(status_code=res.status_code, content=payload)

    disposition = res.headers.get("content-disposition")
    fallback_name = f"patchform_{item_id}"
    filename = _filename_from_disposition(disposition, fallback_name)
    origin = (res.headers.get("x-patchform-origin") or "internal").strip().lower()

    # 庁内由来 or ストレージ未設定 → 従来どおりストリーム
    if origin != "external" or not objstore.is_configured():
        return Response(
            content=res.content,
            media_type=ctype or "application/octet-stream",
            headers={
                "Content-Disposition": disposition
                or f'attachment; filename="{fallback_name}"'
            },
        )

    # 庁外由来 → SeaweedFS へ再ホストして署名付き URL / carrier で返す
    claims = _claims_from_request(request)
    user_id = _user_id(claims) or PATCHFORM_SERVICE_USER
    presigned, object_key = objstore.put_and_presign(
        res.content,
        filename=filename,
        content_type=ctype or "application/octet-stream",
        user_id=user_id,
    )
    if not object_key:
        # 再ホストに失敗した場合はストリームにフォールバック
        return Response(
            content=res.content,
            media_type=ctype or "application/octet-stream",
            headers={
                "Content-Disposition": disposition
                or f'attachment; filename="{fallback_name}"'
            },
        )
    carrier = artifact_delivery.use_carrier(ARTIFACT_DELIVERY_MODE, request)
    return JSONResponse(
        content={
            "rehosted": True,
            "display_name": filename,
            "mime_type": ctype or "application/octet-stream",
            "file_url": "" if carrier else (presigned or ""),
            "object_key": object_key,
            "delivery": "carrier" if carrier else "open",
        }
    )


@app.post("/patchform/applications/{application_id}/items")
async def patchform_add_application_item(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/applications/{application_id}/items"),
        headers,
        body,
    )


@app.post("/patchform/applications/{application_id}/items/{item_id}/file")
async def patchform_fulfill_application_item(
    application_id: str, item_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/applications/{application_id}/items/{item_id}/file"),
        headers,
        body,
        timeout=60,
    )


@app.delete("/patchform/applications/{application_id}/items/{item_id}/file")
async def patchform_clear_application_item(
    application_id: str, item_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "DELETE",
        _patchform_app_url(f"/applications/{application_id}/items/{item_id}/file"),
        headers,
    )


@app.delete("/patchform/applications/{application_id}/items/{item_id}")
async def patchform_delete_application_item(
    application_id: str, item_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "DELETE",
        _patchform_app_url(f"/applications/{application_id}/items/{item_id}"),
        headers,
    )


@app.post("/patchform/applications/{application_id}/items/{item_id}/source")
async def patchform_set_application_item_source(
    application_id: str, item_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/applications/{application_id}/items/{item_id}/source"),
        headers,
        body,
    )


@app.post("/patchform/applications/{application_id}/items/order")
async def patchform_reorder_application_items(
    application_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/applications/{application_id}/items/order"),
        headers,
        body,
    )


async def _proxy_patchform_export(path: str, request: Request, fallback_name: str) -> Response:
    err, headers = _patchform_headers(request)
    if err:
        return err
    fmt = (request.query_params.get("format") or "csv").strip() or "csv"
    qs = f"?format={quote(fmt)}"
    since = (request.query_params.get("since") or "").strip()
    if since:
        qs += f"&since={quote(since)}"
    ids = (request.query_params.get("ids") or "").strip()
    if ids:
        qs += f"&ids={quote(ids)}"
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            res = await client.get(_patchform_app_url(path) + qs, headers=headers)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={
                "error": f"フォームサービスに接続できませんでした: {e}",
                "enabled": False,
            },
        )
    ctype = res.headers.get("content-type", "")
    if res.status_code == 200 and (
        ctype.startswith("text/csv") or "ndjson" in ctype
    ):
        ext = "jsonl" if fmt == "jsonl" else "csv"
        return Response(
            content=res.content,
            media_type=ctype or "text/csv",
            headers={
                "Content-Disposition": res.headers.get(
                    "content-disposition",
                    f'attachment; filename="{fallback_name}.{ext}"',
                )
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "フォームサービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.get("/patchform/procedures/{procedure_id}/export")
async def patchform_export_procedure(procedure_id: str, request: Request) -> Response:
    return await _proxy_patchform_export(
        f"/procedures/{procedure_id}/export",
        request,
        f"procedure_{procedure_id}",
    )


@app.get("/patchform/applications/{application_id}/export")
async def patchform_export_application(application_id: str, request: Request) -> Response:
    return await _proxy_patchform_export(
        f"/applications/{application_id}/export",
        request,
        f"application_{application_id}",
    )


async def _proxy_patchform_portable(path: str, request: Request, fallback_name: str) -> Response:
    """可搬化JSON（書き出し）を添付ファイルとしてそのまま通す。"""
    err, headers = _patchform_headers(request)
    if err:
        return err
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            res = await client.get(_patchform_app_url(path), headers=headers)
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=503,
            content={"error": f"フォームサービスに接続できませんでした: {e}", "enabled": False},
        )
    if res.status_code == 200:
        return Response(
            content=res.content,
            media_type=res.headers.get("content-type", "application/json; charset=utf-8"),
            headers={
                "Content-Disposition": res.headers.get(
                    "content-disposition", f'attachment; filename="{fallback_name}.json"'
                )
            },
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "フォームサービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.get("/patchform/forms/{form_id}/portable")
async def patchform_export_form_portable(form_id: str, request: Request) -> Response:
    return await _proxy_patchform_portable(
        f"/forms/{form_id}/portable", request, f"form_{form_id}"
    )


@app.post("/patchform/forms/import")
async def patchform_import_form(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url("/forms/import"), headers, body, timeout=60
    )


@app.get("/patchform/procedures/{procedure_id}/portable")
async def patchform_export_procedure_portable(procedure_id: str, request: Request) -> Response:
    return await _proxy_patchform_portable(
        f"/procedures/{procedure_id}/portable", request, f"procedure_{procedure_id}"
    )


@app.post("/patchform/procedures/import")
async def patchform_import_procedure(request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_patchform(
        "POST", _patchform_app_url("/procedures/import"), headers, body, timeout=60
    )


@app.post("/patchform/forms/{form_id}/duplicate")
async def patchform_duplicate_form(form_id: str, request: Request) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "POST", _patchform_app_url(f"/forms/{form_id}/duplicate"), headers, {}, timeout=60
    )


@app.post("/patchform/procedures/{procedure_id}/duplicate")
async def patchform_duplicate_procedure(
    procedure_id: str, request: Request
) -> JSONResponse:
    err, headers = _patchform_headers(request)
    if err:
        return err
    return await _proxy_patchform(
        "POST",
        _patchform_app_url(f"/procedures/{procedure_id}/duplicate"),
        headers,
        {},
        timeout=60,
    )


# ---------------------------------------------------------------------------
# 利用者一括管理 専用ページ(/admin/users) 用プロキシ（管理者限定）
#
# 汎用 exApp フォーム（Markdown 出力）では一覧・ドライラン・適用の往復がしづらいため、
# 専用ページから叩く構造化 REST を usermgmt-app へ転送する。backend 側で管理者権限を
# 検証（403）し、内部署名を付けて転送する。スコープは管理者専用チーム(ADMIN_TEAM_ID)。
# ---------------------------------------------------------------------------
def _usermgmt_app_url(path: str) -> str:
    if USERMGMT_APP_URL.endswith("/invoke"):
        base = USERMGMT_APP_URL[: -len("/invoke")]
    else:
        base = USERMGMT_APP_URL.rstrip("/")
    return base + path


def _usermgmt_headers(
    request: Request,
) -> tuple[JSONResponse | None, dict[str, str], dict[str, Any]]:
    """いま開いている組織棟の管理者（またはシステム管理者）だけ通す。

    署名スコープは管理者チーム。usermgmt-app はそのスコープを、backend が
    権限を確認したあとの入場許可として扱う。別の棟の名前はここから出さない。
    """
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "Unauthorized"}), {}, {}
    active = _active_tenant_id(user_id, claims)
    tenant = teams_store.get_tenant(active) if not _has_no_tenant(active) else None
    if not tenant or tenant.get("kind") != teams_store.TENANT_KIND_ORG:
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE}), {}, {}
    is_system_admin = _is_system_admin(claims)
    if not is_system_admin and not teams_store.is_tenant_admin(active, user_id):
        return _forbidden("利用者の管理には管理者権限が必要です"), {}, {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": ADMIN_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, ADMIN_TEAM_ID, team_ids),
        "Content-Type": "application/json",
    }
    return None, headers, {
        "tenant_id": tenant["tenantId"],
        "allow_system_admin": is_system_admin,
    }


def _ascii_header(value: str) -> str:
    """HTTP ヘッダ値にできる ASCII だけを返す。表示名の日本語は空にする。"""
    text = (value or "").strip()
    try:
        text.encode("ascii")
    except UnicodeEncodeError:
        return ""
    return text


def _usermgmt_self_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str]]:
    """本人向け（自己プロフィール/パスワード）用の署名ヘッダ。管理者権限は不要。

    対象ユーザーは JWT の sub（メール）と、ログイン名（username）から解決する。
    メールを変えたあとも、ログイン中のセッションから本人の姓名を変更できる。
    """
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "Unauthorized"}), {}
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    teams_hdr = _user_teams_header(user_id)
    # name は表示名。日本語は HTTP ヘッダに載せると送信側で落ち、
    # 認証ミドルウェアがそれを 401 にするとログイン画面へ戻される。
    login_name = _ascii_header(claims.get("name") or "")
    if login_name.lower() == user_id.lower():
        login_name = ""
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": teams_hdr,
        "x-scope": COMMON_TEAM_ID,
        **intauth.signed_headers(
            user_id, groups_str, COMMON_TEAM_ID, team_ids, login_name or None
        ),
        "Content-Type": "application/json",
    }
    if login_name:
        headers["x-username"] = login_name
    return None, headers


async def _request_usermgmt(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    params: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    """utilmgmt-app へ転送し (status_code, payload) を返す（棟の後処理用）。"""
    try:
        async with httpx.AsyncClient(timeout=180) as client:
            res = await client.request(
                method, url, headers=headers, json=json_body, params=params
            )
    except httpx.HTTPError as e:
        return 502, {"error": f"利用者管理サービスに接続できませんでした: {e}"}
    try:
        return res.status_code, res.json()
    except ValueError:
        return res.status_code, {
            "error": "利用者管理サービスから不正な応答を受け取りました"
        }


async def _proxy_usermgmt(
    method: str,
    url: str,
    headers: dict[str, str],
    json_body: Any | None = None,
    params: dict[str, Any] | None = None,
) -> JSONResponse:
    try:
        # 適用は Keycloak への多数の書き込みを伴うため長めのタイムアウト。
        async with httpx.AsyncClient(timeout=180) as client:
            res = await client.request(
                method, url, headers=headers, json=json_body, params=params
            )
    except httpx.HTTPError as e:
        return JSONResponse(
            status_code=502,
            content={"error": f"利用者管理サービスに接続できませんでした: {e}"},
        )
    try:
        payload = res.json()
    except ValueError:
        payload = {"error": "利用者管理サービスから不正な応答を受け取りました"}
    return JSONResponse(status_code=res.status_code, content=payload)


@app.get("/my/profile")
async def get_my_profile(request: Request) -> JSONResponse:
    """本人のプロフィール（姓名・表示名）を取得する。"""
    err, headers = _usermgmt_self_headers(request)
    if err:
        return err
    return await _proxy_usermgmt("GET", _usermgmt_app_url("/me/profile"), headers)


@app.put("/my/profile")
async def update_my_profile(request: Request) -> JSONResponse:
    """本人のプロフィール（姓・名）を更新する。"""
    err, headers = _usermgmt_self_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_usermgmt("PUT", _usermgmt_app_url("/me/profile"), headers, body)


@app.post("/my/password")
async def change_my_password(request: Request) -> JSONResponse:
    """本人のパスワードを変更する（現行パスワード検証あり）。"""
    err, headers = _usermgmt_self_headers(request)
    if err:
        return err
    body = await request.json()
    return await _proxy_usermgmt("POST", _usermgmt_app_url("/me/password"), headers, body)


# 専用ページの CSV 見出し。usermgmt-app と同じ別名を、ここで扱う列だけ持つ。
_USER_CSV_ALIASES = {
    "action": "action",
    "username": "username",
    "user": "username",
    "email": "email",
    "mail": "email",
    "firstname": "firstName",
    "first_name": "firstName",
    "名": "firstName",
    "lastname": "lastName",
    "last_name": "lastName",
    "姓": "lastName",
    "name": "name",
    "displayname": "name",
    "password": "password",
    "groups": "groups",
    "group": "groups",
    "enabled": "enabled",
    "temporary": "temporary",
    "groupsmode": "groupsMode",
    "groups_mode": "groupsMode",
    "tenant": "tenant",
    "tenantid": "tenant",
    "tenant_id": "tenant",
    "テナント": "tenant",
    "棟": "tenant",
}
_NOT_IN_TENANT = "対象の利用者が見当たりません"


def _tenant_member_ids(tenant_id: str) -> set[str]:
    """この棟の主所属と招待所属。招待で管理者にした人も一覧に出す。"""
    ids: set[str] = set()
    for member in teams_store.list_tenant_memberships(tenant_id):
        if member.get("role") not in (
            teams_store.TENANT_ROLE_PRIMARY,
            teams_store.TENANT_ROLE_GUEST,
        ):
            continue
        user_id = teams_store.normalize_email(member.get("userId") or "")
        if user_id:
            ids.add(user_id)
    return ids


def _identity_in(ids: set[str], *values: str) -> bool:
    for value in values:
        norm = teams_store.normalize_email(value)
        if norm and norm in ids:
            return True
    return False


def _parse_user_csv_row(raw: dict[str, Any]) -> dict[str, str]:
    row: dict[str, str] = {}
    for key, value in raw.items():
        if key is None:
            continue
        canon = _USER_CSV_ALIASES.get(str(key).strip().lower())
        if canon:
            row[canon] = (value or "").strip()
    return row


def _csv_column(fieldnames: list[str], canon: str) -> str | None:
    for name in fieldnames:
        if _USER_CSV_ALIASES.get(name.strip().lower()) == canon:
            return name
    return None


def _prepare_user_admin_csv(
    csv_text: str,
    tenant_id: str,
    *,
    allow_system_admin: bool,
) -> tuple[str, list[dict[str, Any]]]:
    """この画面の CSV を、いま開いている組織棟の所属者だけに限定する。

    人はメールアドレスで識別する。メールの無い行は送らない。
    棟の列は空にする（所属は呼び出し側が開いている棟へ付ける）。
    この棟の所属でない人の更新・削除は送らない。所属でない人の upsert は作成だけにし、
    既存アカウントの更新や所属の移動をしない。棟の管理者は SystemAdminGroup を付けられない。
    元の CSV に無い姓名の列は足さない（空列で氏名を消さないため）。
    """
    members = _tenant_member_ids(tenant_id)
    reader = csv.DictReader(io.StringIO((csv_text or "").lstrip("\ufeff")))
    fieldnames = [name for name in (reader.fieldnames or []) if name]
    action_col = _csv_column(fieldnames, "action") or "action"
    groups_col = _csv_column(fieldnames, "groups") or "groups"
    tenant_col = _csv_column(fieldnames, "tenant")
    if action_col not in fieldnames:
        fieldnames.append(action_col)
    if groups_col not in fieldnames:
        fieldnames.append(groups_col)
    kept: list[dict[str, str]] = []
    skipped: list[dict[str, Any]] = []
    for raw in reader:
        row = _parse_user_csv_row(raw)
        if not any(row.values()):
            continue
        action = (row.get("action") or "upsert").strip().lower() or "upsert"
        groups = [
            part.strip()
            for part in (row.get("groups") or "").replace(";", ",").split(",")
            if part.strip()
        ]
        if not allow_system_admin:
            groups = [name for name in groups if name != "SystemAdminGroup"]
            if not groups:
                groups = ["UserGroup"]
        email = (row.get("email") or "").strip()
        if not email:
            skipped.append(
                {
                    "username": row.get("username", ""),
                    "email": "",
                    "action": action,
                    "groups": groups,
                    "result": "スキップ",
                    "note": "メールアドレスは必須です",
                    "error": "メールアドレスは必須です",
                }
            )
            continue
        is_member = _identity_in(members, email, row.get("username") or "")
        if action in ("update", "delete") and not is_member:
            skipped.append(
                {
                    "username": row.get("username", ""),
                    "email": row.get("email", ""),
                    "action": action,
                    "groups": groups,
                    "result": "スキップ",
                    "note": _NOT_IN_TENANT,
                    "error": _NOT_IN_TENANT,
                }
            )
            continue
        if action == "upsert" and not is_member:
            action = "create"
        out = {name: (raw.get(name) or "") for name in fieldnames}
        out[action_col] = action
        out[groups_col] = ",".join(groups)
        if tenant_col:
            out[tenant_col] = ""
        kept.append(out)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(kept)
    return buf.getvalue(), skipped


def _csv_has_body(text: str) -> bool:
    return len([line for line in text.splitlines() if line.strip()]) > 1


def _hide_tenant_fields(row: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in row.items()
        if key not in ("tenant", "tenantName", "tenantError")
    }


def _detach_deleted_member(tenant_id: str, row: dict[str, Any]) -> None:
    """削除できた利用者の、この棟の主所属だけ外す。"""
    if (row.get("result") or "") != "削除":
        return
    for target in (row.get("email") or "", row.get("username") or ""):
        if not target:
            continue
        current = teams_store.get_tenant_membership(tenant_id, target)
        if current and current.get("role") == teams_store.TENANT_ROLE_PRIMARY:
            teams_store.remove_tenant_membership(tenant_id, target)


def _attach_created_member(tenant_id: str, row: dict[str, Any]) -> None:
    """新規作成だけ、開いている組織棟の主所属を付ける。更新では所属を動かさない。"""
    if (row.get("result") or "") != "作成":
        return
    target = row.get("email") or row.get("username") or ""
    if not target:
        return
    try:
        teams_store.upsert_tenant_membership(
            tenant_id,
            target,
            role=teams_store.TENANT_ROLE_PRIMARY,
        )
    except Exception:  # noqa: BLE001
        note = (row.get("note") or "").strip()
        row["note"] = f"{note}／所属の設定に失敗しました".strip("／")


@app.get("/admin/users")
async def list_admin_users(request: Request) -> JSONResponse:
    err, headers, ctx = _usermgmt_headers(request)
    if err:
        return err
    qp = request.query_params
    try:
        requested = int(qp.get("limit") or 200)
    except (TypeError, ValueError):
        requested = 200
    requested = max(1, min(requested, 1000))
    # 先頭ページだけ見てから絞ると、所属者が件数の外に落ちる。
    # 取得上限まで読んでから、この棟の所属者だけに絞る。
    status, payload = await _request_usermgmt(
        "GET",
        _usermgmt_app_url("/users"),
        headers,
        params={"search": qp.get("search") or "", "limit": 1000},
    )
    if status == 200 and isinstance(payload, dict):
        members = _tenant_member_ids(ctx["tenant_id"])
        filtered = []
        for user in payload.get("users") or []:
            if not _identity_in(members, user.get("email") or "", user.get("username") or ""):
                continue
            filtered.append(_hide_tenant_fields(user))
        reached = len(filtered) > requested or bool(payload.get("limitReached"))
        payload["users"] = filtered[:requested]
        payload["count"] = len(payload["users"])
        payload["limitReached"] = reached
    return JSONResponse(status_code=status, content=payload)


@app.post("/admin/users/plan")
async def plan_admin_users(request: Request) -> JSONResponse:
    err, headers, ctx = _usermgmt_headers(request)
    if err:
        return err
    body = await request.json()
    csv_text = body.get("csv_text") or ""
    if not str(csv_text).strip():
        return JSONResponse(status_code=400, content={"error": "CSV が指定されていません（csv_text が空です）"})
    rewritten, skipped = _prepare_user_admin_csv(
        csv_text,
        ctx["tenant_id"],
        allow_system_admin=bool(ctx["allow_system_admin"]),
    )
    rows: list[dict[str, Any]] = []
    if _csv_has_body(rewritten):
        status, payload = await _request_usermgmt(
            "POST",
            _usermgmt_app_url("/users/plan"),
            headers,
            {"csv_text": rewritten},
        )
        if status != 200:
            return JSONResponse(status_code=status, content=payload)
        rows = [_hide_tenant_fields(row) for row in (payload.get("rows") or [])]
    rows.extend(_hide_tenant_fields(row) for row in skipped)
    return JSONResponse(content={"rows": rows, "count": len(rows)})


@app.get("/admin/users/service-tokens")
async def list_service_tokens(request: Request) -> JSONResponse:
    err, _headers, ctx = _usermgmt_headers(request)
    if err:
        return err
    return JSONResponse(content={"tokens": service_tokens.list_tokens(ctx["tenant_id"])})


@app.post("/admin/users/service-tokens")
async def issue_service_token(request: Request) -> JSONResponse:
    """台帳専用のトークンを1枚出す。文字列はこの応答で一度だけ返す。"""
    err, _headers, ctx = _usermgmt_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        body = {}
    email = teams_store.normalize_email(str(body.get("email") or ""))
    label = str(body.get("label") or "").strip()
    groups = body.get("groups") if isinstance(body.get("groups"), list) else []
    if not email or not _identity_in(_tenant_member_ids(ctx["tenant_id"]), email):
        return JSONResponse(status_code=400, content={"error": _NOT_IN_TENANT})
    if any(str(group) == "SystemAdminGroup" for group in groups):
        return JSONResponse(
            status_code=400,
            content={"error": "システム管理者にはトークンを発行できません"},
        )
    if not label or len(label) > 80:
        return JSONResponse(status_code=400, content={"error": "名前は1文字以上80文字以内にしてください"})
    claims = _claims_from_request(request)
    secret, row = service_tokens.issue(email, ctx["tenant_id"], label, _user_id(claims))
    return JSONResponse(content={"token": secret, **row})


@app.post("/admin/users/service-tokens/{token_id}/revoke")
async def revoke_service_token(token_id: str, request: Request) -> JSONResponse:
    err, _headers, ctx = _usermgmt_headers(request)
    if err:
        return err
    if not service_tokens.revoke(token_id, ctx["tenant_id"]):
        return JSONResponse(status_code=404, content={"error": "トークンが見つかりません"})
    return JSONResponse(content={"ok": True})


@app.post("/admin/users/sessions/revoke")
async def revoke_admin_user_sessions(request: Request) -> JSONResponse:
    """いま開いている組織の利用者について、アプリのログインと庁内 SSO を切る。"""
    err, _headers, ctx = _usermgmt_headers(request)
    if err:
        return err
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        body = {}
    email = str(body.get("email") or "")
    username = str(body.get("username") or "")
    members = _tenant_member_ids(ctx["tenant_id"])
    # この組織の識別子だけを切る。リクエストに混ぜた他人の ID は使わない。
    allowed = [value for value in (email, username) if _identity_in(members, value)]
    if not allowed:
        return JSONResponse(
            status_code=404, content={"error": "この組織の利用者が見つかりません"}
        )
    revoked = sessions.revoke_matching(allowed)
    identity_provider = await _end_keycloak_sessions(*allowed)
    audit.record(
        request,
        action="auth.session.revoke",
        status=200,
        output_text=(
            f"対象={','.join(allowed)} revoked={revoked} idp={identity_provider}"
        ),
    )
    return JSONResponse(
        content={"revoked": revoked, "identityProvider": identity_provider}
    )


@app.post("/admin/users/apply")
async def apply_admin_users(request: Request) -> JSONResponse:
    err, headers, ctx = _usermgmt_headers(request)
    if err:
        return err
    body = await request.json()
    csv_text = body.get("csv_text") or ""
    if not str(csv_text).strip():
        return JSONResponse(status_code=400, content={"error": "CSV が指定されていません（csv_text が空です）"})
    tenant_id = ctx["tenant_id"]
    rewritten, skipped = _prepare_user_admin_csv(
        csv_text,
        tenant_id,
        allow_system_admin=bool(ctx["allow_system_admin"]),
    )
    results: list[dict[str, Any]] = []
    if _csv_has_body(rewritten):
        status, payload = await _request_usermgmt(
            "POST",
            _usermgmt_app_url("/users/apply"),
            headers,
            {"csv_text": rewritten},
        )
        if status != 200:
            return JSONResponse(status_code=status, content=payload)
        for row in payload.get("results") or []:
            item = _hide_tenant_fields(row)
            _attach_created_member(tenant_id, item)
            _detach_deleted_member(tenant_id, item)
            results.append(item)
    results.extend(_hide_tenant_fields(row) for row in skipped)
    return JSONResponse(content={"results": results, "count": len(results)})


@app.get("/me/teams")
async def get_my_teams(request: Request) -> JSONResponse:
    """ログインユーザー自身の所属チーム（共有先の選択肢に使う）。"""
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    teams = _member_teams(user_id)
    if user_id:
        active = _active_tenant_id(user_id, claims)
        teams = [
            t
            for t in teams
            if teams_store.team_visible_in_tenant(t["teamId"], active)
        ]
    return JSONResponse(content={"teams": teams})


@app.get("/exapps/histories")
async def list_exapp_histories(
    request: Request,
    teamId: str = Query(default=""),
    exAppId: str = Query(default=""),
) -> dict[str, Any]:
    # ListInvokeExAppHistoriesResponse（ログインユーザー自身の履歴のみ）
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not teamId or not exAppId:
        return {"history": [], "lastEvaluatedKey": None}
    tenant_id = _active_tenant_id(user_id, claims)
    history = teams_store.list_exapp_histories(teamId, exAppId, user_id, tenant_id)
    return {"history": history, "lastEvaluatedKey": None}


@app.get("/exapps/history")
async def get_exapp_history(
    request: Request,
    teamId: str = Query(default=""),
    exAppId: str = Query(default=""),
    createdDate: str = Query(default=""),
) -> dict[str, Any]:
    # GetInvokeExAppHistoryResponse（本人の履歴のみ）
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not teamId or not exAppId or not createdDate:
        return {"history": None}
    if (
        teamId != COMMON_TEAM_ID
        and not _is_system_admin(claims)
        and not teams_store.can_read_team(teamId, user_id)
    ):
        return {"history": None}
    hist = teams_store.get_exapp_history(
        teamId,
        exAppId,
        createdDate,
        user_id,
        _active_tenant_id(user_id, claims),
    )
    return {"history": hist}


@app.post("/exapps/history/title")
async def rename_exapp_history_title(request: Request) -> JSONResponse:
    """文字起こし案件の名前だけを、本人の履歴に書き戻す。"""
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    team_id = str(body.get("teamId") or "")
    ex_app_id = str(body.get("exAppId") or "")
    created = str(body.get("createdDate") or "")
    title = str(body.get("caseTitle") or "").strip()
    if ex_app_id != "whisper":
        return JSONResponse(status_code=400, content={"error": "この履歴の名前は変更できません。"})
    if not team_id or not created or not title:
        return JSONResponse(status_code=400, content={"error": "案件名を指定してください。"})
    if len(title) > 200:
        return JSONResponse(status_code=400, content={"error": "案件名は200文字までです。"})
    if (
        team_id != COMMON_TEAM_ID
        and not _is_system_admin(claims)
        and not teams_store.can_read_team(team_id, user_id)
    ):
        return _forbidden("この案件の名前は変更できません。")
    updated = teams_store.rename_exapp_history_case(
        team_id,
        ex_app_id,
        created,
        user_id=user_id,
        tenant_id=_active_tenant_id(user_id, claims),
        case_title=title,
    )
    if not updated:
        return JSONResponse(status_code=404, content={"error": "案件が見つかりません。"})
    return JSONResponse(content={"history": updated})


@app.get("/exapps/artifact-carrier")
async def get_artifact_carrier(
    request: Request,
    objectKey: str = Query(default=""),
    s3Url: str = Query(default=""),
    format: str = Query(default=""),
) -> Response:
    """成果物のダウンロード URL を記載した「リンクファイル(.txt/.html)」を返す。

    LGWAN 端末は成果物本体へ直接アクセスできないため、URL を記したファイルを
    ダウンロードさせ、データ持ち出し経路でインターネット接続端末へ移して開く運用を支える。
    """
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"})

    key = (objectKey or "").strip()
    if not key and s3Url:
        key = objstore.key_from_url(s3Url) or ""
    if not key or not objstore.is_managed_key(key):
        return JSONResponse(status_code=400, content={"error": "オブジェクトキーが不正です"})

    # 所有者チェック（キーの user_hash セグメント一致。管理者は横断可）
    if not objstore.owns_key(key, user_id) and not _is_system_admin(claims):
        return _forbidden("このファイルにアクセスする権限がありません")

    url = objstore.presign_existing(key)
    if not url:
        return JSONResponse(status_code=404, content={"error": "ファイルが見つかりません"})

    display_name = objstore.filename_from_key(key)
    expiry = _carrier_expiry_text()

    fmt = (format or "").strip().lower()
    if fmt not in ("txt", "html"):
        fmt = "html" if ARTIFACT_CARRIER_FORMAT == "html" else "txt"

    if fmt == "html":
        body = _carrier_html(display_name, url, expiry)
        media_type = "text/html; charset=utf-8"
        carrier_name = f"{display_name}_link.html"
    else:
        body = _carrier_txt(display_name, url, expiry)
        media_type = "text/plain; charset=utf-8"
        carrier_name = f"{display_name}_link.txt"

    try:
        audit.record(
            request,
            action="file.carrier",
            usecase="exapp",
            output_text=f"{display_name} ({fmt})",
        )
    except Exception:  # noqa: BLE001
        pass

    ascii_name = objstore.sanitize_filename(carrier_name)
    disposition = (
        f'attachment; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(carrier_name)}"
    )
    return Response(
        content=body.encode("utf-8"),
        media_type=media_type,
        headers={"Content-Disposition": disposition},
    )


# ---------------------------------------------------------------------------
# おすすめアプリ（システム全体）
# ---------------------------------------------------------------------------
@app.get("/official-apps/runtime")
async def official_apps_runtime(request: Request) -> JSONResponse:
    """起動中の公式アプリ。おすすめ設定・棟の機能一覧の候補に使う。"""
    claims = _claims_from_request(request)
    if not _user_id(claims):
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    running = await _running_official_app_ids()
    return JSONResponse(
        content={
            "catalog": list(teams_store.OFFICIAL_CATALOG_EXAPP_IDS),
            "running": running,
        }
    )


@app.get("/recommended-apps")
async def get_recommended_apps(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _user_id(claims):
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    return JSONResponse(
        content={
            "exAppIds": teams_store.get_recommended_exapp_ids(),
            "availableIds": await _running_official_app_ids(),
        }
    )


@app.put("/recommended-apps")
async def put_recommended_apps(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _is_system_admin(claims):
        return _forbidden("おすすめアプリの設定はシステム管理者のみ可能です")
    body = await request.json()
    raw = body.get("exAppIds")
    if raw is not None and not isinstance(raw, list):
        return JSONResponse(status_code=400, content={"error": "exAppIds は配列です"})
    ids = teams_store.set_recommended_exapp_ids(
        [str(x) for x in (raw or [])]
    )
    return JSONResponse(
        content={
            "exAppIds": ids,
            "availableIds": await _running_official_app_ids(),
        }
    )


# ---------------------------------------------------------------------------
# テナント（棟）
# ---------------------------------------------------------------------------
def _can_admin_tenant(claims: dict[str, Any], tenant_id: str) -> bool:
    if _is_system_admin(claims):
        return True
    return teams_store.is_tenant_admin(tenant_id, _user_id(claims))


@app.get("/me/tenants")
async def get_my_tenants(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    # 真のマルチテナント運用では、ログインだけで棟を自動付与しない。
    # 棟は利用者登録時に指定するか、後から招待で付ける。
    mine = {
        t["tenantId"]: t for t in teams_store.list_tenants_for_user(user_id)
    }
    if _is_system_admin(claims):
        tenants = []
        for t in teams_store.list_tenants():
            extra = mine.get(t["tenantId"], {})
            tenants.append(
                {
                    **t,
                    "role": extra.get("role") or "admin",
                    "isAdmin": True,
                }
            )
    else:
        tenants = list(mine.values())
    return JSONResponse(
        content={
            "tenants": tenants,
            "activeTenantId": _active_tenant_id(user_id, claims),
            "isSystemAdmin": _is_system_admin(claims),
        }
    )


@app.put("/me/tenants/active")
async def set_my_active_tenant(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    body = await request.json()
    tenant_id = (body.get("tenantId") or "").strip()
    if not tenant_id:
        return JSONResponse(status_code=400, content={"error": "tenantId は必須です"})
    err = teams_store.set_active_tenant_id(
        user_id, tenant_id, allow_any=_is_system_admin(claims)
    )
    if err:
        return JSONResponse(status_code=403, content={"error": err})
    return JSONResponse(content={"activeTenantId": tenant_id})


@app.get("/tenants/feature-apps")
async def list_tenant_feature_apps(request: Request) -> JSONResponse:
    """機能設定のチェックに足す、共通チームの公開アプリ。"""
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    if not _is_system_admin(claims) and not any(
        t.get("isAdmin") for t in teams_store.list_tenants_for_user(user_id)
    ):
        return _forbidden()
    apps = [
        app
        for app in teams_store.list_common_feature_apps()
        if app["id"] not in ADMIN_ONLY_EXAPP_IDS
    ]
    return JSONResponse(content={"apps": apps})


@app.get("/tenants")
async def list_tenants(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "Unauthorized"})
    if _is_system_admin(claims):
        tenants = teams_store.list_tenants()
    else:
        tenants = [
            t for t in teams_store.list_tenants_for_user(user_id) if t.get("isAdmin")
        ]
    return JSONResponse(content={"tenants": tenants})


@app.post("/tenants")
async def create_tenant(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _is_system_admin(claims):
        return _forbidden("棟の作成はシステム管理者のみ可能です")
    body = await request.json()
    name = (body.get("tenantName") or "").strip()
    if not name:
        return JSONResponse(status_code=400, content={"error": "tenantName は必須です"})
    features = body.get("features")
    if features is not None and not isinstance(features, dict):
        return JSONResponse(status_code=400, content={"error": "features はオブジェクトです"})
    tenant = teams_store.create_tenant(name, features=features)
    return JSONResponse(content=tenant)


@app.put("/tenants/{tenant_id}")
async def update_tenant(tenant_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_admin_tenant(claims, tenant_id):
        return _forbidden()
    body = await request.json()
    name = body.get("tenantName")
    features = body.get("features")
    if features is not None and not isinstance(features, dict):
        return JSONResponse(status_code=400, content={"error": "features はオブジェクトです"})
    tenant = teams_store.update_tenant(
        tenant_id, tenant_name=name, features=features
    )
    if not tenant:
        return JSONResponse(status_code=404, content={"error": "棟が見つかりません"})
    return JSONResponse(content=tenant)


@app.delete("/tenants/{tenant_id}")
async def delete_tenant(tenant_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _is_system_admin(claims):
        return _forbidden("棟の削除はシステム管理者のみ可能です")
    err = teams_store.delete_tenant(tenant_id)
    if err:
        return JSONResponse(status_code=400, content={"error": err})
    return JSONResponse(content={})


@app.get("/tenants/{tenant_id}/members")
async def list_tenant_members(tenant_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_admin_tenant(claims, tenant_id):
        return _forbidden()
    if not teams_store.get_tenant(tenant_id):
        return JSONResponse(status_code=404, content={"error": "棟が見つかりません"})
    return JSONResponse(
        content={"members": teams_store.list_tenant_memberships(tenant_id)}
    )


@app.post("/tenants/{tenant_id}/members")
async def invite_tenant_member(tenant_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_admin_tenant(claims, tenant_id):
        return _forbidden()
    if not teams_store.get_tenant(tenant_id):
        return JSONResponse(status_code=404, content={"error": "棟が見つかりません"})
    body = await request.json()
    email = teams_store.normalize_email(body.get("email") or body.get("userId"))
    if not email:
        return JSONResponse(status_code=400, content={"error": "email は必須です"})
    tenant = teams_store.get_tenant(tenant_id)
    default_role = (
        teams_store.TENANT_ROLE_SHARED
        if tenant and tenant["kind"] == teams_store.TENANT_KIND_SHARED
        else teams_store.TENANT_ROLE_GUEST
    )
    role = (body.get("role") or default_role).strip()
    member = teams_store.upsert_tenant_membership(
        tenant_id,
        email,
        role=role,
        is_admin=bool(body.get("isAdmin")),
    )
    return JSONResponse(content=member)


@app.put("/tenants/{tenant_id}/members/{user_id}")
async def update_tenant_member(
    tenant_id: str, user_id: str, request: Request
) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_admin_tenant(claims, tenant_id):
        return _forbidden()
    body = await request.json()
    current = teams_store.get_tenant_membership(tenant_id, user_id)
    if not current:
        return JSONResponse(status_code=404, content={"error": "メンバーが見つかりません"})
    member = teams_store.upsert_tenant_membership(
        tenant_id,
        user_id,
        role=body.get("role") or current["role"],
        is_admin=bool(body.get("isAdmin", current["isAdmin"])),
    )
    return JSONResponse(content=member)


@app.delete("/tenants/{tenant_id}/members/{user_id}")
async def remove_tenant_member(
    tenant_id: str, user_id: str, request: Request
) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_admin_tenant(claims, tenant_id):
        return _forbidden()
    teams_store.remove_tenant_membership(tenant_id, user_id)
    return JSONResponse(content={})


# ---------------------------------------------------------------------------
# チーム管理 (Team Access Control API)
# ---------------------------------------------------------------------------
@app.get("/teams", response_model=None)
async def list_teams(request: Request) -> dict[str, Any] | JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if _is_system_admin(claims):
        teams = teams_store.list_teams()
    else:
        by_id: dict[str, dict[str, Any]] = {}
        for t in teams_store.list_teams_for_admin(user_id):
            by_id[t["teamId"]] = t
        for t in teams_store.list_teams_for_tenant_admin(user_id):
            by_id[t["teamId"]] = t
        teams = list(by_id.values())
    # 管理者ツールは管理一覧から除外。共通アプリはスーパー管理者と
    # その棟の管理者だけが一覧へ出す。活性棟が取れなければ既定の棟には落とさない。
    if not user_id:
        return JSONResponse(status_code=400, content={"error": "棟が指定されていません"})
    active = _active_tenant_id(user_id, claims)
    if _has_no_tenant(active):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    if _is_system_admin(claims):
        teams = [t for t in teams if t["teamId"] != ADMIN_TEAM_ID]
        teams.sort(key=lambda t: (0 if t["teamId"] == COMMON_TEAM_ID else 1, t.get("teamName", "")))
    else:
        keep_common = teams_store.is_tenant_admin_of_team(user_id, COMMON_TEAM_ID)
        teams = [
            t
            for t in teams
            if t["teamId"] != ADMIN_TEAM_ID
            and (t["teamId"] != COMMON_TEAM_ID or keep_common)
        ]
    teams = [
        t
        for t in teams
        if teams_store.team_visible_in_tenant(t["teamId"], active)
    ]
    return {"teams": teams, "lastEvaluatedKey": None}


@app.post("/teams")
async def create_team(request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    body = await request.json()
    team_name = body.get("teamName", "")
    admin_email = body.get("teamAdminEmail", "")
    parent_team_id = (body.get("parentTeamId") or "").strip() or None
    tenant_id = (body.get("tenantId") or "").strip() or None
    if not team_name or not admin_email:
        return JSONResponse(
            status_code=400, content={"error": "teamName と teamAdminEmail は必須です"}
        )
    if not tenant_id and parent_team_id:
        parent = teams_store.get_team(parent_team_id)
        tenant_id = (parent or {}).get("tenantId") or None
    if not tenant_id:
        if not user_id:
            return JSONResponse(
                status_code=400, content={"error": "棟が指定されていません"}
            )
        tenant_id = _active_tenant_id(user_id, claims)
    if _has_no_tenant(tenant_id):
        return JSONResponse(status_code=403, content={"error": _NO_TENANT_MESSAGE})
    if not _is_system_admin(claims) and not (
        user_id and teams_store.is_tenant_admin(tenant_id, user_id)
    ):
        return _forbidden("チーム作成はシステム管理者またはその棟の管理者のみ可能です")
    if tenant_id and not teams_store.get_tenant(tenant_id):
        return JSONResponse(status_code=400, content={"error": "棟が見つかりません"})
    parent_err = teams_store.validate_parent_team_id(
        None, parent_team_id, tenant_id=tenant_id
    )
    if parent_err:
        return JSONResponse(status_code=400, content={"error": parent_err})
    try:
        team = teams_store.create_team(
            team_name, admin_email, parent_team_id, tenant_id=tenant_id
        )
    except ValueError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    # 新規チームには「ナレッジ検索」のみ自動登録。
    # タグ管理・登録・管理は専用ページ /knowledge（スコープ選択）で行う。
    teams_store.create_exapp(team["teamId"], _team_rag_search_app(team_name))
    return JSONResponse(content=team)


@app.get("/teams/{team_id}")
async def get_team(team_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    team = teams_store.get_team(team_id)
    if not team:
        return JSONResponse(status_code=404, content={"error": "チームが見つかりません"})
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    return JSONResponse(content=team)


@app.get("/teams/{team_id}/raw")
async def get_team_raw(team_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    team = teams_store.get_team(team_id)
    if not team:
        return JSONResponse(status_code=404, content={"error": "チームが見つかりません"})
    team["users"] = teams_store.list_team_users(team_id)
    team["exApps"] = teams_store.list_team_exapps(team_id)
    # raw はフロントで文字列として扱われるため JSON 文字列で返す
    return JSONResponse(content=json.dumps(team, ensure_ascii=False))


@app.put("/teams/{team_id}")
async def update_team(team_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if team_id in (COMMON_TEAM_ID, ADMIN_TEAM_ID):
        return _forbidden("固定チームの名称は変更できません")
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    body = await request.json()
    parent_team_id = body.get("parentTeamId") if "parentTeamId" in body else ...
    if parent_team_id is not ...:
        current = teams_store.get_team(team_id)
        parent_err = teams_store.validate_parent_team_id(
            team_id,
            (parent_team_id or "").strip() or None,
            tenant_id=(current or {}).get("tenantId"),
        )
        if parent_err:
            return JSONResponse(status_code=400, content={"error": parent_err})
    team = teams_store.update_team(team_id, body.get("teamName", ""), parent_team_id)
    if not team:
        return JSONResponse(status_code=404, content={"error": "チームが見つかりません"})
    return JSONResponse(content=team)


@app.delete("/teams/{team_id}")
async def delete_team(team_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if team_id in (COMMON_TEAM_ID, ADMIN_TEAM_ID):
        return _forbidden("固定チームは削除できません")
    if not _is_system_admin(claims):
        return _forbidden("チーム削除はシステム管理者のみ可能です")
    teams_store.delete_team(team_id)
    # このチームの RAG ナレッジ(Qdrant スコープ)も消去する（ベストエフォート）
    try:
        base = RAG_APP_URL.rsplit("/invoke", 1)[0]
        async with httpx.AsyncClient(timeout=10) as client:
            await client.post(
                f"{base}/clear_scope",
                json={"scope": team_id},
                headers={
                    "x-api-key": RAG_API_KEY,
                    # システム操作として scope をバインドして署名
                    **intauth.signed_headers("system", "", team_id),
                },
            )
    except httpx.HTTPError as e:
        print(f"[teams] チームのナレッジ消去に失敗（残存の可能性）: {e}")
    return JSONResponse(content={})


# ---- メンバー管理 ----
def _can_manage_team(claims: dict[str, Any], team_id: str) -> bool:
    user_id = _user_id(claims)
    return (
        _is_system_admin(claims)
        or teams_store.is_team_admin(team_id, user_id)
        or teams_store.is_tenant_admin_of_team(user_id, team_id)
    )


@app.get("/teams/{team_id}/users")
async def list_team_users(team_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    return JSONResponse(
        content={"teamUsers": teams_store.list_team_users(team_id), "lastEvaluatedKey": None}
    )


@app.get("/teams/{team_id}/users/{user_id}")
async def get_team_user(team_id: str, user_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    user = teams_store.get_team_user(team_id, user_id)
    if not user:
        return JSONResponse(status_code=404, content={"error": "メンバーが見つかりません"})
    return JSONResponse(content=user)


@app.post("/teams/{team_id}/users")
async def create_team_user(team_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    body = await request.json()
    email = teams_store.normalize_email(body.get("email", ""))
    if not email:
        return JSONResponse(status_code=400, content={"error": "email は必須です"})
    # 既存メンバーは追加ではなく明示的な「更新」で権限変更する（黙って上書きしない）
    if teams_store.get_team_user(team_id, email):
        return JSONResponse(
            status_code=409,
            content={
                "error": (
                    "このメールアドレスは既にこのチームのメンバーです。"
                    "権限の変更はメンバー一覧の更新から行ってください。"
                )
            },
        )
    is_primary = body.get("isPrimary")
    if is_primary is not None:
        is_primary = bool(is_primary)
    try:
        user = teams_store.create_team_user(
            team_id, email, bool(body.get("isAdmin")), is_primary
        )
    except ValueError as e:
        return JSONResponse(status_code=400, content={"error": str(e)})
    if user is None:
        return JSONResponse(status_code=409, content={"error": "既にメンバーです。"})
    return JSONResponse(content=user)


@app.put("/teams/{team_id}/users/{user_id}")
async def update_team_user(team_id: str, user_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    body = await request.json()
    is_admin = bool(body.get("isAdmin"))
    is_primary = body.get("isPrimary")
    if is_primary is not None:
        is_primary = bool(is_primary)
    # 最後の管理者を一般化しようとした場合はエラー
    if not is_admin and teams_store.is_team_admin(team_id, user_id):
        if teams_store.count_team_admins(team_id) <= 1:
            return JSONResponse(
                status_code=400,
                content={"error": "チーム管理者が0人になるため変更できません"},
            )
    user = teams_store.update_team_user(team_id, user_id, is_admin, is_primary)
    if not user:
        return JSONResponse(status_code=404, content={"error": "メンバーが見つかりません"})
    return JSONResponse(content=user)


@app.delete("/teams/{team_id}/users/{user_id}")
async def delete_team_user(team_id: str, user_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    if teams_store.is_team_admin(team_id, user_id) and teams_store.count_team_admins(
        team_id
    ) <= 1:
        return JSONResponse(
            status_code=400,
            content={"error": "チーム管理者が0人になるため削除できません"},
        )
    teams_store.delete_team_user(team_id, user_id)
    return JSONResponse(content={})


# ---- AI アプリ管理（チーム単位）----
@app.get("/teams/{team_id}/exapps")
async def list_team_exapps(team_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    return JSONResponse(
        content={
            "teamExApps": teams_store.list_team_exapps(team_id),
            "lastEvaluatedKey": None,
        }
    )


@app.get("/teams/{team_id}/exapps/{ex_app_id}")
async def find_exapp(team_id: str, ex_app_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    app_def = teams_store.get_exapp(team_id, ex_app_id)
    if not app_def:
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})
    # 管理者限定アプリ（監査ログ参照等）は非管理者に定義(apiKey含む)を返さない
    if ex_app_id in ADMIN_ONLY_EXAPP_IDS and not _is_system_admin(claims):
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})
    # 実行ページからの詳細取得: 共通 / システム管理者 / 所属・配下閲覧 が閲覧可
    if (
        team_id != COMMON_TEAM_ID
        and not _is_system_admin(claims)
        and not teams_store.can_read_team(team_id, user_id)
    ):
        return _forbidden()
    return JSONResponse(content=app_def)


@app.get("/teams/{team_id}/exapps/{ex_app_id}/raw")
async def get_exapp_raw(team_id: str, ex_app_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    app_def = teams_store.get_exapp(team_id, ex_app_id)
    if not app_def:
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})
    # raw はフロントで文字列として扱われるため JSON 文字列で返す
    return JSONResponse(content=json.dumps(app_def, ensure_ascii=False))


@app.post("/teams/{team_id}/exapps")
async def create_exapp(team_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    body = await request.json()
    return JSONResponse(content=teams_store.create_exapp(team_id, body))


@app.put("/teams/{team_id}/exapps/{ex_app_id}")
async def update_exapp(team_id: str, ex_app_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    body = await request.json()
    app_def = teams_store.update_exapp(team_id, ex_app_id, body)
    if not app_def:
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})
    return JSONResponse(content=app_def)


@app.post("/teams/{team_id}/exapps/{ex_app_id}/order")
async def move_exapp_order(team_id: str, ex_app_id: str, request: Request) -> JSONResponse:
    """チーム内の表示順を一つ上または下へ動かす。"""
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    body = await request.json()
    direction = body.get("direction")
    if direction not in ("up", "down"):
        return JSONResponse(
            status_code=400, content={"error": "direction は up または down です"}
        )
    app_def = teams_store.move_exapp_display_order(team_id, ex_app_id, direction)
    if not app_def:
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})
    return JSONResponse(content=app_def)


@app.delete("/teams/{team_id}/exapps/{ex_app_id}")
async def delete_exapp(team_id: str, ex_app_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    if not teams_store.delete_exapp(team_id, ex_app_id):
        return JSONResponse(
            status_code=400,
            content={"error": "組み込みアプリは削除できません。非表示にする場合は下書きにしてください"},
        )
    return JSONResponse(content={})


@app.post("/teams/{team_id}/exapps/{ex_app_id}/copy")
async def copy_exapp(team_id: str, ex_app_id: str, request: Request) -> JSONResponse:
    claims = _claims_from_request(request)
    if not _can_manage_team(claims, team_id):
        return _forbidden()
    body = await request.json()
    app_def = teams_store.copy_exapp(team_id, ex_app_id, body)
    if not app_def:
        return JSONResponse(status_code=404, content={"error": "AI アプリが見つかりません"})
    return JSONResponse(content=app_def)


def _delete_exapp_history_artifacts(histories: list[dict[str, Any]]) -> None:
    if not objstore.is_configured():
        return
    keys: list[str] = []
    for hist in histories:
        keys.extend(objstore.keys_from_artifacts(hist.get("artifacts")))
    if keys:
        objstore.delete_keys(keys)


@app.delete("/teams/{team_id}/exapps/{ex_app_id}/history")
async def delete_exapp_history(
    team_id: str,
    ex_app_id: str,
    request: Request,
    createdDate: str = Query(default=""),
    sessionId: str = Query(default=""),
) -> JSONResponse:
    """AI アプリの実行履歴を削除する（共通 / システム管理者 / 所属メンバー）。

    createdDate: 1 往復を削除。sessionId: その会話の全往復を削除。
    """
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if (
        team_id != COMMON_TEAM_ID
        and not _is_system_admin(claims)
        and not teams_store.can_read_team(team_id, user_id)
    ):
        return _forbidden()
    owner_id = None if _is_system_admin(claims) else user_id
    tenant_id = _active_tenant_id(user_id, claims)
    if sessionId:
        hists = teams_store.list_exapp_histories_by_session(
            team_id, ex_app_id, sessionId, owner_id, tenant_id
        )
        _delete_exapp_history_artifacts(hists)
        teams_store.delete_exapp_histories_by_session(
            team_id, ex_app_id, sessionId, owner_id, tenant_id
        )
        return JSONResponse(content={})
    if createdDate:
        hist = teams_store.get_exapp_history(
            team_id, ex_app_id, createdDate, owner_id, tenant_id, for_cleanup=True
        )
        if hist:
            _delete_exapp_history_artifacts([hist])
        teams_store.delete_exapp_history(
            team_id, ex_app_id, createdDate, owner_id, tenant_id
        )
    return JSONResponse(content={})


def _ledger_base() -> str:
    raw = LEDGER_APP_URL
    if raw.endswith("/invoke"):
        raw = raw[: -len("/invoke")]
    return raw.rstrip("/")


def _service_token_secret(request: Request) -> str:
    header = request.headers.get("authorization") or ""
    if not header.lower().startswith("bearer "):
        return ""
    return header.split(" ", 1)[1].strip()


def _ledger_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str], str]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if user_id:
        groups_str = ",".join(claims.get("groups") or [])
        tenant_id = _active_tenant_id(user_id, claims)
        team_ids = _user_team_ids_str(user_id)
    else:
        resolved = service_tokens.resolve(_service_token_secret(request))
        if not resolved:
            return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}, ""
        user_id = resolved["userId"]
        tenant_id = resolved["tenantId"]
        if not _identity_in(_tenant_member_ids(tenant_id), user_id):
            return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}, ""
        # トークンは台帳の読み書きだけ。システム管理者の権限は載せない。
        groups_str = "UserGroup"
        ids = teams_store.filter_team_ids_for_tenant(
            teams_store.list_effective_team_ids_for_user(user_id), tenant_id
        )
        team_ids = ",".join(ids)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-scope": tenant_id,
        **intauth.signed_headers(user_id, groups_str, tenant_id, team_ids),
    }
    return None, headers, tenant_id


def _foreign_ledger_grants(body: bytes, tenant_id: str) -> JSONResponse | None:
    if not body:
        return None
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or "grants" not in data:
        return None
    grants = data.get("grants") or []
    if not isinstance(grants, list):
        return None
    allowed = _tenant_team_ids(tenant_id)
    foreign = [
        str(item.get("team_id") or "")
        for item in grants
        if isinstance(item, dict) and str(item.get("team_id") or "") not in allowed
    ]
    if foreign:
        return JSONResponse(status_code=400, content={"error": "そのチームはこの棟にありません"})
    return None


async def _proxy_ledger(request: Request, suffix: str) -> Response:
    err, headers, tenant_id = _ledger_headers(request)
    if err:
        return err
    body = await request.body()
    if request.method in ("POST", "PATCH") and (
        suffix in ("/ledgers",) or (suffix.startswith("/ledgers/") and suffix.count("/") == 2)
    ):
        blocked = _foreign_ledger_grants(body, tenant_id)
        if blocked:
            return blocked
    url = _ledger_base() + suffix
    if request.url.query:
        url = f"{url}?{request.url.query}"
    content_type = request.headers.get("content-type")
    if content_type:
        headers["Content-Type"] = content_type
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            res = await client.request(request.method, url, headers=headers, content=body)
    except httpx.HTTPError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "enabled": False,
                "error": (
                    "台帳サービスに接続できませんでした。"
                    "有効化するには `docker compose --profile ledger up -d` "
                    "または `COMPOSE_PROFILES=ledger` を設定してください。"
                    f"（詳細: {exc}）"
                ),
            },
        )
    media = (res.headers.get("content-type") or "application/json").split(";")[0]
    if suffix == "/config" and res.status_code == 200:
        try:
            data = res.json()
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            data["teams"] = _admin_teams_list(tenant_id)
            return JSONResponse(data)
    return Response(content=res.content, status_code=res.status_code, media_type=media)


@app.api_route("/ledger", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def ledger_root(request: Request) -> Response:
    return await _proxy_ledger(request, "")


@app.api_route("/ledger/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def ledger_proxy(path: str, request: Request) -> Response:
    return await _proxy_ledger(request, "/" + path.lstrip("/"))


# ---------------------------------------------------------------------------
# 文書比較(/docdiff)。監査にはファイル名だけを残し、本文は残さない。
# ---------------------------------------------------------------------------
def _docdiff_base() -> str:
    raw = DOC_DIFF_APP_URL
    if raw.endswith("/invoke"):
        raw = raw[: -len("/invoke")]
    return raw.rstrip("/")


async def _proxy_docdiff(request: Request, suffix: str) -> Response:
    err, headers, _tenant_id = _ledger_headers(request)
    if err:
        return err
    body = await request.body()
    url = _docdiff_base() + suffix
    if request.url.query:
        url = f"{url}?{request.url.query}"
    content_type = request.headers.get("content-type")
    if content_type:
        headers["Content-Type"] = content_type
    try:
        async with httpx.AsyncClient(timeout=240.0) as client:
            res = await client.request(request.method, url, headers=headers, content=body)
    except httpx.HTTPError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "enabled": False,
                "error": (
                    "文書比較サービスに接続できませんでした。"
                    "有効化するには `docker compose --profile docdiff up -d` "
                    "または `COMPOSE_PROFILES=docdiff` を設定してください。"
                    f"（詳細: {exc}）"
                ),
            },
        )
    if request.method == "POST" and res.status_code == 200 and (
        suffix.endswith("/run") or suffix.endswith("/rerun")
    ):
        try:
            data = res.json()
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            try:
                audit.record(
                    request,
                    action="docdiff.compare",
                    exAppId="docdiff",
                    input_text=f"{data.get('oldName') or ''} / {data.get('newName') or ''}",
                    output_text="",
                    status=res.status_code,
                )
            except Exception:  # noqa: BLE001
                pass
    media = (res.headers.get("content-type") or "application/json").split(";")[0]
    response = Response(content=res.content, status_code=res.status_code, media_type=media)
    disposition = res.headers.get("content-disposition")
    if disposition:
        response.headers["Content-Disposition"] = disposition
    return response


@app.api_route("/docdiff/{path:path}", methods=["GET", "POST", "PATCH", "DELETE"])
async def docdiff_proxy(path: str, request: Request) -> Response:
    return await _proxy_docdiff(request, "/" + path.lstrip("/"))


# ---------------------------------------------------------------------------
# 保育所入所選考(/hoiku)。監査には案件名と件数だけを残し、児童の中身は残さない。
# ---------------------------------------------------------------------------
def _hoiku_base() -> str:
    raw = HOIKU_APP_URL
    if raw.endswith("/invoke"):
        raw = raw[: -len("/invoke")]
    return raw.rstrip("/")


async def _proxy_hoiku(request: Request, suffix: str) -> Response:
    err, headers, _tenant_id = _ledger_headers(request)
    if err:
        return err
    body = await request.body()
    url = _hoiku_base() + suffix
    if request.url.query:
        url = f"{url}?{request.url.query}"
    content_type = request.headers.get("content-type")
    if content_type:
        headers["Content-Type"] = content_type
    try:
        async with httpx.AsyncClient(timeout=240.0) as client:
            res = await client.request(request.method, url, headers=headers, content=body)
    except httpx.HTTPError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "enabled": False,
                "error": (
                    "保育所入所選考サービスに接続できませんでした。"
                    "有効化するには `docker compose --profile hoiku up -d` "
                    "または `COMPOSE_PROFILES=hoiku` を設定してください。"
                    f"（詳細: {exc}）"
                ),
            },
        )
    if request.method == "POST" and res.status_code == 200 and suffix.endswith("/match"):
        try:
            data = res.json()
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            try:
                audit.record(
                    request,
                    action="hoiku.match",
                    exAppId="hoiku",
                    input_text=str(data.get("title") or ""),
                    output_text=f"{data.get('assigned') or 0}/{data.get('applied') or 0}",
                    status=res.status_code,
                )
            except Exception:  # noqa: BLE001
                pass
    media = (res.headers.get("content-type") or "application/json").split(";")[0]
    response = Response(content=res.content, status_code=res.status_code, media_type=media)
    disposition = res.headers.get("content-disposition")
    if disposition:
        response.headers["Content-Disposition"] = disposition
    return response


@app.api_route("/hoiku/{path:path}", methods=["GET", "POST", "PATCH", "DELETE"])
async def hoiku_proxy(path: str, request: Request) -> Response:
    return await _proxy_hoiku(request, "/" + path.lstrip("/"))


# ---------------------------------------------------------------------------
# 公用文点検(/kouyoubun)。監査には案件名と件数だけを残し、本文は残さない。
# ---------------------------------------------------------------------------
def _kouyoubun_base() -> str:
    raw = KOYOUBUN_APP_URL
    if raw.endswith("/invoke"):
        raw = raw[: -len("/invoke")]
    return raw.rstrip("/")


async def _proxy_kouyoubun(request: Request, suffix: str) -> Response:
    err, headers, _tenant_id = _ledger_headers(request)
    if err:
        return err
    body = await request.body()
    url = _kouyoubun_base() + suffix
    if request.url.query:
        url = f"{url}?{request.url.query}"
    content_type = request.headers.get("content-type")
    if content_type:
        headers["Content-Type"] = content_type
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            res = await client.request(request.method, url, headers=headers, content=body)
    except httpx.HTTPError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "enabled": False,
                "error": (
                    "公用文点検サービスに接続できませんでした。"
                    "有効化するには `docker compose --profile kouyoubun up -d` "
                    "または `COMPOSE_PROFILES=kouyoubun` を設定してください。"
                    f"（詳細: {exc}）"
                ),
            },
        )
    if request.method == "POST" and res.status_code == 200 and (
        suffix.endswith("/inspect") or suffix.endswith("/fix")
    ):
        try:
            data = res.json()
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            summary = data.get("summary") or {}
            try:
                audit.record(
                    request,
                    action="kouyoubun.fix" if suffix.endswith("/fix") else "kouyoubun.inspect",
                    exAppId="kouyoubun",
                    input_text=(
                        f"{data.get('title') or ''} / {data.get('sourceName') or ''} / "
                        f"必須 {summary.get('必須', 0)} 推奨 {summary.get('推奨', 0)} "
                        f"判断 {summary.get('判断', 0)}"
                    ),
                    output_text="",
                    status=res.status_code,
                )
            except Exception:  # noqa: BLE001
                pass
    media = (res.headers.get("content-type") or "application/json").split(";")[0]
    response = Response(content=res.content, status_code=res.status_code, media_type=media)
    disposition = res.headers.get("content-disposition")
    if disposition:
        response.headers["Content-Disposition"] = disposition
    return response


@app.api_route("/kouyoubun/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def kouyoubun_proxy(path: str, request: Request) -> Response:
    return await _proxy_kouyoubun(request, "/" + path.lstrip("/"))


# ---------------------------------------------------------------------------
# メール専用ページ(/mail)。パスワード、件名、本文は監査に残さない。
# 送信の成否では To / Cc / Bcc を残す。
# ---------------------------------------------------------------------------
def _mail_base() -> str:
    raw = MAIL_APP_URL
    if raw.endswith("/invoke"):
        raw = raw[: -len("/invoke")]
    return raw.rstrip("/")


def _mail_model_id() -> str:
    chosen = (os.environ.get("MAIL_MODEL") or "").strip()
    return chosen or (os.environ.get("DEFAULT_MODEL") or "qwen2.5:7b").strip()


def _mail_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str], str]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}, ""
    tenant_id = _active_tenant_id(user_id, claims)
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-scope": tenant_id,
        **intauth.signed_headers(user_id, groups_str, tenant_id, team_ids),
    }
    return None, headers, tenant_id


def _mail_json(body: bytes) -> dict[str, Any]:
    if not body:
        return {}
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _mail_addresses(value: Any) -> str:
    if isinstance(value, str):
        items = [part.strip() for part in value.replace(";", ",").split(",")]
    elif isinstance(value, list):
        items = [str(part).strip() for part in value]
    else:
        items = []
    clean = [item[:320] for item in items if item]
    return ", ".join(clean)


def _mail_recipients(data: dict[str, Any]) -> str:
    return (
        f"To: {_mail_addresses(data.get('to'))}\n"
        f"Cc: {_mail_addresses(data.get('cc'))}\n"
        f"Bcc: {_mail_addresses(data.get('bcc'))}"
    )


def _mail_action(method: str, suffix: str) -> str:
    if method == "POST" and suffix == "/accounts":
        return "mail.account.create"
    if method == "DELETE" and suffix.count("/") == 2 and suffix.startswith("/accounts/"):
        return "mail.account.delete"
    if method == "POST" and suffix.endswith("/send") and "/accounts/" in suffix:
        return "mail.send"
    return ""


def _mail_audit(request: Request, action: str, status: int, detail: str) -> None:
    try:
        audit.record(
            request,
            action=action,
            usecase="/mail",
            exAppId="mail",
            status=status,
            input_text=detail,
        )
    except Exception:  # noqa: BLE001
        print("[mail] 監査ログの記録に失敗")


def _mail_model_denied(claims: dict[str, Any]) -> str | None:
    model_id = _mail_model_id()
    tenant_id = _active_tenant_id(_user_id(claims), claims)
    if policy.is_model_allowed(
        _user_scope_ids(claims), _is_system_admin(claims), model_id, tenant_id
    ):
        return None
    return f"モデル「{model_id}」の利用は許可されていません（管理者にお問い合わせください）。"


def _mail_send_account_id(suffix: str) -> str:
    parts = [part for part in suffix.split("/") if part]
    if len(parts) != 3 or parts[0] != "accounts" or parts[2] != "send":
        return ""
    account_id = parts[1]
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", account_id):
        return ""
    return account_id


async def _mail_prepare_attachments(
    request: Request,
    headers: dict[str, str],
    suffix: str,
    data: dict[str, Any],
    body: bytes,
) -> tuple[dict[str, Any], bytes] | JSONResponse:
    """アップロード済みのキーを、アカウント設定に従って添付か本文リンクにする。"""
    if not data.get("attachments"):
        return data, body
    account_id = _mail_send_account_id(suffix)
    if not account_id:
        return JSONResponse(status_code=400, content={"error": "アカウントの指定が不正です"})
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            res = await client.get(f"{_mail_base()}/accounts", headers=headers)
    except httpx.HTTPError:
        return JSONResponse(status_code=503, content={"error": "添付の設定を確認できませんでした"})
    if res.status_code != 200:
        return JSONResponse(status_code=503, content={"error": "添付の設定を確認できませんでした"})
    accounts = _mail_json(res.content).get("accounts")
    mode = ""
    if isinstance(accounts, list):
        for item in accounts:
            if isinstance(item, dict) and item.get("id") == account_id:
                mode = str(item.get("attachmentMode") or "file")
                break
    if not mode:
        return JSONResponse(status_code=404, content={"error": "アカウントが見つかりません"})
    user_id = headers.get("x-user-id") or ""
    expiry = min(mail_attach.link_ttl(), 7 * 24 * 3600)

    def share(name: str, blob: bytes) -> str:
        if not objstore.is_configured():
            raise ValueError("ダウンロード用の署名付きURLを作れませんでした")
        url, _key = objstore.put_and_presign(
            blob,
            filename=name,
            content_type=_guess_media_type(name) or None,
            user_id=user_id,
            expiry=expiry,
        )
        if not url:
            raise ValueError("ダウンロード用の署名付きURLを作れませんでした")
        return url

    try:
        prepared = mail_attach.prepare_send(
            data,
            mode=mode,
            files_dir=FILES_DIR,
            share=share,
        )
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return prepared, json.dumps(prepared, ensure_ascii=False).encode("utf-8")


async def _proxy_mail(request: Request, suffix: str) -> Response:
    err, headers, tenant_id = _mail_headers(request)
    if err:
        return err
    body = await request.body()
    data = _mail_json(body)
    action = _mail_action(request.method, suffix)
    claims = _claims_from_request(request)
    if request.method == "POST" and suffix.endswith("/chat"):
        denied = _mail_model_denied(claims)
        if denied:
            return JSONResponse(status_code=403, content={"error": denied})
        messages = data.get("messages") if isinstance(data.get("messages"), list) else []
        user_text = ""
        for item in reversed(messages):
            if isinstance(item, dict) and item.get("role") == "user":
                user_text = str(item.get("content") or "")
                break
        draft = data.get("draft") if isinstance(data.get("draft"), dict) else {}
        draft_text = "\n".join(
            str(draft.get(key) or "") for key in ("to", "cc", "subject", "body")
        )
        blocked, reason = ngwords.check(f"{user_text}\n{draft_text}", tenant_id)
        if blocked:
            _mail_audit(request, "input.blocked", 403, user_text)
            return JSONResponse(
                status_code=403,
                content={"error": reason or "入力に使用できない語句が含まれています。"},
            )
    if action == "mail.send":
        recipients = _mail_recipients(data)
        prepared = await _mail_prepare_attachments(request, headers, suffix, data, body)
        if isinstance(prepared, JSONResponse):
            _mail_audit(request, action, prepared.status_code, recipients)
            return prepared
        data, body = prepared
        blocked, reason = ngwords.check(
            f"{data.get('subject') or ''}\n{data.get('body') or ''}", tenant_id
        )
        if blocked:
            _mail_audit(request, "mail.send", 403, recipients)
            return JSONResponse(
                status_code=403,
                content={"error": reason or "入力に使用できない語句が含まれています。"},
            )
    url = _mail_base() + suffix
    if request.url.query:
        url = f"{url}?{request.url.query}"
    content_type = request.headers.get("content-type")
    if content_type:
        headers["Content-Type"] = content_type
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            res = await client.request(request.method, url, headers=headers, content=body)
    except httpx.HTTPError as exc:
        if action == "mail.send":
            _mail_audit(request, action, 503, _mail_recipients(data))
        elif action:
            _mail_audit(request, action, 503, "")
        return JSONResponse(
            status_code=503,
            content={
                "enabled": False,
                "error": (
                    "メールサービスに接続できませんでした。"
                    "有効化するには `docker compose --profile mail up -d` "
                    "または `COMPOSE_PROFILES=mail` を設定してください。"
                    f"（詳細: {exc}）"
                ),
            },
        )
    if action == "mail.send":
        _mail_audit(request, action, res.status_code, _mail_recipients(data))
    elif action == "mail.account.create":
        email = str(data.get("email") or "")[:320]
        account_id = ""
        if res.status_code < 300:
            created = _mail_json(res.content)
            account = created.get("account") if isinstance(created.get("account"), dict) else {}
            account_id = str(account.get("id") or "")
        _mail_audit(request, action, res.status_code, f"id={account_id} email={email}")
    elif action == "mail.account.delete":
        account_id = suffix.rsplit("/", 1)[-1]
        _mail_audit(request, action, res.status_code, f"id={account_id}")
    media = (res.headers.get("content-type") or "application/json").split(";")[0]
    response = Response(content=res.content, status_code=res.status_code, media_type=media)
    disposition = res.headers.get("content-disposition")
    if disposition:
        response.headers["Content-Disposition"] = disposition
    return response


@app.api_route("/mail", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def mail_root(request: Request) -> Response:
    return await _proxy_mail(request, "")


@app.api_route("/mail/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def mail_proxy(path: str, request: Request) -> Response:
    return await _proxy_mail(request, "/" + path.lstrip("/"))


# ---------------------------------------------------------------------------
# トーク専用ページ(/talk)。本文と添付の中身は監査に残さない。
# ---------------------------------------------------------------------------
def _talk_base() -> str:
    return talk_agent.service_base(TALK_APP_URL)


def _talk_model_id() -> str:
    return talk_agent.model_name()


async def _talk_display_name(user_id: str) -> str:
    try:
        profiles = await portal_login.member_profiles([user_id])
        name = str((profiles.get(user_id.lower()) or {}).get("name") or "").strip()
        if name:
            return name[:80]
    except Exception:  # noqa: BLE001
        print("[talk] 表示名の取得に失敗")
    return user_id


async def _talk_headers(
    request: Request, *, named: bool = False
) -> tuple[JSONResponse | None, dict[str, str], str, str]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}, "", ""
    tenant_id = _active_tenant_id(user_id, claims)
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-scope": tenant_id,
        **intauth.signed_headers(user_id, groups_str, tenant_id, team_ids),
    }
    if named:
        headers["x-user-name"] = quote(await _talk_display_name(user_id), safe="")
    return None, headers, tenant_id, user_id


def _talk_teams(user_id: str, claims: dict[str, Any]) -> list[dict[str, str]]:
    tenant_id = _active_tenant_id(user_id, claims)
    teams: list[dict[str, str]] = []
    for team in teams_store.list_teams_for_member(user_id):
        full = teams_store.get_team(team["teamId"])
        if not full or full.get("tenantId") != tenant_id:
            continue
        if team["teamId"] in (teams_store.COMMON_TEAM_ID, teams_store.ADMIN_TEAM_ID):
            continue
        teams.append(
            {"teamId": full["teamId"], "teamName": str(full.get("teamName") or full["teamId"])}
        )
    return teams


def _talk_audit(request: Request, action: str, status: int, detail: str) -> None:
    try:
        audit.record(
            request,
            action=action,
            usecase="/talk",
            exAppId="talk",
            status=status,
            input_text=detail[:500],
        )
    except Exception:  # noqa: BLE001
        print("[talk] 監査ログの記録に失敗")


def _talk_model_denied(claims: dict[str, Any]) -> str | None:
    model_id = _talk_model_id()
    tenant_id = _active_tenant_id(_user_id(claims), claims)
    if policy.is_model_allowed(
        _user_scope_ids(claims), _is_system_admin(claims), model_id, tenant_id
    ):
        return None
    return f"モデル「{model_id}」の利用は許可されていません（管理者にお問い合わせください）。"


def _talk_texts(data: dict[str, Any]) -> str:
    parts: list[str] = []
    for key in ("name", "body", "displayName"):
        if data.get(key):
            parts.append(str(data[key]))
    for item in data.get("files") or []:
        if isinstance(item, dict) and item.get("filename"):
            parts.append(str(item["filename"]))
    payload = data.get("payload")
    if isinstance(payload, dict):
        parts.append(json.dumps(payload, ensure_ascii=False))
    return "\n".join(parts)


def _talk_action(method: str, suffix: str) -> str:
    path = suffix.rstrip("/")
    if method == "POST" and path == "/rooms":
        return "talk.room.create"
    if method == "PATCH" and path.count("/") == 2 and path.startswith("/rooms/"):
        return "talk.room.rename"
    if method == "DELETE" and path.count("/") == 2 and path.startswith("/rooms/"):
        return "talk.room.delete"
    if method == "POST" and path.endswith("/bridge") and path.startswith("/rooms/"):
        return "talk.room.bridge"
    if method == "POST" and path.endswith("/members") and path.startswith("/rooms/"):
        return "talk.member.add"
    if method == "DELETE" and "/members/" in path:
        return "talk.member.remove"
    if method == "POST" and path.endswith("/messages"):
        return "talk.message.create"
    if method == "DELETE" and "/messages/" in path and path.startswith("/rooms/"):
        return "talk.message.delete"
    if method == "POST" and path.endswith("/cancel"):
        return "talk.proposal.cancel"
    return ""


def _talk_detail(action: str, suffix: str, data: dict[str, Any], payload: dict[str, Any]) -> str:
    room_id = ""
    parts = [part for part in suffix.split("/") if part]
    if len(parts) >= 2 and parts[0] == "rooms":
        room_id = parts[1]
    if action == "talk.room.create":
        room = payload.get("room") if isinstance(payload.get("room"), dict) else {}
        return f"room={room.get('id') or ''}"
    if action == "talk.message.create":
        message = payload.get("message") if isinstance(payload.get("message"), dict) else {}
        kind = str(message.get("kind") or "")
        attached = bool(message.get("attachments"))
        return f"room={room_id} kind={kind} attachment={int(attached)}"
    if action == "talk.message.delete":
        return f"room={room_id}"
    if action in {"talk.member.add", "talk.member.remove"}:
        return f"room={room_id}"
    if action == "talk.proposal.cancel":
        proposal = payload.get("proposal") if isinstance(payload.get("proposal"), dict) else {}
        return f"room={room_id} kind={proposal.get('kind') or ''}"
    if action in {"talk.room.delete", "talk.room.rename"}:
        return f"room={room_id}"
    if action == "talk.room.bridge":
        room = payload.get("room") if isinstance(payload.get("room"), dict) else {}
        return f"room={room_id} gateway={room.get('bridgeGateway') or ''}"
    return ""


def _talk_down(exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={
            "enabled": False,
            "error": (
                "トークに接続できませんでした。"
                "有効化するには `docker compose --profile talk up -d` "
                "または `COMPOSE_PROFILES=talk` を設定してください。"
                f"（詳細: {exc}）"
            ),
        },
    )


async def _talk_http(
    method: str,
    path: str,
    headers: dict[str, str],
    *,
    json_body: dict[str, Any] | None = None,
    content: bytes | None = None,
    content_type: str | None = None,
    internal: bool = False,
) -> httpx.Response:
    sent = dict(headers)
    if internal:
        sent["x-talk-internal"] = "1"
    if json_body is not None:
        sent["Content-Type"] = "application/json"
    elif content_type:
        sent["Content-Type"] = content_type
    async with httpx.AsyncClient(timeout=120.0) as client:
        return await client.request(
            method,
            _talk_base() + path,
            headers=sent,
            json=json_body,
            content=None if json_body is not None else content,
        )


async def _talk_up(base: str) -> bool:
    if not base:
        return False
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            res = await client.get(base + "/health")
        return res.status_code == 200
    except httpx.HTTPError:
        return False


def _talk_read_text(res: httpx.Response) -> str:
    if res.status_code >= 400:
        try:
            message = str(res.json().get("error") or "")
        except ValueError:
            message = ""
        return message or f"読めませんでした（{res.status_code}）"
    return res.text[:4000]


async def _talk_web_context(
    request: Request, room_messages: list[dict[str, Any]]
) -> tuple[list[dict[str, str]], str, str]:
    """エージェント宛の本文で Web を検索する。抜粋はモデル用で、部屋の発言にはしない。

    3 つ目は、モデルを呼ばずにそのまま返す失敗の文。空なら抜粋で答える。
    """
    query, history = talk_agent.web_search_request(room_messages)
    if not query:
        return [], talk_agent.format_web_context([]), ""
    if history and (len(query) < 12 or websearch.FOLLOWUP_RE.search(query)):
        query = await _web_search_rewrite(history, query)
    _user_id, tenant_id, _claims = _request_scope(request)
    denied = _ngword_denied(request, query, usecase="/talk")
    if denied:
        return [], talk_agent.format_web_context([], error=denied), ""
    query = _masked_prompt(query, tenant_id)
    try:
        audit.record(request, action="web_search", usecase="/talk", input_text=query)
    except Exception:  # noqa: BLE001
        pass
    try:
        passages = await websearch.search(query)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        print(f"[talk] web search failed: {status}")
        if status == 403:
            return [], "", (
                "Web検索の接続先が、APIキーの無い利用を拒否しました。"
                "FIRECRAWL_API_KEY を設定すると検索できます。"
            )
        return [], "", "Web検索の接続先がエラーを返したため、結果を取得できませんでした。"
    except Exception as exc:  # noqa: BLE001
        print(f"[talk] web search failed: {type(exc).__name__}")
        return [], "", "Web検索の接続先に届かなかったため、結果を取得できませんでした。"
    return passages, talk_agent.format_web_context(passages), ""


async def _talk_mcp_view(request: Request) -> dict[str, Any]:
    """依頼した人の、ノートブックで On の MCP。読めないときは空。"""
    empty: dict[str, Any] = {"tools": [], "notes": "", "firecrawl": False, "ok": False}
    err, service_headers = _procuretech_hearing_headers(request)
    if err:
        return empty
    base = talk_agent.service_base(NOTEBOOK_APP_URL)
    if not base or not await _talk_up(base):
        return empty
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.get(base + "/agent-tools", headers=service_headers)
    except httpx.HTTPError:
        return empty
    if res.status_code != 200:
        return empty
    try:
        data = res.json()
    except ValueError:
        return empty
    if not isinstance(data, dict):
        return empty
    data["ok"] = True
    return data


async def _talk_agent_reply(
    request: Request, headers: dict[str, str], room_id: str, *, web_search: bool = False
) -> dict[str, Any] | None:
    try:
        return await _talk_agent_reply_body(request, headers, room_id, web_search=web_search)
    finally:
        if room_id:
            try:
                await _talk_http(
                    "POST",
                    f"/rooms/{room_id}/agent-idle",
                    headers,
                    json_body={"searching": web_search},
                    internal=True,
                )
            except httpx.HTTPError:
                pass


async def _talk_agent_reply_body(
    request: Request, headers: dict[str, str], room_id: str, *, web_search: bool = False
) -> dict[str, Any] | None:
    try:
        listed = await _talk_http(
            "GET", f"/rooms/{room_id}/messages?limit=40", headers
        )
    except httpx.HTTPError:
        return None
    if listed.status_code != 200:
        return None
    try:
        room_messages = listed.json().get("messages") or []
    except ValueError:
        return None

    async def read_tool(name: str, args: dict[str, Any]) -> str:
        try:
            if name == "list_chosei_events":
                if not await _talk_up(talk_agent.service_base(CHOSEI_APP_URL)):
                    return "日程調整は止まっています。"
                err, service_headers = _chosei_headers(request)
                if err:
                    return "日程調整を読めませんでした。"
                base = talk_agent.service_base(CHOSEI_APP_URL)
                async with httpx.AsyncClient(timeout=30.0) as client:
                    res = await client.get(base + "/events", headers=service_headers)
                    if res.status_code >= 400:
                        return _talk_read_text(res)
                    try:
                        listed_events = res.json().get("events") or []
                    except ValueError:
                        return "日程調整を読めませんでした。"
                    summaries = []
                    for item in listed_events[:8]:
                        event_id = talk_agent.chosei_event_id(
                            item.get("id") if isinstance(item, dict) else ""
                        )
                        if not event_id:
                            continue
                        detail_res = await client.get(
                            base + f"/events/{event_id}", headers=service_headers
                        )
                        if detail_res.status_code >= 400:
                            continue
                        try:
                            summaries.append(talk_agent.participation_view(detail_res.json()))
                        except ValueError:
                            continue
                if not summaries:
                    return "見られる日程はありません。"
                return json.dumps({"events": summaries}, ensure_ascii=False)
            if name == "get_chosei_event":
                event_id = talk_agent.chosei_event_id(args.get("eventId"))
                if not event_id:
                    return "日程の ID がありません。"
                if not await _talk_up(talk_agent.service_base(CHOSEI_APP_URL)):
                    return "日程調整は止まっています。"
                err, service_headers = _chosei_headers(request)
                if err:
                    return "日程調整を読めませんでした。"
                base = talk_agent.service_base(CHOSEI_APP_URL)
                async with httpx.AsyncClient(timeout=30.0) as client:
                    listed_res = await client.get(base + "/events", headers=service_headers)
                    if listed_res.status_code >= 400:
                        return _talk_read_text(listed_res)
                    try:
                        visible = {
                            str(item.get("id") or "")
                            for item in (listed_res.json().get("events") or [])
                            if isinstance(item, dict)
                        }
                    except ValueError:
                        return "日程調整を読めませんでした。"
                    if event_id not in visible:
                        return "その日程は見られません。"
                    res = await client.get(base + f"/events/{event_id}", headers=service_headers)
                if res.status_code >= 400:
                    return _talk_read_text(res)
                try:
                    detail = res.json()
                except ValueError:
                    return "日程調整を読めませんでした。"
                return json.dumps(talk_agent.participation_view(detail), ensure_ascii=False)
            if name == "list_ledgers":
                if not await _talk_up(talk_agent.service_base(LEDGER_APP_URL)):
                    return "台帳は止まっています。"
                err, service_headers, _tenant = _ledger_headers(request)
                if err:
                    return "台帳を読めませんでした。"
                async with httpx.AsyncClient(timeout=30.0) as client:
                    res = await client.get(
                        talk_agent.service_base(LEDGER_APP_URL) + "/ledgers",
                        headers=service_headers,
                    )
                return _talk_read_text(res)
            if name == "get_ledger":
                ledger_id = str(args.get("ledgerId") or "").strip()
                if not ledger_id:
                    return "台帳の ID がありません。"
                err, service_headers, _tenant = _ledger_headers(request)
                if err:
                    return "台帳を読めませんでした。"
                async with httpx.AsyncClient(timeout=30.0) as client:
                    res = await client.get(
                        talk_agent.service_base(LEDGER_APP_URL) + f"/ledgers/{ledger_id}",
                        headers=service_headers,
                    )
                return _talk_read_text(res)
        except httpx.HTTPError:
            return "読めませんでした。"
        return "その参照はできません。"

    async def available(kind: str) -> bool:
        bases = {
            "chosei_event": talk_agent.service_base(CHOSEI_APP_URL),
            "ledger_row": talk_agent.service_base(LEDGER_APP_URL),
            "task_issue": talk_agent.service_base(TASKLOG_APP_URL),
            "notebook_source": talk_agent.service_base(NOTEBOOK_APP_URL),
        }
        return await _talk_up(bases.get(kind, ""))

    passages: list[dict[str, str]] = []
    web_context = ""
    search_failure = ""
    mcp_view = await _talk_mcp_view(request)
    mcp_tools = mcp_view.get("tools") if isinstance(mcp_view.get("tools"), list) else []
    mcp_notes = str(mcp_view.get("notes") or "")
    if web_search and websearch.enabled():
        if mcp_view.get("ok") and mcp_view.get("firecrawl"):
            passages, web_context, search_failure = await _talk_web_context(request, room_messages)
        elif not mcp_view.get("ok"):
            web_context = (
                "Web検索は、ノートブックの MCP 設定を読めなかったため行っていません。"
                "検索したと書かず、その旨を伝えてください。"
            )
        else:
            web_context = (
                "Web検索はノートブックの MCP でオフです。"
                "検索したと書かず、オフであることを伝えてください。"
            )

    async def call_mcp(name: str, args: dict[str, Any]) -> str:
        err, service_headers = _procuretech_hearing_headers(request)
        if err:
            return "MCP を呼べませんでした。"
        base = talk_agent.service_base(NOTEBOOK_APP_URL)
        try:
            async with httpx.AsyncClient(timeout=50.0) as client:
                res = await client.post(
                    base + "/agent-tools/call",
                    headers=service_headers,
                    json={"name": name, "arguments": args},
                )
        except httpx.HTTPError:
            return "MCP の呼び出しに失敗しました。"
        if res.status_code >= 400:
            return "MCP の呼び出しに失敗しました。"
        try:
            body = res.json()
        except ValueError:
            return "MCP の応答を読めませんでした。"
        return str(body.get("text") or "") if isinstance(body, dict) else ""

    if search_failure:
        result = {"text": search_failure, "proposal": None}
    else:
        result = await talk_bridge.reply(
            room_messages,
            read_tool=read_tool,
            available=available,
            web_context=web_context,
            mcp_tools=mcp_tools,
            mcp_notes=mcp_notes,
            mcp_tool=call_mcp,
        )
    reply_text = talk_agent.with_sources(str(result.get("text") or ""), passages) or "返事を作れませんでした。"
    try:
        saved = await _talk_http(
            "POST",
            f"/rooms/{room_id}/agent-messages",
            headers,
            json_body={
                "body": reply_text,
                "proposal": result.get("proposal"),
            },
            internal=True,
        )
    except httpx.HTTPError:
        return None
    if saved.status_code >= 400:
        return None
    try:
        return saved.json().get("message")
    except ValueError:
        return None


def _talk_pii(tenant_id: str, text: str) -> dict[str, Any] | None:
    if not text.strip():
        return None
    try:
        from shared.pii_scan import format_warning_message, load_pii_settings, scan

        settings = load_pii_settings(tenant_id)
        found = scan(
            text,
            enable_ner=False,
            check_mynumber=bool(settings.get("check_mynumber", True)),
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[talk] 個人情報検査をスキップ: {exc}")
        return None
    categories = found.get("categories") or []
    if not categories:
        return None
    return {
        "warned": True,
        "categories": categories,
        "message": format_warning_message(found),
    }


async def _proxy_talk(request: Request, suffix: str) -> Response:
    if talk_access.client_blocked(suffix):
        return JSONResponse(status_code=403, content={"error": "この操作はできません"})
    named = request.method != "GET"
    err, headers, tenant_id, user_id = await _talk_headers(request, named=named)
    if err:
        return err
    body = await request.body()
    data = _mail_json(body)
    action = _talk_action(request.method, suffix)
    claims = _claims_from_request(request)
    if request.method == "POST" and suffix.rstrip("/").endswith("/messages"):
        if talk_agent.wants_agent(data.get("mentionIds") if isinstance(data.get("mentionIds"), list) else []):
            denied = _talk_model_denied(claims)
            if denied:
                return JSONResponse(status_code=403, content={"error": denied})
    if request.method in {"POST", "PATCH"}:
        creating = request.method == "POST" and suffix.rstrip("/") == "/rooms"
        adding = request.method == "POST" and suffix.rstrip("/").endswith("/members")
        if creating or adding:
            outsider = talk_access.outside_tenant(
                talk_access.member_ids_in(data, creating_room=creating),
                {row["userId"] for row in teams_store.list_tenant_memberships(tenant_id)},
            )
            if outsider:
                return JSONResponse(status_code=400, content={"error": outsider})
        blocked, reason = ngwords.check(_talk_texts(data), tenant_id)
        if blocked:
            _talk_audit(request, "input.blocked", 403, "")
            return JSONResponse(
                status_code=403,
                content={"error": reason or "入力に使用できない語句が含まれています。"},
            )
    content_type = request.headers.get("content-type")
    search_on = (
        request.method == "POST"
        and suffix.rstrip("/").endswith("/messages")
        and isinstance(data, dict)
        and bool(data.get("webSearch"))
        and websearch.enabled()
    )
    if isinstance(data, dict) and data.get("webSearch") and not search_on:
        data = {key: value for key, value in data.items() if key != "webSearch"}
        body = json.dumps(data, ensure_ascii=False).encode()
        content_type = "application/json"
    url_suffix = suffix
    if request.url.query:
        url_suffix = f"{suffix}?{request.url.query}"
    try:
        res = await _talk_http(
            request.method,
            url_suffix,
            headers,
            content=body,
            content_type=content_type,
        )
    except httpx.HTTPError as exc:
        if action:
            _talk_audit(request, action, 503, "")
        return _talk_down(exc)
    media = (res.headers.get("content-type") or "application/json").split(";")[0]
    payload: dict[str, Any] = {}
    if "json" in media:
        payload = _mail_json(res.content)
    if action:
        _talk_audit(request, action, res.status_code, _talk_detail(action, suffix, data, payload))
    if (
        res.status_code < 300
        and request.method == "POST"
        and suffix.rstrip("/").endswith("/messages")
        and isinstance(payload.get("message"), dict)
    ):
        message = payload["message"]
        scan = str(message.pop("scanText", "") or "")
        requested = bool(message.pop("agentRequested", False))
        warning = _talk_pii(tenant_id, f"{message.get('body') or ''}\n{scan}")
        if warning:
            payload["pii"] = warning
        if requested:
            agent_message = await _talk_agent_reply(
                request,
                headers,
                message.get("roomId") or "",
                web_search=search_on,
            )
            if agent_message:
                payload["agentMessage"] = agent_message
        return JSONResponse(status_code=res.status_code, content=payload)
    response = Response(content=res.content, status_code=res.status_code, media_type=media)
    disposition = res.headers.get("content-disposition")
    if disposition:
        response.headers["Content-Disposition"] = disposition
    return response


@app.get("/talk/directory")
async def talk_directory(request: Request) -> JSONResponse:
    err, _headers, tenant_id, user_id = await _talk_headers(request)
    if err:
        return err
    if not teams_store.get_tenant_membership(tenant_id, user_id):
        return JSONResponse(status_code=403, content={"error": "メンバーを表示できません"})
    rows = teams_store.list_tenant_memberships(tenant_id)
    profiles: dict[str, Any] = {}
    try:
        profiles = await portal_login.member_profiles([row["userId"] for row in rows])
    except Exception:  # noqa: BLE001
        print("[talk] 名簿の表示名を取得できませんでした")
    members = []
    for row in rows:
        uid = row["userId"]
        name = str((profiles.get(uid.lower()) or {}).get("name") or "").strip()
        members.append({"userId": uid, "displayName": name or uid})
    return JSONResponse(content={"members": members})


@app.get("/talk/teams")
async def talk_teams(request: Request) -> JSONResponse:
    err, _headers, _tenant_id, user_id = await _talk_headers(request)
    if err:
        return err
    claims = _claims_from_request(request)
    return JSONResponse(content={"teams": _talk_teams(user_id, claims)})


@app.post("/talk/rooms/{room_id}/proposals/{proposal_id}/confirm")
async def talk_confirm(room_id: str, proposal_id: str, request: Request) -> JSONResponse:
    err, headers, tenant_id, user_id = await _talk_headers(request, named=True)
    if err:
        return err
    try:
        current = await _talk_http(
            "GET", f"/rooms/{room_id}/proposals/{proposal_id}", headers
        )
    except httpx.HTTPError as exc:
        return _talk_down(exc)
    if current.status_code != 200:
        return JSONResponse(status_code=current.status_code, content=_mail_json(current.content))
    proposal = _mail_json(current.content).get("proposal")
    if not isinstance(proposal, dict):
        return JSONResponse(status_code=404, content={"error": "提案が見つかりません"})
    incoming = _mail_json(await request.body())
    payload = incoming.get("payload") if isinstance(incoming.get("payload"), dict) else proposal.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    blocked, reason = ngwords.check(json.dumps(payload, ensure_ascii=False), tenant_id)
    if blocked:
        _talk_audit(request, "input.blocked", 403, "")
        return JSONResponse(
            status_code=403,
            content={"error": reason or "入力に使用できない語句が含まれています。"},
        )
    kind = str(proposal.get("kind") or "")
    claims = _claims_from_request(request)

    async def begin() -> dict[str, Any] | None:
        res = await _talk_http(
            "POST",
            f"/rooms/{room_id}/proposals/{proposal_id}/begin",
            headers,
            json_body={"payload": payload},
            internal=True,
        )
        if res.status_code == 409:
            return None
        body = _mail_json(res.content)
        if res.status_code >= 400:
            raise RuntimeError(str(body.get("error") or "確認を始められませんでした"))
        saved = body.get("proposal")
        return saved if isinstance(saved, dict) else None

    async def finish(target_id: str, summary: str) -> None:
        res = await _talk_http(
            "POST",
            f"/rooms/{room_id}/proposals/{proposal_id}/finish",
            headers,
            json_body={"targetId": target_id, "summary": summary},
            internal=True,
        )
        if res.status_code >= 400:
            raise RuntimeError(str(_mail_json(res.content).get("error") or "記録に失敗しました"))

    async def abort() -> None:
        await _talk_http(
            "POST",
            f"/rooms/{room_id}/proposals/{proposal_id}/abort",
            headers,
            json_body={},
            internal=True,
        )

    async def perform(perform_kind: str, perform_payload: dict[str, Any]) -> tuple[str, str]:
        if perform_kind == "task_issue":
            allowed = {team["teamId"] for team in _talk_teams(user_id, claims)}
            if perform_payload.get("teamId") not in allowed:
                raise ValueError("課題の登録先チームを選んでください")

        async def post(service: str, method: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
            if service == "chosei":
                service_err, service_headers = _chosei_headers(request)
                base = talk_agent.service_base(CHOSEI_APP_URL)
            elif service == "ledger":
                service_err, service_headers, _tenant = _ledger_headers(request)
                base = talk_agent.service_base(LEDGER_APP_URL)
            elif service == "tasklog":
                service_err, service_headers = await _nishukan_headers(request)
                base = _tasklog_app_url("")
            elif service == "notebook":
                service_err, service_headers = _procuretech_hearing_headers(request)
                base = talk_agent.service_base(NOTEBOOK_APP_URL)
            else:
                raise RuntimeError("その提案は登録できません")
            if service_err:
                raise RuntimeError("認証が必要です")
            async with httpx.AsyncClient(timeout=60.0) as client:
                res = await client.request(method, base + path, headers=service_headers, json=body)
            saved = _mail_json(res.content)
            if res.status_code >= 400:
                raise RuntimeError(str(saved.get("error") or "登録に失敗しました"))
            return saved

        return await talk_exec.perform(perform_kind, perform_payload, post)

    if not talk_exec.should_perform(str(proposal.get("status") or "")):
        _talk_audit(request, "talk.proposal.confirm", 200, f"kind={kind}")
        return JSONResponse(content={"proposal": proposal, "performed": False})
    try:
        result = await talk_bridge.confirm(
            str(proposal.get("status") or ""),
            payload,
            perform,
            begin,
            finish,
            abort,
        )
    except (httpx.HTTPError, RuntimeError) as exc:
        return JSONResponse(status_code=502, content={"error": str(exc)})
    if not result.get("ok"):
        return JSONResponse(status_code=400, content={"error": result.get("error") or "登録に失敗しました"})
    _talk_audit(
        request,
        "talk.proposal.confirm",
        200,
        f"kind={kind} target={result.get('targetId') or ''}",
    )
    return JSONResponse(content={"ok": True, "performed": bool(result.get("performed")), "targetId": result.get("targetId") or ""})


@app.api_route("/talk", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def talk_root(request: Request) -> Response:
    return await _proxy_talk(request, "")


@app.api_route("/talk/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def talk_proxy(path: str, request: Request) -> Response:
    return await _proxy_talk(request, "/" + path.lstrip("/"))


# ---------------------------------------------------------------------------
# カレンダー専用ページ(/calendar)。連携 URL と予定の題名は監査に残さない。
# 公開フィードだけはログインなしで、トークンで返す。
# ---------------------------------------------------------------------------
_CALENDAR_TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,128}$")


def _calendar_base() -> str:
    raw = CALENDAR_APP_URL
    if raw.endswith("/invoke"):
        raw = raw[: -len("/invoke")]
    return raw.rstrip("/")


def _calendar_model_id() -> str:
    chosen = (os.environ.get("CALENDAR_MODEL") or "").strip()
    return chosen or (os.environ.get("DEFAULT_MODEL") or "qwen2.5:7b").strip()


def _calendar_headers(request: Request) -> tuple[JSONResponse | None, dict[str, str], str]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    if not user_id:
        return JSONResponse(status_code=401, content={"error": "認証が必要です"}), {}, ""
    tenant_id = _active_tenant_id(user_id, claims)
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    headers = {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-scope": tenant_id,
        **intauth.signed_headers(user_id, groups_str, tenant_id, team_ids),
    }
    return None, headers, tenant_id


def _calendar_identity(request: Request) -> dict[str, Any]:
    claims = _claims_from_request(request)
    user_id = _user_id(claims)
    return {
        "userId": user_id,
        "tenantId": _active_tenant_id(user_id, claims),
        "groups": list(claims.get("groups") or []),
        "name": claims.get("name") or user_id,
        "email": claims.get("email") or user_id,
        "systemAdmin": _is_system_admin(claims),
    }


def _calendar_claims(identity: dict[str, Any]) -> dict[str, Any]:
    groups = [str(item) for item in (identity.get("groups") or []) if item]
    if identity.get("systemAdmin") and "SystemAdminGroup" not in groups:
        groups.append("SystemAdminGroup")
    user_id = str(identity.get("userId") or "")
    return {
        "sub": user_id,
        "email": str(identity.get("email") or user_id),
        "name": str(identity.get("name") or user_id),
        "groups": groups,
    }


def _calendar_json(body: bytes) -> dict[str, Any]:
    if not body:
        return {}
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _calendar_action(method: str, suffix: str) -> str:
    if method == "POST" and suffix == "/sources":
        return "calendar.source.create"
    if method == "DELETE" and suffix.startswith("/sources/"):
        return "calendar.source.delete"
    if method == "GET" and suffix == "/feed":
        return "calendar.feed.issue"
    if method == "POST" and suffix == "/feed/rotate":
        return "calendar.feed.rotate"
    if method == "POST" and suffix == "/events":
        return "calendar.event.create"
    if method == "PATCH" and suffix.startswith("/events/"):
        return "calendar.event.update"
    if method == "DELETE" and suffix.startswith("/events/"):
        return "calendar.event.delete"
    return ""


def _calendar_audit(request: Request, action: str, status: int, detail: str) -> None:
    try:
        audit.record(
            request,
            action=action,
            usecase="/calendar",
            exAppId="calendar",
            status=status,
            input_text=detail,
        )
    except Exception:  # noqa: BLE001
        print("[calendar] 監査ログの記録に失敗")


def _calendar_model_denied(claims: dict[str, Any]) -> str | None:
    model_id = _calendar_model_id()
    tenant_id = _active_tenant_id(_user_id(claims), claims)
    if policy.is_model_allowed(
        _user_scope_ids(claims), _is_system_admin(claims), model_id, tenant_id
    ):
        return None
    return f"モデル「{model_id}」の利用は許可されていません（管理者にお問い合わせください）。"


def _calendar_feed_url(token: str, request: Request | None = None) -> str:
    if CALENDAR_PUBLIC_ENDPOINT:
        return f"{CALENDAR_PUBLIC_ENDPOINT}/feeds/{token}.ics"
    if request is not None:
        prefix = (request.headers.get("x-forwarded-prefix") or "/api").rstrip("/")
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
        proto = request.headers.get("x-forwarded-proto") or request.url.scheme
        if host:
            return f"{proto}://{host}{prefix}/calendar/feeds/{token}.ics"
    return f"/api/calendar/feeds/{token}.ics"


async def _calendar_get_json(url: str, headers: dict[str, str]) -> dict[str, Any] | None:
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            res = await client.get(url, headers=headers)
    except httpx.HTTPError:
        return None
    if res.status_code != 200:
        return None
    try:
        data = res.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _calendar_chosei_headers(claims: dict[str, Any]) -> dict[str, str]:
    user_id = _user_id(claims)
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    return {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-user-teams": _user_teams_header(user_id),
        "x-scope": COMMON_TEAM_ID,
        **intauth.signed_headers(user_id, groups_str, COMMON_TEAM_ID, team_ids),
    }


def _calendar_tasklog_headers(claims: dict[str, Any]) -> dict[str, str] | None:
    user_id = _user_id(claims)
    if not user_id:
        return None
    payload = _nishukan_access_payload(user_id, claims)
    raw = base64.b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).decode("ascii")
    scope = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    return {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-scope": scope,
        "x-tasklog-access": raw,
        **intauth.signed_headers(user_id, groups_str, scope, team_ids),
    }


def _calendar_lms_headers(claims: dict[str, Any]) -> dict[str, str] | None:
    user_id = _user_id(claims)
    payload = _lms_access_payload(user_id, claims)
    if payload is None:
        return None
    raw = base64.b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).decode("ascii")
    scope = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    groups_str = ",".join(claims.get("groups") or [])
    team_ids = _user_team_ids_str(user_id)
    return {
        "x-api-key": RAG_API_KEY,
        "x-user-id": user_id,
        "x-user-groups": groups_str,
        "x-user-tags": team_ids,
        "x-scope": scope,
        "x-lms-access": raw,
        **intauth.signed_headers(user_id, groups_str, scope, team_ids),
    }


async def _calendar_collect_overlay(claims: dict[str, Any]) -> list[dict[str, Any]]:
    user_id = _user_id(claims)
    events: list[dict[str, Any]] = []
    listed = await _calendar_get_json(_chosei_app_url("/events"), _calendar_chosei_headers(claims))
    rows = listed.get("events") if listed and isinstance(listed.get("events"), list) else []
    for item in rows[:50]:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        detail = await _calendar_get_json(
            _chosei_app_url(f"/events/{item['id']}"), _calendar_chosei_headers(claims)
        )
        if detail:
            events.extend(calendar_overlay.chosei_events(detail))
    tasklog_headers = _calendar_tasklog_headers(claims)
    if tasklog_headers:
        home = await _calendar_get_json(_tasklog_app_url("/home"), tasklog_headers)
        teams = home.get("teams") if home and isinstance(home.get("teams"), list) else []
        team_ids = [str(team.get("teamId") or "") for team in teams if isinstance(team, dict)]
        if not team_ids and home:
            team_ids = [str(home.get("teamId") or "")]
        seen_teams: set[str] = set()
        issues: list[dict[str, Any]] = []
        for team_id in team_ids:
            if not team_id or team_id in seen_teams:
                continue
            seen_teams.add(team_id)
            payload = home if home and home.get("teamId") == team_id else await _calendar_get_json(
                _tasklog_app_url("/home") + f"?teamId={quote(team_id)}", tasklog_headers
            )
            if payload:
                issues.extend(calendar_overlay.collect_tasklog_issues(payload))
        events.extend(calendar_overlay.tasklog_events(issues, user_id))
    lms_headers = _calendar_lms_headers(claims)
    if lms_headers:
        home = await _calendar_get_json(_lms_app_url("/home"), lms_headers)
        learning = home.get("learning") if home and isinstance(home.get("learning"), list) else []
        events.extend(calendar_overlay.lms_events(learning))
    return events


async def _calendar_save_context(
    headers: dict[str, str], identity: dict[str, Any], overlay: list[dict[str, Any]]
) -> None:
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            await client.put(
                f"{_calendar_base()}/feed/context",
                headers={**headers, "Content-Type": "application/json"},
                json={"identity": identity, "overlay": overlay},
            )
    except httpx.HTTPError:
        print("[calendar] フィード文脈の保存に失敗")


async def _proxy_calendar(request: Request, suffix: str) -> Response:
    err, headers, tenant_id = _calendar_headers(request)
    if err:
        return err
    body = await request.body()
    data = _calendar_json(body)
    action = _calendar_action(request.method, suffix)
    claims = _claims_from_request(request)
    if request.method == "POST" and suffix.endswith("/chat"):
        denied = _calendar_model_denied(claims)
        if denied:
            return JSONResponse(status_code=403, content={"error": denied})
        messages = data.get("messages") if isinstance(data.get("messages"), list) else []
        user_text = ""
        for item in reversed(messages):
            if isinstance(item, dict) and item.get("role") == "user":
                user_text = str(item.get("content") or "")
                break
        blocked, reason = ngwords.check(f"{user_text}\n{data.get('agenda') or ''}", tenant_id)
        if blocked:
            _calendar_audit(request, "input.blocked", 403, "")
            return JSONResponse(
                status_code=403,
                content={"error": reason or "入力に使用できない語句が含まれています。"},
            )
    if request.method in {"POST", "PATCH"} and suffix.startswith("/events"):
        blocked, reason = ngwords.check(
            f"{data.get('title') or ''}\n{data.get('notes') or ''}\n{data.get('location') or ''}",
            tenant_id,
        )
        if blocked:
            if action:
                _calendar_audit(request, action, 403, "")
            return JSONResponse(
                status_code=403,
                content={"error": reason or "入力に使用できない語句が含まれています。"},
            )
    url = _calendar_base() + suffix
    if request.url.query:
        url = f"{url}?{request.url.query}"
    content_type = request.headers.get("content-type")
    if content_type:
        headers["Content-Type"] = content_type
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            res = await client.request(request.method, url, headers=headers, content=body)
    except httpx.HTTPError as exc:
        if action:
            _calendar_audit(request, action, 503, "")
        return JSONResponse(
            status_code=503,
            content={
                "enabled": False,
                "error": (
                    "カレンダーサービスに接続できませんでした。"
                    "有効化するには `docker compose --profile calendar up -d` "
                    "または `COMPOSE_PROFILES=calendar` を設定してください。"
                    f"（詳細: {exc}）"
                ),
            },
        )
    if action:
        detail = ""
        if action.startswith("calendar.source.") and suffix.startswith("/sources/"):
            detail = f"id={suffix.rsplit('/', 1)[-1]}"
        elif action.startswith("calendar.event.") and suffix.startswith("/events/"):
            detail = f"id={suffix.rsplit('/', 1)[-1]}"
        _calendar_audit(request, action, res.status_code, detail)
    media = (res.headers.get("content-type") or "application/json").split(";")[0]
    if request.method == "GET" and suffix in {"/config", "/events", "/feed"} and res.status_code == 200:
        payload = _calendar_json(res.content)
        if suffix == "/config":
            payload["publicEndpoint"] = CALENDAR_PUBLIC_ENDPOINT
            payload["overlayCalendars"] = list(calendar_overlay.OVERLAY_CALENDARS)
            return JSONResponse(content=payload)
        identity = _calendar_identity(request)
        overlay = await _calendar_collect_overlay(claims)
        await _calendar_save_context(headers, identity, overlay)
        if suffix == "/feed":
            token = str(payload.get("token") or "")
            payload["url"] = _calendar_feed_url(token, request) if token else ""
            payload.pop("token", None)
            return JSONResponse(content=payload)
        events = payload.get("events") if isinstance(payload.get("events"), list) else []
        payload["events"] = events + overlay
        payload["overlayCalendars"] = list(calendar_overlay.OVERLAY_CALENDARS)
        return JSONResponse(content=payload)
    if request.method == "POST" and suffix == "/feed/rotate" and res.status_code == 200:
        payload = _calendar_json(res.content)
        token = str(payload.get("token") or "")
        identity = _calendar_identity(request)
        overlay = await _calendar_collect_overlay(claims)
        await _calendar_save_context(headers, identity, overlay)
        return JSONResponse(content={"url": _calendar_feed_url(token, request) if token else ""})
    response = Response(content=res.content, status_code=res.status_code, media_type=media)
    disposition = res.headers.get("content-disposition")
    if disposition:
        response.headers["Content-Disposition"] = disposition
    return response


@app.get("/calendar/feeds/{name}")
async def calendar_public_feed(name: str) -> Response:
    token = name[:-4] if name.endswith(".ics") else ""
    if not token or not _CALENDAR_TOKEN.fullmatch(token):
        return JSONResponse(status_code=404, content={"error": "フィードが見つかりません"})
    key_headers = {"x-api-key": RAG_API_KEY}
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            owner_res = await client.get(
                f"{_calendar_base()}/internal/feeds/{token}", headers=key_headers
            )
    except httpx.HTTPError:
        return JSONResponse(status_code=503, content={"error": "カレンダーサービスに接続できませんでした"})
    if owner_res.status_code != 200:
        return JSONResponse(status_code=404, content={"error": "フィードが見つかりません"})
    owner = _calendar_json(owner_res.content)
    identity = owner.get("identity") if isinstance(owner.get("identity"), dict) else {}
    if identity.get("userId"):
        overlay = await _calendar_collect_overlay(_calendar_claims(identity))
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                await client.put(
                    f"{_calendar_base()}/internal/feeds/{token}/overlay",
                    headers={**key_headers, "Content-Type": "application/json"},
                    json={"overlay": overlay},
                )
        except httpx.HTTPError:
            print("[calendar] 公開フィードの重ね予定を更新できませんでした")
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            ics_res = await client.get(
                f"{_calendar_base()}/internal/feeds/{token}/ics", headers=key_headers
            )
    except httpx.HTTPError:
        return JSONResponse(status_code=503, content={"error": "カレンダーサービスに接続できませんでした"})
    if ics_res.status_code != 200:
        return JSONResponse(status_code=404, content={"error": "フィードが見つかりません"})
    return Response(
        content=ics_res.content,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'inline; filename="calendar.ics"'},
    )


@app.api_route("/calendar", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def calendar_root(request: Request) -> Response:
    return await _proxy_calendar(request, "")


@app.api_route("/calendar/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def calendar_proxy(path: str, request: Request) -> Response:
    return await _proxy_calendar(request, "/" + path.lstrip("/"))

