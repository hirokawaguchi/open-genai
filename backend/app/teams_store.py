"""チーム / テナント / メンバー / AI アプリ(exApp) の永続化レイヤ (SQLite)。

クラウド版 源内 は DynamoDB + Cognito グループで管理するが、
Open GENAI ではマネージドサービスに依存せず SQLite で完結させる。

- 権限グループ(SystemAdminGroup 等) は Keycloak(SAML) 由来
- テナント（棟）がチームより上位。主鍵 / 招待鍵 / 共有棟の共通鍵で区切る
- チーム単位の管理権限は team_users.isAdmin で表現
- 共通チーム(COMMON_TEAM_ID) はデフォルト棟の部屋（従来の共有ナレッジ）。共有棟の鍵は自動では付与しない
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import unicodedata
import uuid
from typing import Any

from .think_text import strip_think_tags

DB_PATH = os.environ.get("TEAMS_DB_PATH", "/data/open-genai-teams.db")

COMMON_TEAM_ID = "00000000-0000-0000-0000-000000000000"
# 管理者向けアプリ（監査ログ参照/利用者一括管理/モデル制御/入力制限/RAGナレッジ管理）を
# 共通アプリから分離して表示するための専用チーム。システム管理者のみに見える。
ADMIN_TEAM_ID = "00000000-0000-0000-0000-0000000000a1"
ADMIN_TEAM_NAME = "管理者ツール"

# テナント（棟）。DEFAULT は既存データの居場所。SHARED は招待された人だけの共有棟。
DEFAULT_TENANT_ID = "00000000-0000-0000-0000-0000000000t1"
SHARED_TENANT_ID = "00000000-0000-0000-0000-0000000000t0"
DEFAULT_TENANT_NAME = "デフォルト"
SHARED_TENANT_NAME = "共有"
TENANT_KIND_ORG = "org"
TENANT_KIND_SHARED = "shared"
TENANT_ROLE_PRIMARY = "primary"
TENANT_ROLE_GUEST = "guest"
TENANT_ROLE_SHARED = "shared"
FIXED_TENANT_IDS = frozenset({DEFAULT_TENANT_ID, SHARED_TENANT_ID})
# 「どの棟にも所属していない」を表す番兵。実在の tenantId(UUID) とは衝突しない。
# 履歴・カタログ・ナレッジのフィルタで使うと何にも一致せず、空を返す。
NO_TENANT_ID = "__none__"

# GenU 組み込み機能の itemId。共通チームのカタログ（名前・紹介・公開）として登録し、
# ピン留め対象にもする。knowledge は専用ページだが同じカタログで出し分ける。
GENU_APP_IDS = frozenset({"chat", "generate", "translate", "image", "diagram", "knowledge"})

# 利用者ごとのピン留め上限
MAX_APP_PINS = 8

_lock = threading.Lock()


def _now() -> str:
    # フロントは createdDate/updatedDate を数値(ms)として扱うためエポック(ms)文字列で返す
    return str(int(time.time() * 1000))


def normalize_email(email: str | None) -> str:
    """利用者識別子(メール)を正規化する（前後空白除去＋小文字化）。

    識別子はメール（SAML NameID）で全体を横断するため、表記ゆれ（大文字小文字・
    余分な空白）で同一人物が別 ID 扱いになる/取り違えるのを防ぐ。保存・照合の
    両方で必ず本関数を通す。
    """
    return (email or "").strip().lower()


def normalize_org_name(name: str | None) -> str:
    """所属・チーム名の表記ゆれを潰す（全角英数→半角、前後空白除去）。

    初期リストの「ＤＸ推進課」と画面入力の「DX推進課」を同一視する。
    """
    return unicodedata.normalize("NFKC", (name or "")).strip()


def _connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# ---------------------------------------------------------------------------
# 初期化 + シード
# ---------------------------------------------------------------------------
def init_db(seed_exapps: list[dict[str, Any]] | None = None) -> None:
    with _lock, _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS teams (
                teamId TEXT PRIMARY KEY,
                teamName TEXT NOT NULL,
                parentTeamId TEXT,
                createdDate TEXT NOT NULL,
                updatedDate TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS team_users (
                teamId TEXT NOT NULL,
                userId TEXT NOT NULL,
                username TEXT NOT NULL,
                isAdmin INTEGER NOT NULL DEFAULT 0,
                isPrimary INTEGER NOT NULL DEFAULT 0,
                createdDate TEXT NOT NULL,
                updatedDate TEXT NOT NULL,
                PRIMARY KEY (teamId, userId)
            );

            CREATE TABLE IF NOT EXISTS exapps (
                exAppId TEXT PRIMARY KEY,
                teamId TEXT NOT NULL,
                exAppName TEXT NOT NULL,
                endpoint TEXT NOT NULL DEFAULT '',
                apiKey TEXT NOT NULL DEFAULT '',
                config TEXT NOT NULL DEFAULT '',
                placeholder TEXT NOT NULL DEFAULT '',
                systemPrompt TEXT,
                systemPromptKeyName TEXT,
                description TEXT NOT NULL DEFAULT '',
                howToUse TEXT NOT NULL DEFAULT '',
                copyable INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'draft',
                displayOrder INTEGER,
                createdDate TEXT NOT NULL,
                updatedDate TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS exapp_histories (
                teamId TEXT NOT NULL,
                exAppId TEXT NOT NULL,
                createdDate TEXT NOT NULL,
                teamName TEXT NOT NULL DEFAULT '',
                exAppName TEXT NOT NULL DEFAULT '',
                userId TEXT NOT NULL DEFAULT '',
                tenantId TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-0000000000t1',
                inputs TEXT NOT NULL DEFAULT '{}',
                outputs TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'COMPLETED',
                progress TEXT NOT NULL DEFAULT '',
                artifacts TEXT,
                sessionId TEXT,
                statusUrl TEXT,
                statusOrigin TEXT,
                delivery TEXT,
                PRIMARY KEY (teamId, exAppId, createdDate)
            );

            CREATE TABLE IF NOT EXISTS user_app_pins (
                userId TEXT NOT NULL,
                teamId TEXT NOT NULL,
                itemId TEXT NOT NULL,
                tenantId TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-0000000000t1',
                displayOrder INTEGER NOT NULL,
                pinnedDate TEXT NOT NULL,
                PRIMARY KEY (userId, teamId, itemId, tenantId)
            );
            """
        )
        _migrate_org_columns(conn)
        _migrate_audit_viewers(conn)
        # 共通チーム / 管理者ツール チーム（いずれもシステム管理下の固定チーム）
        for fixed_id, fixed_name in (
            (COMMON_TEAM_ID, "共通アプリ"),
            (ADMIN_TEAM_ID, ADMIN_TEAM_NAME),
        ):
            row = conn.execute(
                "SELECT teamId FROM teams WHERE teamId = ?", (fixed_id,)
            ).fetchone()
            if not row:
                now = _now()
                conn.execute(
                    "INSERT INTO teams (teamId, teamName, createdDate, updatedDate)"
                    " VALUES (?, ?, ?, ?)",
                    (fixed_id, fixed_name, now, now),
                )
        _migrate_tenants(conn)
        _migrate_app_settings(conn)
        _migrate_tenant_scoped_user_data(conn)
        _migrate_exapp_display_order(conn)
        _migrate_exapp_history_async(conn)
        # 既存行は、いま利用者に見えている並びに揃えて番号を振る。
        _fill_missing_display_orders(conn)

    # 共通チームに既定アプリ(RAG 等)をシード
    for app in seed_exapps or []:
        upsert_seed_exapp(app)
    # 今回足したシードは末尾へ。既に番号があるアプリは動かさない。
    with _lock, _connect() as conn:
        _fill_missing_display_orders(conn)


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _migrate_exapp_display_order(conn: sqlite3.Connection) -> None:
    """既存 DB に表示順を足す。未設定の行は後で番号を振る。"""
    if "displayOrder" not in _table_columns(conn, "exapps"):
        conn.execute("ALTER TABLE exapps ADD COLUMN displayOrder INTEGER")


def _migrate_exapp_history_async(conn: sqlite3.Connection) -> None:
    """既存 DB に、非同期の問い合わせを再開するための列を足す。"""
    columns = _table_columns(conn, "exapp_histories")
    for name in ("statusUrl", "statusOrigin", "delivery"):
        if name not in columns:
            conn.execute(f"ALTER TABLE exapp_histories ADD COLUMN {name} TEXT")


def _migrate_org_columns(conn: sqlite3.Connection) -> None:
    """既存 DB に parentTeamId / isPrimary を加算する。"""
    if "parentTeamId" not in _table_columns(conn, "teams"):
        conn.execute("ALTER TABLE teams ADD COLUMN parentTeamId TEXT")
    if "isPrimary" not in _table_columns(conn, "team_users"):
        conn.execute(
            "ALTER TABLE team_users ADD COLUMN isPrimary INTEGER NOT NULL DEFAULT 0"
        )
        # 既存メンバーは、利用者ごとに最も古い所属を主所属にする
        conn.execute(
            """
            UPDATE team_users SET isPrimary = 1
            WHERE rowid IN (
                SELECT MIN(rowid) FROM team_users GROUP BY userId
            )
            """
        )


# 公式カタログ（棟の機能・おすすめ設定）。未設定時のおすすめもこの順。
OFFICIAL_CATALOG_EXAPP_IDS = (
    "chat",
    "generate",
    "translate",
    "image",
    "diagram",
    "whisper",
    "prompt",
    "chosei",
    "doccheck",
    "docdiff",
    "hoiku",
    "kouyoubun",
    "patchform",
    "docmaker",
    "ledger",
    "procuretech-navigator",
    "procuretech-editor",
    "office-word",
    "office-excel",
    "office-powerpoint",
    "knowledge",
    "rag",
    "notebook",
    "ssh",
    "browser",
    "lms",
    "tasklog",
    "worldmonitor",
    "budget",
    "mail",
    "talk",
    "calendar",
)
DEFAULT_RECOMMENDED_EXAPP_IDS = OFFICIAL_CATALOG_EXAPP_IDS
# 本体に同梱。外部マイクロサービスや画像生成サーバの起動は見ない。
ALWAYS_ON_OFFICIAL_EXAPP_IDS = (
    "chat",
    "generate",
    "translate",
    "diagram",
    "knowledge",
    "rag",
)
RECOMMENDED_SETTING_KEY = "recommendedExAppIds"
# 後からおすすめ候補に足した ID。保存済み設定に無ければ一度だけ既定オンにする。
RECOMMENDED_BACKFILL_IDS = (
    "rag",
    "lms",
    "tasklog",
    "worldmonitor",
    "budget",
    "ledger",
    "mail",
    "talk",
    "calendar",
    "docdiff",
    "hoiku",
    "kouyoubun",
    "office-word",
    "office-excel",
    "office-powerpoint",
)
RECOMMENDED_BACKFILL_KEY = "recommendedExAppIdsBackfill"


def select_running_official_exapp_ids(
    *,
    image_up: bool,
    service_up: dict[str, bool],
) -> list[str]:
    """起動中の公式アプリ ID。棟の機能フラグは見ない（管理画面の候補用）。"""
    ok = set(ALWAYS_ON_OFFICIAL_EXAPP_IDS)
    if image_up:
        ok.add("image")
    ok.update(app_id for app_id, up in service_up.items() if up)
    return [i for i in OFFICIAL_CATALOG_EXAPP_IDS if i in ok]


