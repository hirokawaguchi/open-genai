# 二週間の仕事

二週間の仕事は、[Tasklog](tasklog.md) の期枠ビューです。

- 画面: `/tasklog?view=timebox`
- `/nishukan` と `/jigyo` は、そのビューへ転送します
- 起動: `docker compose --profile tasklog up -d --build`

期枠の列、所属長、定型、受付鍵は課題管理の期枠タブにあります。規則は [docs/tasklog.md](tasklog.md) です。受付 URL は `POST /api/nishukan/arrivals/{定型ID}` のままです。`nishukan-app` のコンテナは起動しません。
