# Multi-Source Sales Reconciliation Engine

Reconciles the same sales transactions as they appear in **three systems that
never tie out** — a POS terminal export, a CRM export, and the accounting
ledger — finds every discrepancy, classifies its probable cause, and quantifies
the dollars at risk before month-end close.

> **Headline result:** On 1,000 base transactions with 169 seeded discrepancies,
> the engine achieves **100% break-detection recall** and **100% cause-label
> accuracy**, correctly absorbing 19 customer-name variations without false
> breaks, and surfaces **$12,849 of value at risk** across 150 exceptions.

---

## The business problem

Finance closes the books monthly, but the three systems that record sales each
tell a slightly different story:

- the **POS** double-scans some sales (duplicates),
- the **CRM** is missing some sales entirely and stores others under a slightly
  different customer name or a tweaked amount,
- the **ledger** records some sales a day or two late (timing).

Someone has to find *where* and *why* they diverge — by hand this is hours of
spreadsheet work every month, and errors slip through into management reporting.

## What this project does

1. Ingests three CSVs with **different date formats, a currency-string amount
   column, and no shared key**.
2. Cleans and standardizes them (date parsing, currency stripping, customer-name
   normalization).
3. Matches records across sources on a fuzzy **customer + amount + date** basis.
4. Classifies every non-matching record as `AMOUNT`, `TIMING`, `MISSING`, or
   `DUPLICATE`, with a human-readable detail and a `value_at_risk` figure.
5. Emits a **break report**, a **KPI summary**, and a **scorecard** that grades
   the engine against ground truth.

## How to run

```bash
pip install -r requirements.txt

python src/generate_data.py --n 1000 --seed 42   # create the three sources
python src/reconcile.py                           # run the engine
python src/evaluate.py                            # score vs. ground truth
```

Outputs land in `data/output/`:

| File | Purpose |
|------|---------|
| `reconciliation_full.csv` | one row per reconciled transaction |
| `break_report.csv` | only the discrepancies, for review |
| `summary_by_status.csv` | counts + value at risk per break type |
| `kpi_summary.csv` | match rate and total value at risk |
| `evaluation_scorecard.csv` | recall + label accuracy vs. ground truth |

## Power BI dashboard

`powerbi/` contains a build guide (`DASHBOARD_GUIDE.md`) for a one-page report:
a match-rate KPI card, value-at-risk by break type, a break-type breakdown, and
a filterable break-report table. It reads the CSVs in `data/output/` directly.

## Repository layout

```
01-sales-reconciliation/
├── src/
│   ├── generate_data.py   # synthetic 3-source data + ground truth
│   ├── reconcile.py       # the reconciliation engine
│   └── evaluate.py        # precision/recall scorecard
├── data/
│   ├── raw/               # generated source files
│   └── output/            # engine outputs (dashboard inputs)
├── powerbi/               # dashboard build guide
├── docs/
│   └── DECISIONS.md       # matching-tolerance trade-offs explained
├── requirements.txt
└── README.md
```

## Key engineering decisions

See [`docs/DECISIONS.md`](docs/DECISIONS.md). The short version: blocking is done
on **customer only** (not customer+amount) so that an amount that drifted is
still compared against its counterpart and reported as `AMOUNT` rather than a
false `MISSING`. Amount and date tolerances are then resolved *inside* each
customer block. This one decision moved amount-break recall from 6% to 100%.