def _migrate_tenant_scoped_user_data(conn: sqlite3.Connection) -> None:
    """チャット以外の利用者データ（ピン・アプリ実行履歴）を棟で分ける。"""
    if "tenantId" not in _table_columns(conn, "exapp_histories"):
        conn.execute(
            "ALTER TABLE exapp_histories ADD COLUMN tenantId TEXT NOT NULL DEFAULT ''"
        )
    conn.execute(
        "UPDATE exapp_histories SET tenantId = ? WHERE tenantId = '' OR tenantId IS NULL",
        (DEFAULT_TENANT_ID,),
    )
    if "tenantId" not in _table_columns(conn, "user_app_pins"):
        conn.executescript(
            f"""
            CREATE TABLE user_app_pins_v2 (
                userId TEXT NOT NULL,
                teamId TEXT NOT NULL,
                itemId TEXT NOT NULL,
                tenantId TEXT NOT NULL DEFAULT '{DEFAULT_TENANT_ID}',
                displayOrder INTEGER NOT NULL,
                pinnedDate TEXT NOT NULL,
                PRIMARY KEY (userId, teamId, itemId, tenantId)
            );
            INSERT INTO user_app_pins_v2
                (userId, teamId, itemId, tenantId, displayOrder, pinnedDate)
            SELECT userId, teamId, itemId, '{DEFAULT_TENANT_ID}', displayOrder, pinnedDate
            FROM user_app_pins;
            DROP TABLE user_app_pins;
            ALTER TABLE user_app_pins_v2 RENAME TO user_app_pins;
            """
        )


def _scope_tenant_id(tenant_id: str | None) -> str:
    """ピンと実行履歴の読み書き先。空はエラーで、特定の組織棟には落とさない。"""
    tid = (tenant_id or "").strip()
    if not tid:
        raise ValueError("棟が指定されていません")
    return tid


def _migrate_app_settings(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updatedDate TEXT NOT NULL
        )
        """
    )


def _migrate_audit_viewers(conn: sqlite3.Connection) -> None:
    """監査ログを閲覧してよい利用者（システム管理者が個別に追加する）表。

    棟では分けない。ここに載った ID は、システム管理者と同じく全棟の監査ログを
    閲覧できる（入力・出力の本文を含む）。付与・取消はシステム管理者だけが行う。
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_viewers (
            userId TEXT PRIMARY KEY,
            createdDate TEXT NOT NULL
        )
        """
    )


def list_audit_viewers() -> list[str]:
    """監査ログの個別閲覧を許可された利用者 ID（古い順）。"""
    with _lock, _connect() as conn:
        _migrate_audit_viewers(conn)
        rows = conn.execute(
            "SELECT userId FROM audit_viewers ORDER BY createdDate ASC, userId ASC"
        ).fetchall()
    return [r["userId"] for r in rows]


def is_audit_viewer(user_id: str) -> bool:
    """この利用者が監査ログの個別閲覧を許可されているか。"""
    uid = normalize_email(user_id)
    if not uid:
        return False
    with _lock, _connect() as conn:
        _migrate_audit_viewers(conn)
        r = conn.execute(
            "SELECT 1 FROM audit_viewers WHERE userId = ? LIMIT 1", (uid,)
        ).fetchone()
    return bool(r)


def add_audit_viewer(user_id: str) -> str | None:
    """監査ログの閲覧者を追加する。正規化後の ID を返す（空なら None）。"""
    uid = normalize_email(user_id)
    if not uid:
        return None
    with _lock, _connect() as conn:
        _migrate_audit_viewers(conn)
        conn.execute(
            "INSERT INTO audit_viewers (userId, createdDate) VALUES (?, ?)"
            " ON CONFLICT(userId) DO NOTHING",
            (uid, _now()),
        )
    return uid


def remove_audit_viewer(user_id: str) -> None:
    """監査ログの閲覧者を取り消す。"""
    uid = normalize_email(user_id)
    if not uid:
        return
    with _lock, _connect() as conn:
        _migrate_audit_viewers(conn)
        conn.execute("DELETE FROM audit_viewers WHERE userId = ?", (uid,))


def _published_common_extra_ids(conn: sqlite3.Connection, wanted: list[str]) -> list[str]:
    """公式カタログ以外で、共通チームに公開されているアプリ ID。入力順を保つ。"""
    official = set(DEFAULT_RECOMMENDED_EXAPP_IDS)
    candidates = [i for i in wanted if i not in official]
    if not candidates:
        return []
    placeholders = ",".join("?" for _ in candidates)
    rows = conn.execute(
        "SELECT exAppId FROM exapps"
        f" WHERE teamId = ? AND status = 'published' AND exAppId IN ({placeholders})",
        (COMMON_TEAM_ID, *candidates),
    ).fetchall()
    ok = {r["exAppId"] for r in rows}
    return [i for i in candidates if i in ok]


def normalize_recommended_exapp_ids(
    ids: list[str] | None, *, extra: list[str] | None = None
) -> list[str]:
    wanted = [str(i).strip() for i in (ids or []) if str(i).strip()]
    wanted_set = set(wanted)
    official = [i for i in DEFAULT_RECOMMENDED_EXAPP_IDS if i in wanted_set]
    extra_ok = set(extra or [])
    seen = set(official)
    extras: list[str] = []
    for item in wanted:
        if item in seen or item in set(DEFAULT_RECOMMENDED_EXAPP_IDS):
            continue
        if item in extra_ok:
            extras.append(item)
            seen.add(item)
    return official + extras


def _read_json_list(conn: sqlite3.Connection, key: str) -> list[str] | None:
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (key,)
    ).fetchone()
    if not row:
        return None
    try:
        raw = json.loads(row["value"])
    except (TypeError, json.JSONDecodeError):
        return None
    if not isinstance(raw, list):
        return None
    return [str(x) for x in raw]


def _write_json_list(conn: sqlite3.Connection, key: str, values: list[str]) -> None:
    conn.execute(
        "INSERT INTO app_settings (key, value, updatedDate) VALUES (?, ?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value,"
        " updatedDate = excluded.updatedDate",
        (key, json.dumps(values, ensure_ascii=False), _now()),
    )


def get_recommended_exapp_ids() -> list[str]:
    """おすすめに出すアプリ。未保存なら公式カタログの全件。

    公式カタログに加え、保存値のうち共通チームで公開中のアプリも残す。
    """
    with _lock, _connect() as conn:
        _migrate_app_settings(conn)
        raw = _read_json_list(conn, RECOMMENDED_SETTING_KEY)
        if raw is None:
            return list(DEFAULT_RECOMMENDED_EXAPP_IDS)
        extra = _published_common_extra_ids(conn, raw)
        saved = normalize_recommended_exapp_ids(raw, extra=extra)
        done = set(_read_json_list(conn, RECOMMENDED_BACKFILL_KEY) or [])
        add = [
            i
            for i in RECOMMENDED_BACKFILL_IDS
            if i in DEFAULT_RECOMMENDED_EXAPP_IDS and i not in saved and i not in done
        ]
        if add:
            saved = normalize_recommended_exapp_ids([*saved, *add], extra=extra)
            _write_json_list(conn, RECOMMENDED_SETTING_KEY, saved)
            _write_json_list(conn, RECOMMENDED_BACKFILL_KEY, sorted(done | set(add)))
        return saved


def set_recommended_exapp_ids(ids: list[str] | None) -> list[str]:
    with _lock, _connect() as conn:
        _migrate_app_settings(conn)
        raw = [str(i).strip() for i in (ids or []) if str(i).strip()]
        extra = _published_common_extra_ids(conn, raw)
        normalized = normalize_recommended_exapp_ids(raw, extra=extra)
        _write_json_list(conn, RECOMMENDED_SETTING_KEY, normalized)
        done = set(_read_json_list(conn, RECOMMENDED_BACKFILL_KEY) or [])
        done.update(RECOMMENDED_BACKFILL_IDS)
        _write_json_list(conn, RECOMMENDED_BACKFILL_KEY, sorted(done))
    return normalized


def _migrate_tenants(conn: sqlite3.Connection) -> None:
    """テナント表と teams.tenantId を足す。

    棟が空の既存チームだけをデフォルト棟へ埋める（カラム追加前の移管）。
    すでに別棟の共通アプリは上書きしない。起動のたびに利用者へ鍵は足さない。
    """
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS tenants (
            tenantId TEXT PRIMARY KEY,
            tenantName TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'org',
            features TEXT NOT NULL DEFAULT '{}',
            createdDate TEXT NOT NULL,
            updatedDate TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tenant_memberships (
            tenantId TEXT NOT NULL,
            userId TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'guest',
            isAdmin INTEGER NOT NULL DEFAULT 0,
            createdDate TEXT NOT NULL,
            updatedDate TEXT NOT NULL,
            PRIMARY KEY (tenantId, userId)
        );
        CREATE TABLE IF NOT EXISTS user_tenant_prefs (
            userId TEXT PRIMARY KEY,
            activeTenantId TEXT,
            updatedDate TEXT NOT NULL
        );
        """
    )
    if "tenantId" not in _table_columns(conn, "teams"):
        conn.execute("ALTER TABLE teams ADD COLUMN tenantId TEXT")
    now = _now()
    for tid, name, kind in (
        (DEFAULT_TENANT_ID, DEFAULT_TENANT_NAME, TENANT_KIND_ORG),
        (SHARED_TENANT_ID, SHARED_TENANT_NAME, TENANT_KIND_SHARED),
    ):
        if not conn.execute(
            "SELECT 1 FROM tenants WHERE tenantId = ?", (tid,)
        ).fetchone():
            conn.execute(
                "INSERT INTO tenants"
                " (tenantId, tenantName, kind, features, createdDate, updatedDate)"
                " VALUES (?, ?, ?, '{}', ?, ?)",
                (tid, name, kind, now, now),
            )
    conn.execute(
        "UPDATE teams SET tenantId = ?"
        " WHERE teamId = ? AND (tenantId IS NULL OR tenantId = '')",
        (DEFAULT_TENANT_ID, COMMON_TEAM_ID),
    )
    conn.execute(
        "UPDATE teams SET tenantId = NULL WHERE teamId = ?",
        (ADMIN_TEAM_ID,),
    )
    conn.execute(
        "UPDATE teams SET tenantId = ? WHERE tenantId IS NULL AND teamId NOT IN (?, ?)",
        (DEFAULT_TENANT_ID, COMMON_TEAM_ID, ADMIN_TEAM_ID),
    )


