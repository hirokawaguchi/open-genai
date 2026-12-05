# 文書生成・合成サービス 連携契約（procuretech-editor）

`procuretech-editor`（Markdown エディタ）は、ヒアリングシート（Excel）から章別 Markdown を
生成し、出力ファイルを Word/Excel に組み立てる後段処理を、**差し替え可能（pluggable）な外部
サービス**に委譲します。生成ロジック（テンプレート・プロンプト・LLM/Dify 連携）は非公開の
別サービスに閉じ込め、Open GENAI 本体はこの契約に沿って HTTP で呼び出すだけです。

公開リポジトリには、この契約を満たす**公開の汎用リファレンス実装** `procuretech-generate-app/`
を同梱しています。ナビゲーションシート
（`B1=hearing-sheet`、設問と回答は別セル、`生成指示`）を読み取り、
設問ごとの材料ファイルと生成指示に基づく成果物 Markdown の生成・Word(.docx) 合成・
様式ダウンロードまで一通り動作します。成果物の本文は LLM で書きます
（未設定・失敗時は成果物を作らず README に注記します）。
テーマ無しの「素の文書」の Word 化の既定バックエンドでもあり
（`EDITOR_COMPOSE_URL`）、`docker compose up` で標準起動します。
入力シートは `notebook-app`（専用ページ `/notebook`）で作れます。
本番のテーマ固有生成サービス（例: 調達仕様書）は非公開のため本リポジトリには含めません。

- 呼び出し元クライアント: `procuretech-editor-app/app/generate.py`
- 汎用リファレンス実装（生成側）: `procuretech-generate-app/app/main.py`

## エンドポイント一覧

| メソッド / パス | 用途 |
| --- | --- |
| `POST {base_url}/generate` | 生成ジョブ開始（multipart で Excel をアップロード） |
| `GET  {base_url}/status/{request_id}` | 進捗ポーリング |
| `GET  {base_url}/waiting/{request_id}` | 生成ジョブの待ち画像（任意。`image/png`） |
| `POST {base_url}/waiting-picture` | 書き出し待ち用の画像（任意。`image/png`） |
| `GET  {base_url}/result/{request_id}` | 生成結果 zip の取得 |
| `POST {base_url}/compose` | 順序付き Markdown を指定形式（既定 `.docx`）に合成し zip で返す |
| `POST {base_url}/excel` | 書き出し時に、その時点の章 Markdown＋保存パラメータから Excel を生成（任意実装） |
| `GET  {base_url}/template/{input_key}` | 入力（ヒアリングシート）の様式ファイルを配信（任意実装） |

`base_url` はテーマ定義の `api_url`（省略時は環境変数 `EDITOR_GENERATE_URL`）。
`api_key` が設定されている場合、すべてのリクエストに `X-API-Key` ヘッダを付与します
（省略時は `EDITOR_GENERATE_API_KEY`）。

### POST /generate

- `multipart/form-data`
  - ファイル: テーマ定義の各入力 `key`（例: `systemplan`, `global`, `hearing`）＝アップロード Excel。
  - フォーム: `username`（利用者識別）, `doc_type`（テーマの文書種別。例 `specification`）,
    `options`（任意の JSON 文字列）。
- 応答: `{"request_id": "<id>"}`（`200` または `202`）。
- 汎用リファレンス実装は先頭シートの種別マーカーと設問行を読む。
  - `B1`: 種別マーカー `hearing-sheet`（旧 `navigation-sheet` も可）
  - `A2` / `B2`: 見出し `項目` / `回答`（旧見出し `値` も読む）
  - 3 行目以降: 設問（A）と回答（B）。各行が 1 つの材料ファイル。回答の改行はセル内改行
  - A 列 `生成指示` の B セル: 成果物 Markdown を書くための処理指示（LLM）
  - 旧形式（A 列 `ナビゲーション` の B に Markdown 表）も読む
  項目の追加・改名・削除は自由。空雛形は `GET /template/hearing`（`navigation` も可）。
  画面からの作成は [`docs/notebook.md`](notebook.md)。
  結果 zip は `README.md`（概要と同梱一覧）、`01_設問名.md`（回答の転記。表・見出しなど Markdown はそのまま）、
  指示があるときは `生成文書.md`（`section_key=generated`）を含む。
  LLM 未設定・失敗・指示空のときは `生成文書.md` を作らず、README の「注記」に理由を書く。

### GET /status/{request_id}

