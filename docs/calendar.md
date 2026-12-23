# カレンダー

普段の Google カレンダーや Outlook と、庁内の日時を重ねて見るアプリです。この画面へ予定を移す運用は求めません。日常の予定の正本は、利用者が普段開いているカレンダーです。
Compose の **profile `calendar`** でオプション起動します。

## 起動

```bash
docker compose --profile calendar up -d --build
```

または `.env` に `COMPOSE_PROFILES=calendar` を足して、普段の起動に含めます。
`calendar-app` のポートはホストに出しません。ブラウザは Open GENAI の `/calendar` と `/api/calendar/*` 経由です。

未起動のあいだはアプリ一覧に出ません。`/calendar` を開くと有効化手順だけを表示します。

## 構成

- 専用ページ: `/calendar`
- フロント: `genai-web/packages/web/src/open-genai/calendar/`
- マイクロサービス: `calendar-app`（コンテナ `open-genai-calendar-app`。内部ポート `8028`）
- backend は `/calendar/*` を HMAC 付きでプロキシする
- 公開フィードだけはログインなしで、トークンで返す
- 連携 URL とフィードトークンは暗号化する。画面と監査には出さない

## 画面

ヘッダと使い方は小さくし、月・週・日の重ね表示に画面を使います。左はミニ月とカレンダー一覧です。右端はチャットのアイコンだけで、開くとチャットが予定の上に重なります。メールと同じ開閉です。

連携した Google / Outlook の予定は読み取り専用です。日程調整の候補、課題の開始と期限、研修の期限は、各アプリが起動しているときだけ重ねます。自分用の予定作成は補助です。

## 連携

最初の連携は ICS です。OAuth と CalDAV は使いません。

1. Google の「iCal 形式の秘密のアドレス」、または Outlook の公開 ICS URL を登録する
2. 公開 ICS の URL を、普段のカレンダーに「URL で追加」する
3. 以降の確認は、普段のカレンダーでも `/calendar` でもできる

公開フィードに入れるもの:

- 日程調整: 自分が関係する候補日時（題名に「候補」と付ける）
- 課題管理: 担当が自分の課題の開始日と期限
- 研修: 自分への割当の期限
- `/calendar` で補助的に作った自分用の予定

公開フィードに入れないもの:

- 重ねて表示している Google / Outlook の予定。入れると同じ予定が二重になる

相手側の ICS 更新は数時間遅れることがあります。画面には最終取得時刻を出します。「更新」でその場で取り直せます。閉域で外へ出られないときは、ICS ファイルの取り込みを使います。

トークンは再発行できます。古い URL はすぐに無効になります。予定の題名はフィードに載るので、個人情報は題名に書かないでください。

## 公開フィード

Google と Outlook のサーバが URL を取りに来ます。庁内だけのホストでは届きません。日程調整と同じく、インターネットから届く `CALENDAR_PUBLIC_ENDPOINT` を別に置きます。例は `https://calendar.example.jp` と [`proxy/calendar.public.conf.example`](../proxy/calendar.public.conf.example)。公開するのは `/feeds/{token}.ics` だけです。ログイン画面、`/api`、Keycloak はこのホストに出しません。

公開の受け口が無い環境では、庁内の `/api/calendar/feeds/{token}.ics` は確認用です。Google / Outlook からは購読できません。

## 接続先

ループバック、リンクローカル、クラウドのメタデータへは接続しません。プライベートアドレスは既定で拒否します。庁内のグループウェア ICS を取るときだけ `CALENDAR_ALLOW_PRIVATE=1` にします。

## 監査と入力制限

連携の追加と削除、フィードの発行と再発行、補助の予定操作を監査します。連携 URL、予定の題名、メモは残しません。

チャットの発言と、予定の題名・メモ・場所には、チャットと同じ入力制限をかけます。使うモデルは棟のモデル制御で止めます。

## 環境変数

| 変数 | 既定 | 用途 |
| --- | --- | --- |
| `CALENDAR_APP_URL` | `http://calendar-app:8028/invoke` | backend からの接続先 |
| `CALENDAR_PUBLIC_ENDPOINT` | （空） | Google / Outlook が取りに来る公開 URL |
| `CALENDAR_SECRET` | （空。空なら `INTERNAL_SIGNING_SECRET`） | 連携 URL とトークンの暗号鍵 |
| `CALENDAR_ALLOW_PRIVATE` | `0` | `1` でプライベートアドレスを許可 |
| `CALENDAR_REFRESH_SECONDS` | `900` | 連携 ICS を取り直す間隔（秒） |
| `CALENDAR_MODEL` | `DEFAULT_MODEL`、無ければ `qwen2.5:7b` | チャットに使うモデル |
| `OPENAI_BASE_URL` | （空なら Ollama の `/v1`） | モデルの接続先 |
| `COMPOSE_PROFILES` | （空） | `calendar` を含めると起動 |

`calendar_app_data` ボリュームに連携と予定が残ります。契約終了時の `docker compose down -v` で、ほかのボリュームと一緒に消えます。