def upsert_seed_exapp(app: dict[str, Any]) -> None:
    """固定 exAppId の既定アプリを冪等に登録する（RAG など）。

    既存の場合も、配線項目（フォーム定義 placeholder・エンドポイント・API キー・
    config・状態）は最新のシードへ更新する。名前・紹介文・使い方は管理者が共通アプリ
    編集で直していることがあるので、空のときだけシードで埋める。
    """
    with _lock, _connect() as conn:
        exists = conn.execute(
            "SELECT exAppId, teamId, exAppName, description, howToUse, status"
            " FROM exapps WHERE exAppId = ?",
            (app["exAppId"],),
        ).fetchone()
        now = _now()
        new_team = app.get("teamId", COMMON_TEAM_ID)
        if exists:
            old_team = exists["teamId"]
            name = (exists["exAppName"] or "").strip() or app.get("exAppName", "")
            description = (exists["description"] or "").strip() or app.get("description", "")
            how_to_use = (exists["howToUse"] or "").strip() or app.get("howToUse", "")
            # 以前の文面は「ファイルはクラウドに送らない」と断定していた。
            # 方式を選べるようにしたので、その文面が残っているときだけ使い方を差し替える。
            if app.get("exAppId") == "whisper" and (
                "ファイルとして添付した音声はクラウドに送信されない" in how_to_use
                or "方式を選びます。選択肢が1つのときは、そのまま入力します。" in how_to_use
                or "マイクの音声は OpenAI（gpt-live-transcribe）へ送信されます。" in how_to_use
                or "ファイルの目安は 180MB までです。それを超える場合は分割してください。" in how_to_use
            ):
                how_to_use = app.get("howToUse", "")
            if (
                app.get("exAppId") == "whisper"
                and description == "音声・動画ファイルをテキストに書き起こします（タイムスタンプ付き）。"
            ):
                description = app.get("description", "")
            if app.get("exAppId") == "notebook" and (
                "指示に入れる" in how_to_use or "[[回答" in how_to_use
            ):
                how_to_use = app.get("howToUse", "")
            if (
                app.get("exAppId") == "browser"
                and description
                == "サーバ上の Chromium をこの画面に表示します。公開されている Web サイトを開けます。"
            ):
                description = app.get("description", "")
            if app.get("exAppId") == "docdiff" and "変更一覧は Excel で書き出せます" in how_to_use:
                how_to_use = app.get("howToUse", "")
            if app.get("exAppId") == "docdiff" and description in {
                "Word と文字入り PDF の新旧を並べ、見出し・段落・表の差分を確認します。",
                "Word と文字入り PDF の新旧を、読み順の文で比べます。",
                "見出し・段落・表の差分を確認します。",
            }:
                description = app.get("description", "")
            if app.get("exAppId") == "talk" and "棟" in description:
                description = app.get("description", "")
            if app.get("exAppId") == "talk" and "棟" in how_to_use:
                how_to_use = app.get("howToUse", "")
            # 公開ステータスは管理者がメニュー表示の切り替えに使うので上書きしない
            status = (exists["status"] or "").strip() or app.get("status", "published")
            # teamId もシード定義へ揃える（管理者アプリを専用チームへ移設する移行も兼ねる）
            conn.execute(
                "UPDATE exapps SET teamId=?, exAppName=?, endpoint=?, apiKey=?, config=?,"
                " placeholder=?, description=?, howToUse=?, copyable=?, status=?,"
                " updatedDate=? WHERE exAppId=?",
                (
                    new_team,
                    name,
                    app.get("endpoint", ""),
                    app.get("apiKey", ""),
                    app.get("config", ""),
                    app.get("placeholder", ""),
                    description,
                    how_to_use,
                    1 if app.get("copyable") else 0,
                    status,
                    now,
                    app["exAppId"],
                ),
            )
            # teamId 変更時は履歴・ピン留めも追随（例: rag-manage の ADMIN→COMMON）
            if old_team != new_team:
                team_row = conn.execute(
                    "SELECT teamName FROM teams WHERE teamId = ?", (new_team,)
                ).fetchone()
                if team_row:
                    new_team_name = team_row["teamName"]
                elif new_team == COMMON_TEAM_ID:
                    new_team_name = "共通アプリ"
                elif new_team == ADMIN_TEAM_ID:
                    new_team_name = ADMIN_TEAM_NAME
                else:
                    new_team_name = ""
                conn.execute(
                    "UPDATE exapp_histories SET teamId = ?, teamName = ?"
                    " WHERE teamId = ? AND exAppId = ?",
                    (
                        new_team,
                        new_team_name,
                        old_team,
                        app["exAppId"],
                    ),
                )
                # ピンは PK(userId, teamId, itemId)。移行先に既にある行は旧側を捨てる
                conflict_users = [
                    r["userId"]
                    for r in conn.execute(
                        "SELECT userId FROM user_app_pins"
                        " WHERE teamId = ? AND itemId = ?",
                        (new_team, app["exAppId"]),
                    ).fetchall()
                ]
                if conflict_users:
                    placeholders = ",".join("?" for _ in conflict_users)
                    conn.execute(
                        f"DELETE FROM user_app_pins WHERE teamId = ? AND itemId = ?"
                        f" AND userId IN ({placeholders})",
                        (old_team, app["exAppId"], *conflict_users),
                    )
                conn.execute(
                    "UPDATE user_app_pins SET teamId = ?"
                    " WHERE teamId = ? AND itemId = ?",
                    (new_team, old_team, app["exAppId"]),
                )
            return
        conn.execute(
            "INSERT INTO exapps (exAppId, teamId, exAppName, endpoint, apiKey, config,"
            " placeholder, systemPrompt, systemPromptKeyName, description, howToUse,"
            " copyable, status, createdDate, updatedDate)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                app["exAppId"],
                new_team,
                app.get("exAppName", ""),
                app.get("endpoint", ""),
                app.get("apiKey", ""),
                app.get("config", ""),
                app.get("placeholder", ""),
                app.get("systemPrompt"),
                app.get("systemPromptKeyName"),
                app.get("description", ""),
                app.get("howToUse", ""),
                1 if app.get("copyable") else 0,
                app.get("status", "published"),
                now,
                now,
            ),
        )


def refresh_placeholder_by_endpoint(
    endpoint: str,
    placeholder: str,
    how_to_use: str | None = None,
    exclude_team_id: str | None = None,
) -> int:
    """指定エンドポイントの exApp のフォーム定義(placeholder)を最新化する。

    同一マイクロサービスを指す既存アプリのフォーム項目を、名前や説明はそのままに
    更新する（exclude_team_id を指定するとそのチームは対象外＝共通の検索/管理
    アプリはシード側で個別管理するため除外できる）。更新件数を返す。
    """
    params: list[Any] = [placeholder]
    set_clause = "placeholder=?"
    if how_to_use is not None:
        set_clause += ", howToUse=?"
        params.append(how_to_use)
    set_clause += ", updatedDate=?"
    params.append(_now())
    where = "endpoint=?"
    params.append(endpoint)
    if exclude_team_id is not None:
        where += " AND teamId<>?"
        params.append(exclude_team_id)
    with _lock, _connect() as conn:
        cur = conn.execute(f"UPDATE exapps SET {set_clause} WHERE {where}", params)
        return cur.rowcount


# ---------------------------------------------------------------------------
# Tenant helpers (conn を既に持っているとき用。外側で _lock)
# ---------------------------------------------------------------------------
def _parse_features(raw: str | None) -> dict[str, Any]:
    try:
        data = json.loads(raw or "{}")
    except (json.JSONDecodeError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _row_to_tenant(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "tenantId": r["tenantId"],
        "tenantName": r["tenantName"],
        "kind": r["kind"],
        "features": _parse_features(r["features"] if "features" in r.keys() else "{}"),
        "createdDate": r["createdDate"],
        "updatedDate": r["updatedDate"],
    }


def _row_to_membership(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "tenantId": r["tenantId"],
        "userId": r["userId"],
        "role": r["role"],
        "isAdmin": bool(r["isAdmin"]),
        "createdDate": r["createdDate"],
        "updatedDate": r["updatedDate"],
    }


def _unset_primary_tenant(conn: sqlite3.Connection, user_id: str) -> None:
    conn.execute(
        "UPDATE tenant_memberships SET role = ?, updatedDate = ?"
        " WHERE userId = ? AND role = ?",
        (TENANT_ROLE_GUEST, _now(), user_id, TENANT_ROLE_PRIMARY),
    )


def _upsert_membership_conn(
    conn: sqlite3.Connection,
    tenant_id: str,
    user_id: str,
    *,
    role: str,
    is_admin: bool = False,
    overwrite: bool = False,
) -> None:
    user_id = normalize_email(user_id)
    now = _now()
    existing = conn.execute(
        "SELECT role, isAdmin FROM tenant_memberships"
        " WHERE tenantId = ? AND userId = ?",
        (tenant_id, user_id),
    ).fetchone()
    if existing and not overwrite:
        return
    if role == TENANT_ROLE_PRIMARY:
        _unset_primary_tenant(conn, user_id)
    if existing:
        conn.execute(
            "UPDATE tenant_memberships SET role = ?, isAdmin = ?, updatedDate = ?"
            " WHERE tenantId = ? AND userId = ?",
            (role, 1 if is_admin else 0, now, tenant_id, user_id),
        )
        return
    conn.execute(
        "INSERT INTO tenant_memberships"
        " (tenantId, userId, role, isAdmin, createdDate, updatedDate)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (tenant_id, user_id, role, 1 if is_admin else 0, now, now),
    )


def _has_primary_tenant(conn: sqlite3.Connection, user_id: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM tenant_memberships WHERE userId = ? AND role = ? LIMIT 1",
            (user_id, TENANT_ROLE_PRIMARY),
        ).fetchone()
        is not None
    )


def _ensure_home_key(conn: sqlite3.Connection, user_id: str) -> None:
    """既存利用者にデフォルト棟の主鍵だけ付ける。共有棟は自動では付けない。"""
    user_id = normalize_email(user_id)
    if not user_id:
        return
    role = (
        TENANT_ROLE_PRIMARY
        if not _has_primary_tenant(conn, user_id)
        else TENANT_ROLE_GUEST
    )
    _upsert_membership_conn(conn, DEFAULT_TENANT_ID, user_id, role=role)


def ensure_user_home_tenant(user_id: str) -> None:
    """デフォルト棟の主鍵を付ける（既存DBの一度きり移行専用）。

    真のマルチテナント運用では新規ログインで自動付与しない。棟は利用者登録時に
    指定するか、後から招待で付ける。移行スクリプトや管理操作からのみ呼ぶこと。
    """
    with _lock, _connect() as conn:
        _ensure_home_key(conn, user_id)


def find_org_tenant(token: str) -> dict[str, Any] | None:
    """棟の ID か名前で組織棟を1件解決する。共有棟・基盤棟は対象外。

    利用者登録で棟を必須指定するときに使う（ID 完全一致を優先、無ければ名前一致）。
    """
    token = (token or "").strip()
    if not token:
        return None
    by_id = get_tenant(token)
    if by_id and by_id["kind"] == TENANT_KIND_ORG and by_id["tenantId"] != SHARED_TENANT_ID:
        return by_id
    norm = normalize_org_name(token)
    for t in list_tenants():
        if t["kind"] != TENANT_KIND_ORG or t["tenantId"] == SHARED_TENANT_ID:
            continue
        if normalize_org_name(t["tenantName"]) == norm:
            return t
    return None


def get_primary_tenant_name(user_id: str) -> str | None:
    """利用者の主鍵の棟名（一覧表示の所属棟ラベル用）。無ければ None。"""
    tid = get_primary_tenant_id(user_id)
    if not tid:
        return None
    t = get_tenant(tid)
    return t["tenantName"] if t else None


# ---------------------------------------------------------------------------
# Team
# ---------------------------------------------------------------------------
def _row_to_team(r: sqlite3.Row) -> dict[str, Any]:
    keys = set(r.keys())
    parent = r["parentTeamId"] if "parentTeamId" in keys else None
    tenant = r["tenantId"] if "tenantId" in keys else None
    return {
        "teamId": r["teamId"],
        "teamName": r["teamName"],
        "parentTeamId": parent or None,
        "tenantId": tenant or None,
        "createdDate": r["createdDate"],
        "updatedDate": r["updatedDate"],
    }


def _would_cycle(conn: sqlite3.Connection, team_id: str, parent_id: str) -> bool:
    """parent_id を祖先方向へ辿り、team_id に戻れば循環。"""
    seen: set[str] = set()
    current: str | None = parent_id
    while current:
        if current == team_id or current in seen:
            return True
        seen.add(current)
        row = conn.execute(
            "SELECT parentTeamId FROM teams WHERE teamId = ?", (current,)
        ).fetchone()
        current = (row["parentTeamId"] if row else None) or None
    return False


def validate_parent_team_id(
    team_id: str | None,
    parent_team_id: str | None,
    *,
    tenant_id: str | None = None,
) -> str | None:
    """親子設定の妥当性。問題があればメッセージ、なければ None。"""
    parent_team_id = (parent_team_id or "").strip() or None
    if not parent_team_id:
        return None
    if parent_team_id in (COMMON_TEAM_ID, ADMIN_TEAM_ID):
        return "固定チームを親にはできません"
    if team_id and parent_team_id == team_id:
        return "自分自身を親にはできません"
    with _lock, _connect() as conn:
        parent = conn.execute(
            "SELECT teamId, tenantId FROM teams WHERE teamId = ?", (parent_team_id,)
        ).fetchone()
        if not parent:
            return "親チームが見つかりません"
        parent_tenant = parent["tenantId"] if "tenantId" in parent.keys() else None
        if tenant_id and parent_tenant and parent_tenant != tenant_id:
            return "親チームは同じ棟のチームにしてください"
        if team_id and _would_cycle(conn, team_id, parent_team_id):
            return "親チームの指定が循環しています"
    return None


def list_teams() -> list[dict[str, Any]]:
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM teams ORDER BY createdDate ASC"
        ).fetchall()
    return [_row_to_team(r) for r in rows]


