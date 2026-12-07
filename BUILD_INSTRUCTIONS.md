# Build instructions: Contract-Aware Order Quote Engine

You are building a Python project from scratch in this empty folder, in VS Code. Read this whole file first, then work through the phases in order. Do not skip ahead.

## 0. Working rules (follow throughout)

1. **Plan, then build.** Before writing code, restate the plan in a few lines. After each phase, run the tests and show the result before moving on.
2. **Money maths is deterministic.** Use `decimal.Decimal` for every price, quantity multiplier, percentage and total. Never use `float` for money. Load JSON with `parse_float=Decimal`. No LLM or network call may ever be involved in a calculation.
3. **Every number must be traceable.** Every price, discount or rebate in the output must name the clause id and the document (main agreement or amendment) the value came from.
4. **No contract values in code.** Prices, tiers, thresholds, dates and index values come only from the data files. The code contains rules, not numbers. The only built-in defaults allowed are listed in section 4.8.
5. **Fail loudly with useful messages.** Missing index values, unknown items, invalid contract JSON and similar problems must stop with a clear message that names the file, clause or field. Never guess.
6. **Findings are for human review.** Output wording says "flagged", "for review", never "overcharge" or "guaranteed saving".
7. **Keep dependencies minimal:** Python 3.11+, `pydantic>=2` (schema validation), `pytest` (tests), `ruff` (lint/format, dev only). No other packages without asking.
8. **Commit after each phase** with `git init` done in phase 1. Use short, clear commit messages.
9. If anything in this file is ambiguous or contradictory, stop and ask rather than guessing.

## 1. What the system does

Given:
- a **contract**: a main supply agreement plus any number of amendments, already converted to structured JSON (`contract.json`),
- **market data** (monthly index series: commodity indices, FX rates, etc.),
- the buyer's **order history**, and
- a **new order** with one or more product lines,

the system:
1. Works out which contract terms are in force on the order date by applying amendments clause by clause (later amendments override earlier ones, field by field).
2. Prices each product line using that product's formula (index-linked, or commodity x FX + premium), including price collars.
3. Finds every discount that applies to each line: volume tiers counted over the contract's period (month/quarter/year), time-limited promotions, and early-payment terms. Discounts in the same non-stacking group are not combined: the best one wins.
4. Checks cross-product terms: an annual aggregate rebate on combined spend across all products.
5. Raises contract alerts (auto-renewal notice deadlines) and opportunities (next volume tier, expiring promotions).
6. Prints a clear report where every number cites its clause and source document, and can output the same result as JSON.

Out of scope for now: reading contract PDFs/Word files (see phase 11, an interface stub only), a web UI, databases, taxes (GST), delivery penalties, force majeure.

## 2. Project layout

Create exactly this structure:

```
quote-engine/
├── BUILD_INSTRUCTIONS.md          (this file)
├── README.md
├── pyproject.toml
├── .gitignore
├── .vscode/
│   ├── settings.json
│   ├── launch.json
│   └── extensions.json
├── data/                          (user's real data goes here later; keep empty except .gitkeep)
│   └── .gitkeep
├── src/quote_engine/
│   ├── __init__.py
│   ├── __main__.py                (calls cli.main)
│   ├── models.py                  (pydantic models and enums)
│   ├── loader.py                  (read + validate JSON files)
│   ├── resolver.py                (amendment resolution + provenance)
│   ├── pricing.py                 (formula prices)
│   ├── discounts.py               (volume, promo, stacking, payment)
│   ├── rebate.py                  (annual aggregate rebate)
│   ├── alerts.py                  (renewal alerts)
│   ├── quote.py                   (orchestration; returns result objects)
│   ├── report.py                  (text and JSON output)
│   ├── money.py                   (Decimal helpers: money(), pct(), fmt())
│   ├── periods.py                 (calendar month/quarter/year windows)
│   ├── cli.py                     (argparse CLI)
│   └── extraction/
│       ├── __init__.py
│       └── README.md              (interface stub only, see phase 11)
└── tests/
    ├── fixtures/                  (files from Appendix A, synthetic test data)
    │   ├── contract.json
    │   ├── index_series.json
    │   ├── order_history.json
    │   └── order.json
    ├── test_resolver.py
    ├── test_pricing.py
    ├── test_discounts.py
    ├── test_rebate.py
    ├── test_alerts.py
    ├── test_quote_golden.py
    ├── test_validation.py
    └── test_cli.py
```

