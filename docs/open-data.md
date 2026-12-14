# オープンデータ実証

公開データのカタログ検索、自然文・選択式の集計、表データの整形を、職員が同じ画面で試用する OpenGENAI アプリです。ポータルを書き換えず、別の試用環境で効果を比較します。

## 起動と動作確認

開発用 Compose でアプリを起動し、OpenGENAI にログインして、データを入れる棟を選びます。`TENANT_ID` には管理画面で確認した棟の ID を指定してください。

```sh
docker compose --profile open-data up -d --build
docker compose --profile open-data exec open-data-app \
  python -m app.import_snapshot --db "/data/${TENANT_ID}/catalog.db" \
  --manifest /app/samples/manifest.json
```

`/open-data` のカタログで「人口」を検索し、集計の対象に「地区別・月別の人口と世帯数」を選びます。`人口` の合計を `集計日` でグループ化すると、1月から順に 2585、2598、2617 人になります。月をまたいだ人口合計には意味がないので、年単位の人口を出す例としては使いません。整形では同じ CSV の3列目の見出しを変更し、プレビューを確認して出力できます。

自然文検索・集計案を使う場合は `.env` に `OPEN_DATA_MODEL` を指定し、backend とアプリを再作成します。既定の推論先は `OLLAMA_BASE_URL` の `/v1` です。別の OpenAI 互換先を使う場合は専用の `OPEN_DATA_OPENAI_BASE_URL` と必要に応じて `OPEN_DATA_OPENAI_API_KEY` を設定します。

カタログの自然文欄に「地区別の住民数を月ごとに比べたい」などと入力します。モデルには質問だけを送り、提案された検索語で当該棟のカタログを照合します。表示する資料・出典はカタログに登録済みのものだけです。詳細の「この資料を分析」で対象ファイルと質問を引き継ぎ、集計案を確認してから実行できます。集計案の作成時は選択した資料名と列定義もモデルに送りますが、ファイルやセル値は送信しません。質問に個人情報や非公開情報は入力しないでください。自然文機能が使えない場合も、キーワード検索と選択式集計を利用できます。

本番構成でも `--profile open-data` を使用します。アプリ自体はホストポートを開きません。利用者は既存の認証と棟の機能設定を通り、評価データの書き出しはその棟の管理者またはシステム管理者だけが行えます。試用環境の TLS・接続許可・アカウント・推論先は環境別の overlay に置きます。

## 公開データの追加・更新

1. 利用条件・出典を確認し、個人情報を含まないことを確認した公開カタログ CSV（データセット一覧とリソース一覧）と、操作を許可する CSV/XLSX を別ディレクトリに用意します。公開されていても、個人情報を含む行や列は試用に持ち込みません。必要に応じ、公開一覧から試用対象の行・列を抽出したコピーを使用します。
2. [サンプルのマニフェスト](../open-data-app/samples/manifest.json) を基に、取得日、元 URL、ライセンス、版、対象ファイルの相対パスと SHA-256 を設定します。`public: true` と `nonPii: true` はオペレーターの確認結果であり、自動判定ではありません。ファイルの公開・個人情報確認を一般利用者の自己申告だけに委ねないため、画面からの任意アップロードは提供しません。
3. `datasetCsv.columns` と `resourceCsv.columns` のフィールド名に公開 CSV の列名を割り当てます。`id`、`datasetId`、`title`、`format` の対応を確認します。データセットの分野・年度・検索キーワードは `category`、`year`、`keyword1`〜`keyword3`。集計対象年が不明な場合は、更新日から推定せず空にします。個別の URL 列がない場合は `sourceUrlTemplate` を設定できます（例：`https://example.jp/dataset/{id:0>5}/`、`https://example.jp/resource/?id={id}`）。リソースはデータセット ID で結合し、ライセンスの個別指定がなければデータセット側を引き継ぎます。
4. 解析を許可する CSV は `analysisEnabled: true` にして、全列の `columns` を元の順序で定義します。型は `string`、`integer`、`number`、`date`。比率や指標コードなど加算・平均してはいけない列には `aggregatable: false` を設定します。年次・地区別の集計には、小計・総計行の混在や単位の差を確認済みの資産を使います。
5. 合意した棟の `/data/<棟ID>/catalog.db` へ `app.import_snapshot` で取り込みます。overlay のマニフェスト一式はコンテナに読み取り専用で渡し、リポジトリには含めません。再取込はスナップショット単位。同じ版の別内容は拒否し、不正な新しい取込で古い版を置き換えません。`catalog.db.assets/` に取込済みバイナリがあるため、更新・バックアップ・終了時処理で DB とセットで扱います。