def list_teams_for_admin(user_id: str) -> list[dict[str, Any]]:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT t.* FROM teams t"
            " JOIN team_users u ON t.teamId = u.teamId"
            " WHERE u.userId = ? AND u.isAdmin = 1"
            " ORDER BY t.createdDate ASC",
            (user_id,),
        ).fetchall()
    return [_row_to_team(r) for r in rows]


def get_team(team_id: str) -> dict[str, Any] | None:
    with _lock, _connect() as conn:
        r = conn.execute(
            "SELECT * FROM teams WHERE teamId = ?", (team_id,)
        ).fetchone()
    return _row_to_team(r) if r else None


def create_team(
    team_name: str,
    admin_email: str,
    parent_team_id: str | None = None,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    team_id = str(uuid.uuid4())
    admin_email = normalize_email(admin_email)
    team_name = normalize_org_name(team_name)
    parent_team_id = (parent_team_id or "").strip() or None
    tenant_id = (tenant_id or "").strip() or None
    now = _now()
    with _lock, _connect() as conn:
        if parent_team_id and not tenant_id:
            parent = conn.execute(
                "SELECT tenantId FROM teams WHERE teamId = ?", (parent_team_id,)
            ).fetchone()
            if parent and parent["tenantId"]:
                tenant_id = parent["tenantId"]
        if not tenant_id:
            raise ValueError("棟が指定されていません")
        has_primary = conn.execute(
            "SELECT 1 FROM team_users WHERE userId = ? AND isPrimary = 1 LIMIT 1",
            (admin_email,),
        ).fetchone()
        conn.execute(
            "INSERT INTO teams"
            " (teamId, teamName, parentTeamId, tenantId, createdDate, updatedDate)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (team_id, team_name, parent_team_id, tenant_id, now, now),
        )
        conn.execute(
            "INSERT INTO team_users"
            " (teamId, userId, username, isAdmin, isPrimary, createdDate, updatedDate)"
            " VALUES (?, ?, ?, 1, ?, ?, ?)",
            (team_id, admin_email, admin_email, 0 if has_primary else 1, now, now),
        )
        if tenant_id == SHARED_TENANT_ID:
            _upsert_membership_conn(
                conn, SHARED_TENANT_ID, admin_email, role=TENANT_ROLE_SHARED
            )
        else:
            role = (
                TENANT_ROLE_PRIMARY
                if not _has_primary_tenant(conn, admin_email)
                else TENANT_ROLE_GUEST
            )
            _upsert_membership_conn(conn, tenant_id, admin_email, role=role)
        team = conn.execute(
            "SELECT * FROM teams WHERE teamId = ?", (team_id,)
        ).fetchone()
        admin_user = conn.execute(
            "SELECT * FROM team_users WHERE teamId = ? AND userId = ?",
            (team_id, admin_email),
        ).fetchone()
    result = _row_to_team(team)
    result["teamUser"] = _row_to_team_user(admin_user)
    return result


def update_team(
    team_id: str, team_name: str, parent_team_id: str | None | object = ...
) -> dict[str, Any] | None:
    team_name = normalize_org_name(team_name)
    with _lock, _connect() as conn:
        if parent_team_id is ...:
            conn.execute(
                "UPDATE teams SET teamName = ?, updatedDate = ? WHERE teamId = ?",
                (team_name, _now(), team_id),
            )
        else:
            parent = (parent_team_id or "").strip() or None
            conn.execute(
                "UPDATE teams SET teamName = ?, parentTeamId = ?, updatedDate = ?"
                " WHERE teamId = ?",
                (team_name, parent, _now(), team_id),
            )
        r = conn.execute(
            "SELECT * FROM teams WHERE teamId = ?", (team_id,)
        ).fetchone()
    return _row_to_team(r) if r else None


def delete_team(team_id: str) -> None:
    with _lock, _connect() as conn:
        parent_row = conn.execute(
            "SELECT parentTeamId FROM teams WHERE teamId = ?", (team_id,)
        ).fetchone()
        new_parent = (parent_row["parentTeamId"] if parent_row else None) or None
        conn.execute(
            "UPDATE teams SET parentTeamId = ? WHERE parentTeamId = ?",
            (new_parent, team_id),
        )
        conn.execute("DELETE FROM user_app_pins WHERE teamId = ?", (team_id,))
        conn.execute("DELETE FROM exapps WHERE teamId = ?", (team_id,))
        conn.execute("DELETE FROM team_users WHERE teamId = ?", (team_id,))
        conn.execute("DELETE FROM teams WHERE teamId = ?", (team_id,))


# ---------------------------------------------------------------------------
# Team users (members)
# ---------------------------------------------------------------------------
def _row_to_team_user(r: sqlite3.Row) -> dict[str, Any]:
    keys = set(r.keys())
    return {
        "teamId": r["teamId"],
        "userId": r["userId"],
        "username": r["username"],
        "isAdmin": bool(r["isAdmin"]),
        "isPrimary": bool(r["isPrimary"]) if "isPrimary" in keys else False,
        "createdDate": r["createdDate"],
        "updatedDate": r["updatedDate"],
    }


def _unset_primary(conn: sqlite3.Connection, user_id: str) -> None:
    conn.execute(
        "UPDATE team_users SET isPrimary = 0, updatedDate = ? WHERE userId = ?",
        (_now(), user_id),
    )


def _user_has_primary(conn: sqlite3.Connection, user_id: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM team_users WHERE userId = ? AND isPrimary = 1 LIMIT 1",
            (user_id,),
        ).fetchone()
        is not None
    )


def list_team_users(team_id: str) -> list[dict[str, Any]]:
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM team_users WHERE teamId = ? ORDER BY createdDate ASC",
            (team_id,),
        ).fetchall()
    return [_row_to_team_user(r) for r in rows]


def get_team_user(team_id: str, user_id: str) -> dict[str, Any] | None:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        r = conn.execute(
            "SELECT * FROM team_users WHERE teamId = ? AND userId = ?",
            (team_id, user_id),
        ).fetchone()
    return _row_to_team_user(r) if r else None


def create_team_user(
    team_id: str, email: str, is_admin: bool, is_primary: bool | None = None
) -> dict[str, Any] | None:
    """新規メンバーを追加する。

    既存メンバーがいる場合は **何も変更せず None を返す**（INSERT OR REPLACE による
    参加日時リセットや権限の意図しない上書きを防ぐ）。権限変更は明示的な更新
    (`update_team_user`) で行うこと。
    is_primary 未指定なら、主所属が無い利用者だけ主所属にする。
    """
    email = normalize_email(email)
    now = _now()
    with _lock, _connect() as conn:
        existing = conn.execute(
            "SELECT 1 FROM team_users WHERE teamId = ? AND userId = ?",
            (team_id, email),
        ).fetchone()
        if existing:
            return None
        team_row = conn.execute(
            "SELECT tenantId FROM teams WHERE teamId = ?", (team_id,)
        ).fetchone()
        raw_tenant = team_row["tenantId"] if team_row else None
        tenant_id = (raw_tenant or "").strip()
        if not tenant_id:
            raise ValueError("チームに棟がありません")
        if is_primary is None:
            is_primary = not _user_has_primary(conn, email)
        if is_primary:
            _unset_primary(conn, email)
        conn.execute(
            "INSERT INTO team_users"
            " (teamId, userId, username, isAdmin, isPrimary, createdDate, updatedDate)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (team_id, email, email, 1 if is_admin else 0, 1 if is_primary else 0, now, now),
        )
        if tenant_id == SHARED_TENANT_ID:
            _upsert_membership_conn(
                conn, SHARED_TENANT_ID, email, role=TENANT_ROLE_SHARED
            )
        else:
            role = (
                TENANT_ROLE_PRIMARY
                if not _has_primary_tenant(conn, email)
                else TENANT_ROLE_GUEST
            )
            _upsert_membership_conn(conn, tenant_id, email, role=role)
        r = conn.execute(
            "SELECT * FROM team_users WHERE teamId = ? AND userId = ?",
            (team_id, email),
        ).fetchone()
    return _row_to_team_user(r)


def update_team_user(
    team_id: str,
    user_id: str,
    is_admin: bool,
    is_primary: bool | None = None,
) -> dict[str, Any] | None:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        if is_primary:
            _unset_primary(conn, user_id)
        sets = "isAdmin = ?, updatedDate = ?"
        params: list[Any] = [1 if is_admin else 0, _now()]
        if is_primary is not None:
            sets += ", isPrimary = ?"
            params.append(1 if is_primary else 0)
        params.extend([team_id, user_id])
        conn.execute(
            f"UPDATE team_users SET {sets} WHERE teamId = ? AND userId = ?",
            params,
        )
        r = conn.execute(
            "SELECT * FROM team_users WHERE teamId = ? AND userId = ?",
            (team_id, user_id),
        ).fetchone()
    return _row_to_team_user(r) if r else None


def delete_team_user(team_id: str, user_id: str) -> None:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        row = conn.execute(
            "SELECT isPrimary FROM team_users WHERE teamId = ? AND userId = ?",
            (team_id, user_id),
        ).fetchone()
        conn.execute(
            "DELETE FROM team_users WHERE teamId = ? AND userId = ?",
            (team_id, user_id),
        )
        if row and row["isPrimary"]:
            nxt = conn.execute(
                "SELECT teamId FROM team_users WHERE userId = ?"
                " ORDER BY createdDate ASC LIMIT 1",
                (user_id,),
            ).fetchone()
            if nxt:
                conn.execute(
                    "UPDATE team_users SET isPrimary = 1, updatedDate = ?"
                    " WHERE teamId = ? AND userId = ?",
                    (_now(), nxt["teamId"], user_id),
                )


def count_team_admins(team_id: str) -> int:
    with _lock, _connect() as conn:
        r = conn.execute(
            "SELECT COUNT(*) AS c FROM team_users WHERE teamId = ? AND isAdmin = 1",
            (team_id,),
        ).fetchone()
    return r["c"]


def is_team_admin(team_id: str, user_id: str) -> bool:
    u = get_team_user(team_id, user_id)
    return bool(u and u["isAdmin"])


def is_team_member(team_id: str, user_id: str) -> bool:
    return get_team_user(team_id, user_id) is not None


def user_admins_any_team(user_id: str) -> bool:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        r = conn.execute(
            "SELECT 1 FROM team_users WHERE userId = ? AND isAdmin = 1 LIMIT 1",
            (user_id,),
        ).fetchone()
    return r is not None


def list_team_ids_for_user(user_id: str) -> list[str]:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT teamId FROM team_users WHERE userId = ?", (user_id,)
        ).fetchall()
    return [r["teamId"] for r in rows]


def get_primary_team_id(user_id: str) -> str | None:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        r = conn.execute(
            "SELECT teamId FROM team_users WHERE userId = ? AND isPrimary = 1 LIMIT 1",
            (user_id,),
        ).fetchone()
    return r["teamId"] if r else None


def list_descendant_team_ids(team_id: str) -> list[str]:
    """team_id の子孫（自身は含まない）。深さ優先で循環を防ぐ。"""
    if not team_id:
        return []
    with _lock, _connect() as conn:
        rows = conn.execute("SELECT teamId, parentTeamId FROM teams").fetchall()
    children: dict[str, list[str]] = {}
    for r in rows:
        parent = r["parentTeamId"]
        if parent:
            children.setdefault(parent, []).append(r["teamId"])
    out: list[str] = []
    stack = list(children.get(team_id, []))
    seen = {team_id}
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        out.append(current)
        stack.extend(children.get(current, []))
    return out


def list_effective_team_ids_for_user(user_id: str) -> list[str]:
    """読取用タグ = 明示所属 + 主所属の子孫。追加タグ（兼務）は展開しない。"""
    member_ids = list_team_ids_for_user(user_id)
    primary = get_primary_team_id(user_id)
    result = set(member_ids)
    if primary:
        result.update(list_descendant_team_ids(primary))
    return [tid for tid in result if tid]


def can_read_team(team_id: str, user_id: str) -> bool:
    return team_id in list_effective_team_ids_for_user(user_id)


