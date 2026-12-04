# Evaluation: standardized month-, quarter- and year-end reports

**Date:** 2026-12-04
**Question:** Should `beans` reporting be enhanced to produce formal,
standardized month-end, quarter-end and year-end reports in markdown? Each
report would have an executive summary, the balance sheet, income statement and
statement of cash flows as of the period end, the status of the economic balance
sheet, and statistics and risk measures. The `beans-report` skill would be
extended to produce and interpret them.
**Branch:** `claude/charming-turing-s6v4xn`
**Method:** read `reports.py`, `analysis.py`, `economic.py`, `forecast.py`,
`_toolcore/bundle.py`, `ai/review.py`, `ai/prompts.py`, the `beans-report`
skill and the two 2026-09-04 evaluations it came from. Then I built a 14-month
test ledger (October 2025 to November 2026: salary, rent, card-paid groceries
drifting +$22/month, a loan, savings and brokerage contributions, and one $2,000
vet bill in May 2026). I assembled a November 2026 month-end pack from today's
commands. Every figure below came from a command run against that ledger.

---

## Verdict

**Not as proposed. A narrower version is worth doing.**

The proposal bundles three things with different merits:

| Component | Merit | Why |
|---|---|---|
| Statements as of a period end, in markdown | **Low on its own** | It already works. `report income/balance/cashflow` and `analyze` all anchor to any past period end today. Markdown would only change the format. |
| Monthly cadence, formal 5-section shape | **Negative** | Household books barely move month to month. In the test ledger, November and October net income differ by $22.00. A formal monthly pack would be mostly boilerplate, and its one-month ratios are actively misleading (below). |
| Economic balance sheet in every report | **Negative monthly, sound yearly** | On default settings its month-over-month change equals the change in accounting net worth, to the cent. It also cannot be computed correctly as of a past date today (a look-ahead defect, below). |
| Executive summary and interpretation in the skill | **Real, but it overlaps** | `beans ai review --focus economic` already writes a CFO narrative over almost exactly this bundle. The skill's own scope deliberately excludes single-period and period-over-period work. |
| Risk measures beyond the existing ratios | **Real gap** | `analyze` covers savings rate, liquidity, leverage and DTI. There is no concentration, volatility, or trailing-basis measure anywhere in the product. |

What I would build instead: **one** deterministic period-close command for
quarters and years, with the defects it exposed fixed first, and a small
`close` mode in the skill that interprets the pack against the previous one.
Monthly stays what it is today, the trend briefing. Details are at the end.

---

## The evidence

### 1. The statements already exist, and they anchor correctly

For a November 2026 close, run on 4 December:

```
report income  --period 2026-11 --compare   → $6,500.00 income, $2,966.00 expenses, vs. October
report balance --date 2026-11-30            → $113,878.00 assets, $97,978.00 net worth, balances
report cashflow --period 2026-11            → +$2,134.00, ties $57,744.00 → $59,878.00
analyze        --period 2026-11             → savings rate 54.4%, runway 20.2 months
```

All four tie, all four have `--json`, and the balance sheet takes an as-of date.
Producing them is not the gap. Rendering them as markdown is mechanical work on
JSON shapes that already exist, roughly a day.

So whether this is worth doing rests on what goes *around* the statements:
the cadence, the economic section, the risk measures, and the narrative.

### 2. One-month ratios mislead, and the report would headline them

`analyze` computes runway as cash divided by the **period's own** monthly
expenses. Over a month, one lumpy bill dominates:

| Basis | Cash at 2026-05-31 | Runway |
|---|---:|---:|
| `analyze --period 2026-04` | | 15.8 months |
| `analyze --period 2026-05` (vet bill month) | $46,744.00 | **9.7 months** |
| `analyze --from 2025-06-01 --to 2026-05-31` (trailing) | $46,744.00 | 15.5 months |

The May month-end report would say runway fell by more than a third. Cash did
not fall. A $2,000 vet bill landed in the denominator. This is exactly the trap
the `beans-report` skill exists to prevent, and a standardized report would
print it in its key-statistics table every month.

The fix belongs in the product, not in prose: a trailing basis for the
rate-based ratios (savings rate, runway, DTI), for example `analyze --basis
trailing-12`. The skill's rule that it never computes money in prose rules out
letting the narrative correct it.