- 応答: `{"status": "processing" | "success" | "error", "progress": <0-100>, "current_step"?: str, "waiting_ready"?: bool, "error"?: str}`
- `error` のときは `error` にユーザー提示用メッセージ（例: Dify 失敗理由）を入れることを推奨。
- `waiting_ready` は任意。待ち画像（プロジェクト識別用。仕様書本文では使わない）が
  `GET /waiting/{request_id}` で取れるときに `true`。エディタは進捗パーセントと併せて表示する。
  完了予定時刻は画像にも応答にも含めない。

### GET /waiting/{request_id}

- 任意実装。応答: `200` で `image/png`。未知の `request_id` は `404`。
- ジョブはあるが画像未準備なら、実装側のフォールバック PNG を返してよい。

### POST /waiting-picture

- 任意実装。ジョブに紐づかない待ち画像を都度生成する。
- Open GENAI エディタの書き出し待ち表示は、この API を呼ばず、Markdown 生成時に
  取り込んだ `images/{request_id}_waiting.png` を流用する（無ければフォールバック）。
- 本文: `{ "username"?: str }`（省略可）。
- 応答: 常に `200` で `image/png`。画像生成に失敗してもフォールバック PNG を返す。

### GET /result/{request_id}

- 応答: `application/zip`。中身は以下（詳細は「結果 zip の構造」）。
  - 章別 Markdown（`section*.md`, `README.md`, `rfi1.md` など）
  - 任意で `images/{request_id}_waiting.png`（待ち画像。案件フォルダの `images/` へ取り込まれる。Word 本文には埋め込まない）
  - `sections.json`（各ファイルへ安定 ID＝`section_key` を付与するマニフェスト）
  - 任意で `template_data.json`（書き出し時の Excel 生成に使う保存パラメータ。
    例: `{"nextyear":"2027","phaselist":"1, 2, 3","projectName":"…"}`）。
    Open GENAI 側はファイルとして取り込まず、プロジェクトのパラメータとして保持し、
    `/excel` 呼び出し時に `params` として送り返す。

### POST /compose

- `application/json`

```json
{
  "outputs": [
    {
      "name": "調達仕様書",
      "format": "docx",
      "sections": [
        { "filename": "section1.md", "content": "# 背景\n...\n![図](images/zu1.png)" },
        { "filename": "section2.md", "content": "# 目的\n..." }
      ]
    }
  ],
  "reference": "specification",
  "assets": {
    "images/zu1.png": "<base64>"
  }
}
```

- `outputs[].sections` は**呼び出し元で解決済みの本文を順序どおり**に並べたもの。
- `outputs[].format` は任意。`docx`（既定）/ `html` / `pptx` / `txt` / `md`。
  省略時は従来どおり `.docx`。未対応の形式は `422` `{"error": "…"}`（その出力は呼び出し元がスキップする）。
- 生成側は連結した Markdown を指定形式へ変換する。
  - **docx**: テーマ固有サービス（例: spec-app / pandoc）またはリファレンス実装（python-docx）。
    リファレンス実装では、文字組みを保ち、ヘッダー・題名・見出しに装飾罫を付けない。
  - **html / pptx / txt / md**: 公開リファレンス実装 `procuretech-generate-app` が担う。
    エディタは docx をテーマの `/compose` へ、それ以外を `EDITOR_COMPOSE_URL` へ振り分ける。
    html は縦スクロールの庁内文書。pptx は既定で LLM（`OPENAI_BASE_URL`、空なら Ollama）が
    見出し骨格のうえに節ごとの用途・役割と要点を載せ、題名は原文の事実（と判断）を完全文にし、
    伏せた内容レビューで deck JSON を組み、装飾帯・装飾罫のない 16:9 のスライドに描く。
    描画前に溢れる・空のレイアウトは分割または全幅へ直す。
    分岐・関係・完成イメージは図枠を置く。原稿の ```` ```mermaid ```` は呼び出し元が
    先に PNG 化して assets に載せる。ノートが新たに図にした枚だけ
    `need_mermaid` → `POST /compose/jobs/{id}/mermaid`。同期 `/compose` と画像化失敗時は箱と矢印。
    スライド題名と同じ見出しは本文に出さない。収まらない KPI（文書番号・日付など）は項目表に直す。根拠原文はスピーカーノート（pptx）に残す。
    `GENERATE_PPTX_LLM=0` または計画失敗時は html を長文変換、pptx を見出し分割へ落とす。
    出力の `plan` を false にすると、その pptx だけ見出し分割にする。チャットは省略し、従来どおり計画する。Markdown エディタは、ファイル名が「-スライド.md」（「-スライド-2.md」を含む）の原稿だけ plan を false にする。
    `GENERATE_PPTX_REVIEW=0` でレビューだけ省略。
- `reference` は任意（Word のスタイル参照ドキュメントの種別など）。docx 以外では無視してよい。
- `assets` は任意。本文が参照する**画像を `{相対パス: base64}`** で渡す。視覚形式（docx / html / pptx）では
  画像を埋め込む。html は data URI で単一ファイルにする。md / txt は画像を埋め込まない。
  相対パスは Markdown の画像記法 `![alt](相対パス)` と一致させること。
  **Mermaid 図はコードのままでは画像化されない**ため、呼び出し元（エディタ）が
  視覚形式の合成前に PNG 画像へ変換して `assets` に載せ、本文の ```` ```mermaid ```` ブロックを
  画像参照へ差し替えてから送る。md / txt では Mermaid をコードのまま残す。
