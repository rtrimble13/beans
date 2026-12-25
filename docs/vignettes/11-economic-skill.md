# An economic balance sheet with Claude

**What you'll accomplish:** turn "am I actually going to be all right?" into a
written, testable plan — and find out which of your own assumptions the answer
really hangs on. You'll use the `beans-economic` **agent skill** for Claude
Code, and you'll run every command it runs.

**Prerequisites:** [Getting started](01-getting-started.md) and the
[economic balance sheet vignette](06-economic-balance-sheet.md) — this assumes
you know what human capital and future consumption *are*. Install instructions:
[`docs/claude-skill-setup.md`](../claude-skill-setup.md).

> **Nothing here is posted to your ledger.** The forward-looking inputs are
> assumptions by design. The only file the skill writes is a plan document you
> approve.

## 0. A ledger to work from

Reuse the trend vignette's throwaway ledger — thirteen months of a household
earning about $6,600 and spending about $3,150:

```sh
./sample-trend-ledger.sh /tmp/econ-demo.db
export BEANS_LEDGER=/tmp/econ-demo.db
```

## 1. The number, and why it is not an answer

`beans` will tell you your economic net worth right now:

```sh
beans economic npv
```

```text
Financial capital (net)      63,142.00
+ Human capital           1,328,521.66
- Future consumption       -878,948.86
--------------------------------------
Economic net worth (NPV)   $512,714.80

Estimated from the ledger (monthly)
Income    6,300.00
Spending  3,146.50
```

(To reproduce these figures later than September 2026, add `--as-of 2026-09-04`.)

Half a million dollars ahead. Now watch what happens when you change one
assumption — and *only* an assumption, the ledger is untouched:

```sh
beans economic npv --growth 3%       #  $1,069,479.92
beans economic npv --inflation 3%    #    -$114,889.96
beans economic npv --work-years 15   #     $96,467.61
```

One growth assumption takes this household from half a million ahead to **a
hundred thousand behind**. (That flag raises spending alone. Real inflation
would raise pay and the discount rate too, which is why step 3 settles the
basis first.) Nothing is wrong with the arithmetic. The figure simply is not a fact about the household; it is a
fact about the inputs, and the default inputs were nobody's considered opinion.

That is the job. Not to compute the number — `beans` does that — but to find
out what it rests on.

## 2. Preflight — what is actually known

```sh
cd ~/.claude/skills/beans-economic/scripts
./preflight.py --as-of 2026-09-04 --lookback 12 --work-years 25
```

```text
as_of               : 2026-09-04
accounting_net_worth: 63142.00
auto_basis          : monthly_income 6300.00, monthly_expense 3146.50 (12 months)
income_split        : from work 6300.00, from investments 0.00
left_out            : nothing
history             : 2025-08-01 .. 2026-09-01, 13 months, 91 transactions
projection_leverage : 13 months of history, 300 months projected — 1:23
warn: the run-rate is not flat — Expenses:Food:Groceries, Expenses:Insurance,
      Expenses:Entertainment moved more than 15% across the window.
```

Three things worth pausing on.

**`accounting_net_worth: 63,142.00` is the only figure on the statement that is
not an assumption.** Everything else — human capital, future consumption, the
lot — is a model output. Keep the two apart in your head and in your sentences.

**1:23.** Thirteen months of history are about to be projected twenty-five
years forward. That is not a reason to stop; it *is* a reason to say so every
time the human-capital figure gets quoted. And the run-rate is drifting, which
means a flat annuity off today's number will be wrong for the entire horizon —
in a known direction.

**`left_out` is empty here, because this household has no dividends and no
loan.** With either, the estimate would leave them out and name them: the
investments and the debt are already on the balance sheet, and counting what
they pay or cost would count them twice.

## 3. The interview

Six lines. Two the ledger can estimate. Four it cannot know anything about at
all — no amount of bookkeeping reveals whether you have a pension.

```
build my economic balance sheet
```

The conversation covers, one at a time: when you stop working, whether income
changes before then, and whether the figure is after tax; whether spending
changes when you stop, and whether it includes loan payments; a pension
(from when, how much, indexed?); an inheritance you would genuinely plan
around; a bequest you intend to leave; and anything else large and future —
care costs, tuition, a settlement, the tax due on retirement accounts.

The last one is worth asking about precisely because
`beans economic create-template` has **no section for it**; the skill writes
one.

Before any rate, Claude settles the **basis**. Real, the default, means today's
dollars and rates with inflation taken off. Every rate in the plan has to follow
it: a real discount rate beside spending that grows by inflation makes a sound
plan look insolvent.

Suppose the answers are: today's dollars; pay rising 1% a year faster than
prices; retire September 2046; spending drops about 20% then; a workplace
pension of $2,400/month, index-linked, from the same date; no inheritance being
planned around; no specific bequest; nothing else known. Those become:

