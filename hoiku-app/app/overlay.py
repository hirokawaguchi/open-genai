"""環境 overlay の前処理・読み込み・初期設定を読み込む。

`HOIKU_CUSTOMIZATION=module:ClassName` を指定すると、起動時にそのクラスを読み込む。
`HOIKU_OVERLAY_DIR` を指定すると、そのディレクトリを import パスに足す。
未設定なら差し込みなしで、ChilmAI の既定動作になる。

overlay のクラスは、必要なメソッドだけ持てばよい（すべて任意）。

- ``create_preprocessor()`` → ChilmAI の ``BasePreprocessor`` サブクラス
- ``create_parser()`` → ChilmAI の ``InputParser`` サブクラス
- ``default_mapping()`` → 初期の列名マッピング（dict）
- ``data_rules()`` → データ画面に出す説明（dict）

overlay コードはアプリと同じ権限で動くため、信頼できるコードだけを指定する。
指定があるのに読み込めない場合は、黙って既定へ戻さず、例外で止める。
"""

from __future__ import annotations

import importlib
import os
import sys
from functools import lru_cache
from typing import Any


class OverlayError(RuntimeError):
    """overlay の指定・読み込みに失敗したときに送出する。"""


def _ensure_overlay_dir() -> None:
    directory = (os.environ.get("HOIKU_OVERLAY_DIR") or "").strip()
    if directory and directory not in sys.path:
        sys.path.insert(0, directory)


@lru_cache(maxsize=1)
def _customization() -> Any | None:
    spec = (os.environ.get("HOIKU_CUSTOMIZATION") or "").strip()
    if not spec:
        return None
    _ensure_overlay_dir()
    if ":" not in spec:
        raise OverlayError(
            f"HOIKU_CUSTOMIZATION は 'module:ClassName' の形式で指定してください: {spec!r}"
        )
    module_name, _, class_name = spec.partition(":")
    module_name = module_name.strip()
    class_name = class_name.strip()
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001
        raise OverlayError(
            f"overlay モジュールを読み込めませんでした: {module_name}（{exc}）"
        ) from exc
    try:
        klass = getattr(module, class_name)
    except AttributeError as exc:
        raise OverlayError(f"overlay クラスが見つかりません: {spec}") from exc
    try:
        return klass()
    except Exception as exc:  # noqa: BLE001
        raise OverlayError(
            f"overlay クラスを初期化できませんでした: {spec}（{exc}）"
        ) from exc


def load() -> None:
    """起動時に overlay を読み込む。指定が不正なら例外で止める。"""
    _customization()


def _call(name: str) -> Any | None:
    inst = _customization()
    if inst is None:
        return None
    fn = getattr(inst, name, None)
    if fn is None:
        return None
    return fn()


def preprocessor() -> Any | None:
    """overlay の前処理インスタンス。無ければ None。"""
    return _call("create_preprocessor")


def parser() -> Any | None:
    """overlay の読み込みインスタンス。無ければ None。"""
    return _call("create_parser")


def mapping_override() -> dict[str, Any] | None:
    """overlay の初期列名マッピング。無ければ None。"""
    result = _call("default_mapping")
    return result if isinstance(result, dict) else None


def data_rules() -> dict[str, Any] | None:
    """overlay のデータ画面説明。無ければ None。"""
    result = _call("data_rules")
    return result if isinstance(result, dict) else None