### 3. The economic balance sheet is the wrong thing to report monthly

With the template's default relative horizons (25 working years, 40 living
years, both counted from `as_of`), sliding `as_of` by one month slides the whole
window. The annuity values do not change:

| as_of | Accounting net worth | Human capital | Economic net worth |
|---|---:|---:|---:|
| 2026-10-31 | 94,444.00 | 1,532,561.94 | 437,556.64 |
| 2026-11-30 | 97,978.00 | 1,532,561.94 | 441,090.64 |

Human capital is identical to the cent. Economic net worth moved by the same
amount as accounting net worth, which is November's net income of $3,534.00.
Month to month, the economic section restates the balance sheet with a large
assumption-driven constant added. Reporting it monthly invites a reader to
over-read a number that cannot move unless an assumption is edited.

It earns its place **once a year**, alongside a deliberate review of its
assumptions. That is the `beans-economic` skill's job, and its sensitivity
analysis says more than one point estimate.

### 4. Defect: a back-dated economic balance sheet has look-ahead bias

> **Status: fixed** on this branch. `forecast.forecast` takes `base_date`,
> and `economic._run_rates` passes `inputs.as_of`. With the fix, the March 31
> basis below is 2,724.00. Regression tests are in `tests/test_economic.py`.

`economic.py:_run_rates` calls `forecast.forecast(...)` with no base date, so
the income and spending run-rates always come from the lookback ending
**today**. Only the position honours the configured `as_of`:

| config `as_of` | Monthly expense basis | Accounting net worth |
|---|---:|---:|
| 2026-12-04 | 3,011.67 | 97,978.00 |
| 2026-03-31 | **3,011.67** | 71,090.00 |

A March 31 economic balance sheet is valued using April to November spending.
That is wrong today, whether or not this report is built. A quarter-end or
year-end report regenerated later would silently disagree with the one produced
at the time. `proforma.build(..., base_date=...)` already accepts the date;
`forecast.forecast` needs to accept it and pass it through, and `_run_rates`
needs to pass `inputs.as_of`. **Fix this first, independently.**

### 5. The interpretation overlaps two surfaces that already exist

| Surface | What it does |
|---|---|
| `beans ai review [--focus economic]` | Gathers IS (with `--compare`), BS, CF, `analyze`, budget, net worth (+ economic), then asks for a headline, what changed vs. prior, ranked concerns, and actions. Ends "Not licensed financial advice." |
| MCP `review` prompt / `beans_review_bundle` | The same bundle and the same brief, for Claude Desktop and other MCP hosts. |
| `beans-report` skill | Multi-period trends. Its `SKILL.md` says it is **not** for a single period or a period-over-period briefing, and names `ai review` as the owner. |

The proposed executive summary is a fourth way to write the
`ai review` narrative. The 2026-09-04 evaluation drew this boundary to prevent
exactly that ("the skill must start where that stops"). Reversing it makes the
answer to "which one do I run at month end?" ambiguous again.