def list_inherited_teams_for_user(user_id: str) -> list[dict[str, str]]:
    """主所属の子孫のうち、明示所属していないチーム（閲覧専用）。"""
    member_ids = set(list_team_ids_for_user(user_id))
    primary = get_primary_team_id(user_id)
    if not primary:
        return []
    inherited_ids = [
        tid for tid in list_descendant_team_ids(primary) if tid not in member_ids
    ]
    if not inherited_ids:
        return []
    placeholders = ",".join("?" for _ in inherited_ids)
    with _lock, _connect() as conn:
        rows = conn.execute(
            f"SELECT teamId, teamName FROM teams WHERE teamId IN ({placeholders})"
            " ORDER BY createdDate ASC",
            inherited_ids,
        ).fetchall()
    return [
        {"teamId": r["teamId"], "teamName": r["teamName"]}
        for r in rows
        if r["teamId"] not in (COMMON_TEAM_ID, ADMIN_TEAM_ID)
    ]


# 全体公開を表す予約スコープ（全利用者が暗黙保持）。チームIDとは衝突しない固定値。
PUBLIC_SCOPE = "public"


def list_teams_for_member(user_id: str) -> list[dict[str, Any]]:
    """利用者が所属するチーム（id+name）。共有先の選択肢に使う。

    共通/管理者ツールの固定チームは共有先にしないため除外する。
    配下の閲覧専用チームは含めない（明示所属だけ）。
    """
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT t.teamId AS teamId, t.teamName AS teamName,"
            " u.isPrimary AS isPrimary"
            " FROM teams t JOIN team_users u ON t.teamId = u.teamId"
            " WHERE u.userId = ? ORDER BY t.createdDate ASC",
            (user_id,),
        ).fetchall()
    return [
        {
            "teamId": r["teamId"],
            "teamName": r["teamName"],
            "isPrimary": bool(r["isPrimary"]),
        }
        for r in rows
        if r["teamId"] not in (COMMON_TEAM_ID, ADMIN_TEAM_ID)
    ]


# ---------------------------------------------------------------------------
# Tenant (棟)
# ---------------------------------------------------------------------------
def list_tenants() -> list[dict[str, Any]]:
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM tenants ORDER BY kind DESC, createdDate ASC"
        ).fetchall()
    return [_row_to_tenant(r) for r in rows]


def get_tenant(tenant_id: str) -> dict[str, Any] | None:
    with _lock, _connect() as conn:
        r = conn.execute(
            "SELECT * FROM tenants WHERE tenantId = ?", (tenant_id,)
        ).fetchone()
    return _row_to_tenant(r) if r else None


def create_tenant(
    tenant_name: str,
    *,
    kind: str = TENANT_KIND_ORG,
    features: dict[str, Any] | None = None,
) -> dict[str, Any]:
    tenant_id = str(uuid.uuid4())
    tenant_name = normalize_org_name(tenant_name)
    if kind not in (TENANT_KIND_ORG, TENANT_KIND_SHARED):
        kind = TENANT_KIND_ORG
    now = _now()
    feat = json.dumps(features or {}, ensure_ascii=False)
    with _lock, _connect() as conn:
        conn.execute(
            "INSERT INTO tenants"
            " (tenantId, tenantName, kind, features, createdDate, updatedDate)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (tenant_id, tenant_name, kind, feat, now, now),
        )
        r = conn.execute(
            "SELECT * FROM tenants WHERE tenantId = ?", (tenant_id,)
        ).fetchone()
    return _row_to_tenant(r)


def update_tenant(
    tenant_id: str,
    *,
    tenant_name: str | None = None,
    features: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    current = get_tenant(tenant_id)
    if not current:
        return None
    name = (
        normalize_org_name(tenant_name)
        if tenant_name is not None
        else current["tenantName"]
    )
    feat = json.dumps(
        features if features is not None else current["features"],
        ensure_ascii=False,
    )
    with _lock, _connect() as conn:
        conn.execute(
            "UPDATE tenants SET tenantName = ?, features = ?, updatedDate = ?"
            " WHERE tenantId = ?",
            (name, feat, _now(), tenant_id),
        )
        r = conn.execute(
            "SELECT * FROM tenants WHERE tenantId = ?", (tenant_id,)
        ).fetchone()
    return _row_to_tenant(r) if r else None


def delete_tenant(tenant_id: str) -> str | None:
    """削除する。問題があればメッセージ、なければ None。"""
    if tenant_id in FIXED_TENANT_IDS:
        return "固定の棟は削除できません"
    tenant = get_tenant(tenant_id)
    if not tenant:
        return "棟が見つかりません"
    with _lock, _connect() as conn:
        used = conn.execute(
            "SELECT 1 FROM teams WHERE tenantId = ? LIMIT 1", (tenant_id,)
        ).fetchone()
        if used:
            return "チームが残っている棟は削除できません"
        conn.execute(
            "DELETE FROM tenant_memberships WHERE tenantId = ?", (tenant_id,)
        )
        conn.execute(
            "UPDATE user_tenant_prefs SET activeTenantId = NULL"
            " WHERE activeTenantId = ?",
            (tenant_id,),
        )
        conn.execute("DELETE FROM tenants WHERE tenantId = ?", (tenant_id,))
    return None


def list_tenant_memberships(tenant_id: str) -> list[dict[str, Any]]:
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM tenant_memberships WHERE tenantId = ?"
            " ORDER BY createdDate ASC",
            (tenant_id,),
        ).fetchall()
    return [_row_to_membership(r) for r in rows]


def get_tenant_membership(tenant_id: str, user_id: str) -> dict[str, Any] | None:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        r = conn.execute(
            "SELECT * FROM tenant_memberships WHERE tenantId = ? AND userId = ?",
            (tenant_id, user_id),
        ).fetchone()
    return _row_to_membership(r) if r else None


def upsert_tenant_membership(
    tenant_id: str,
    user_id: str,
    *,
    role: str,
    is_admin: bool = False,
) -> dict[str, Any] | None:
    """主鍵 / 招待鍵 / 共通鍵を渡す。tenant が無ければ None。"""
    if role not in (
        TENANT_ROLE_PRIMARY,
        TENANT_ROLE_GUEST,
        TENANT_ROLE_SHARED,
    ):
        role = TENANT_ROLE_GUEST
    if not get_tenant(tenant_id):
        return None
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        _upsert_membership_conn(
            conn, tenant_id, user_id, role=role, is_admin=is_admin, overwrite=True
        )
        r = conn.execute(
            "SELECT * FROM tenant_memberships WHERE tenantId = ? AND userId = ?",
            (tenant_id, user_id),
        ).fetchone()
    return _row_to_membership(r) if r else None


def remove_tenant_membership(tenant_id: str, user_id: str) -> None:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        conn.execute(
            "DELETE FROM tenant_memberships WHERE tenantId = ? AND userId = ?",
            (tenant_id, user_id),
        )
        pref = conn.execute(
            "SELECT activeTenantId FROM user_tenant_prefs WHERE userId = ?",
            (user_id,),
        ).fetchone()
        if pref and pref["activeTenantId"] == tenant_id:
            conn.execute(
                "UPDATE user_tenant_prefs SET activeTenantId = NULL, updatedDate = ?"
                " WHERE userId = ?",
                (_now(), user_id),
            )


def list_tenants_for_user(user_id: str) -> list[dict[str, Any]]:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT t.*, m.role AS role, m.isAdmin AS isAdmin"
            " FROM tenants t JOIN tenant_memberships m ON t.tenantId = m.tenantId"
            " WHERE m.userId = ? ORDER BY t.kind DESC, t.createdDate ASC",
            (user_id,),
        ).fetchall()
    out = []
    for r in rows:
        item = _row_to_tenant(r)
        item["role"] = r["role"]
        item["isAdmin"] = bool(r["isAdmin"])
        out.append(item)
    return out


def get_primary_tenant_id(user_id: str) -> str | None:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        r = conn.execute(
            "SELECT tenantId FROM tenant_memberships"
            " WHERE userId = ? AND role = ? LIMIT 1",
            (user_id, TENANT_ROLE_PRIMARY),
        ).fetchone()
    return r["tenantId"] if r else None


def can_access_tenant(tenant_id: str, user_id: str) -> bool:
    return get_tenant_membership(tenant_id, user_id) is not None


def is_tenant_admin(tenant_id: str, user_id: str) -> bool:
    m = get_tenant_membership(tenant_id, user_id)
    return bool(m and m["isAdmin"])


def tenant_id_of_team(team_id: str) -> str | None:
    team = get_team(team_id)
    return (team or {}).get("tenantId")


def is_tenant_admin_of_team(user_id: str, team_id: str) -> bool:
    """そのチームが属する棟の管理者か。基盤専用チームは対象外。"""
    tid = tenant_id_of_team(team_id)
    if not tid:
        return False
    return is_tenant_admin(tid, user_id)


# rag-app の管理判定が同じ文字列を見る。Keycloak のグループではない。
TENANT_SCOPE_ADMIN_GROUP = "TenantScopeAdmin"


def knowledge_proxy_groups(
    groups: list[str] | None, user_id: str, scope: str
) -> str:
    """ナレッジサービスへ渡すグループ文字列。

    対象スコープの棟の管理者には管理印を足す。印は署名の対象になり、
    そのリクエストのスコープにだけ効く。JWT に同じ名前があっても一度外し、
    棟の管理者であるときだけ付け直す。
    """
    cleaned = [g for g in (groups or []) if g and g != TENANT_SCOPE_ADMIN_GROUP]
    if user_id and scope and is_tenant_admin_of_team(user_id, scope):
        cleaned.append(TENANT_SCOPE_ADMIN_GROUP)
    return ",".join(cleaned)


def list_tenant_ids_administered(user_id: str) -> list[str]:
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT tenantId FROM tenant_memberships"
            " WHERE userId = ? AND isAdmin = 1",
            (user_id,),
        ).fetchall()
    return [r["tenantId"] for r in rows]


def list_teams_for_tenant_admin(user_id: str) -> list[dict[str, Any]]:
    """棟管理者が見られるチーム（管理対象棟のチーム）。"""
    tenant_ids = list_tenant_ids_administered(user_id)
    if not tenant_ids:
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for tid in tenant_ids:
        for team in list_teams_in_tenant(tid):
            if team["teamId"] in seen or team["teamId"] == ADMIN_TEAM_ID:
                continue
            seen.add(team["teamId"])
            out.append(team)
    return out


def get_active_tenant_id(user_id: str, *, allow_any: bool = False) -> str:
    """活性棟。保存値が使えるならそれ、なければ主鍵、なければ共有棟、なければ所属なし。

    allow_any はシステム管理者が、鍵が無くても保存済みの棟を維持するため。
    鍵も保存された活性棟も無ければ所属なしであり、特定の組織棟には落とさない。
    """
    user_id = normalize_email(user_id)
    with _lock, _connect() as conn:
        pref = conn.execute(
            "SELECT activeTenantId FROM user_tenant_prefs WHERE userId = ?",
            (user_id,),
        ).fetchone()
        saved = (pref["activeTenantId"] if pref else None) or None
        if saved:
            exists = conn.execute(
                "SELECT 1 FROM tenants WHERE tenantId = ?", (saved,)
            ).fetchone()
            member = conn.execute(
                "SELECT 1 FROM tenant_memberships WHERE tenantId = ? AND userId = ?",
                (saved, user_id),
            ).fetchone()
            if exists and (allow_any or member):
                return saved
    primary = get_primary_tenant_id(user_id)
    if primary:
        return primary
    if can_access_tenant(SHARED_TENANT_ID, user_id):
        return SHARED_TENANT_ID
    return NO_TENANT_ID


