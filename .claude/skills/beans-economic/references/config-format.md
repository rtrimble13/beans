# The answers schema and the document format

## The answers JSON

What you hand `build_config.py`. Everything optional except
`settings.discount_rate`; any line you omit becomes `Mode: none` with the note
"not discussed".

```json
{
  "as_of": "2026-09-04",
  "settings": {
    "basis": "real",
    "expected_inflation": "2.2%",
    "discount_rate": "3%",
    "discount_rate_source": "20-year TIPS yield, 2026-09-03",
    "income_growth": "0%",
    "inflation": "0%",
    "work_years": 25,
    "live_years": 40,
    "lookback_months": 12,
    "exclude": ["Income:Other"],
    "include": []
  },
  "lines": {
    "income": {
      "mode": "stream",
      "note": "Salary now; stops at retirement in 2046.",
      "segments": [
        {"from": "2026-09-01", "amount": "6600", "growth": "1%"},
        {"from": "2046-09-01", "amount": "0"}
      ]
    },
    "consumption": {"mode": "auto", "note": "From the ledger run-rate."},
    "pension": {
      "mode": "stream",
      "segments": [{"from": "2046-09-01", "amount": "2400", "growth": "0%"}]
    },
    "inheritance": {
      "mode": "stream",
      "flows": [{"date": "2040-01-01", "amount": "50000"}]
    },
    "bequest": {"mode": "none", "note": "Nothing planned."},
    "other": {"mode": "scalar", "amount": "500", "growth": "2%", "years": 10,
              "note": "Care costs for a parent.",
              "growth_reason": "Care costs have outrun prices."}
  }
}
```

The six `lines` keys are exactly: `income`, `consumption`, `pension`,
`inheritance`, `bequest`, `other`. Anything else is refused.

## Modes

| Mode | Means | Needs |
|---|---|---|
| `auto` | estimate from the ledger run-rate | nothing — **only valid for `income` and `consumption`** |
| `scalar` | a flat or growing monthly amount over a horizon | `amount`, optional `growth`, optional `years` |
| `stream` | a piecewise schedule, one for each person, **or** dated lump sums | exactly one of `segments`, `people` or `flows` |
| `none` | excluded — modelled as zero | nothing, but give a `note` |

A `scalar` line without `years` runs to the end of the plan: `work_years` or
`work_until` for income, `live_years` or `live_until` for the rest. It follows
when a scenario moves that end. Give `years` only to a line that ends sooner.

An `auto` line leaves out investment income and interest on debt, which are
already on the balance sheet. `settings.exclude` leaves out more accounts, and
`settings.include` counts ones it would leave out. Each is a list of account
names, a parent covers the accounts under it, and an unknown name is refused.
`build_config.py` prints what was left out.

`auto` on any line but income or consumption is refused, with the reason: there
is nothing in the books to estimate a pension from.

## `segments` vs `flows`

This is the distinction that is easy to get wrong, so the script enforces it.

- **`segments`** — a *monthly* schedule. Each entry's amount prevails from its
  date until the next entry's date. Dates must strictly ascend. A final segment
  of `0` is how you stop a stream (retirement).
- **`people`** — a `segments` schedule for each name; see below.
- **`flows`** — *one-off* dated lump sums. An inheritance received, tuition
  paid, a settlement.

Under the hood the difference is a column: beans reads a table with a `Growth`
column as a monthly schedule and one without as lump sums. `build_config.py`
emits the right shape, which is most of why it exists.

## A schedule for each person

`people` gives a line one monthly schedule for each name, in place of
`segments`. The line is their sum, and every result shows each person's part.

```json
"income": {"mode": "stream", "people": {
  "Alex": [{"from": "2026-12-01", "amount": "7500", "growth": "1%"},
           {"from": "2046-12-01", "amount": "0"}],
  "Sam":  [{"from": "2026-12-01", "amount": "5000", "growth": "1%"},
           {"from": "2048-06-01", "amount": "0"}]}}
```

Dates ascend for each name. In the document it is the same table with a `Person`
column. A name can be anything that tells two schedules apart, such as
`Social Security` and `Company pension` on the pension line. `scenarios.py` needs
it to test the loss of one earner.

## Needs, wants and wishes

A row of `consumption`, `bequest` or `other` can have a `priority`: `need`,
`want` or `wish`. The user decides it.

