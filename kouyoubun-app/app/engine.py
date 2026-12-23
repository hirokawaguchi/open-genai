"""同梱した点検スクリプトを呼ぶ。規則は書き換えない。"""

from __future__ import annotations

import sys
from pathlib import Path

from .errors import KouyoubunError

VENDOR = Path(__file__).resolve().parents[1] / "vendor"
if str(VENDOR) not in sys.path:
    sys.path.insert(0, str(VENDOR))

import kouyoubun_lint as lint  # noqa: E402

PROFILES = lint.PROFILES
KINDS = ("auto", "normal", "speech")
PROFILE_LABELS = {
    "strict": "原則型",
    "standard": "標準型",
    "plain": "読みやすさ型",
}


def _joyo():
    try:
        return lint.load_joyo()
    except OSError as exc:
        raise KouyoubunError("常用漢字の一覧を読めませんでした。", 500) from exc


def inspect_text(
    src: str,
    *,
    profile: str = "standard",
    kanji: bool = True,
    kind: str = "auto",
) -> dict:
    if profile not in PROFILES:
        raise KouyoubunError("型は原則型、標準型、読みやすさ型のどれかです。")
    if kind not in KINDS:
        raise KouyoubunError("文書の種類は auto / normal / speech のどれかです。")
    joyo = _joyo() if kanji else None
    detected, words = lint.detect_kind(src) if kind == "auto" else (kind, ["指定"])
    findings = lint.lint_text(
        src,
        profile,
        kanji=kanji,
        joyo=joyo,
        kind=detected,
    )
    return {
        "profile": profile,
        "kind": detected,
        "kindWords": words,
        "findings": [item.to_json() for item in findings],
        "summary": lint.summarize(findings),
        "keigo": lint.keigo_stats(src),
    }


def fix_text(src: str, *, profile: str = "standard", kanji: bool = True, kind: str = "auto") -> dict:
    if profile not in PROFILES:
        raise KouyoubunError("型は原則型、標準型、読みやすさ型のどれかです。")
    fixed, log = lint.fix_text(src, profile)
    remaining = inspect_text(fixed, profile=profile, kanji=kanji, kind=kind)
    remaining["fixed"] = fixed
    remaining["changes"] = log
    remaining["changeCount"] = len(log)
    return remaining