def set_active_tenant_id(
    user_id: str, tenant_id: str, *, allow_any: bool = False
) -> str | None:
    """活性棟を保存。鍵が無ければメッセージ。"""
    user_id = normalize_email(user_id)
    if not get_tenant(tenant_id):
        return "棟が見つかりません"
    if not allow_any and not can_access_tenant(tenant_id, user_id):
        return "この棟の鍵がありません"
    with _lock, _connect() as conn:
        conn.execute(
            "INSERT INTO user_tenant_prefs (userId, activeTenantId, updatedDate)"
            " VALUES (?, ?, ?)"
            " ON CONFLICT(userId) DO UPDATE SET"
            " activeTenantId = excluded.activeTenantId,"
            " updatedDate = excluded.updatedDate",
            (user_id, tenant_id, _now()),
        )
    return None


def list_teams_in_tenant(tenant_id: str) -> list[dict[str, Any]]:
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM teams WHERE tenantId = ? ORDER BY createdDate ASC",
            (tenant_id,),
        ).fetchall()
    return [_row_to_team(r) for r in rows]


def visible_tenant_ids_for_scope(active_tenant_id: str) -> set[str]:
    """活性棟で見てよい tenantId。共有棟は活性が共有のときだけ。"""
    return {active_tenant_id}


def team_visible_in_tenant(team_id: str, active_tenant_id: str) -> bool:
    """活性棟からそのチームのナレッジ／アプリを見てよいか。"""
    if team_id == ADMIN_TEAM_ID:
        return False
    team = get_team(team_id)
    if not team:
        return False
    tid = team.get("tenantId")
    return tid in visible_tenant_ids_for_scope(active_tenant_id)


def filter_team_ids_for_tenant(
    team_ids: list[str], active_tenant_id: str
) -> list[str]:
    allowed = visible_tenant_ids_for_scope(active_tenant_id)
    out: list[str] = []
    for tid in team_ids:
        if tid == ADMIN_TEAM_ID:
            continue
        team = get_team(tid)
        if team and team.get("tenantId") in allowed:
            out.append(tid)
    return out


# ---------------------------------------------------------------------------
# exApps
# ---------------------------------------------------------------------------
def _row_to_exapp(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "teamId": r["teamId"],
        "exAppId": r["exAppId"],
        "exAppName": r["exAppName"],
        "endpoint": r["endpoint"],
        "apiKey": r["apiKey"],
        "config": r["config"],
        "placeholder": r["placeholder"],
        "systemPrompt": r["systemPrompt"],
        "systemPromptKeyName": r["systemPromptKeyName"],
        "description": r["description"],
        "howToUse": r["howToUse"],
        "copyable": bool(r["copyable"]),
        "status": r["status"],
        "displayOrder": r["displayOrder"],
        "createdDate": r["createdDate"],
        "updatedDate": r["updatedDate"],
    }


def list_team_exapps(team_id: str) -> list[dict[str, Any]]:
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM exapps WHERE teamId = ?"
            " ORDER BY displayOrder IS NULL, displayOrder ASC, createdDate ASC, exAppId ASC",
            (team_id,),
        ).fetchall()
    return [_row_to_exapp(r) for r in rows]


def get_exapp(team_id: str, ex_app_id: str) -> dict[str, Any] | None:
    with _lock, _connect() as conn:
        r = conn.execute(
            "SELECT * FROM exapps WHERE teamId = ? AND exAppId = ?",
            (team_id, ex_app_id),
        ).fetchone()
    return _row_to_exapp(r) if r else None


def get_exapp_by_id(ex_app_id: str) -> dict[str, Any] | None:
    with _lock, _connect() as conn:
        r = conn.execute(
            "SELECT * FROM exapps WHERE exAppId = ?", (ex_app_id,)
        ).fetchone()
    return _row_to_exapp(r) if r else None


def _next_display_order(conn: sqlite3.Connection, team_id: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(displayOrder), -1) AS m FROM exapps WHERE teamId = ?",
        (team_id,),
    ).fetchone()
    return int(row["m"]) + 1


def _write_exapp(conn: sqlite3.Connection, ex_app_id: str, team_id: str, data: dict[str, Any]) -> None:
    now = _now()
    order = data.get("displayOrder")
    if isinstance(order, bool) or not isinstance(order, int):
        order = _next_display_order(conn, team_id)
    conn.execute(
        "INSERT OR REPLACE INTO exapps (exAppId, teamId, exAppName, endpoint, apiKey,"
        " config, placeholder, systemPrompt, systemPromptKeyName, description, howToUse,"
        " copyable, status, displayOrder, createdDate, updatedDate)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            ex_app_id,
            team_id,
            data.get("exAppName", ""),
            data.get("endpoint", ""),
            data.get("apiKey", ""),
            data.get("config", ""),
            data.get("placeholder", ""),
            data.get("systemPrompt"),
            data.get("systemPromptKeyName"),
            data.get("description", ""),
            data.get("howToUse", ""),
            1 if data.get("copyable") else 0,
            data.get("status", "draft"),
            order,
            data.get("createdDate", now),
            now,
        ),
    )


def create_exapp(team_id: str, data: dict[str, Any]) -> dict[str, Any]:
    ex_app_id = str(uuid.uuid4())
    # 複製元の番号を引き継がず、チームの末尾に置く。
    payload = {k: v for k, v in data.items() if k != "displayOrder"}
    with _lock, _connect() as conn:
        _write_exapp(conn, ex_app_id, team_id, payload)
        r = conn.execute(
            "SELECT * FROM exapps WHERE exAppId = ?", (ex_app_id,)
        ).fetchone()
    return _row_to_exapp(r)


def is_builtin_exapp(app: dict[str, Any] | None) -> bool:
    """源内の汎用ページ（チャット等）をカタログ登録した組み込みアプリか。"""
    if not app:
        return False
    try:
        cfg = json.loads(app.get("config") or "{}")
    except (json.JSONDecodeError, TypeError):
        return False
    return bool(cfg.get("builtin"))


# 組み込みページは AI アプリ一覧の末尾に、この順で並んでいた。
_BUILTIN_TAIL_ORDER = (
    "chat",
    "generate",
    "translate",
    "image",
    "diagram",
    "knowledge",
)


def _is_knowledge_search_config(ex_app_id: str, config: str | None) -> bool:
    if ex_app_id == "rag":
        return True
    try:
        cfg = json.loads(config or "{}")
    except (json.JSONDecodeError, TypeError):
        return False
    return isinstance(cfg, dict) and cfg.get("rag_role") == "search"


def _initial_display_order_key(row: sqlite3.Row) -> tuple:
    """番号が無い行を、これまでの一覧と同じ並びにするためのキー。"""
    ex_app_id = row["exAppId"]
    config = row["config"]
    if is_builtin_exapp({"exAppId": ex_app_id, "config": config}):
        group = 2
        try:
            builtin_rank = _BUILTIN_TAIL_ORDER.index(ex_app_id)
        except ValueError:
            builtin_rank = len(_BUILTIN_TAIL_ORDER)
    elif _is_knowledge_search_config(ex_app_id, config):
        group = 1
        builtin_rank = 0
    else:
        group = 0
        builtin_rank = 0
    # 作成日時はシードの初回登録のまま残ることがある。一覧が使っていたのは行の並び。
    return (group, builtin_rank, row["rowid"])


def _fill_missing_display_orders(conn: sqlite3.Connection) -> None:
    """displayOrder が空のアプリに番号を振る。既にある番号は変えない。"""
    rows = conn.execute(
        "SELECT rowid, exAppId, teamId, config, createdDate, displayOrder FROM exapps"
    ).fetchall()
    by_team: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        by_team.setdefault(row["teamId"], []).append(row)
    for items in by_team.values():
        missing = [row for row in items if row["displayOrder"] is None]
        if not missing:
            continue
        if len(missing) == len(items):
            ordered = sorted(items, key=_initial_display_order_key)
            for index, row in enumerate(ordered):
                conn.execute(
                    "UPDATE exapps SET displayOrder = ? WHERE exAppId = ?",
                    (index, row["exAppId"]),
                )
            continue
        known = [int(row["displayOrder"]) for row in items if row["displayOrder"] is not None]
        start = max(known) + 1
        missing.sort(key=lambda row: (row["createdDate"] or "", row["rowid"]))
        for offset, row in enumerate(missing):
            conn.execute(
                "UPDATE exapps SET displayOrder = ? WHERE exAppId = ?",
                (start + offset, row["exAppId"]),
            )


def display_order_sort_key(app: dict[str, Any]) -> tuple:
    order = app.get("displayOrder")
    if isinstance(order, bool) or not isinstance(order, int):
        order = 2**31 - 1
    return (order, str(app.get("createdDate") or ""), str(app.get("exAppId") or ""))


