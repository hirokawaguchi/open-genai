"""ブロック列の対応。完全一致、近い範囲の曖昧一致、移動の順。"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from .model import Block
from .normalize import folded_units, match_key

_FUZZY = 72


@dataclass
class Diff:
    kind: str
    old: Block | None = None
    new: Block | None = None
    old_spans: list[list[int]] = field(default_factory=list)
    new_spans: list[list[int]] = field(default_factory=list)
    cells: list[dict] = field(default_factory=list)
    location: str = ""

    def to_dict(self) -> dict:
        return {
            "id": "",
            "kind": self.kind,
            "location": self.location,
            "oldId": self.old.id if self.old else None,
            "newId": self.new.id if self.new else None,
            "oldSpans": self.old_spans,
            "newSpans": self.new_spans,
            "cells": self.cells,
        }


def align(old: list[Block], new: list[Block], *, ignore_numbering: bool = True) -> list[Diff]:
    old_paths = _paths(old)
    new_paths = _paths(new)
    matcher = difflib.SequenceMatcher(
        a=[block.key for block in old],
        b=[block.key for block in new],
        autojunk=False,
    )
    diffs: list[Diff] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "delete":
            diffs.extend(Diff(kind="delete", old=block) for block in old[i1:i2])
        elif tag == "insert":
            diffs.extend(Diff(kind="insert", new=block) for block in new[j1:j2])
        else:
            diffs.extend(_pair(old[i1:i2], new[j1:j2]))
    diffs = _moves(diffs)
    for diff in diffs:
        anchor = diff.new or diff.old
        if anchor is None:
            continue
        if diff.new is not None:
            diff.location = new_paths.get(diff.new.id, "")
        else:
            diff.location = old_paths.get(diff.old.id, "") if diff.old else ""
        if diff.kind == "change" and diff.old and diff.new:
            diff.old_spans, diff.new_spans = _spans(diff.old.text, diff.new.text)
            diff.cells = _cells(diff.old, diff.new, ignore_numbering=ignore_numbering)
    return diffs


def _pair(olds: list[Block], news: list[Block]) -> list[Diff]:
    candidates: list[tuple[int, int, int]] = []
    for i, old in enumerate(olds):
        for j, new in enumerate(news):
            if not old.key or not new.key:
                continue
            if old.key == new.key:
                score = 100
            elif min(len(old.key), len(new.key)) < 4:
                continue
            else:
                score = int(fuzz.ratio(old.key, new.key))
            if score >= _FUZZY:
                candidates.append((score, i, j))
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    used_old: set[int] = set()
    used_new: set[int] = set()
    pairs: list[tuple[int, int]] = []
    for _score, i, j in candidates:
        if i in used_old or j in used_new:
            continue
        used_old.add(i)
        used_new.add(j)
        pairs.append((i, j))
    diffs: list[Diff] = []
    for i, j in sorted(pairs):
        kind = "move" if olds[i].key == news[j].key else "change"
        diffs.append(Diff(kind=kind, old=olds[i], new=news[j]))
    for i, block in enumerate(olds):
        if i not in used_old:
            diffs.append(Diff(kind="delete", old=block))
    for j, block in enumerate(news):
        if j not in used_new:
            diffs.append(Diff(kind="insert", new=block))
    return diffs


def _moves(diffs: list[Diff]) -> list[Diff]:
    inserts = [diff for diff in diffs if diff.kind == "insert" and diff.new and diff.new.key]
    used: set[int] = set()
    for diff in diffs:
        if diff.kind != "delete" or diff.old is None or not diff.old.key:
            continue
        for index, insert in enumerate(inserts):
            if index in used or insert.new is None:
                continue
            if insert.new.key == diff.old.key:
                diff.kind = "move"
                diff.new = insert.new
                used.add(index)
                insert.kind = "drop"
                break
    return [diff for diff in diffs if diff.kind != "drop"]


def _spans(old: str, new: str) -> tuple[list[list[int]], list[list[int]]]:
    """下線は NFKC で揃えたあとの違いだけ。康熙部首と通常の漢字は同じ字なので線を付けない。"""
    old_folded, old_origin = folded_units(old)
    new_folded, new_origin = folded_units(new)
    matcher = difflib.SequenceMatcher(a=old_folded, b=new_folded, autojunk=False)
    old_spans: list[list[int]] = []
    new_spans: list[list[int]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        old_span = _project(old, old_origin, i1, i2)
        new_span = _project(new, new_origin, j1, j2)
        if old_span:
            old_spans.append(old_span)
        if new_span:
            new_spans.append(new_span)
    return _merge(old_spans), _merge(new_spans)


def _project(text: str, origin: list[int], start: int, end: int) -> list[int] | None:
    if start >= end or not origin:
        return None
    left = origin[start]
    right = origin[end - 1] + 1
    while left < right and text[left].isspace():
        left += 1
    while right > left and text[right - 1].isspace():
        right -= 1
    if left >= right:
        return None
    return [left, right]


def _merge(spans: list[list[int]]) -> list[list[int]]:
    if not spans:
        return []
    merged = [spans[0]]
    for start, end in spans[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _cells(old: Block, new: Block, *, ignore_numbering: bool) -> list[dict]:
    if not old.grid or not new.grid:
        return []
    rows = max(len(old.grid), len(new.grid))
    found: list[dict] = []
    for row in range(rows):
        left = old.grid[row] if row < len(old.grid) else []
        right = new.grid[row] if row < len(new.grid) else []
        cols = max(len(left), len(right))
        for col in range(cols):
            old_text = left[col] if col < len(left) else ""
            new_text = right[col] if col < len(right) else ""
            if match_key(old_text, ignore_numbering=ignore_numbering) != match_key(
                new_text, ignore_numbering=ignore_numbering
            ):
                found.append({"row": row, "col": col, "old": old_text, "new": new_text})
    return found


def _paths(blocks: list[Block]) -> dict[str, str]:
    stack: list[tuple[int, str]] = []
    paths: dict[str, str] = {}
    for block in blocks:
        if block.kind == "heading":
            level = max(block.level, 1)
            stack = [(lv, text) for lv, text in stack if lv < level]
            stack.append((level, _short(block.text)))
            paths[block.id] = " / ".join(text for _, text in stack)
            continue
        path = " / ".join(text for _, text in stack)
        if path:
            paths[block.id] = path
        elif block.page:
            paths[block.id] = f"{block.page}ページ"
        else:
            paths[block.id] = _short(block.text) or "本文"
    return paths


def _short(text: str) -> str:
    flat = " ".join(text.split())
    return flat[:40]