## 3. Data file formats

All percentage fields (names ending in `_pct`) are in **percent units**: `3.5` means 3.5%, `20` means 20%. Never fractions. Dates are ISO `YYYY-MM-DD`. Month keys are `YYYY-MM`.

### 3.1 `contract.json`

Top level:

| Field | Type | Meaning |
|---|---|---|
| `id` | string | contract number |
| `buyer`, `supplier` | string | party names |
| `currency` | string | e.g. `INR` |
| `items` | object | item code -> `{ "name": string, "unit": string }` |
| `base` | object | `{ "id": string, "effective": date, "clauses": { clause_id: clause } }` |
| `amendments` | list | each `{ "id": string, "effective": date, "changes": { clause_id: partial clause } }` |

A clause always has `type`, `title`, and (except `renewal`) `applies_to`: either `"all"` or a list of item codes. Clause ids are strings like `"7.1"`.

### 3.2 Clause types and fields

**`formula_price`**: price = `base_price` x (index value / `base_index`), optionally held within a collar.
`base_price`, `base_index`, `index_series` (key into index_series.json), `adjust_months` (list of 1-12), `lag_months` (int >= 0), `collar_pct` (optional; price may not move more than this percent above or below `base_price`).

**`fx_formula_price`**: price = (commodity value x fx value / `divisor`) + `premium_per_unit`.
`commodity_series`, `fx_series`, `divisor`, `premium_per_unit`, `adjust_months`, `lag_months`.

**`volume_discount`**: tiered discount on cumulative quantity.
`period` (`calendar_month` | `calendar_quarter` | `calendar_year`), `tiers` (list of `{min_qty, discount_pct}`), optional `stack_group` (string).

**`time_limited_discount`**: promotion.
`discount_pct`, `valid_from`, `valid_to` (both inclusive), optional `min_order_qty` (default 0), optional `stack_group`.

**`payment_discount`**: early payment.
`discount_pct`, `pay_within_days`.

**`aggregate_rebate`**: rebate on combined spend.
`period` (same options), `threshold_value` (money), `rebate_pct`, `retroactive` (bool), optional `conditions` (free text shown to the user).

**`renewal`**: auto-renewal.
`term_end` (date), `notice_days` (int), `renew_months` (int). No `applies_to`.

### 3.3 Amendment semantics

- An amendment `changes` entry for an existing clause id replaces **only the fields listed**. Lists (e.g. `tiers`) are replaced as a whole, not merged.
- A `changes` entry for a clause id that does not exist yet creates a new clause; it must contain `type` and all required fields for that type.
- `{"terminated": true}` removes the clause from that effective date onward.
- Amendments apply in ascending `effective` order; if two share a date, keep their list order.
- An amendment applies if `effective <= order date` (effective date is inclusive).
- After merging, **validate every resulting clause** against its model. If the merged clause is invalid, raise an error naming the amendment id and clause id.
- Track **provenance**: for every field of every resolved clause, remember which document id (`base.id` or an amendment id) it came from.

### 3.4 `index_series.json`

```
{ "SERIES_NAME": { "YYYY-MM": number, ... }, ... }
```

### 3.5 `order_history.json`

List of previous orders: `{ "order_id", "date", "item", "qty", "net_value" }`. `net_value` is the invoiced value after volume/promo discounts and before early-payment discount, excluding taxes. `qty` and `net_value` are Decimals (`qty` may be integer-valued).

### 3.6 `order.json`

```
{ "date": "YYYY-MM-DD", "lines": [ { "item": "CODE", "qty": number }, ... ] }
```
`qty` must be > 0. Every `item` must exist in `contract.items`.

## 4. Calculation rules (the heart of the system)

### 4.1 Resolving terms (`resolver.py`)
Implement `resolve(contract, on_date) -> ResolvedTerms` containing: `clauses` (id -> validated clause model + provenance map), and `documents_in_force` (list of document ids, base first). If `on_date < base.effective`, raise an error.
Helper: a function returning a short source string for a clause, e.g. `"MSA + Amendment 2"` (unique document ids that contributed fields, in order of first appearance).

### 4.2 Which clauses apply to an item
A clause applies to item X if `applies_to == "all"` or X is in the list.

