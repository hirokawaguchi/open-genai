"""匿名試用 CSV を集計する: python -m app.summarize_trial TRIAL_EVENTS.csv"""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Iterable

from .trial import TrialEvent


def summarize(rows: Iterable[TrialEvent]) -> list[dict]:
    groups = defaultdict(list)
    for row in rows:
        groups[(row.feature, row.taskCode, row.variant)].append(row)
    result = []
    for (feature, task, variant), events in sorted(groups.items()):
        passed = [event for event in events if event.success]
        result.append({
            "feature": feature,
            "taskCode": task,
            "variant": variant,
            "attempts": len(events),
            "passed": len(passed),
            "successRate": len(passed) / len(events),
            "medianElapsedSeconds": median(event.elapsedSeconds for event in events),
            "medianElapsedSecondsIfPassed": median(event.elapsedSeconds for event in passed) if passed else None,
            "medianReworkSecondsIfPassed": median(event.reworkSeconds for event in passed) if passed else None,
        })
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path)
    args = parser.parse_args()
    try:
        with args.csv_path.open(encoding="utf-8-sig", newline="") as stream:
            results = summarize(TrialEvent.model_validate(row) for row in csv.DictReader(stream))
    except (OSError, ValueError, csv.Error):
        parser.exit(1, "試用評価 CSV の形式を確認してください。\n")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