- 応答: `application/zip`。出力ファイルごとに `<name>.<format>` を格納。

### POST /excel

Excel 出力（見積費用総括表・プロポーザル一次審査表など）は、**書き出し（合成）時**に
その時点の（編集済み）章 Markdown と保存パラメータから生成する。

- `application/json`

```json
{
  "builder": "quotation",
  "params": { "nextyear": "2027", "phaselist": "1, 2, 3", "projectName": "…", "username": "…" },
  "sections": { "background": "# 背景\n…", "system": "# システム要件\n…" }
}
```

- `builder`: 生成方法の識別子（例: `quotation`=見積費用総括表 / `primaryexam`=一次審査表）。
  どの章を使うか・LLM/Dify をどう呼ぶかは**生成側が builder ごとに決める**。
- `params`: 生成時に保存したパラメータ（`/generate` の `template_data.json` 由来）。
- `sections`: 現時点の（編集済み）章本文を `{section_key: 本文}` で渡す。生成側は builder に
  必要な章だけ使う。**ソース章が欠落していればその章はスキップ**して部分的に作成する。
- 応答:
  - `200`: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`（xlsx バイト列）。
  - `422`: 生成対象なし・パラメータ不足など、**この出力をスキップすべき**とき（`{"error": "…"}`）。
    呼び出し元は当該出力を最終 zip から外し、利用者に理由を提示する。
  - `400`/`5xx`: 不正・失敗。

長時間かかる一次審査表は、任意で非同期ジョブにもできる。

- `POST {base_url}/excel/jobs` → `202` `{request_id, status, progress, current_step}`
- `GET {base_url}/excel/jobs/{request_id}` → 進捗（`current_step` に章・見出し）
- `GET {base_url}/excel/jobs/{request_id}/result` → 完了時 xlsx
- 未実装なら `POST /excel` の同期応答にフォールバックする。

### GET /template/{input_key}

- テーマ定義の入力 `key`（例: `systemplan`, `global`, `hearing`, `navigation`）に対応する**様式**
  （空フォームの Excel）を配信する。実装は任意（未対応なら `404`）。
  汎用リファレンス実装は `hearing` / `navigation` で空のヒアリングシート（`hearing-sheet.xlsx`）を返す。
- 応答: `200` で `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`、
  `Content-Disposition: attachment; filename="..."`。見つからなければ `404`。
- テーマ定義の入力に `"template": true` を付けると、エディタの生成ダイアログに
  「様式をダウンロード」リンクが表示され、`GET /procuretech-editor/themes/{theme}/inputs/{key}/template`
  経由でこのファイルが配布される（ExApp が取得して署名付き URL で返す）。

## 結果 zip の構造 と `sections.json`

`sections.json` を zip に含めると、各ファイルへ**安定 ID（`section_key`）**を関連付けて取り込みます。
これにより、後段の合成定義がファイル名の変更に強くなります。

```json
{
  "theme": "procurement_spec",
  "sections": [
    { "file": "section1.md", "section_key": "background",       "title": "背景",         "order": 1 },
    { "file": "section2.md", "section_key": "businessPurpose",  "title": "目的",         "order": 2 },
    { "file": "rfi1.md",     "section_key": "rfi",              "title": "情報提供依頼",  "order": 10 }
  ]
}
```

- `section_key`: 章の安定 ID。合成定義（どの出力にどの章をどの順で入れるか）はこの ID で参照する。
  `sections.json` に載っていない手動アップロードのファイルは `file_id` で参照する。
- `order`: 取り込み時の表示順の目安。

## Excel 出力（書き出し時に生成）

見積費用総括表・プロポーザル一次審査表のような **Excel 出力は `/generate` 時に固定せず、
書き出し（合成）時に `/excel` で生成**する。これにより、取り込み後に章 Markdown を編集した
内容が Excel（特に一次審査表）にも反映される（参考実装と同じ運用）。

- 合成定義では出力種別 `kind=excel` と生成方法 `builder`（例 `quotation` / `primaryexam`）を持つ。
  ソース章は生成側が決めるため、Excel 出力は `items`（章の並び）を持たない。
- 書き出し時、Open GENAI 側は有効な Excel 出力ごとに `/excel` を呼び、返った xlsx を
  最終 zip（`.docx` と同じ zip）に同梱する。`422`（対象章なし等）や通信失敗（Dify 504 等）
  ならその出力だけ外し、Word など他成果物は zip に残して利用者へ理由を提示する。
- 見積費用総括表は Markdown に依存せず `params`（`nextyear`/`phaselist`）から作る。
  一次審査表は `sections` の該当章（section2/4/5/6 相当）を LLM/Dify で要件抽出して作る。

## テーマ定義（管理者設定）

テーマ↔ヒアリングシート↔API の紐づけは環境変数 `EDITOR_GENERATE_THEMES`(JSON 配列) で与える。
未設定時は `EDITOR_GENERATE_URL` を用いる単一テーマ（調達仕様書）を既定で使う。

```json
[
  {
    "id": "procurement_spec",
    "label": "調達仕様書",
    "doc_type": "specification",
    "api_url": "http://procuretech-spec-app:8016",
    "api_key": "",
    "inputs": [
      { "key": "systemplan", "label": "情報化企画書（systemplan.xlsx）", "marker": "systemplan", "accept": ".xlsx", "template": true },
      { "key": "global",     "label": "全般的事項（global.xlsx）",       "marker": "global",     "accept": ".xlsx", "template": true }
    ]
  }
]
```

## 関連環境変数

| 変数 | 既定 | 用途 |
| --- | --- | --- |
| `EDITOR_GENERATE_URL` | （空） | 既定テーマの生成/合成サービス base URL |
| `EDITOR_GENERATE_API_KEY` | （空） | `X-API-Key` に付与するキー |
| `EDITOR_GENERATE_TIMEOUT` | `180` | 呼び出しタイムアウト（秒） |
| `EDITOR_GENERATE_DOC_TYPE` | `specification` | 既定テーマの `doc_type` |
| `EDITOR_GENERATE_THEMES` | （空） | テーマ定義（JSON 配列） |
| `EDITOR_COMPOSE_URL` | `http://procuretech-generate-app:8016` | 素の文書（テーマ無し）の Word 合成先（汎用サービス） |
| `EDITOR_COMPOSE_API_KEY` | `EDITOR_GENERATE_API_KEY` | 汎用合成サービスへ付与するキー |