### 4.3 Reference month for index lookups (`pricing.py`)
Given order date, `adjust_months` and `lag_months`:
1. Find the latest adjust month `m` with `m <= order month` in the order's year. If none exists, use the largest adjust month in the **previous** year.
2. Subtract `lag_months` from that (year, month), wrapping across years.
3. The result is the month key to look up in each series.

Examples (adjust months 1,4,7,10, lag 1): order 2026-11-18 -> adjust month Oct -> reference 2026-09. Order 2026-03-10 -> adjust month Jan -> reference 2025-12. Monthly formula (adjust months 1..12, lag 1): order in Nov -> reference Oct; order in Jan -> reference Dec of the previous year.

### 4.4 Prices
- `formula_price`: `raw = base_price * index / base_index`. If `collar_pct` is set: `lo = base_price * (1 - collar_pct/100)`, `hi = base_price * (1 + collar_pct/100)`, `price = min(max(raw, lo), hi)`. Record whether the collar changed the price and show the raw value.
- `fx_formula_price`: `price = commodity * fx / divisor + premium_per_unit`. No collar.
- Round the unit price to 2 decimals (ROUND_HALF_UP) after the calculation.
- If an item has no price clause in force, or the index value for the reference month is missing, raise an error naming the series and month.

### 4.5 Discounts per line (`discounts.py`)
Build a list of **candidate discounts**, each with: clause id, title, percent, source string, human-readable "why", optional stack group, and `applied` flag.

**Volume discount:** window = the calendar month/quarter/year containing the order date. `prior` = sum of `qty` of history entries for the **same item** with date in `[window start, order date]`. `cumulative = prior + current qty`. The applicable tier is the highest tier with `min_qty <= cumulative`. The discount applies to the **whole current order line**, not to earlier orders. The "why" text must show prior, window dates, current qty, cumulative and tier. Also compute the next tier above `cumulative` (if any) for the opportunities list: quantity still needed and the window end date.

**Time-limited discount:** applies when `valid_from <= order date <= valid_to` and qty >= `min_order_qty`. If the date is valid but qty is below the minimum, create an opportunity: "order N more units on this PO to qualify". If the order qualifies and the promotion ends within the expiry-warning window (default 30 days), create an "expiring" opportunity.

**Stacking:** among candidates sharing the same `stack_group`, only the one with the highest percent is applied. Ties: lowest clause id (string order). The others stay in the output with `applied=false` and a `superseded_by` note. Candidates with no stack group are all applied.

**Net unit price:** `unit_net = price * product over applied discounts of (1 - pct/100)`, rounded **once** to 2 decimals (ROUND_HALF_UP). `line_net = round2(unit_net * qty)`. `line_gross = round2(price * qty)`.

**Early payment discount:** not included in `line_net`. For each line compute `line_paid_early = round2(line_net * product of (1 - pct/100))` over payment_discount clauses applying to the item. Order level total = sum of rounded lines.

### 4.6 Annual aggregate rebate (`rebate.py`)
For each `aggregate_rebate` clause in force:
- Window = calendar year/quarter/month of the order date.
- `prior_spend` = sum of `net_value` of history entries inside the window whose item the clause applies to.
- `order_net` = sum of `line_net` over the order's lines the clause applies to.
- `cumulative = prior_spend + order_net`.
- If `cumulative >= threshold_value`:
  - already triggered if `prior_spend >= threshold_value`.
  - `retroactive = true`: `rebate_total = round2(cumulative * rebate_pct/100)`. `rebate_from_order` = the whole `rebate_total` if not already triggered, otherwise `round2(order_net * rebate_pct/100)`.
  - `retroactive = false`: rebate applies only to the amount above the threshold: `rebate_total = round2((cumulative - threshold) * pct/100)`; `rebate_from_order = round2(min(order_net, cumulative - threshold) * pct/100)`.
- Otherwise: `gap = threshold - cumulative`; `rebate_if_reached = round2(threshold * pct/100)` for retroactive clauses (or 0 with a note for non-retroactive).
- Always pass the clause's `conditions` text through to the output.

### 4.7 Alerts (`alerts.py`)
For each `renewal` clause: `deadline = term_end - notice_days`.
- If order date > `term_end`: no alert.
- If order date > `deadline`: alert that the notice deadline passed N days ago and the contract will auto-renew for `renew_months` months from `term_end + 1 day` on the terms then in force.
- Otherwise: alert showing days left until the deadline.

