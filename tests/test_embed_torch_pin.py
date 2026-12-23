from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _pinned_torch() -> tuple[int, int, int]:
    text = (ROOT / "embed-app" / "Dockerfile").read_text(encoding="utf-8")
    match = re.search(r"torch==(\d+)\.(\d+)\.(\d+)", text)
    assert match, "embed-app/Dockerfile は torch を固定すること"
    return tuple(int(part) for part in match.groups())


def test_embed_torch_satisfies_transformers_minimum() -> None:
    # transformers 5.25 は torch>=2.6 が無いとモデルを無効化し、起動時に落ちる。
    assert _pinned_torch() >= (2, 6, 0)


def test_embed_keeps_cpu_torch_index() -> None:
    text = (ROOT / "embed-app" / "Dockerfile").read_text(encoding="utf-8")
    assert "https://download.pytorch.org/whl/cpu" in text
