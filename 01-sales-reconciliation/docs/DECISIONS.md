# Engineering Decisions & Trade-offs

This document exists because the interesting part of a reconciliation project is
*not* the code — it's the judgment calls. These are the decisions an interviewer
will probe.

## 1. There is no shared key

The three systems don't share a transaction id (only the hidden ground-truth
file has one). So records must be matched on a **composite of customer + amount +
date**. Every decision below flows from that constraint.

## 2. Blocking on customer only, not customer + amount

**The trap:** the obvious blocking key is `customer + rounded_amount`. It's fast
and it works — until an amount drifts. A transaction whose CRM amount changed by
$8 lands in a *different* block from its POS counterpart, they never get
compared, and the engine reports it as `MISSING` from CRM instead of `AMOUNT`.

**Measured impact:** with amount in the blocking key, amount-break recall was
~6% and `MISSING` was inflated to 124 (vs. 30 truly missing). Blocking on
customer only moved amount recall to 100% and MISSING back to the correct 30.

**The cost:** customer-only blocks are larger, so matching is slower and two
genuinely different transactions for the same customer *could* be mismatched.
Mitigated by the eligibility gates in decision 4.

## 3. Amount tolerance: $10.00, with a $0.01 "identical" floor

Two records within **$10** can be the same transaction (price override, rounding,
a discount keyed in one system). Anything within **$0.01** is treated as truly
identical (no break). Between those, it's flagged `AMOUNT` with the exact spread.

**Trade-off:** too tight and legitimate rounding shows up as noise; too loose and
two different small invoices for one customer get merged. $10 was chosen because
the seeded overrides span ±$8; in production this would be set from the business's
actual override policy, not guessed.

## 4. Date window: ±3 days = TIMING, beyond = MISSING

A counterpart within **3 days** is treated as the same sale recorded late
(`TIMING`). Beyond the window, it's not considered a match at all. This is what
separates a late entry from a genuinely absent one.

**Trade-off:** a wider window catches more late entries but risks pairing two
distinct same-customer, same-amount sales that happened in the same week. Three
days matches typical batch-posting lag.

## 5. Matching is greedy nearest-neighbor, not global-optimal

Within a customer block, each POS row claims its **lowest combined
(amount-gap + date-gap) score** among unused candidates. This is greedy: it can
be beaten by a globally-optimal assignment (e.g. Hungarian algorithm).

**Why greedy is the right call here:** transactions inside a block are usually
well-separated in amount/date, so greedy and optimal agree in practice; greedy is
O(n·k) instead of O(n³) and far easier to explain to a stakeholder. If block
collisions became common, upgrading to `scipy.optimize.linear_sum_assignment`
would be the next step.

## 6. Duplicates are decided per-source, before matching

Exact repeats (same customer/date/amount) within the POS file are flagged as
`DUPLICATE` up front and excluded from matching, so a double-scan doesn't consume
the CRM/ledger counterpart that the real transaction needs.

## 7. Nothing is silently dropped

CRM and ledger rows that never match a POS record are reported as **orphans**
rather than discarded. In reconciliation, an unexplained row is exactly the thing
finance needs to see — hiding it would defeat the purpose.

## What I'd do differently at real scale

- Replace greedy matching with optimal assignment inside large blocks.
- Learn tolerances from historical matched pairs instead of hard-coding them.
- Add a confidence score per match so borderline pairs route to human review.
- Persist to a database with an audit trail rather than flat CSVs.
