"""
generate_data.py
------------------
Generates three intentionally-divergent transaction exports that represent the
same underlying sales, as they would appear in three different systems:

    1. POS export        (point-of-sale terminal)
    2. CRM export        (sales team's system)
    3. Accounting ledger (finance system of record)

Real companies never have these three tie out perfectly. This script seeds a
known set of discrepancies so the reconciliation engine can be measured against
ground truth:

    - TIMING      : transaction recorded a day later in one system
    - AMOUNT      : rounding / price-override differences
    - MISSING     : transaction absent from one system
    - DUPLICATE   : one system double-recorded a transaction
    - NAME_DRIFT  : same customer spelled differently across systems

A ground-truth file (ground_truth.csv) records exactly which break was injected
into which transaction, so precision/recall of the engine can be computed.

Usage:
    python src/generate_data.py --n 1000 --seed 42
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

RAW_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"

CUSTOMERS = [
    "Acme Industrial", "Blue Ridge Supply", "Corium Labs", "Delta Freight",
    "Evergreen Retail", "Foxtrot Media", "Granite Partners", "Halcyon Foods",
    "Ironclad Security", "Juniper Health", "Kestrel Analytics", "Lumen Optics",
    "Meridian Tools", "Northwind Traders", "Orion Logistics", "Pinnacle Realty",
]

# Alternate spellings a CRM might contain vs. the clean POS name.
NAME_VARIANTS = {
    "Acme Industrial": "ACME Industrial Inc",
    "Blue Ridge Supply": "Blue Ridge Supply Co.",
    "Corium Labs": "Corium Laboratories",
    "Northwind Traders": "Northwind Trading",
    "Ironclad Security": "Ironclad Security LLC",
}


def _base_transactions(n: int, rng: np.random.Generator) -> pd.DataFrame:
    """The 'truth' before any system-specific corruption is applied."""
    start = pd.Timestamp("2024-01-01")
    dates = start + pd.to_timedelta(rng.integers(0, 180, size=n), unit="D")
    customers = rng.choice(CUSTOMERS, size=n)
    # Amounts skew toward smaller invoices with a long tail of large ones.
    amounts = np.round(rng.lognormal(mean=6.0, sigma=0.9, size=n), 2)
    amounts = np.clip(amounts, 15.0, 50_000.0)

    df = pd.DataFrame(
        {
            "txn_id": [f"T{100000 + i}" for i in range(n)],
            "date": dates,
            "customer": customers,
            "amount": amounts,
        }
    )
    return df.sort_values("date").reset_index(drop=True)


def generate(n: int, seed: int) -> None:
    rng = np.random.default_rng(seed)
    base = _base_transactions(n, rng)

    pos = base.copy()
    crm = base.copy()
    ledger = base.copy()

    truth_rows = []

    # ---- Decide which transactions get which break ----------------------
    idx = base.index.to_numpy().copy()
    rng.shuffle(idx)

    def take(count: int) -> np.ndarray:
        nonlocal idx
        chosen, idx = idx[:count], idx[count:]
        return chosen

    n_timing = int(n * 0.05)
    n_amount = int(n * 0.05)
    n_missing = int(n * 0.03)
    n_dup = int(n * 0.02)
    n_name = int(n * 0.04)

    # TIMING: ledger records the sale 1-2 days later than POS.
    for i in take(n_timing):
        delay = int(rng.integers(1, 3))
        ledger.loc[i, "date"] = ledger.loc[i, "date"] + pd.Timedelta(days=delay)
        truth_rows.append((base.loc[i, "txn_id"], "TIMING"))

    # AMOUNT: CRM has a small price override / rounding difference.
    for i in take(n_amount):
        delta = np.round(rng.uniform(-8, 8), 2)
        if abs(delta) < 0.01:
            delta = 0.05
        crm.loc[i, "amount"] = np.round(crm.loc[i, "amount"] + delta, 2)
        truth_rows.append((base.loc[i, "txn_id"], "AMOUNT"))

    # MISSING: transaction never made it into the CRM.
    missing_ids = take(n_missing)
    crm = crm.drop(index=missing_ids)
    for i in missing_ids:
        truth_rows.append((base.loc[i, "txn_id"], "MISSING"))

    # DUPLICATE: POS terminal double-scanned the sale.
    dup_ids = take(n_dup)
    dup_rows = pos.loc[dup_ids].copy()
    pos = pd.concat([pos, dup_rows], ignore_index=True)
    for i in dup_ids:
        truth_rows.append((base.loc[i, "txn_id"], "DUPLICATE"))

    # NAME_DRIFT: CRM uses an alternate spelling for the customer.
    for i in take(n_name):
        original = crm.loc[i, "customer"]
        if original in NAME_VARIANTS:
            crm.loc[i, "customer"] = NAME_VARIANTS[original]
            truth_rows.append((base.loc[i, "txn_id"], "NAME_DRIFT"))

    # ---- Systems don't share a clean key. Drop txn_id from CRM & ledger
    #      so the engine must match on date + customer + amount. -----------
    pos_out = pos.rename(columns={"txn_id": "pos_ref"})
    crm_out = crm.drop(columns=["txn_id"]).copy()
    crm_out.insert(0, "crm_ref", [f"C{i:06d}" for i in range(len(crm_out))])
    ledger_out = ledger.drop(columns=["txn_id"]).copy()
    ledger_out.insert(0, "gl_ref", [f"GL{i:06d}" for i in range(len(ledger_out))])

    # Formatting quirks each system would realistically have.
    pos_out["date"] = pos_out["date"].dt.strftime("%Y-%m-%d")
    crm_out["date"] = crm_out["date"].dt.strftime("%m/%d/%Y")          # US format
    ledger_out["date"] = ledger_out["date"].dt.strftime("%d-%b-%Y")    # 01-Jan-2024
    crm_out["amount"] = crm_out["amount"].map(lambda x: f"${x:,.2f}")  # currency string

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    pos_out.to_csv(RAW_DIR / "pos_export.csv", index=False)
    crm_out.to_csv(RAW_DIR / "crm_export.csv", index=False)
    ledger_out.to_csv(RAW_DIR / "accounting_ledger.csv", index=False)

    truth = pd.DataFrame(truth_rows, columns=["txn_id", "injected_break"])
    truth.to_csv(RAW_DIR / "ground_truth.csv", index=False)

    print(f"POS rows     : {len(pos_out):>5}  -> data/raw/pos_export.csv")
    print(f"CRM rows     : {len(crm_out):>5}  -> data/raw/crm_export.csv")
    print(f"Ledger rows  : {len(ledger_out):>5}  -> data/raw/accounting_ledger.csv")
    print(f"Injected breaks: {len(truth):>3}  -> data/raw/ground_truth.csv")
    print(truth["injected_break"].value_counts().to_string())


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Generate divergent transaction sources.")
    ap.add_argument("--n", type=int, default=1000, help="number of base transactions")
    ap.add_argument("--seed", type=int, default=42, help="random seed")
    args = ap.parse_args()
    generate(args.n, args.seed)