### 4.8 Allowed built-in defaults
Only these may live in code: ROUND_HALF_UP to 2 decimals; the expiry-warning window (default 30 days, overridable via CLI `--expiry-warning-days`); `min_order_qty` default 0; `retroactive` has no default (required).

## 5. Output

### 5.1 Result objects
`quote.py` returns a dataclass/pydantic model tree (documents in force, per-line results, order totals, rebate results, alerts, opportunities). `report.py` renders it; calculation code never prints.

### 5.2 Text report (default)
Sections in this order: header (contract id, supplier, order date, documents in force); one block per line (price with clause/source and the formula note; every discount candidate with its why and applied/superseded status; net unit price and line totals); ORDER TOTAL (gross, net, saving, total if paid early); one block per rebate clause; FOR REVIEW (alerts, then opportunities); a closing line saying flagged items are for human review. Use thousands separators and 2 decimals. Appendix B shows the exact expected report for the main test scenario; match its content (whitespace need not match exactly).

### 5.3 JSON report (`--json`)
The same result as JSON. Decimals serialize as strings with 2 decimals for money, and as plain strings for percentages and quantities. Dates ISO.

## 6. CLI (`cli.py`, `python -m quote_engine ...`)

Use `argparse` with subcommands. Defaults for file paths point to `data/`.

- `quote` : `--order order.json` `--contract` `--index` `--history` `--date YYYY-MM-DD` (overrides the order date, to see older terms) `--json` `--what-if ITEM:q1,q2,...` `--expiry-warning-days N`.
- `what-if` output: for the given item and quantities on the order date, a table of winning discount %, net price per unit, and line total, marking the lowest per-unit net price(s) with `<- lowest per-unit`. It prices this one line only (no rebate).
- `terms` : `--contract` `--date` : print every clause in force on that date with its fields and provenance (which document each field came from). This is the debugging tool for amendments.
- `validate` : `--contract` (also optionally `--index`, `--history`, `--order`): validate files against the schema and the rules in section 3, print OK or a list of problems, exit code 0/1. Also check: every `applies_to` item exists; every `index_series`/`commodity_series`/`fx_series` named in a clause exists in the index file; amendment effective dates are not before the base effective date.

Exit codes: 0 success, 1 validation or data error (message to stderr), 2 usage error.

## 7. VS Code setup

Create these files:

`.vscode/settings.json`:
```json
{
  "python.testing.pytestEnabled": true,
  "python.testing.pytestArgs": ["tests"],
  "python.analysis.typeCheckingMode": "basic",
  "editor.formatOnSave": true,
  "[python]": { "editor.defaultFormatter": "charliermarsh.ruff" },
  "files.exclude": { "**/__pycache__": true, ".pytest_cache": true, ".ruff_cache": true }
}
```

`.vscode/extensions.json`: recommend `ms-python.python`, `ms-python.vscode-pylance`, `charliermarsh.ruff`.

`.vscode/launch.json`: three configurations using module `quote_engine`: "Quote (test fixtures)" with args `quote --order tests/fixtures/order.json --contract tests/fixtures/contract.json --index tests/fixtures/index_series.json --history tests/fixtures/order_history.json`; "Terms on date" (`terms ... --date 2026-06-10` against the fixtures); "Validate fixtures". Set `"cwd": "${workspaceFolder}"` and `"env": {"PYTHONPATH": "${workspaceFolder}/src"}`.

`pyproject.toml`: project name `quote-engine`, `requires-python >= 3.11`, dependency `pydantic>=2`, optional `dev` extras `pytest`, `ruff`; `src` layout; `[tool.pytest.ini_options]` with `pythonpath = ["src"]`; ruff line length 100; console script `quote-engine = "quote_engine.cli:main"`.

`.gitignore`: standard Python (venv, `__pycache__`, caches, `.vscode/*.log`), plus `data/*` except `.gitkeep`.

Then give me these terminal commands to run in VS Code (do not run anything that needs the network without telling me): create a venv, activate it, `pip install -e ".[dev]"`, `pytest`.

## 8. Phases (do in order, test after each)