def sort_exapps_for_display(apps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(apps, key=display_order_sort_key)


def move_exapp_display_order(
    team_id: str, ex_app_id: str, direction: str
) -> dict[str, Any] | None:
    """チーム内で一つ上または下へ動かし、番号を振り直す。"""
    if direction not in ("up", "down"):
        return None
    if not get_exapp(team_id, ex_app_id):
        return None
    apps = list_team_exapps(team_id)
    index = next((i for i, app in enumerate(apps) if app["exAppId"] == ex_app_id), None)
    if index is None:
        return None
    target = index - 1 if direction == "up" else index + 1
    ordered = [app["exAppId"] for app in apps]
    if 0 <= target < len(ordered):
        ordered[index], ordered[target] = ordered[target], ordered[index]
    with _lock, _connect() as conn:
        for pos, app_id in enumerate(ordered):
            conn.execute(
                "UPDATE exapps SET displayOrder = ? WHERE teamId = ? AND exAppId = ?",
                (pos, team_id, app_id),
            )
        row = conn.execute(
            "SELECT * FROM exapps WHERE teamId = ? AND exAppId = ?",
            (team_id, ex_app_id),
        ).fetchone()
    return _row_to_exapp(row) if row else None


def list_builtin_exapps() -> list[dict[str, Any]]:
    """組み込みカタログ（下書き含む）。メニュー表示の判定用。"""
    teams = {t["teamId"]: t["teamName"] for t in list_teams()}
    with _lock, _connect() as conn:
        rows = conn.execute("SELECT * FROM exapps").fetchall()
    result = []
    for r in rows:
        app = _row_to_exapp(r)
        if is_builtin_exapp(app):
            result.append({**app, "teamName": teams.get(app["teamId"], "")})
    return result


def update_exapp(team_id: str, ex_app_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
    current = get_exapp(team_id, ex_app_id)
    if not current:
        return None
    incoming = {k: v for k, v in data.items() if v is not None}
    if is_builtin_exapp(current):
        incoming = {
            k: incoming[k]
            for k in ("exAppName", "description", "howToUse", "status")
            if k in incoming
        }
    merged = {**current, **incoming}
    merged["createdDate"] = current["createdDate"]
    with _lock, _connect() as conn:
        _write_exapp(conn, ex_app_id, team_id, merged)
        r = conn.execute(
            "SELECT * FROM exapps WHERE exAppId = ?", (ex_app_id,)
        ).fetchone()
    return _row_to_exapp(r)


def delete_exapp(team_id: str, ex_app_id: str, *, allow_builtin: bool = False) -> bool:
    """削除する。組み込みカタログは削除不可（False）。廃止シードだけ allow_builtin で消す。"""
    current = get_exapp(team_id, ex_app_id)
    if current and is_builtin_exapp(current) and not allow_builtin:
        return False
    with _lock, _connect() as conn:
        conn.execute(
            "DELETE FROM exapps WHERE teamId = ? AND exAppId = ?",
            (team_id, ex_app_id),
        )
        conn.execute(
            "DELETE FROM user_app_pins WHERE teamId = ? AND itemId = ?",
            (team_id, ex_app_id),
        )
    return True


def reassign_exapp_refs(team_id: str, old_id: str, new_id: str) -> None:
    """旧 exAppId のピン・履歴を新 ID へ付け替える。

    新 ID 側に既にあるピンは旧側を捨てる（PK 衝突回避）。履歴は両方残してよいので
    旧 ID のままにする（監査の識別子を書き換えない）。
    """
    with _lock, _connect() as conn:
        conflict_users = [
            r["userId"]
            for r in conn.execute(
                "SELECT userId FROM user_app_pins WHERE teamId = ? AND itemId = ?",
                (team_id, new_id),
            ).fetchall()
        ]
        if conflict_users:
            placeholders = ",".join("?" for _ in conflict_users)
            conn.execute(
                f"DELETE FROM user_app_pins WHERE teamId = ? AND itemId = ?"
                f" AND userId IN ({placeholders})",
                (team_id, old_id, *conflict_users),
            )
        conn.execute(
            "UPDATE user_app_pins SET itemId = ? WHERE teamId = ? AND itemId = ?",
            (new_id, team_id, old_id),
        )


def copy_exapp(team_id: str, ex_app_id: str, overrides: dict[str, Any]) -> dict[str, Any] | None:
    src = get_exapp(team_id, ex_app_id)
    if not src:
        return None
    data = {**src, **{k: v for k, v in overrides.items() if v is not None}}
    if not overrides.get("exAppName"):
        data["exAppName"] = f"{src['exAppName']} のコピー"
    data.pop("createdDate", None)
    return create_exapp(team_id, data)


def list_knowledge_scopes(
    user_id: str, is_system_admin: bool, tenant_id: str | None = None
) -> list[dict[str, Any]]:
    """ナレッジ UI 用のスコープ一覧（活性棟のチーム。共通は自棟にあるときだけ）。"""
    active = tenant_id or get_active_tenant_id(user_id)
    scopes: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(scope: str, name: str, kind: str, can_manage: bool) -> None:
        if scope in seen:
            if can_manage:
                for item in scopes:
                    if item["scope"] == scope:
                        item["canManage"] = True
            return
        seen.add(scope)
        scopes.append(
            {"scope": scope, "name": name, "kind": kind, "canManage": can_manage}
        )

    if team_visible_in_tenant(COMMON_TEAM_ID, active):
        _add(
            COMMON_TEAM_ID,
            "共有ナレッジ（共通）",
            "common",
            is_system_admin or is_tenant_admin_of_team(user_id, COMMON_TEAM_ID),
        )
    if is_system_admin and active and active != NO_TENANT_ID:
        for t in list_teams_in_tenant(active):
            if t["teamId"] in (COMMON_TEAM_ID, ADMIN_TEAM_ID):
                continue
            _add(t["teamId"], t.get("teamName") or t["teamId"], "team", True)
    for t in list_teams_for_tenant_admin(user_id):
        if t["teamId"] in (COMMON_TEAM_ID, ADMIN_TEAM_ID):
            continue
        if not team_visible_in_tenant(t["teamId"], active):
            continue
        _add(t["teamId"], t.get("teamName") or t["teamId"], "team", True)
    for t in list_teams_for_member(user_id):
        if t["teamId"] in (COMMON_TEAM_ID, ADMIN_TEAM_ID):
            continue
        if not team_visible_in_tenant(t["teamId"], active):
            continue
        _add(t["teamId"], t.get("teamName") or t["teamId"], "team", True)
    for t in list_inherited_teams_for_user(user_id):
        if t["teamId"] in (COMMON_TEAM_ID, ADMIN_TEAM_ID):
            continue
        if not team_visible_in_tenant(t["teamId"], active):
            continue
        _add(
            t["teamId"],
            f"{t.get('teamName') or t['teamId']}（配下・閲覧）",
            "team",
            False,
        )
    return scopes


def list_common_feature_apps() -> list[dict[str, str]]:
    """棟の機能設定に足す共通アプリ。公式カタログの ID は除く。

    公開済みだけ。下書きや、チームに置いたアプリは含めない。
    """
    official = set(OFFICIAL_CATALOG_EXAPP_IDS)
    apps: list[dict[str, str]] = []
    for app in list_team_exapps(COMMON_TEAM_ID):
        app_id = str(app.get("exAppId") or "")
        if not app_id or app_id in official or app.get("status") != "published":
            continue
        apps.append({"id": app_id, "label": str(app.get("exAppName") or app_id)})
    apps.sort(key=lambda item: item["label"])
    return apps


def builtin_feature_enabled(tenant_id: str | None, ex_app_id: str) -> bool:
    """tenants.features でアプリを隠す。キーが無ければ出す。"""
    if not tenant_id or not ex_app_id:
        return True
    tenant = get_tenant(tenant_id)
    if not tenant:
        return True
    features = tenant.get("features") or {}
    if ex_app_id not in features:
        return True
    return bool(features[ex_app_id])


def list_visible_exapps(
    user_id: str,
    is_system_admin: bool,
    tenant_id: str | None = None,
) -> list[dict[str, Any]]:
    """AI アプリ一覧（公開済み）を可視範囲で返す（teamName 付き）。

    - システム管理者: 活性棟＋共有棟（管理者ツールは常に可）
    - それ以外: 明示所属 + 主所属の配下 + 共通チーム（管理者ツールは除外）
    - 共通チームの公開アプリは全区のカタログに出す。ナレッジの部屋範囲とは独立
    """
    teams = {t["teamId"]: t["teamName"] for t in list_teams()}
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM exapps WHERE status = 'published'"
        ).fetchall()
    visible_team_ids = set(list_effective_team_ids_for_user(user_id))
    visible_team_ids.add(COMMON_TEAM_ID)
    if tenant_id:
        visible_team_ids = set(
            filter_team_ids_for_tenant(list(visible_team_ids), tenant_id)
        )
        visible_team_ids.add(COMMON_TEAM_ID)
    result = []
    for r in rows:
        app = _row_to_exapp(r)
        if app["teamId"] == ADMIN_TEAM_ID and not is_system_admin:
            continue
        if is_system_admin and app["teamId"] == ADMIN_TEAM_ID:
            result.append({**app, "teamName": teams.get(app["teamId"], "")})
            continue
        if app["teamId"] == COMMON_TEAM_ID:
            result.append({**app, "teamName": teams.get(app["teamId"], "")})
            continue
        if is_system_admin or app["teamId"] in visible_team_ids:
            if tenant_id and app["teamId"] != ADMIN_TEAM_ID:
                if not team_visible_in_tenant(app["teamId"], tenant_id):
                    continue
            result.append({**app, "teamName": teams.get(app["teamId"], "")})
    return sort_exapps_for_display(result)


# ---------------------------------------------------------------------------
# 利用者ごとの AI アプリ ピン留め（カテゴリ横断・本人のみ）
# ---------------------------------------------------------------------------
def list_user_app_pins(
    user_id: str, tenant_id: str | None = None
) -> list[dict[str, Any]]:
    """本人のピン留め一覧（displayOrder 昇順）。活性棟だけ返す。"""
    user_id = normalize_email(user_id)
    tenant_id = _scope_tenant_id(tenant_id)
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT teamId, itemId, displayOrder FROM user_app_pins"
            " WHERE userId = ? AND tenantId = ? ORDER BY displayOrder ASC",
            (user_id, tenant_id),
        ).fetchall()
    return [
        {"teamId": r["teamId"], "itemId": r["itemId"], "displayOrder": r["displayOrder"]}
        for r in rows
    ]


def _is_pinnable_app(
    user_id: str,
    team_id: str,
    item_id: str,
    is_system_admin: bool,
    tenant_id: str | None = None,
) -> bool:
    """ピン留め可能か（本人が見える公開 exApp、または共通チームの公式機能）。"""
    tenant_id = _scope_tenant_id(tenant_id)
    if team_id == COMMON_TEAM_ID and (
        item_id in GENU_APP_IDS or item_id in OFFICIAL_CATALOG_EXAPP_IDS
    ):
        if not builtin_feature_enabled(tenant_id, item_id):
            return False
        app = get_exapp(COMMON_TEAM_ID, item_id)
        # 未シード環境の後方互換。登録済みなら公開中だけピン留め可。
        if app is None:
            return True
        return app.get("status") == "published"
    visible = list_visible_exapps(user_id, is_system_admin, tenant_id)
    return any(a["teamId"] == team_id and a["exAppId"] == item_id for a in visible)


def add_user_app_pin(
    user_id: str,
    team_id: str,
    item_id: str,
    is_system_admin: bool,
    tenant_id: str | None = None,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """ピンを追加する。成功時は最新一覧、失敗時はエラーメッセージを返す。"""
    user_id = normalize_email(user_id)
    tenant_id = _scope_tenant_id(tenant_id)
    if not _is_pinnable_app(user_id, team_id, item_id, is_system_admin, tenant_id):
        return None, "ピン留めできないアプリです"
    with _lock, _connect() as conn:
        existing = conn.execute(
            "SELECT 1 FROM user_app_pins"
            " WHERE userId = ? AND teamId = ? AND itemId = ? AND tenantId = ?",
            (user_id, team_id, item_id, tenant_id),
        ).fetchone()
        if not existing:
            count_row = conn.execute(
                "SELECT COUNT(*) AS c FROM user_app_pins"
                " WHERE userId = ? AND tenantId = ?",
                (user_id, tenant_id),
            ).fetchone()
            if int(count_row["c"]) >= MAX_APP_PINS:
                return None, f"ピン留めは{MAX_APP_PINS}件までです"
            max_row = conn.execute(
                "SELECT COALESCE(MAX(displayOrder), -1) AS m FROM user_app_pins"
                " WHERE userId = ? AND tenantId = ?",
                (user_id, tenant_id),
            ).fetchone()
            next_order = int(max_row["m"]) + 1
            conn.execute(
                "INSERT INTO user_app_pins"
                " (userId, teamId, itemId, tenantId, displayOrder, pinnedDate)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, team_id, item_id, tenant_id, next_order, _now()),
            )
    return list_user_app_pins(user_id, tenant_id), None


def remove_user_app_pin(
    user_id: str, team_id: str, item_id: str, tenant_id: str | None = None
) -> list[dict[str, Any]]:
    user_id = normalize_email(user_id)
    tenant_id = _scope_tenant_id(tenant_id)
    with _lock, _connect() as conn:
        conn.execute(
            "DELETE FROM user_app_pins"
            " WHERE userId = ? AND teamId = ? AND itemId = ? AND tenantId = ?",
            (user_id, team_id, item_id, tenant_id),
        )
    return list_user_app_pins(user_id, tenant_id)


# ---------------------------------------------------------------------------
# exApp 実行履歴（会話継続/履歴表示のためにローカルでも保持する）
# ---------------------------------------------------------------------------
def _row_to_history(r: sqlite3.Row) -> dict[str, Any]:
    keys = r.keys()
    outputs = r["outputs"]
    if isinstance(outputs, str):
        outputs = strip_think_tags(outputs)
    return {
        "teamId": r["teamId"],
        "teamName": r["teamName"],
        "exAppId": r["exAppId"],
        "exAppName": r["exAppName"],
        "userId": r["userId"],
        "tenantId": r["tenantId"] if "tenantId" in keys else DEFAULT_TENANT_ID,
        "inputs": json.loads(r["inputs"] or "{}"),
        "outputs": outputs,
        "createdDate": r["createdDate"],
        "status": r["status"],
        "progress": r["progress"],
        "artifacts": json.loads(r["artifacts"]) if r["artifacts"] else None,
        "sessionId": r["sessionId"],
    }


def create_exapp_history(data: dict[str, Any]) -> dict[str, Any]:
    """AI アプリの実行結果を履歴として保存する。

    createdDate は (teamId, exAppId) 内で一意になるよう、衝突時は +1ms ずらす。
    """
    team_id = data.get("teamId", "")
    ex_app_id = data.get("exAppId", "")
    tenant_id = _scope_tenant_id(data.get("tenantId"))
    created = data.get("createdDate") or _now()
    with _lock, _connect() as conn:
        # 同一ミリ秒の衝突を避ける
        while conn.execute(
            "SELECT 1 FROM exapp_histories WHERE teamId = ? AND exAppId = ? AND createdDate = ?",
            (team_id, ex_app_id, created),
        ).fetchone():
            created = str(int(created) + 1)
        conn.execute(
            "INSERT INTO exapp_histories (teamId, exAppId, createdDate, teamName,"
            " exAppName, userId, tenantId, inputs, outputs, status, progress,"
            " artifacts, sessionId, statusUrl, statusOrigin, delivery)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                team_id,
                ex_app_id,
                created,
                data.get("teamName", ""),
                data.get("exAppName", ""),
                data.get("userId", ""),
                tenant_id,
                json.dumps(data.get("inputs") or {}, ensure_ascii=False),
                data.get("outputs", ""),
                data.get("status", "COMPLETED"),
                data.get("progress", ""),
                json.dumps(data["artifacts"], ensure_ascii=False)
                if data.get("artifacts")
                else None,
                data.get("sessionId"),
                data.get("statusUrl"),
                data.get("statusOrigin"),
                data.get("delivery"),
            ),
        )
        r = conn.execute(
            "SELECT * FROM exapp_histories WHERE teamId = ? AND exAppId = ? AND createdDate = ?",
            (team_id, ex_app_id, created),
        ).fetchone()
    return _row_to_history(r)


