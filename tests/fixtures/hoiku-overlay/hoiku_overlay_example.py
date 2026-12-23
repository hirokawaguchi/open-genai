"""テスト用の架空 overlay。example.jp 想定で、実在自治体の基準は含まない。

指数合計から点数を作り直し、画面の説明文と初期列名を差し替える。
overlay の作り方の最小例でもある。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pandas as pd
from chilmai.generic.config import DEFAULT_CONFIG
from chilmai.generic.preprocessor import BasePreprocessor


class ExampleCityPreprocessor(BasePreprocessor):
    """指数合計の降順で点数（score_1）を作る、架空の前処理。"""

    def validate(
        self,
        children_df: pd.DataFrame,
        daycares_df: pd.DataFrame,
    ) -> list[dict[str, Any]]:
        if "指数合計" not in children_df.columns:
            return [
                {
                    "message": "申込者データに 指数合計 の列が必要です。",
                    "type": "config",
                    "code": None,
                }
            ]
        return []

    def transform_children(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        # 指数合計が高いほど優先。同点は申請者番号の小さい順でタイブレーク。
        out["score_1"] = self.rank_by(
            out,
            [("指数合計", "desc"), ("child_id", "asc")],
        )
        return out


class ExampleCityCustomization:
    """hoiku-app が読み込む overlay のエントリクラス。"""

    def create_preprocessor(self) -> ExampleCityPreprocessor:
        return ExampleCityPreprocessor()

    def default_mapping(self) -> dict[str, dict[str, str]]:
        mapping = deepcopy(DEFAULT_CONFIG)
        mapping["output"]["result_daycare_name"] = "選考結果施設名"
        return mapping

    def data_rules(self) -> dict[str, Any]:
        return {
            "intro": "この棟では、申込者データの 指数合計 から点数を作り直します。",
            "sections": [
                {
                    "heading": "点数",
                    "paragraphs": ["指数合計が高いほど優先します。"],
                    "items": ["同点のときは申請者番号の小さい順に並べます。"],
                },
            ],
        }
