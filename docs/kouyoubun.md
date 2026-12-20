# 公用文点検（kouyoubun）

文化審議会建議「公用文作成の考え方」に沿って、機械で拾える表記を候補として出します。Compose の **profile `kouyoubun`** でオプション起動します。

点検スクリプトは [minowatoyo/jp-kouyoubun-skill](https://github.com/minowatoyo/jp-kouyoubun-skill) の `kouyoubun_lint.py` を、規則を変えずに同梱しています。非公式の補助であり、文化庁・文部科学省・デジタル庁の公式判定ではありません。最終判断は人が行い、自団体の公用文規程を優先します。

## 起動

```bash
docker compose --profile kouyoubun up -d --build

# または .env に
# COMPOSE_PROFILES=kouyoubun
```

画面は `/kouyoubun` です。未起動のときは有効化手順だけ出ます。

## 使い方

画面は「案件一覧」「点検」「結果」「出力」のタブです。

1. 「案件一覧」で案件名を付けて作る。名前は後から変えられる
2. 「点検」で本文を貼るか、txt / Markdown / Word（`.docx`） / 文字入り PDF を入れ、型（原則型・標準型・読みやすさ型）を選んで点検する
3. 「結果」で指摘を見る。区分は必須・推奨・判断
4. 「出力」で一意に決まる表記だけを機械修正し、直した全文を保存する

案件は利用者と棟で分けます。原稿、点検結果、機械修正後の全文は案件に残ります。監査には案件名と件数だけを残し、本文は残しません。

LLM による書き直しや添削はしません。法令と条例そのものは対象外です。

## 環境変数

| 変数 | 説明 | 例 |
|------|------|-----|
| `COMPOSE_PROFILES` | `kouyoubun` を含めると起動 | `kouyoubun` |
| `KOYOUBUN_APP_URL` | backend → サービス | `http://kouyoubun-app:8029/invoke` |
| `KOYOUBUN_MAX_BYTES` | 1 ファイルのバイト上限 | `10485760` |
| `KOYOUBUN_MAX_CHARS` | 本文の字数上限 | `200000` |

## 出典

- 出典：「「公用文作成の考え方」について（建議）」（文化庁）（https://www.bunka.go.jp/seisaku/bunkashingikai/kokugo/hokoku/93650001_01.html）（2026年12月4日に利用）
- 出典：「公用文における漢字使用等について（平成22年内閣訓令第1号）」（文化庁ウェブサイト掲載）（https://www.bunka.go.jp/kokugo_nihongo/sisaku/joho/joho/kijun/sanko/koyobun/pdf/kunrei.pdf）（2026年12月4日に利用）
- 「「公用文作成の考え方」について（建議）」及び「公用文における漢字使用等について（平成22年内閣訓令第1号）」を、minowatoyo が加工して作成した点検スクリプトを同梱しています。詳細は `kouyoubun-app/vendor/NOTICE.md` を見てください。