One honest note in the proposal's favour: `review_bundle_spec` runs
`report balance` and `networth` with **no as-of date**. So `beans ai review
--period 2026-11`, run on 4 December, reads the balance sheet as of 4 December,
not 30 November. That review is not period-end-correct today. Like the
look-ahead defect, it should be fixed in `_toolcore/bundle.py` (pass the
period's end to `--date`), not worked around in a new report.

### 6. The cash-flow statement needs a caveat a formal report would have to carry

Groceries and dining charged to the card show up under **financing**, as the
card payment (`Liabilities:Credit Card -1,086.00`), not under operating. So
"Net Cash from Operating Activities" of $4,620.00 overstates household
operating cash flow by the card-funded consumption. This is documented
(MANUAL, `report cashflow`) and configurable per account (`cf_category`), so
it is not a bug. But a "standardized" statement read by someone other than its
author needs that caveat stated every time. That is real interpretive work the
skill could do well.

### 7. Who reads a *standardized* report?

Standardization pays when a reader compares across entities or across authors.
A household ledger usually has one author and one reader. Standardization
starts paying when the report leaves the household, for example to a partner,
a planner or a lender. That happens at year end and sometimes at quarter end,
rarely monthly. A fixed shape also becomes a contract: once someone diffs or
archives these files, every layout change is a breaking change.

---

## What is genuinely missing

Setting aside cadence and format, the exercise surfaced four real gaps. Each
is worth closing on its own merits:

1. **Economic `as_of` look-ahead** (§4). A correctness defect. Small fix.
2. **Review bundle not anchored to period end** (§5). A correctness defect in
   `ai review` and MCP. Small fix.
3. **No trailing basis for rate ratios** (§2). Without it, no period-end figure
   for runway or savings rate is safe to publish for a month.
4. **No risk measures beyond leverage and liquidity.** Candidates the ledger can
   already support, all deterministic:
   - *Income concentration*: share of income from the largest source (100% in
     the test ledger: one salary).
   - *Asset concentration*: largest single asset as a share of total assets,
     and the invested share of net worth.
   - *Volatility*: robust dispersion of monthly net income over the trailing
     12 (the MAD that `trend.py` already uses).
   - *Debt service*: scheduled loan payments as a share of income (from
     `loans`).
   - *FX exposure*: foreign-denominated share of assets (from `fx`).
   - *Unrealized gains*: share of investment value not yet realized (from
     `invest`).

   These belong in `analyze --json`, so `ai review`, MCP and the skill all
   inherit them, which is the `_toolcore` single-source rule.

---

## Recommendation

### Do now, regardless (small, correctness)

- Fix the economic run-rate look-ahead: thread `base_date` through
  `forecast.forecast` and pass `inputs.as_of` from `economic._run_rates`. Add a
  test that a back-dated `as_of` excludes later months.
- Anchor `review_bundle_spec`'s balance sheet and net worth to the period's
  end date. `report balance` already takes `--date`. `networth` needs an `--end`
  flag: `reports.net_worth_trend` already accepts `end`, but the CLI never
  passes it.

### Do if you want a period-end artifact (medium)

- **`analyze --basis trailing-N`**, plus the risk measures above, in
  `analysis.py`. This is the real substance of the "statistics and risk
  measures" part of the proposal, and it is useful on its own.
- **One command, not three**, for example `beans report close --period
  2026-Q4 [--format md]`. The grain comes from the period spec. It assembles
  IS (vs. prior period *and* the same period last year), BS as of the end, CF,
  trailing-basis ratios and risk measures, and the trial-balance tie-out. It
  produces no narrative: it is deterministic, tested and diffable, like every
  other report. The economic section appears only with `--economic FILE`, so
  it is never assumption-laden by default. It works for any period, but the
  documentation recommends quarter and year.
- **A `close` mode in `beans-report`.** It runs the command, writes the pack to
  a dated file, and puts an executive summary on top. The summary is built by
  the method the skill already has: the trend series for context, the previous
  pack for "what I said last time", and the cash-flow and data-quality caveats.
  Amend the skill's scope note: the executive summary is the skill's, while the
  single-period CFO narrative without a pack remains `ai review`'s.

### Don't

- A separate formal monthly report. Monthly stays the trend briefing, which
  already says "nothing much changed" when that is true.
- The economic balance sheet in every report.
- Markdown rendered by the model from JSON. Standardized output has to come
  from code, or two runs on the same ledger will not match.

### Rough size

| Piece | Est. |
|---|---|
| Two correctness fixes + tests | ~0.5 day |
| Trailing basis + six risk measures in `analyze` + tests | ~1–1.5 days |
| `report close` + markdown renderer + tests | ~1.5–2 days |
| Skill `close` mode, reference doc, evals, vignette | ~1 day |

Comparable to `report trend` plus its skill integration.

---

## Bottom line

You are right to doubt the proposal as written. Its distinctive parts are a
formal monthly cadence and a recurring economic section. Both make a household
report *worse*: they surface one-month ratios that swing on a single bill, and a
number that, on default settings, can only move when an assumption is edited.
Its useful parts are the statements, the risk measures and the interpretation.
The statements already exist, the risk measures are missing, and the
interpretation is already done by `ai review`, minus a period-end anchor.

Fix the two correctness defects whatever you decide. Then, if you want a
durable quarter- and year-end record to keep or share, build one deterministic
`report close` on top of a trailing-basis, risk-aware `analyze`, and give the
skill a thin `close` mode that interprets it against the last one. That is
about half the proposed scope and contains nearly all of its value.

*Not licensed financial advice.*