## ローカル検証（汎用リファレンス実装）

契約を満たす**公開の汎用リファレンス実装** `procuretech-generate-app` は標準起動します。
`/generate`・`/status`・`/result`・`/compose`・`/excel`・`/template`
を実装し、ナビゲーションシートで生成〜Word 合成〜様式ダウンロードまで一通り確認できます
（LLM/Dify 不要）。テーマ無しの素の文書の Word 化は既定でこのサービスが担います。

```bash
docker compose up -d
# これ単体を生成 API にも使う場合は EDITOR_GENERATE_URL=http://procuretech-generate-app:8016 を設定
```

単一入力のサンプルテーマ（ナビゲーションシート 1 枚）を試すには、`EDITOR_GENERATE_THEMES` に次を設定します。

```json
[
  {
    "id": "sample",
    "label": "サンプル文書",
    "doc_type": "sample",
    "api_url": "http://procuretech-generate-app:8016",
    "inputs": [
      { "key": "hearing", "label": "ヒアリングシート", "marker": "hearing-sheet", "accept": ".xlsx", "template": true }
    ]
  }
]
```

入力シートの作り方は [`docs/notebook.md`](notebook.md) を参照してください。

本番の非公開生成サービスを使う場合は、gitignore 対象のオーバーレイ
`docker-compose.procuretech-spec.yml` を重ねて起動します。

```bash
docker compose \
  -f docker-compose.yml -f docker-compose.procuretech-spec.yml \
  --profile procuretech-spec up -d
# .env で EDITOR_GENERATE_URL=http://procuretech-spec-app:8016 を設定
```