```json
{
  "as_of": "2026-09-04",
  "settings": {"basis": "real", "discount_rate": "3%",
               "discount_rate_source": "20-year TIPS yield, for illustration",
               "income_growth": "0%", "inflation": "0%",
               "work_years": 20, "live_years": 40},
  "lines": {
    "income": {"mode": "stream", "note": "Salary as now; stops in September 2046.",
      "segments": [{"from": "2026-09-01", "amount": "6600", "growth": "1%"},
                   {"from": "2046-09-01", "amount": "0"}]},
    "consumption": {"mode": "stream", "note": "Drops ~20% once commute and mortgage go.",
      "segments": [{"from": "2026-09-01", "amount": "3150", "growth": "0%"},
                   {"from": "2046-09-01", "amount": "2520", "growth": "0%"}]},
    "pension": {"mode": "stream", "note": "Workplace pension, index-linked.",
      "segments": [{"from": "2046-09-01", "amount": "2400", "growth": "0%"}]},
    "inheritance": {"mode": "none", "note": "Not planning around it."},
    "bequest": {"mode": "none", "note": "Nothing specific intended."},
    "other": {"mode": "none", "note": "Nothing large and known."}
  }
}
```

Note what the three `none` lines carry: a **reason**. An excluded pension is a
claim that there is no pension, and the skill will not let that be silent.

## 4. Build the document

```sh
./build_config.py answers.json -o plan.md
```

```text
wrote plan.md
  economic net worth: 784321.46 (accounting: 63142.00)
  modelled as zero: Expected inheritance, Bequests, Other obligations
  basis: real — today's dollars; every rate excludes inflation
```

It validated every field, refused any ambiguous rate, chose the right table
shape per mode, and — before the file landed — proved it parses by running
`beans economic npv --file` against a temporary copy. A document this skill
wrote is always one `beans` can read.

It also checked the basis. Give both spending rows 2% growth and it still writes
the document, with a question:

```text
  economic net worth: 618170.83 (accounting: 63142.00)
  warning: consumption grows 2% a year above inflation, because this plan is in
  today's dollars. Correct it, or give lines.consumption.growth_reason.
```

If that 2% was inflation, the plan just lost $166,151 to a mistake. If this
household's costs really will outrun prices, `growth_reason` records why.

It also will not overwrite an existing plan. Yours is an audit trail; keep it.

```sh
beans economic bs --file plan.md
```

```text
Economic Assets
  Financial Capital             65,042.00
  Human Capital              1,299,342.20
  Pension / Benefits           238,268.22
-----------------------------------------
Total Economic Assets       $1,602,652.42

Economic Liabilities
  Financial Liabilities          1,900.00
  Future Consumption           816,430.96
-----------------------------------------
Total Economic Liabilities    $818,330.96

-----------------------------------------
Economic Net Worth            $784,321.46
Accounting Net Worth           $63,142.00
```

## 5. Stress-test it — and read the result carefully

```sh
./sensitivity.py --file plan.md
```

```text
inert   : ['income_growth', 'inflation', 'work_years']
flips   : {}

  date you stop working          244,798.45 .. 1,229,968.95   span 985,170.50
      (10 years earlier .. 10 years later)
  income from work               524,453.02 .. 1,044,189.90   span 519,736.88
      (20% lower .. 20% higher; breaks even at -60.4%)
  premium for uncertain pay      403,821.55 ..   784,321.46   span 380,499.91
      (4% added to the discount rate .. none)
  discount rate                  572,614.63 ..   935,485.14   span 362,870.51
      (7% .. 1%; monotonic on this plan)
  spending                       621,035.26 ..   947,607.65   span 326,572.39
      (20% higher .. 20% lower; breaks even at +96.1%)
  growth in income               671,406.43 ..   912,538.14   span 241,131.71
  growth in spending             706,524.48 ..   852,975.87   span 146,451.39
  pension and benefits           736,667.82 ..   831,975.11   span  95,307.29
  growth in benefits             764,236.62 ..   807,088.81   span  42,852.19
  planning horizon               780,563.42 ..   789,392.39   span   8,828.97
```

**`inert` is not a clean result.** Every line is now an explicit schedule
carrying its own growth, so the global `income_growth`, `inflation` and
`work_years` settings no longer feed anything. Sweeping them moves nothing
because they are disconnected, not because the plan is robust.

So the skill tests the schedules themselves. It varies each line's amounts, its
growth, and the date work stops, in a temporary copy, and leaves `plan.md`
alone. One extra point of growth in spending costs $77,797. Stopping work is by
far the largest question here.

### What was not tested