**Phase 1: Scaffold.** Folder structure, `pyproject.toml`, `.gitignore`, `.vscode/*`, `git init`, empty modules with docstrings, copy Appendix A fixtures into `tests/fixtures/`. Commit.

**Phase 2: Models and loader.** Pydantic v2 models for every clause type (discriminated union on `type`), contract, amendments, order, history entries. `money.py` and `periods.py` helpers. `loader.py` with `parse_float=Decimal`. Tests: fixtures load; invalid files give clear errors (missing field, unknown clause type, `applies_to` item that does not exist, negative qty, bad date).

**Phase 3: Resolver.** Section 3.3 and 4.1. Tests: terms on 2026-03-10, 2026-06-10, 2026-07-01 (amendment effective day is inclusive), 2026-11-18; provenance strings; terminated clause; amendment creating a new clause; list replaced as a whole; invalid merged clause gives an error naming the amendment.

**Phase 4: Pricing.** Sections 4.3 and 4.4. Tests: reference-month examples from 4.3; collar upper bound and lower bound; collar absent; missing series value error.

**Phase 5: Discounts.** Section 4.5. Tests: each window type; prior orders of other items ignored; same-day boundary dates; promo start/end inclusive; below-minimum opportunity; stacking best-wins and tie-break; early payment.

**Phase 6: Rebate and alerts.** Sections 4.6 and 4.7. Tests: below threshold; crossing threshold with this order; already triggered earlier; non-retroactive variant; renewal alert before and after deadline and after term end.

**Phase 7: Orchestration and report.** `quote.py`, `report.py`. Golden tests (section 9).

**Phase 8: CLI.** Section 6. Tests with `subprocess` or direct `main(argv)` calls: exit codes, `--json` parses, `terms`, `validate` good and bad file.

**Phase 9: Hardening.** Run `ruff check` and `ruff format`; make sure no `float` is used anywhere in money paths (add a test that greps `src/` for `float(`); check error messages read well.

**Phase 10: README.** Quick start, file formats (summarize section 3), how each calculation works in plain language, how to add a new clause type (models -> resolver is automatic -> pricing/discounts/rebate module -> report -> tests), limitations (section 10).

**Phase 11: Extraction stub (interface only).** In `src/quote_engine/extraction/` add a `README.md` and a Python `Protocol` named `ContractExtractor` with one method `extract(documents: list[Path]) -> dict` returning contract-JSON-shaped data. Do **not** implement any extraction or call any model. Document in the README that a future extractor must output JSON that passes `validate`, and that a person must review it before use.

## 9. Golden tests (`tests/test_quote_golden.py`)

Use the fixtures in Appendix A. All numbers below must be reproduced exactly.

### 9.1 Main scenario: order.json as given (date 2026-11-18)

- Terms in force: MSA, Amendment 1, Amendment 2, Amendment 3.
- **HRC-2.5, 420 tonnes:** raw formula price 64,960.00 held to the 15% collar at **64,400.00** (source MSA + Amendment 2; reference month 2026-09, HBI 116). Volume tier 3.5% applies (prior 200 in quarter 2026-10-01 to 2026-12-31, cumulative 620). Festive promotion 3.0% is a candidate but **not applied** (superseded by the volume discount). Net unit **62,146.00**; line net **26,101,320.00**; gross **27,048,000.00**.
- **CUB-50, 3,500 kg:** price **970.80** (LME 10,600 x USDINR 88.0 / 1,000 + premium 38; reference month 2026-10; source MSA + Amendment 1). Volume tier 3.0% (prior 2,000 in November, cumulative 5,500). Net unit **941.68**; line net **3,295,880.00**; gross **3,397,800.00**.
- **Order:** gross **30,445,800.00**; net **29,397,200.00**; saving 1,048,600.00; if paid early **28,956,242.00**.
- **Rebate (clause 9.1, MSA + Amendment 2):** threshold 90,000,000.00, 1.25%, retroactive. Prior 69,262,100.00 + order 29,397,200.00 = cumulative **98,659,300.00**. Triggered by this order; not previously triggered. Rebate total and rebate from order: **1,233,241.25**. The conditions text is shown.
- **Alerts:** renewal notice deadline **2026-10-02** passed 47 days ago; auto-renews from 2027-01-01 for 12 months.
- **Opportunities:** HRC-2.5: 380 more tonnes by 2026-12-31 for the 5.0% tier (clause 8.1); Festive promotion expires 2026-12-10, in 22 days (clause 8.5). No copper opportunities (it is already in the top tier).

