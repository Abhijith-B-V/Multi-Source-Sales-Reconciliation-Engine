"""
evaluate.py
------------
Scores the reconciliation engine against the injected ground truth.

Because the engine works without transaction ids (they exist only in the hidden
ground_truth file), we re-derive the txn_id for each break by joining back on the
POS reference, then compare detected break types to injected break types.

Reports per-break-type recall and overall detection accuracy. This is the number
that goes on the resume, so it is computed transparently and written to a file.

Usage:
    python src/evaluate.py
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parents[1]
RAW = BASE / "data" / "raw"
OUT = BASE / "data" / "output"


def main() -> None:
    truth = pd.read_csv(RAW / "ground_truth.csv")
    report = pd.read_csv(OUT / "reconciliation_full.csv")

    # Map each pos_ref back to its original txn_id. The POS export kept txn_id
    # renamed as pos_ref, so they are identical strings.
    report["txn_id"] = report["pos_ref"]

    detected = report[report["status"] != "MATCHED"][["txn_id", "status"]].copy()

    # NAME_DRIFT is expected to be absorbed (matched cleanly), so exclude it from
    # the "should have been detected as a break" set and report it separately.
    absorbed_types = {"NAME_DRIFT"}
    to_detect = truth[~truth["injected_break"].isin(absorbed_types)]

    merged = to_detect.merge(detected, on="txn_id", how="left")
    merged["detected"] = merged["status"].notna()

    rows = []
    for btype, grp in merged.groupby("injected_break"):
        caught = grp["detected"].sum()
        total = len(grp)
        # Was it labeled with the right cause?
        correct_label = ((grp["injected_break"] == grp["status"])).sum()
        rows.append(
            {
                "break_type": btype,
                "injected": total,
                "detected": int(caught),
                "recall_pct": round(100 * caught / total, 1),
                "correctly_labeled": int(correct_label),
                "label_accuracy_pct": round(100 * correct_label / total, 1),
            }
        )

    scorecard = pd.DataFrame(rows).sort_values("break_type")

    overall_recall = round(100 * merged["detected"].mean(), 1)
    overall_label = round(
        100 * (merged["injected_break"] == merged["status"]).mean(), 1
    )

    # Name-drift check: confirm absorbed rows did NOT show up as breaks.
    name_ids = set(truth[truth["injected_break"] == "NAME_DRIFT"]["txn_id"])
    leaked = detected[detected["txn_id"].isin(name_ids)]
    name_absorbed = len(name_ids) - len(leaked)

    scorecard.to_csv(OUT / "evaluation_scorecard.csv", index=False)

    print("Reconciliation engine scorecard")
    print("=" * 46)
    print(scorecard.to_string(index=False))
    print("-" * 46)
    print(f"Overall break recall        : {overall_recall}%")
    print(f"Overall cause-label accuracy : {overall_label}%")
    print(f"Name-drift absorbed cleanly : {name_absorbed}/{len(name_ids)}")


if __name__ == "__main__":
    main()