整形では原本を上書きしません。出力前に見出し・空行・列名変更や対象外の行を確認します。数式や意味を損ねる結合セル、型を安全に扱えない構造は指摘し、CSV 化を止めます。Excel は `.xlsx` のみで、PDF・旧 `.xls` などはカタログ情報のみです。分析は 8 MiB・5万行まで、整形は 5 MiB・1万行までを基本とし、別途列数・セル数上限があります。

Excel が空列まで記録した既定の列幅だけでは、整形の列数上限には達しません。CSV には印刷設定は含まれず、ふりがなや値の意味を保持できない付加情報がある場合は CSV 化を止めます。

[Harunobu](https://www.digital.go.jp/resources/machine-readability-rule/harunobu) v0.3.0 の標準モード（外部 AI 無効）で、出力可能な表の前後を比較します。採点対象外・上限超過時は未採点扱いです。自治体標準オープンデータセットの対象に対しては、承認ファイルに別途 `odsProfile: { name, version, sourceUrl, columns }` を設定します。各 `columns` は `name`、`type`、`required` を持ち、出力結果の必須列・必須値・型を点検します。これらの採点は標準への完全適合証明ではありません。

## 読み取り API

OpenGENAI のアプリ用 JWT を `Authorization: Bearer` で渡します。棟はその利用者の活性棟を使い、クライアントから変更することはできません。操作画面は誤って棟を跨がないよう現在の想定棟 ID を `X-Open-Data-Scope` で送信します。機械クライアントには試用棟に限定したアカウントを用意し、試験用トークンを URL・ファイル・コードに残さないでください。

```sh
BASE=https://genai.example.jp/api/open-data
curl -fsS -H "Authorization: Bearer ${TOKEN}" "${BASE}/openapi.json"
curl -fsS -G -H "Authorization: Bearer ${TOKEN}" \
  --data-urlencode 'q=人口' --data 'format=csv&limit=10' "${BASE}/datasets"
curl -fsS -H "Authorization: Bearer ${TOKEN}" \
  "${BASE}/datasets/sample-population?resourceOffset=0&resourceLimit=30"
curl -fsS -H "Authorization: Bearer ${TOKEN}" \
  "${BASE}/resources/sample-population-csv/file" -o sample.csv
```

検索では `normalized=false` で表記ゆれを吸収しない比較モードにできます。これは同じスナップショットの検索方式の比較であり、現行のポータル検索を再現するものではありません。試用アプリが承認済みとして取り込んだファイルだけが API で取得可能です。

## 職員試用と評価の進め方

- 先に操作説明を行い、接続・認証、3機能の操作、質問窓口を案内します。頻出課題を定め、代表データ・正解・利用手順・手直しの範囲をそろえてから測定します。問い合わせの受付・不具合対応・定期振り返りは運営の作業であり、アプリの自動処理ではありません。
- 同じ課題コードで従来手順と試用版を比べます。カタログは対象発見の成否・取得時間を測り、キーワード・自然文の検索方式と機械クライアント経由の取得も比較します。解析は正答との一致、整形は値を保った出力と採点結果で成否を判断し、各々の時間・手直しも測ります。試行順で結果が偏る場合は順序を入れ替えます。
- 画面の「試用結果の記録」に課題コード・比較区分・成否・所要時間・手直し時間を入力します。コードに人名・所属・個人別の番号を含めず、質問原文も記録しません。管理者は計測 CSV と整形証跡 ZIP を出力できます。前後の採点や変換条件の詳細は、プレビューから保存する JSON を併用します。
- `python -m app.summarize_trial trial-events.csv`（`open-data-app` ディレクトリから実行）で、課題・比較区分別の試行数、成功率、所要時間・手直し中央値を得られます。少人数の試用結果を全庁の効果とは扱わず、母数・失敗例・運用負担・優先度を報告し、次期導入の要求仕様案に反映します。
- 終了時は成果物を別に保管・提出したうえで、独立した試用環境を停止し、試用専用 DB・バイナリ・ログ・バックアップ等を合意した範囲で消去して報告します。[リポジトリの削除スクリプト](../scripts/purge-and-report.sh) は独立した Compose プロジェクト用で、共有環境にはそのまま使いません。

## テスト

```
cd open-data-app
python -m pip install -r requirements.txt pytest
python -m pytest tests
```

認証・棟の分離を含む統合テストは、リポジトリルートで `python -m pip install -r open-data-app/requirements.txt -r backend/requirements.txt -r tests/requirements.txt` を実行してから `python -m pytest open-data-app/integration/test_gateway.py` を実行します。フロントエンドの対象テストは `genai-web` で `npm run web:test -- tests/open-genai/open-data` を実行します。