### 9.2 Earlier-date scenario: same order with `--date 2026-06-10`

- Terms in force: MSA, Amendment 1.
- **HRC-2.5:** price **58,240.00** (HBI 104, reference 2026-03, no collar effect with 20% collar); volume tier 3.5% (prior 350 in 2026-04-01 to 2026-06-30, cumulative 770); net unit **56,201.60**; line net **23,604,672.00**; gross 24,460,800.00.
- **CUB-50:** price **921.05** (LME 10,150 x 87.0 / 1,000 + 38; reference 2026-05); tier 1.5% (prior 0, cumulative 3,500); net unit **907.23**; line net **3,175,305.00**; gross 3,223,675.00.
- **Order:** gross 27,684,475.00; net **26,779,977.00**; if paid early **26,378,277.35**.
- **Rebate (MSA only):** threshold **100,000,000.00**, 1.0%. Prior (only orders dated on or before 2026-06-10) **38,308,020.00** + order = **65,087,997.00**. Not reached; gap **34,912,003.00**; if reached about 1,000,000.00.
- **Alerts:** renewal notice due by 2026-10-02, **114 days left**.
- No festive promotion appears (not yet effective).

### 9.3 What-if for HRC-2.5 on 2026-11-18 (quantities 200, 300, 400, 420, 600, 780)

| qty | winning discount | net per tonne | line total |
|---|---|---|---|
| 200 | 2.0% volume | 63,112.00 | 12,622,400.00 |
| 300 | 3.0% festive promotion | 62,468.00 | 18,740,400.00 |
| 400 | 3.5% volume | 62,146.00 | 24,858,400.00 |
| 420 | 3.5% volume | 62,146.00 | 26,101,320.00 |
| 600 | 3.5% volume | 62,146.00 | 37,287,600.00 |
| 780 | 3.5% volume | 62,146.00 | 48,473,880.00 |

Rows 400 to 780 are all marked lowest per-unit (tied).

## 10. Known limitations (state these in the README)

- The aggregate rebate counts spend by **order date**, but real contracts often count **delivered** goods. An order placed late in the year but delivered after year end may not count.
- Only the clause types in section 3.2 and the period types month/quarter/year are supported. Rolling windows are not.
- Contract terms must be entered as structured JSON; reading PDFs is not implemented, and any future extraction must be reviewed by a person.
- Taxes, delivery penalties, service credits, force majeure and warranty terms are not modelled.
- Order history `net_value` is taken as given; it is not recomputed.

## 11. Definition of done

- [ ] `pytest` passes, including all golden numbers in section 9.
- [ ] `python -m quote_engine validate --contract tests/fixtures/contract.json --index tests/fixtures/index_series.json --history tests/fixtures/order_history.json --order tests/fixtures/order.json` prints OK.
- [ ] `python -m quote_engine quote ...` on the fixtures reproduces Appendix B's content.
- [ ] `python -m quote_engine terms --contract tests/fixtures/contract.json --date 2026-06-10` shows clause 7.1 collar 20 (from MSA) and clause 7.2 premium 38 (from Amendment 1).
- [ ] No `float` in money paths; no contract numbers in `src/`.
- [ ] `ruff check` is clean.
- [ ] README written; `extraction/` stub present with no implementation.
- [ ] A short summary from you of what was built, what you tested, and anything you were unsure about.

---

# Appendix A: Test fixtures (synthetic data, used only by tests)

These are invented test data. When the user's real contract is added later it goes in `data/`, not here. Save each block as the named file in `tests/fixtures/`.

### `contract.json`