def update_exapp_history(
    team_id: str,
    ex_app_id: str,
    created_date: str,
    *,
    user_id: str,
    tenant_id: str,
    outputs: str | None = None,
    status: str | None = None,
    progress: str | None = None,
    artifacts: Any = None,
    update_artifacts: bool = False,
    pending_only: bool = False,
) -> dict[str, Any] | None:
    """実行履歴の状態と出力を更新する。本人・同一棟の1件だけを対象にする。

    pending_only を付けると、確定済みの履歴は書き換えない。
    """
    tenant_id = _scope_tenant_id(tenant_id)
    sets: list[str] = []
    params: list[Any] = []
    if outputs is not None:
        sets.append("outputs = ?")
        params.append(outputs)
    if status is not None:
        sets.append("status = ?")
        params.append(status)
        if status in ("COMPLETED", "ERROR"):
            # 確定したら問い合わせ先は残さない
            sets.append("statusUrl = NULL")
    if progress is not None:
        sets.append("progress = ?")
        params.append(progress)
    if update_artifacts:
        sets.append("artifacts = ?")
        params.append(
            json.dumps(artifacts, ensure_ascii=False) if artifacts is not None else None
        )
    if not sets:
        return get_exapp_history(
            team_id, ex_app_id, created_date, user_id, tenant_id
        )
    params.extend([team_id, ex_app_id, created_date, user_id, tenant_id])
    with _lock, _connect() as conn:
        cur = conn.execute(
            f"UPDATE exapp_histories SET {', '.join(sets)}"
            " WHERE teamId = ? AND exAppId = ? AND createdDate = ?"
            " AND userId = ? AND tenantId = ?"
            + (
                " AND statusUrl IS NOT NULL AND status IN ('IN_PROGRESS', 'ACCEPTED')"
                if pending_only else ""
            ),
            params,
        )
        if cur.rowcount == 0:
            return None
        r = conn.execute(
            "SELECT * FROM exapp_histories"
            " WHERE teamId = ? AND exAppId = ? AND createdDate = ?"
            " AND userId = ? AND tenantId = ?",
            (team_id, ex_app_id, created_date, user_id, tenant_id),
        ).fetchone()
    return _row_to_history(r) if r else None


def rename_exapp_history_case(
    team_id: str,
    ex_app_id: str,
    created_date: str,
    *,
    user_id: str,
    tenant_id: str,
    case_title: str,
) -> dict[str, Any] | None:
    """本人の履歴について、入力の案件名だけを差し替える。"""
    title = case_title.strip()
    if not title:
        return None
    tenant_id = _scope_tenant_id(tenant_id)
    with _lock, _connect() as conn:
        r = conn.execute(
            "SELECT inputs FROM exapp_histories"
            " WHERE teamId = ? AND exAppId = ? AND createdDate = ?"
            " AND userId = ? AND tenantId = ?",
            (team_id, ex_app_id, created_date, user_id, tenant_id),
        ).fetchone()
        if not r:
            return None
        try:
            inputs = json.loads(r["inputs"] or "{}")
        except json.JSONDecodeError:
            inputs = {}
        if not isinstance(inputs, dict):
            inputs = {}
        inputs["caseTitle"] = title
        conn.execute(
            "UPDATE exapp_histories SET inputs = ?"
            " WHERE teamId = ? AND exAppId = ? AND createdDate = ?"
            " AND userId = ? AND tenantId = ?",
            (
                json.dumps(inputs, ensure_ascii=False),
                team_id,
                ex_app_id,
                created_date,
                user_id,
                tenant_id,
            ),
        )
        updated = conn.execute(
            "SELECT * FROM exapp_histories"
            " WHERE teamId = ? AND exAppId = ? AND createdDate = ?"
            " AND userId = ? AND tenantId = ?",
            (team_id, ex_app_id, created_date, user_id, tenant_id),
        ).fetchone()
    return _row_to_history(updated) if updated else None


def fail_in_progress_exapp_histories(ex_app_id: str, message: str) -> int:
    """残った受付中・処理中の履歴をエラーにする。再起動で消えたジョブ向け。"""
    with _lock, _connect() as conn:
        cur = conn.execute(
            "UPDATE exapp_histories SET status = 'ERROR', progress = '', outputs = ?"
            " WHERE exAppId = ? AND status IN ('IN_PROGRESS', 'ACCEPTED')",
            (message, ex_app_id),
        )
        return int(cur.rowcount)


def has_pending_async_exapp_history(
    team_id: str, ex_app_id: str, created: str, user_id: str, tenant_id: str
) -> bool:
    """問い合わせ中の本人・同一棟の履歴が残っているかを確認する。"""
    with _lock, _connect() as conn:
        return conn.execute(
            "SELECT 1 FROM exapp_histories"
            " WHERE teamId = ? AND exAppId = ? AND createdDate = ?"
            " AND userId = ? AND tenantId = ? AND statusUrl IS NOT NULL"
            " AND status IN ('IN_PROGRESS', 'ACCEPTED')",
            (team_id, ex_app_id, created, user_id, _scope_tenant_id(tenant_id)),
        ).fetchone() is not None


def list_pending_async_exapp_histories() -> list[dict[str, Any]]:
    """問い合わせ先を持つ未完了の履歴。起動時の再開用で、API の応答には使わない。"""
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM exapp_histories"
            " WHERE statusUrl IS NOT NULL AND status IN ('IN_PROGRESS', 'ACCEPTED')"
            " ORDER BY createdDate ASC",
        ).fetchall()
    return [
        {
            **_row_to_history(r),
            "statusUrl": r["statusUrl"],
            "statusOrigin": r["statusOrigin"],
            "delivery": r["delivery"],
        }
        for r in rows
    ]


def list_exapp_histories(
    team_id: str,
    ex_app_id: str,
    user_id: str,
    tenant_id: str | None = None,
) -> list[dict[str, Any]]:
    """指定ユーザーの、特定 AI アプリの実行履歴を新しい順で返す。活性棟だけ。"""
    tenant_id = _scope_tenant_id(tenant_id)
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM exapp_histories"
            " WHERE teamId = ? AND exAppId = ? AND userId = ? AND tenantId = ?"
            " ORDER BY createdDate DESC",
            (team_id, ex_app_id, user_id, tenant_id),
        ).fetchall()
    return [_row_to_history(r) for r in rows]


def _history_for_cleanup(row: sqlite3.Row) -> dict[str, Any]:
    """非同期の成果物は自前のキーだけを削除対象にする。旧履歴の URL 互換は維持する。"""
    hist = _row_to_history(row)
    if row["delivery"] is not None:
        for artifact in hist["artifacts"] or []:
            if isinstance(artifact, dict):
                artifact.pop("file_url", None)
    return hist


def get_exapp_history(
    team_id: str,
    ex_app_id: str,
    created_date: str,
    user_id: str | None = None,
    tenant_id: str | None = None,
    *,
    for_cleanup: bool = False,
) -> dict[str, Any] | None:
    tenant_id = _scope_tenant_id(tenant_id)
    with _lock, _connect() as conn:
        if user_id is not None:
            r = conn.execute(
                "SELECT * FROM exapp_histories"
                " WHERE teamId = ? AND exAppId = ? AND createdDate = ?"
                " AND userId = ? AND tenantId = ?",
                (team_id, ex_app_id, created_date, user_id, tenant_id),
            ).fetchone()
        else:
            r = conn.execute(
                "SELECT * FROM exapp_histories"
                " WHERE teamId = ? AND exAppId = ? AND createdDate = ? AND tenantId = ?",
                (team_id, ex_app_id, created_date, tenant_id),
            ).fetchone()
    if r is None:
        return None
    return _history_for_cleanup(r) if for_cleanup else _row_to_history(r)


def list_exapp_histories_older_than(cutoff_created: str) -> list[dict[str, Any]]:
    """createdDate が cutoff より古い実行履歴を返す。"""
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM exapp_histories WHERE createdDate < ?",
            (cutoff_created,),
        ).fetchall()
    return [_history_for_cleanup(r) for r in rows]


def delete_histories_older_than(cutoff_created: str) -> int:
    """createdDate が cutoff より古い実行履歴を削除する。削除件数を返す。"""
    with _lock, _connect() as conn:
        cur = conn.execute(
            "DELETE FROM exapp_histories WHERE createdDate < ?",
            (cutoff_created,),
        )
        return cur.rowcount


def delete_exapp_history(
    team_id: str,
    ex_app_id: str,
    created_date: str,
    user_id: str | None = None,
    tenant_id: str | None = None,
) -> bool:
    tenant_id = _scope_tenant_id(tenant_id)
    with _lock, _connect() as conn:
        if user_id is not None:
            cur = conn.execute(
                "DELETE FROM exapp_histories"
                " WHERE teamId = ? AND exAppId = ? AND createdDate = ?"
                " AND userId = ? AND tenantId = ?",
                (team_id, ex_app_id, created_date, user_id, tenant_id),
            )
        else:
            cur = conn.execute(
                "DELETE FROM exapp_histories"
                " WHERE teamId = ? AND exAppId = ? AND createdDate = ? AND tenantId = ?",
                (team_id, ex_app_id, created_date, tenant_id),
            )
        return cur.rowcount > 0


def list_exapp_histories_by_session(
    team_id: str,
    ex_app_id: str,
    session_id: str,
    user_id: str | None = None,
    tenant_id: str | None = None,
) -> list[dict[str, Any]]:
    """同一 sessionId の実行履歴を古い順で返す（会話単位の削除用）。"""
    if not session_id:
        return []
    tenant_id = _scope_tenant_id(tenant_id)
    with _lock, _connect() as conn:
        if user_id is not None:
            rows = conn.execute(
                "SELECT * FROM exapp_histories"
                " WHERE teamId = ? AND exAppId = ? AND sessionId = ?"
                " AND userId = ? AND tenantId = ?"
                " ORDER BY createdDate ASC",
                (team_id, ex_app_id, session_id, user_id, tenant_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM exapp_histories"
                " WHERE teamId = ? AND exAppId = ? AND sessionId = ? AND tenantId = ?"
                " ORDER BY createdDate ASC",
                (team_id, ex_app_id, session_id, tenant_id),
            ).fetchall()
    return [_history_for_cleanup(r) for r in rows]


def delete_exapp_histories_by_session(
    team_id: str,
    ex_app_id: str,
    session_id: str,
    user_id: str | None = None,
    tenant_id: str | None = None,
) -> int:
    """同一 sessionId の実行履歴をまとめて削除する。削除件数を返す。"""
    if not session_id:
        return 0
    tenant_id = _scope_tenant_id(tenant_id)
    with _lock, _connect() as conn:
        if user_id is not None:
            cur = conn.execute(
                "DELETE FROM exapp_histories"
                " WHERE teamId = ? AND exAppId = ? AND sessionId = ?"
                " AND userId = ? AND tenantId = ?",
                (team_id, ex_app_id, session_id, user_id, tenant_id),
            )
        else:
            cur = conn.execute(
                "DELETE FROM exapp_histories"
                " WHERE teamId = ? AND exAppId = ? AND sessionId = ? AND tenantId = ?",
                (team_id, ex_app_id, session_id, tenant_id),
            )
        return cur.rowcount