```json
"consumption": {"mode": "stream", "segments": [
  {"from": "2026-12-01", "amount": "7000", "priority": "need"},
  {"from": "2046-12-01", "amount": "6000", "priority": "need"},
  {"from": "2026-12-01", "amount": "1500", "priority": "want"}]},
"other": {"mode": "stream", "flows": [
  {"date": "2036-06-01", "amount": "250000", "priority": "wish"}]}
```

- **Each priority is a schedule of its own, and they run side by side.** The
  household above spends 8,500 a month at first, not 1,500. Dates ascend for each
  priority, and a want that ends needs its own row of `0`.
- Give every row on a line a priority, or none of them. For `auto` and `scalar`,
  or a whole table, put `priority` on the line instead.
- A line without one is counted at every level, and the statement names it.

`levels` in the result has economic net worth for the needs, the needs and wants,
and everything. `--up-to need` values the needs alone.

## End dates

`work_until` and `live_until` are dates that do the work of `work_years` and
`live_years`. Give one or the other. Prefer a date: a number of years counts from
`as_of`, so a plan carried to next year with the same number runs a year longer.
`horizon_note` says why the horizon ends when it does.

## A line with its own rate

`discount_premium` on a line adds points to the discount rate for that line
alone, and `premium_reason` records why. It is for income that is less certain
than the rest of the plan:

```json
"income": {"mode": "auto", "discount_premium": "2.5%",
           "premium_reason": "Most of it is commission."}
```

It is a premium and not a rate of its own, so `--rate` and the discount-rate
sweep move every line and keep the gap. Raising `discount_rate` instead would
shrink future spending too. Every result prints each rate used. Leave it out
unless the user has a reason: `lower_income` in the scenarios tests risky pay in
a way that is easier to explain.

## Rates

**Always write a `%`.** `beans` reads a bare number as a percentage, so `3` and
`3%` both mean 3% — but `0.03`, the other natural way to write 3%, means
**0.03%**. It is accepted silently and roughly doubles future consumption.

`econ_io.parse_rate` refuses any bare number below 0.5 and says what it would
have meant. Every rate this skill writes carries an explicit `%` so a document
it produced can never be re-read as a fraction.

Negative growth is allowed (a declining income, deflation); a negative discount
rate is not.

## One basis

`settings.basis` is `real` (today's dollars, rates without inflation) or
`nominal` (future dollars, rates with it). Left out, the plan is read as real
and a warning says so. The document states the basis in its first lines, and
`sensitivity.py` repeats it.

`build_config.py` warns, and still writes the document, when:

| Basis | It asks about |
|---|---|
| `real` | spending, a benefit, a bequest or an obligation that grows at all |
| `real` | pay that grows more than 2% a year, or a discount rate above 4% |
| `nominal` | spending that does not grow |
| either | no `basis`, or no `discount_rate_source` |

Each may be right. The answer is a corrected rate, or the reason: `growth_reason`
on the line, or `rate_reason` in the settings for the discount rate. Reasons are
written into the document, and so is any warning left unanswered.

`settings.expected_inflation` is how fast prices are expected to rise. It puts
fixed loan payments into today's dollars in `beans economic schedule`, and changes
no other figure. It is not `inflation`, which is the growth of an `auto`
spending line and is `0%` in a real plan.

## Standard scenarios

A top-level `scenarios` object is read by `scenarios.py` and is described in
`scenarios.md`. `build_config.py` ignores it.

## The document it writes

Six `##` sections, headed so that beans' own keyword matching lands on the
intended line:

| Heading written | Maps to |
|---|---|
| `## Human capital — future income` | income |
| `## Future consumption — spending` | consumption |
| `## Pension / benefits` | pension |
| `## Expected inheritance` | inheritance |
| `## Bequests` | bequest |
| `## Other obligations` | other |

Note the last two are **separate sections**. The stock
`beans economic create-template` combines them into one
("Bequests / other obligations"), which beans matches to `bequest` — so the
sixth line is unreachable from the stock template. Writing them apart is how
this skill gets at it.

Each section carries the user's note as prose above its `Mode:` line, and every
excluded line is also listed in a comment block near the top, so the exclusions
are visible without reading the whole document.

## Validation

`build_config.py` renders to a temporary file, runs
`beans economic npv --file` against it, and only moves it into place if that
succeeds. A document this skill wrote is therefore always one beans can read.

It refuses to overwrite an existing file without `--force`, because a config
document is somebody's plan and is meant to be kept and diffed.