```json
{
  "id": "MSA-HPE-KMA-2026-007",
  "buyer": "Halden Precision Engineering Pvt. Ltd.",
  "supplier": "Kaveri Metals & Alloys Ltd.",
  "currency": "INR",
  "items": {
    "HRC-2.5": {"name": "Hot-Rolled Steel Coil 2.5 mm", "unit": "tonne"},
    "CUB-50":  {"name": "Electrolytic Copper Busbar 50x6", "unit": "kg"}
  },
  "base": {
    "id": "MSA",
    "effective": "2026-01-01",
    "clauses": {
      "2.2": {
        "type": "renewal", "title": "Auto-renewal",
        "term_end": "2026-12-31", "notice_days": 90, "renew_months": 12
      },
      "7.1": {
        "type": "formula_price", "title": "Steel coil price formula", "applies_to": ["HRC-2.5"],
        "base_price": 56000, "base_index": 100, "index_series": "HBI",
        "adjust_months": [1, 4, 7, 10], "lag_months": 1, "collar_pct": 20
      },
      "7.2": {
        "type": "fx_formula_price", "title": "Copper busbar price formula", "applies_to": ["CUB-50"],
        "commodity_series": "LME_CU_USD_T", "fx_series": "USDINR", "divisor": 1000,
        "premium_per_unit": 42, "adjust_months": [1,2,3,4,5,6,7,8,9,10,11,12], "lag_months": 1
      },
      "8.1": {
        "type": "volume_discount", "title": "Steel coil volume discount", "applies_to": ["HRC-2.5"],
        "period": "calendar_quarter", "stack_group": "volume",
        "tiers": [
          {"min_qty": 300, "discount_pct": 2.0},
          {"min_qty": 600, "discount_pct": 3.5},
          {"min_qty": 1000, "discount_pct": 5.0}
        ]
      },
      "8.2": {
        "type": "volume_discount", "title": "Copper busbar volume discount", "applies_to": ["CUB-50"],
        "period": "calendar_month", "stack_group": "volume",
        "tiers": [
          {"min_qty": 2000, "discount_pct": 1.5},
          {"min_qty": 5000, "discount_pct": 3.0}
        ]
      },
      "9.1": {
        "type": "aggregate_rebate", "title": "Annual aggregate rebate", "applies_to": "all",
        "period": "calendar_year", "threshold_value": 100000000, "rebate_pct": 1.0, "retroactive": true,
        "conditions": "Conditional on no undisputed invoice overdue by more than 30 days at year end (Clause 9.3). Settled by credit note within 60 days after year end."
      },
      "10.2": {
        "type": "payment_discount", "title": "Early payment discount", "applies_to": "all",
        "discount_pct": 1.5, "pay_within_days": 10
      }
    }
  },
  "amendments": [
    {
      "id": "Amendment 1",
      "effective": "2026-04-01",
      "changes": {
        "7.2": {"premium_per_unit": 38},
        "8.2": {
          "tiers": [
            {"min_qty": 1500, "discount_pct": 1.5},
            {"min_qty": 4000, "discount_pct": 3.0}
          ]
        }
      }
    },
    {
      "id": "Amendment 2",
      "effective": "2026-07-01",
      "changes": {
        "7.1": {"collar_pct": 15},
        "9.1": {"threshold_value": 90000000, "rebate_pct": 1.25}
      }
    },
    {
      "id": "Amendment 3",
      "effective": "2026-10-15",
      "changes": {
        "8.5": {
          "type": "time_limited_discount", "title": "Festive promotion", "applies_to": ["HRC-2.5"],
          "stack_group": "volume", "discount_pct": 3.0, "min_order_qty": 300,
          "valid_from": "2026-10-15", "valid_to": "2026-12-10"
        }
      }
    }
  ]
}
```

### `index_series.json`

```json
{
  "HBI": {
    "2025-12": 100, "2026-01": 101, "2026-02": 103, "2026-03": 104, "2026-04": 106,
    "2026-05": 109, "2026-06": 111, "2026-07": 113, "2026-08": 112, "2026-09": 116,
    "2026-10": 118, "2026-11": 121
  },
  "LME_CU_USD_T": {
    "2026-01": 9820, "2026-02": 9900, "2026-03": 10050, "2026-04": 10200, "2026-05": 10150,
    "2026-06": 10300, "2026-07": 10420, "2026-08": 10380, "2026-09": 10510, "2026-10": 10600,
    "2026-11": 10700
  },
  "USDINR": {
    "2026-01": 86.2, "2026-02": 86.4, "2026-03": 86.7, "2026-04": 86.9, "2026-05": 87.0,
    "2026-06": 87.2, "2026-07": 87.3, "2026-08": 87.5, "2026-09": 87.6, "2026-10": 88.0,
    "2026-11": 88.3
  }
}
```

### `order_history.json`

