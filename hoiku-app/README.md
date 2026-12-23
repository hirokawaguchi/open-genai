# 保育所入所選考

申込者データと保育所データから、点数・転園・きょうだい条件を守った入所選考を行う Open GENAI のアプリです。画面は `/hoiku` です。

起動と連携の手順は [docs/hoiku.md](../docs/hoiku.md) を参照してください。計算は [ChilmAI](https://github.com/CyberAgent/ChilmAI) のコアライブラリを使います。詳細は [NOTICE.md](NOTICE.md) を見てください。

自治体ごとの個別ルールは、公開版には入れず、環境ごとの overlay（`HOIKU_OVERLAY_DIR` / `HOIKU_CUSTOMIZATION`）で差し込みます。手順は [docs/hoiku.md](../docs/hoiku.md) を参照してください。
