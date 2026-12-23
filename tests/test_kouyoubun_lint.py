"""同梱した点検スクリプトが、上流と同じ判定をすること。"""

from __future__ import annotations

import sys
from pathlib import Path

VENDOR = Path(__file__).resolve().parents[1] / "kouyoubun-app" / "vendor"
if str(VENDOR) not in sys.path:
    sys.path.insert(0, str(VENDOR))

import kouyoubun_lint as lint  # noqa: E402


def test_h1_and_n1_are_detected_and_fixed() -> None:
    src = "申請して下さい。期限は3ヶ月です。"
    findings = lint.lint_text(src, "standard", kind="normal")
    rules = {item.rule for item in findings}
    assert "H1" in rules
    assert "N1" in rules
    fixed, log = lint.fix_text(src, "standard")
    assert "ください" in fixed
    assert "3か月" in fixed
    assert log


def test_plain_profile_does_not_force_oyobi() -> None:
    src = "申請および届出をしてください。"
    standard = {item.rule for item in lint.lint_text(src, "standard", kind="normal")}
    plain = {item.rule for item in lint.lint_text(src, "plain", kind="normal")}
    assert "H22" in standard
    assert "H22" not in plain