```json
[
  {"order_id": "PO-2601", "date": "2026-01-14", "item": "HRC-2.5", "qty": 280,  "net_value": 15680000.00},
  {"order_id": "PO-2602", "date": "2026-03-09", "item": "CUB-50",  "qty": 3000, "net_value": 2651700.00},
  {"order_id": "PO-2603", "date": "2026-04-21", "item": "HRC-2.5", "qty": 350,  "net_value": 19976320.00},
  {"order_id": "PO-2604", "date": "2026-07-07", "item": "HRC-2.5", "qty": 260,  "net_value": 16161600.00},
  {"order_id": "PO-2605", "date": "2026-10-06", "item": "HRC-2.5", "qty": 200,  "net_value": 12880000.00},
  {"order_id": "PO-2606", "date": "2026-11-04", "item": "CUB-50",  "qty": 2000, "net_value": 1912480.00}
]
```

### `order.json`

```json
{
  "date": "2026-11-18",
  "lines": [
    {"item": "HRC-2.5", "qty": 420},
    {"item": "CUB-50", "qty": 3500}
  ]
}
```

---

# Appendix B: Expected text report for the main scenario

```
MSA-HPE-KMA-2026-007 | Kaveri Metals & Alloys Ltd. | order dated 2026-11-18
Terms in force: MSA, Amendment 1, Amendment 2, Amendment 3

=== HRC-2.5  Hot-Rolled Steel Coil 2.5 mm  x 420 tonnes ===
Price      INR 64,400.00/tonne  [Steel coil price formula, clause 7.1; MSA + Amendment 2]
           HBI 116 (2026-09) vs base 100: raw 64,960.00, held to 15% collar at 64,400.00
Discount   -3.5%: Steel coil volume discount [clause 8.1; MSA]
           200 already ordered 2026-10-01 to 2026-12-31 + 420 now = 620 (tier 600+)
Discount   not applied: Festive promotion [clause 8.5; Amendment 3]
           order of 420 meets the 300 minimum; valid until 2026-12-10 (22 days left)
           superseded by Steel coil volume discount (clause 8.1), not stackable
Net        INR 62,146.00/tonne  ->  line total INR 26,101,320.00  (gross 27,048,000.00)

=== CUB-50  Electrolytic Copper Busbar 50x6  x 3500 kgs ===
Price      INR 970.80/kg  [Copper busbar price formula, clause 7.2; MSA + Amendment 1]
           LME_CU_USD_T 10600 x USDINR 88.0 / 1000 + premium 38 (2026-10)
Discount   -3.0%: Copper busbar volume discount [clause 8.2; MSA + Amendment 1]
           2000 already ordered 2026-11-01 to 2026-11-30 + 3500 now = 5500 (tier 4000+)
Net        INR 941.68/kg  ->  line total INR 3,295,880.00  (gross 3,397,800.00)

=== ORDER TOTAL ===
Gross at formula prices   INR 30,445,800.00
Net after discounts       INR 29,397,200.00   (saving 1,048,600.00)
If paid within terms*     INR 28,956,242.00   (*early-payment discount, clause 10.2)

=== ANNUAL AGGREGATE REBATE [clause 9.1; MSA + Amendment 2] ===
Threshold INR 90,000,000.00 on net purchases of all products, rebate 1.25% of ALL net purchases in the year
Net purchases so far 69,262,100.00 + this order 29,397,200.00 = 98,659,300.00
THIS ORDER REACHES THE THRESHOLD. Rebate on the full year's purchases: INR 1,233,241.25
(Without this order, purchases of 69,262,100.00 were 20,737,900.00 short.)
Check: Conditional on no undisputed invoice overdue by more than 30 days at year end (Clause 9.3). Settled by credit note within 60 days after year end.

=== FOR REVIEW ===
  ! Clause 2.2: the 90-day non-renewal notice deadline was 2026-10-02 (47 days ago). The contract will auto-renew for 12 months from 2027-01-01 on the terms then in force, unless the parties agree otherwise.
  - HRC-2.5: order 380 more tonnes by 2026-12-31 to reach the 5.0% tier (1000+) [clause 8.1]
  - HRC-2.5: Festive promotion (3.0%) expires 2026-12-10, in 22 days [clause 8.5]

Flagged items are for human review; confirm against the signed documents before ordering.
```
