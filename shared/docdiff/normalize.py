"""比較キー。表示文は残し、キーだけ空白と番号を畳む。"""

from __future__ import annotations

import re
import unicodedata

_KANJI_NUM = "〇零一二三四五六七八九十百千"
_ARTICLE = re.compile(rf"^第[{_KANJI_NUM}0-9]+[条章節項款目]\s*")
_DECIMAL = re.compile(r"^[0-9]+(?:\.[0-9]+)*[.)）、]\s*")
_DECIMAL_OUTLINE = re.compile(r"^[0-9]+(?:\.[0-9]+)+\s+")
_PAREN = re.compile(r"^\([0-9]+\)\s*")
_CIRCLED = re.compile(r"^[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]\s*")
_BULLET = re.compile(r"^[・●■□▪◦•\-－—]\s*")
_PATTERNS = (_ARTICLE, _DECIMAL, _DECIMAL_OUTLINE, _PAREN, _CIRCLED, _BULLET)


def strip_numbering(text: str) -> str:
    """先頭の条番号・箇条書き番号・記号を外す。本文が消えるときは元の文を返す。"""
    current = text.strip()
    for _ in range(4):
        updated = current
        for pattern in _PATTERNS:
            updated = pattern.sub("", updated, count=1).lstrip()
        if updated == current:
            break
        current = updated
    return current or text.strip()


def _noncharacter(ch: str) -> bool:
    code = ord(ch)
    return (code & 0xFFFE) == 0xFFFE or 0xFDD0 <= code <= 0xFDEF


def _compat_kanji(ch: str) -> bool:
    """康熙部首と互換漢字。見た目は通常の漢字で、符号だけ違う。"""
    code = ord(ch)
    return 0x2F00 <= code <= 0x2FDF or 0xF900 <= code <= 0xFAFF or 0x2F800 <= code <= 0x2FA1F


def fold_compat(text: str) -> str:
    """表示文を揃える。互換漢字は通常の漢字にし、文字でない符号は除く。"""
    parts: list[str] = []
    for ch in text or "":
        if _noncharacter(ch):
            continue
        if _compat_kanji(ch):
            folded = unicodedata.normalize("NFKC", ch)
            parts.append(folded or ch)
            continue
        parts.append(ch)
    return "".join(parts)


def folded_units(text: str) -> tuple[str, list[int]]:
    """下線用。各文字を NFKC にし、畳んだ文字から元の位置へ戻す。"""
    chars: list[str] = []
    origin: list[int] = []
    for index, ch in enumerate(text or ""):
        if _noncharacter(ch):
            continue
        for out in unicodedata.normalize("NFKC", ch):
            chars.append(out)
            origin.append(index)
    return "".join(chars), origin


def match_key(text: str, *, ignore_numbering: bool) -> str:
    base = unicodedata.normalize("NFKC", text or "").strip()
    if ignore_numbering:
        stripped = strip_numbering(base)
        if stripped:
            base = stripped
    return re.sub(r"\s+", "", base)
