"""
reconcile.py
-------------
Reconciles three transaction sources (POS, CRM, accounting ledger) that share
no common key. Records are matched on a fuzzy composite of date + customer +
amount, discrepancies are classified by probable cause, and outputs are written
for both a human break-report and a Power BI dashboard.

Design decisions (documented in docs/DECISIONS.md):
  - Matching key: normalized-customer + rounded-amount, with a date window,
    because no shared transaction id exists across systems.
  - Amount tolerance: matches within $AMOUNT_TOL are treated as the same txn
    but flagged AMOUNT if they differ by more than a cent.
  - Date window: a +/- DATE_WINDOW_DAYS gap is treated as TIMING, not a miss.
  - Name drift: customers are normalized (lowercased, legal suffixes stripped)
    so 'ACME Industrial Inc' and 'Acme Industrial' collapse to one entity.

Usage:
    python src/reconcile.py
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parents[1]
RAW = BASE / "data" / "raw"
OUT = BASE / "data" / "output"

# ---- Tunable business rules --------------------------------------------------
AMOUNT_TOL = 10.00        # dollars; within this, two records can be the same txn
CENT_TOL = 0.01           # differences below this are considered identical
DATE_WINDOW_DAYS = 3      # a gap up to this many days is TIMING, not MISSING
LEGAL_SUFFIXES = r"\b(inc|incorporated|llc|co|corp|company|ltd|labs?|laboratories|trading|traders)\b"


# ---- Cleaning helpers --------------------------------------------------------
def normalize_customer(name: str) -> str:
    """Collapse spelling/legal-suffix drift to a comparable key."""
    s = str(name).lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(LEGAL_SUFFIXES, " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def parse_amount(series: pd.Series) -> pd.Series:
    """Strip currency symbols/commas and coerce to float."""
    return (
        series.astype(str)
        .str.replace(r"[^0-9.\-]", "", regex=True)
        .replace("", np.nan)
        .astype(float)
    )


def load_sources() -> dict[str, pd.DataFrame]:
    pos = pd.read_csv(RAW / "pos_export.csv")
    crm = pd.read_csv(RAW / "crm_export.csv")
    gl = pd.read_csv(RAW / "accounting_ledger.csv")

    pos["date"] = pd.to_datetime(pos["date"], format="%Y-%m-%d")
    crm["date"] = pd.to_datetime(crm["date"], format="%m/%d/%Y")
    gl["date"] = pd.to_datetime(gl["date"], format="%d-%b-%Y")

    pos["amount"] = parse_amount(pos["amount"])
    crm["amount"] = parse_amount(crm["amount"])
    gl["amount"] = parse_amount(gl["amount"])

    for df in (pos, crm, gl):
        df["cust_key"] = df["customer"].map(normalize_customer)

    return {"pos": pos, "crm": crm, "gl": gl}


# ---- Deduplication -----------------------------------------------------------
def flag_duplicates(df: pd.DataFrame, ref_col: str) -> pd.DataFrame:
    """Mark exact-duplicate rows within a single source (same cust/date/amount)."""
    dup_mask = df.duplicated(subset=["cust_key", "date", "amount"], keep="first")
    df = df.copy()
    df["is_duplicate"] = dup_mask
    return df


# ---- Matching ----------------------------------------------------------------
def _match_key(df: pd.DataFrame) -> pd.Series:
    """
    Blocking key: normalized customer only.

    We deliberately do NOT block on amount. Blocking on amount would push a
    transaction whose amount drifted (an AMOUNT break) into a different block
    from its counterpart, so it would be mis-reported as MISSING instead of
    AMOUNT. Customer-only blocking keeps drifted pairs together; amount and date
    tolerance are then resolved inside the block by _closest().
    """
    return df["cust_key"]


def reconcile(sources: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """
    Build one row per reconciled transaction across the three sources.
    Returns a long 'break report' of everything that did not cleanly tie out.
    """
    pos = flag_duplicates(sources["pos"], "pos_ref")
    crm = sources["crm"].copy()
    gl = sources["gl"].copy()

    # Deduped POS is the anchor (it is closest to point-of-truth for volume).
    pos_clean = pos[~pos["is_duplicate"]].copy()
    pos_clean["mkey"] = _match_key(pos_clean)
    crm["mkey"] = _match_key(crm)
    gl["mkey"] = _match_key(gl)

    records = []

    crm_by_key = {k: g.copy() for k, g in crm.groupby("mkey")}
    gl_by_key = {k: g.copy() for k, g in gl.groupby("mkey")}
    crm_used, gl_used = set(), set()

    for _, prow in pos_clean.iterrows():
        key = prow["mkey"]

        crm_match = _closest(crm_by_key.get(key), prow, crm_used)
        gl_match = _closest(gl_by_key.get(key), prow, gl_used)

        if crm_match is not None:
            crm_used.add(crm_match["crm_ref"])
        if gl_match is not None:
            gl_used.add(gl_match["gl_ref"])

        records.append(_build_record(prow, crm_match, gl_match))

    result = pd.DataFrame(records)

    # CRM / ledger rows never matched to a POS record = orphans (POS missing them
    # or they are spurious). Surface them so nothing is silently dropped.
    orphan_crm = crm[~crm["crm_ref"].isin(crm_used)]
    orphan_gl = gl[~gl["gl_ref"].isin(gl_used)]
    for _, r in orphan_crm.iterrows():
        records.append(_build_record(None, r, None, orphan_source="crm"))
    for _, r in orphan_gl.iterrows():
        records.append(_build_record(None, None, r, orphan_source="gl"))

    # Duplicates flagged in POS reported explicitly.
    for _, r in pos[pos["is_duplicate"]].iterrows():
        records.append(_build_record(r, None, None, forced_status="DUPLICATE"))

    return pd.DataFrame(records)


def _closest(candidates, prow, used):
    """
    Within a customer block, pick the unused candidate that best matches this
    POS row on amount and date. A candidate is eligible only if it falls within
    BOTH the amount tolerance and the date window; among eligible candidates we
    take the smallest combined distance so genuinely different transactions for
    the same customer are not falsely paired.
    """
    if candidates is None or candidates.empty:
        return None
    ref_col = candidates.filter(regex="_ref$").columns[0]
    pool = candidates[~candidates[ref_col].isin(used)].copy()
    if pool.empty:
        return None

    pool["amt_gap"] = (pool["amount"] - prow["amount"]).abs()
    pool["date_gap"] = (pool["date"] - prow["date"]).abs().dt.days
    eligible = pool[
        (pool["amt_gap"] <= AMOUNT_TOL) & (pool["date_gap"] <= DATE_WINDOW_DAYS)
    ]
    if eligible.empty:
        return None

    # Normalize the two distances so neither dominates, then take the nearest.
    eligible = eligible.assign(
        score=eligible["amt_gap"] / max(AMOUNT_TOL, 1e-9)
        + eligible["date_gap"] / max(DATE_WINDOW_DAYS, 1e-9)
    )
    return eligible.sort_values("score").iloc[0]


def _classify(pos_row, crm_row, gl_row) -> tuple[str, str]:
    """Return (status, detail) for a matched/unmatched set of rows."""
    present = {
        "pos": pos_row is not None,
        "crm": crm_row is not None,
        "gl": gl_row is not None,
    }
    n_present = sum(present.values())

    if n_present == 3:
        amts = [pos_row["amount"], crm_row["amount"], gl_row["amount"]]
        if max(amts) - min(amts) > CENT_TOL:
            return "AMOUNT", f"spread=${max(amts)-min(amts):,.2f}"
        dates = [pos_row["date"], crm_row["date"], gl_row["date"]]
        gap = (max(dates) - min(dates)).days
        if gap > 0:
            return "TIMING", f"gap={gap}d"
        return "MATCHED", "all three tie out"

    missing = [s for s, ok in present.items() if not ok]
    return "MISSING", f"absent_from={','.join(missing)}"


def _build_record(pos_row, crm_row, gl_row,
                  orphan_source=None, forced_status=None) -> dict:
    status, detail = (forced_status, "duplicate in POS") if forced_status \
        else _classify(pos_row, crm_row, gl_row)

    def g(row, col):
        return None if row is None else row.get(col)

    amounts = [g(r, "amount") for r in (pos_row, crm_row, gl_row) if r is not None]
    return {
        "pos_ref": g(pos_row, "pos_ref"),
        "crm_ref": g(crm_row, "crm_ref"),
        "gl_ref": g(gl_row, "gl_ref"),
        "customer": g(pos_row, "customer") or g(crm_row, "customer") or g(gl_row, "customer"),
        "pos_amount": g(pos_row, "amount"),
        "crm_amount": g(crm_row, "amount"),
        "gl_amount": g(gl_row, "amount"),
        "value_at_risk": round(max(amounts) - min(amounts), 2) if len(amounts) > 1 else (
            round(amounts[0], 2) if amounts else 0.0),
        "status": status,
        "detail": detail,
        "orphan_source": orphan_source,
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    sources = load_sources()
    report = reconcile(sources)

    # Break report = everything that isn't a clean 3-way match.
    breaks = report[report["status"] != "MATCHED"].copy()

    # Summary for the dashboard.
    summary = (
        report.groupby("status")
        .agg(count=("status", "size"), value_at_risk=("value_at_risk", "sum"))
        .reset_index()
        .sort_values("count", ascending=False)
    )
    total = len(report)
    matched = int((report["status"] == "MATCHED").sum())
    summary_kpi = pd.DataFrame(
        {
            "metric": ["total_transactions", "matched", "match_rate_pct",
                       "total_value_at_risk"],
            "value": [total, matched, round(100 * matched / total, 1),
                      round(breaks["value_at_risk"].sum(), 2)],
        }
    )

    report.to_csv(OUT / "reconciliation_full.csv", index=False)
    breaks.to_csv(OUT / "break_report.csv", index=False)
    summary.to_csv(OUT / "summary_by_status.csv", index=False)
    summary_kpi.to_csv(OUT / "kpi_summary.csv", index=False)

    print(f"Total reconciled rows : {total}")
    print(f"Clean 3-way matches   : {matched} ({100*matched/total:.1f}%)")
    print(f"Breaks to review      : {len(breaks)}")
    print(f"Total value at risk   : ${breaks['value_at_risk'].sum():,.2f}")
    print("\nBreaks by type:")
    print(summary.to_string(index=False))


if __name__ == "__main__":
    main()
