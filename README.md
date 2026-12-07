# quote-engine

A contract-aware order quote engine. Given a supply contract (a main agreement plus
amendments, as structured JSON), monthly market index data, the buyer's order history and a
new order, it:

1. works out which contract terms are in force on the order date (amendments applied field
   by field),
2. prices each line with its formula (index-linked with an optional collar, or
   commodity x FX + premium),
3. finds every applicable discount (volume tiers, time-limited promotions, early payment)
   and applies the non-stacking rules,
4. checks the annual aggregate rebate on combined spend,
5. flags renewal deadlines and opportunities (next volume tier, expiring promotions),
6. prints a report where **every number names its clause and source document**, or the
   same result as JSON.

All money maths uses `decimal.Decimal` with ROUND_HALF_UP to 2 decimals. No network or
model is involved in any calculation. Findings are for human review.

## Quick start

Requires Python 3.11+.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"               # downloads pydantic, pytest, ruff from PyPI
pytest
```

Run against the synthetic test fixtures:

```powershell
python -m quote_engine quote --order tests/fixtures/order.json --contract tests/fixtures/contract.json --index tests/fixtures/index_series.json --history tests/fixtures/order_history.json
```

Your real files go in `data/` (`contract.json`, `index_series.json`,
`order_history.json`, `order.json`); these are the CLI defaults, so with real data in
place `python -m quote_engine quote` is enough. `data/` is git-ignored.

### Commands

| Command | What it does |
|---|---|
| `quote [--order --contract --index --history]` | Full quote report. |
| `quote ... --date 2026-06-10` | Price as of another date (see older terms). |
| `quote ... --json` | Same result as JSON (money as `"1234.50"` strings). |
| `quote ... --what-if HRC-2.5:200,300,400` | Compare one line at several quantities; marks the lowest per-unit net price. No rebate. |
| `quote ... --expiry-warning-days 14` | Flag promotions ending within N days (default 30). |
| `terms --contract ... --date ...` | Every clause in force on a date, each field with the document it came from. |
| `validate --contract ... [--index --history --order]` | Check files and cross-references; prints `OK` or the problems. |

Exit codes: `0` success, `1` validation or data error (message on stderr), `2` usage error.

## File formats

All `*_pct` fields are in percent units (`3.5` = 3.5%). Dates are `YYYY-MM-DD`; month keys
are `YYYY-MM`. Numbers are read as `Decimal`.

**`contract.json`**: `id`, `buyer`, `supplier`, `currency`, `items` (code ->
`{name, unit}`), `base` (`{id, effective, clauses}`), `amendments` (list of
`{id, effective, changes}`). Each clause has `type`, `title` and, except `renewal`,
`applies_to` (`"all"` or a list of item codes).

| Clause type | Fields |
|---|---|
| `formula_price` | `base_price`, `base_index`, `index_series`, `adjust_months`, `lag_months`, optional `collar_pct` |
| `fx_formula_price` | `commodity_series`, `fx_series`, `divisor`, `premium_per_unit`, `adjust_months`, `lag_months` |
| `volume_discount` | `period` (`calendar_month`/`calendar_quarter`/`calendar_year`), `tiers` (`[{min_qty, discount_pct}]`, ascending), optional `stack_group` |
| `time_limited_discount` | `discount_pct`, `valid_from`, `valid_to` (inclusive), optional `min_order_qty` (default 0), optional `stack_group` |
| `payment_discount` | `discount_pct`, `pay_within_days` |
| `aggregate_rebate` | `period`, `threshold_value`, `rebate_pct`, `retroactive` (required), optional `conditions` |
| `renewal` | `term_end`, `notice_days`, `renew_months` |

Amendments: a `changes` entry for an existing clause replaces only the listed fields (lists
are replaced whole); an entry for a new clause id creates it (needs `type` and all required
fields); `{"terminated": true}` removes a clause. Amendments apply in effective-date order
(list order for ties) when `effective <= order date`.

**`index_series.json`**: `{ "SERIES": { "YYYY-MM": number } }`.

**`order_history.json`**: list of `{order_id, date, item, qty, net_value}`; `net_value` is
the invoiced value after volume/promo discounts, before early-payment discount, ex tax.

**`order.json`**: `{date, lines: [{item, qty}]}` with `qty > 0`.

## How each calculation works

- **Terms in force.** Start from the main agreement's clauses; apply each amendment whose
  effective date is on or before the order date, oldest first. Every merged clause is
  re-validated, and each field remembers which document set it, so prices and discounts can
  cite e.g. "MSA + Amendment 2".
- **Reference month.** Prices change only in the `adjust_months`. Take the latest adjust
  month up to the order month (or the last one of the previous year), then step back
  `lag_months`. Index values are read for that month.
- **Formula price.** `base_price x index / base_index`. With a collar, the price is held
  within `base_price +/- collar_pct%`; the report shows the raw value when the collar binds.
- **FX formula price.** `commodity x fx / divisor + premium_per_unit`.
  Unit prices are rounded to 2 decimals.
- **Volume discount.** Add up the quantity of the same item already ordered in the current
  calendar month/quarter/year (up to and including the order date), plus this order's
  quantity; the highest tier reached applies to the whole of this line. The next tier, if
  any, is listed as an opportunity.
- **Promotion.** Applies when the order date is in the validity period and the line meets
  the minimum quantity. Short of the minimum, it is flagged as an opportunity; if it ends
  within the warning window, it is flagged as expiring.
- **Stacking.** Within a `stack_group` only the highest percent applies (ties: lowest
  clause id). The others are shown as "not applied" with what superseded them.
- **Net price.** `price x product(1 - pct/100)` over applied discounts, rounded once to 2
  decimals; line total = net unit x qty, rounded.
- **Early payment.** Shown separately ("if paid within terms"), computed per line from the
  line net and summed.
- **Aggregate rebate.** Combined net spend in the period (history plus this order's line
  nets, for items the clause covers) is compared with the threshold. Retroactive rebates
  pay on all spend once the threshold is reached; non-retroactive ones only on the excess.
  The clause's conditions are always shown.
- **Renewal alert.** Notice deadline = `term_end - notice_days`. Before it, the days left
  are shown; after it (until the term ends), the report flags that the contract will
  auto-renew.

## Adding a new clause type

1. **Models** (`models.py`): add a pydantic model with `type: Literal["your_type"]` and add
   it to the `Clause` union. Validation rules go on the model.
2. **Resolver**: nothing to do. Merging, provenance and re-validation work for any clause in
   the union.
3. **Calculation**: implement the rule in the right module (`pricing.py`, `discounts.py`,
   `rebate.py`, `alerts.py`, or a new module called from `quote.py`). Keep numbers out of
   code; read them from the clause.
4. **Report** (`report.py`): render it with clause id and source; JSON output is automatic
   for dataclass results (mark money fields with `metadata={"money": True}`).
5. **Tests**: add unit tests and, if it changes the fixtures' results, update the golden
   tests.

## Known limitations

- The aggregate rebate counts spend by **order date**, but real contracts often count
  **delivered** goods. An order placed late in the year but delivered after year end may
  not count.
- Only the clause types listed above and calendar month/quarter/year periods are
  supported. Rolling windows are not.
- Contract terms must be entered as structured JSON; reading PDFs/Word files is not
  implemented (`src/quote_engine/extraction/` is an interface stub), and any future
  extraction must be reviewed by a person.
- Taxes (e.g. GST), delivery penalties, service credits, force majeure and warranty terms
  are not modelled.
- Order history `net_value` is taken as given; it is not recomputed.

## Project layout

```
src/quote_engine/   models, loader, resolver, pricing, discounts, rebate, alerts,
                    quote (orchestration), report (text/JSON), money, periods, cli
tests/              unit tests, golden tests, CLI tests; fixtures/ holds synthetic data
data/               your real data (git-ignored)
```
