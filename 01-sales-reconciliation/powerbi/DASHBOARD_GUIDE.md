# Power BI Dashboard — Build Guide (Project 1)

A `.pbix` file is binary and can't be generated from code, so this guide lets you
rebuild the exact dashboard in ~20 minutes. Everything reads from the CSVs the
engine writes to `../data/output/`.

## 1. Load the data

`Home ▸ Get data ▸ Text/CSV` and load all four:

- `reconciliation_full.csv`
- `break_report.csv`
- `summary_by_status.csv`
- `kpi_summary.csv`

In Power Query, set types: `pos_amount`, `crm_amount`, `gl_amount`,
`value_at_risk` → Decimal; `status`, `customer` → Text. Close & Apply.

## 2. Measures (New measure)

```DAX
Match Rate % =
DIVIDE (
    CALCULATE ( COUNTROWS ( reconciliation_full ), reconciliation_full[status] = "MATCHED" ),
    COUNTROWS ( reconciliation_full )
)

Total Value at Risk =
CALCULATE ( SUM ( reconciliation_full[value_at_risk] ), reconciliation_full[status] <> "MATCHED" )

Breaks to Review =
CALCULATE ( COUNTROWS ( reconciliation_full ), reconciliation_full[status] <> "MATCHED" )
```

## 3. Layout (single page, "Reconciliation — Month End")

Top row — three **KPI cards**:
- Match Rate % (format as %, 1 decimal)
- Breaks to Review
- Total Value at Risk (currency)

Middle row:
- **Clustered bar chart** — Axis: `status`, Value: count of rows. Sort desc.
  Filter out `MATCHED` so only breaks show.
- **Donut chart** — Legend: `status`, Value: `Total Value at Risk`.

Bottom row:
- **Table** from `break_report.csv`: `customer`, `status`, `detail`,
  `pos_amount`, `crm_amount`, `gl_amount`, `value_at_risk`.
- Add a **slicer** on `status` and a **slicer** on `customer`.

## 4. Formatting

- Title: "Sales Reconciliation — Month-End Break Report".
- Conditional formatting on the table's `value_at_risk` (color scale, red = high).
- A text box crediting the data-freshness of the source: "Source: POS + CRM +
  GL exports, reconciled by engine v1."

## 5. Screenshot for your portfolio

Export the page as an image (`File ▸ Export ▸ Export to PDF`, or screenshot) and
save it as `powerbi/dashboard_preview.png` so it renders on GitHub without a
Power BI license.