`flips` is empty, and that sentence needs the next one. The output lists what
the sweeps say nothing about:

```text
dates of: pension and benefits
    only the amounts are varied; move a date in a second document and use --compare
changes that happen together
    each assumption is varied alone; losing an earner, for example, changes
    income, spending and benefits. scenarios.py runs the standard ones
```

"Nothing takes this negative" would be a claim. "Nothing that was tested takes
this negative" is a result.

## 6. A decision, priced

```
what would retiring five years earlier cost me?
```

The sweep moved the date and the drop in spending, and left the pension where it
was: $527,411. Suppose the pension can start at the same time. That is a second
document, then a diff:

```text
                              base          other          delta         effect
economic_net_worth      784,321.46 ->   612,837.25   -171,484.21
human_capital         1,299,342.20 -> 1,020,007.54   -279,334.66    -279,334.66
future_consumption      816,430.96 ->   794,006.61    -22,424.35     +22,424.35
other_benefits          238,268.22 ->   323,694.32    +85,426.10     +85,426.10
other_obligations             0.00 ->         0.00         +0.00          +0.00
financial_capital        65,042.00 ->    65,042.00         +0.00          +0.00
financial_liabilities     1,900.00 ->     1,900.00         +0.00          +0.00
adds_up: true
```

`effect` is what each line does to economic net worth: spending less raises it.
The effects add up to the whole change, and the script says so if they do not.

Five years costs **$171,484** in today's dollars — and the decomposition is the
interesting part: $279,335 of forgone earnings, offset by $85,426 of pension
drawn five years earlier and $22,424 of lower lifetime spending. Financial
capital does not move, because the books are the books.

That delta is also more robust than either level, since both scenarios share
every other assumption.

## 7. The briefing

```text
ECONOMIC BALANCE SHEET — 2026-09-04

Accounting net worth (from the books):   $63,142.00
Economic net worth (model output):      $784,321.46

Basis:       today's dollars, 3% discount rate (20-year TIPS yield)
It rests on: retirement Sept 2046, pay rising 1% a year above prices, spending
             -20% at retirement, a $2,400/mo index-linked pension, 40-year
             horizon.
Backed by:   13 months of history projected 25 years forward (1:23), on a
             run-rate that is currently drifting upward.

What moves it, most first:
  1. When work stops — $527,411 five years earlier, $1,017,812 five later.
  2. Income — $524,453 to $1,044,190 across ±20%. Breaks even 60% lower.
  3. How certain the income is — $403,822 if it is discounted 4 points harder
     than the rest of the plan.
  4. Discount rate — $935,485 at 1% down to $572,615 at 7%, monotonic here.
     (On the auto defaults this same sweep is NOT monotonic — it peaks near
     3%. Which shape you get depends on the horizons in play, so check.)
  5. Spending — $621,035 to $947,608 across ±20%.

Nothing that was tested takes this negative.
Not tested: losing the job and drawing the pension early, together.

Excluded (modelled as zero): expected inheritance (not planning around it),
bequests (nothing intended), other obligations (nothing known).

Not licensed financial advice.
```

## What you actually got — and what it refused to do

A written plan, a number, and — the point — a ranked account of what that
number depends on. Along the way the skill declined to:

- state $784,321.46 without the assumptions that produced it;
- let three unmentioned lines become silent zeros;
- report a disconnected setting as "no effect", or an untested one as safe;
- mix rates that include inflation with rates that do not, without asking;
- call a higher discount rate "conservative" without checking the direction —
  on the auto defaults that sweep peaks in the middle, so the direction is not
  something you can assume;
- accept a rate written as `0.03`, which `beans` reads as 0.03%, not 3%;
- overwrite `plan.md` when the second scenario was built;
- write anything at all to the ledger.

## Where to go next

- **Keep the documents.** `base.md`, `retire-early.md`, `no-pension.md`. The
  diff between two of them is the cost of a decision in today's dollars, and
  that is the most useful thing this tool produces.
- **Run the standard scenarios.** `scenarios.py answers.json -o ebs/plan` tests
  the shocks that change several lines at once, such as losing an earner, and
  lists any it could not run and why.
- **Revisit after a real change** — a raise, a new pension, a house. The plan
  is a document, not a one-off calculation. A year on, `roll_forward.py` carries
  it to the new date and shows what time did and what you changed.
- **Fix the inputs first.** If preflight flags a drifting run-rate, the
  [`beans-report` skill](10-reporting-skill.md) will tell you what is drifting
  and by how much, which makes the next set of answers better.
- **Keep it private.** A plan document states your retirement date, your
  pension and any inheritance you expect. Keep it out of any repository you
  push.

Cleanup:

```sh
rm /tmp/econ-demo.db plan.md retire-early.md
```
