---
name: beans-economic
description: >-
  Build and stress-test an economic (holistic) balance sheet on a beans ledger —
  "what's my economic net worth", "value my human capital", "can I afford to
  retire at 60", "what would retiring five years early cost me", "build my
  economic balance sheet", "model my pension", "how sensitive is my plan to
  inflation". Interviews the user for the six forward-looking lines beans cannot
  derive from the books (future income, spending, pension, inheritance, bequests,
  obligations), writes a validated `beans economic` config document from the
  answers, then reports what the answer actually depends on: which assumption
  moves it most, whether it is monotonic, and the income, spending or retirement
  date at which economic net worth crosses zero. Also runs a standard set of
  scenarios, rolls last year's plan forward and explains the change, checks the
  books against portable's holdings, and writes the result as a report. Read-only against the ledger — the
  forward-looking inputs are assumptions and are never posted. Not for ordinary
  reporting (that is `beans report` and the beans-report skill), not for
  importing statements (beans-import), and not for simply narrating one economic
  balance sheet — `beans ai review --focus economic` already does that.
---

# beans — the economic balance sheet

An economic balance sheet is **not a measurement, it is a model**. Exactly one
of its lines comes from the books — Financial Capital. The other five come from
somebody's beliefs about their own life, and those beliefs move the answer far
more than anything in the ledger does.

On one real ledger, holding the books completely constant:

| Change one assumption | Economic net worth |
|---|---:|
| defaults | $512,714.80 |
| income growth 3% | $1,069,479.92 |
| **spending growing 3% a year, discount rate unchanged** | **−$114,889.96** |

One growth assumption takes that household from half a million ahead to a
hundred thousand behind. Nothing was wrong with the arithmetic. The number is
simply not a fact about the household; it is a fact about the inputs.

The last row is also a warning. Three percent *inflation* would raise the
discount rate and income too, and change little. Raising spending alone says
that this household's costs outrun prices by 3% a year for forty years. See
[one basis](#one-basis-real-or-nominal).

So the deliverable here is never a number. It is **a number, its assumptions,
and the range those assumptions produce** — with the input that matters most
named first.

## What this skill is not for

- **Narrating one economic balance sheet.** `beans ai review --focus economic`
  and the MCP `beans_economic_balance_sheet` tool already do that, and
  `beans economic bs` prints it directly. If the user just wants the statement,
  run the command and show it.
- **Ordinary reporting.** Income statements, budgets, spending trends — those
  are `beans report`, `beans analyze` and the `beans-report` skill.
- **Writing to the ledger.** The forward-looking inputs are deliberately never
  posted. That separation is the whole design.

## Guardrails

Non-negotiable. If one conflicts with what you were asked, say so and stop.

1. **Never present an economic net worth without the assumptions that produced
   it, in the same breath.** Not in a footnote, not further down. The number
   alone is the one output shape that misleads.
2. **Never let `Mode: none` pass silently.** An excluded pension is a claim
   that there is no pension. `build_config.py` records every excluded line and
   its reason; repeat them in the briefing.
3. **Never invent a life fact.** No assumed retirement age, no assumed
   lifespan, no assumed inheritance. Ask, or mark the line excluded and say
   which one you excluded and why.
4. **Always report the range, not just the point.** Run `sensitivity.py` before
   briefing. If you are quoting one figure, you are doing this wrong.
5. **Never quote a horizon without its provenance.** Preflight reports the
   ratio — thirteen months of history projected twenty-five years forward is
   1:23. Say it whenever you quote human capital.
6. **Rates always carry a `%`.** `beans` reads a bare `0.03` as 0.03%, not 3%,
   and nearly doubles future consumption without complaining. `econ_io.parse_rate`
   refuses the ambiguous form; do not work around it.
   **And they share one basis.** Real or nominal, never both. If
   `build_config.py` prints a basis warning, ask the user and either correct
   the rate or record their reason. Never brief with one unanswered.
7. **Never overwrite an existing document, result or report.** It is somebody's
   plan. Write a new file and say why. The scripts refuse to; do not delete or
   move a file to get past that without asking.
8. **Never write to the ledger**, and never run `beans economic create-template`
   — this skill writes its own config from answers the user gave, and
   `create-template` would clobber a plan.
9. **The reconciliation is the honest anchor.** Economic net worth always ties
   back to accounting net worth plus the assumed lines. Show both.
10. **End with:** `Not licensed financial advice.`

## Phase 0 — Preflight

```sh
cd .claude/skills/beans-economic/scripts
./preflight.py --lookback 12 --work-years 25    # add -f PATH for a non-default ledger
./preflight.py --as-of 2026-11-30               # a month-end prepared later
```

Needs beans 1.7.0 or later. Use the same `as_of` here and in the document, so
that both read the same net worth.

Read, and carry forward: **accounting net worth** (the one figure that is not an
assumption), the **run-rate basis** `auto` would use, how many months of history
stand behind it, and the **projection leverage** ratio. Also note whether the
run-rate is *drifting* — a flat annuity taken off a base that is climbing will
be wrong for the entire horizon, and preflight says which accounts are moving.

**Nothing may be counted twice.** `auto` values pay and living costs only. It
leaves out dividends, interest and gains, because the investments are already in
financial capital, and loan interest, because the loan is already a debt. Read
`income_split`, `counted` and `left_out`: accounts are recognised by name, so
dividends booked to `Income:Other` still count as pay. Fix that with
`settings.exclude` or `settings.include` in the answers.

Exit status 1 is a blocker (no beans, unreadable ledger, no transactions).
Warnings are not blockers but every one belongs in the briefing.

**If portable holds the record** of an investment account, compare the two
before valuing anything: `check_holdings.py`, in `references/report.md`. It
posts nothing. Show the user any difference and let them settle it.

## Phase 1 — Elicit, or ingest

Six lines. Two can be estimated from the ledger; four can only come from the
user. Work the agenda in `references/interview.md`; the short form is:

| Line | The question |
|---|---|
| Human capital | When do you stop working, and does the income change before then? Is that pay after tax? |
| Future consumption | Does spending change when you stop working? Does it include loan payments, or tax on pay? |
| Pension / benefits | Is there a pension or annuity — from when, how much, indexed? |
| Inheritance | Is there one you would genuinely plan around? |
| Bequests | Do you intend to leave a specific amount? |
| Other obligations | Anything large and future — care costs, tuition, a settlement? What tax is due on retirement accounts and unrealized gains? |

**If the user already has inputs**, run the same agenda in reverse: map what
they brought onto the six lines, and **report the gaps rather than defaulting
them**. A line they did not mention is `Mode: none`, and you say so — silence
must never become a modelling choice on someone's behalf.

**Spending and obligations can have a priority**: `need`, `want` or `wish`. Ask
when the user wants a financial plan, or to know what they could give up. The
priority is always theirs. One document then gives the total for the needs, the
needs and wants, and everything. See `references/config-format.md`.

**Two earners are two schedules**, under `people`. Prefer end dates
(`live_until`) to numbers of years.

Two answers deserve pushing back on, gently, every time:

- *"Just use the ledger run-rate"* for consumption over a 40-year horizon.
  That models someone whose spending never changes for the rest of their life.
  Ask what happens at retirement.
- *"Assume I work to 65"* when the user has not thought about it. It is the
  second-largest driver in most plans; it deserves a real answer.

### One basis: real or nominal

Settle this before any rate. **Default to real**: today's dollars, and every
rate with inflation taken off. People think in today's dollars, and Social
Security statements quote them.

| | Real (default) | Nominal |
|---|---|---|
| Discount rate | A TIPS yield | A Treasury yield |
| Pay | Growth above inflation, often 0% to 1% | Growth including inflation |
| Spending | 0%, unless it outruns prices | Inflation |
| Indexed pension | 0% | Inflation |
| Unindexed pension | Minus inflation | 0% |
| Amounts that start later | Today's dollars | Dollars of that year |

Mixing them is the easiest way to get a wrong answer that looks right. On one
plan, all real gives $1,483,374 and all nominal $1,491,764. A real discount
rate with spending inflated at 2% gives −$48,934.

Ask for the discount rate's source and date as well, and record both.

## Phase 2 — Build the document

Collect the answers into the JSON schema in `references/config-format.md`, then:

```sh
./build_config.py answers.json -o plan.md -f ~/.beans/ledger.db
```

It validates every field, refuses ambiguous rates, chooses the correct table
shape per mode, and **proves the result parses by running
`beans economic npv --file` against it before the file lands**. It will not
overwrite an existing plan.

It writes the basis and the discount rate's source at the top, and **warns when
the rates look as if they are on two bases**. A warning is a question for the
user, not a refusal: health costs can really outrun prices. Correct the rate,
or put the user's reason in `growth_reason`, and build again under a new name.

Show the user the document. It is the audit trail of their assumptions and it
is meant to be read, kept, and diffed later.

## Phase 3 — Sensitivity, which is the analysis

```sh
./sensitivity.py --file plan.md -f ~/.beans/ledger.db -o sens.json
./sensitivity.py --file plan.md --compare retire-early.md -f ~/.beans/ledger.db
```

Roughly sixty-five read-only runs, about ten seconds. A line written as a schedule
is varied in a temporary copy of the document: its amounts by 10% and 20%, its
growth by half a point and one point, and the date work stops by five and ten
years. The plan itself is never changed. It returns:

- **`drivers`** — every swept assumption ranked by the span it produces. This
  is the ranking to lead the briefing with.
- **`sign_flips`** — the value at which economic net worth crosses zero, found
  by bisection. *"Your plan goes negative if work stops before 2039"* is the
  most useful single sentence this analysis produces. Amounts also carry a
  `break_even` when the crossing is outside the swept range: *"income would
  have to be 57% lower"*.
- **`not_tested`** — what the sweeps say nothing about. **Always read it with
  `sign_flips`**: an empty list of flips means nothing *that was tested* takes
  the plan negative. Losing an earner changes three lines at once and is never
  covered by a sweep; the scenarios below cover it.
- **`inert`** — assumptions the config pins, so the global setting does
  nothing. A `stream` schedule carries its own growth and its own end date, so
  sweeping `income_growth` on such a plan moves nothing. The schedule's own
  sweeps (`income_level`, `income_schedule_growth`, `retirement_date`) take
  its place. Never brief an inert setting as a robust one.
- **`monotonic`** plus a note when it is false. **The discount rate is not
  monotonic**: it discounts human capital *and* future consumption over
  different horizons, so raising it "to be conservative" can raise or lower the
  answer depending on where you started. Never describe a rate change as
  conservative without checking.
- **`comparison`** — a scenario diff, line by line. That delta is the cost of
  the decision in today's dollars, which is what the user actually asked. Each
  line's `effect` is signed as it moves economic net worth, and they add up to
  the whole change. If `adds_up` is false, stop: do not brief from it.

### The standard scenarios

```sh
./scenarios.py answers.json -o ebs/ebs-2026-11-30 -f ~/.beans/ledger.db
```

One answers file gives the base case, a document for each scenario and one
table: lower income, an early stop, higher spending, the loss of each earner,
lower benefits, a longer life, and a lower and higher discount rate. Run them
when the user wants a full review, a written report, or to know what a shock
would do. `references/scenarios.md` has the sizes and the facts to ask for.

**A scenario that needs a fact nobody gave is listed as not run.** Ask for the
fact. Never fill it in, and name every scenario that did not run.

### Updating last year's plan

`roll_forward.py roll` carries it to the new date with the same end date, and
`explain` splits the change into time and balances, the market's rate, and the
client's own facts. Never change `as_of` by hand to do this: a number of years
would then end later. See `references/scenarios.md`.

### Year by year

```sh
beans economic schedule --file plan.md            # or --by month, --json
beans economic npv --file plan.md --up-to need    # the needs alone
```

The first lists pay, benefits, spending, obligations and loan payments for each
year, and discounts to the statement. Use it when the user asks when money runs
short, or when a financial plan or portable needs the yearly amounts. It leaves
out what they own today. A real plan with a loan needs
`settings.expected_inflation`: ask, and never assume one.

## Phase 4 — Brief

Lead with the assumptions, not the answer. Structure:

```
ECONOMIC BALANCE SHEET — <as-of>

Accounting net worth (from the books):   $X
Economic net worth (model output):       $Y

Basis:       <today's dollars | future dollars>, discount rate <r> (<source, date>)
It rests on: <the 3-4 assumptions, with values>
Backed by:   <N months of history projected M years forward — 1:R>
Left out of the estimate: <each account in `left_out`, amount and why; or "nothing">

What moves it, most first:
  1. <assumption> — range $A to $B across <band>
  2. …

Breaks even at: <sign-flip boundary, if one falls in a plausible range>
Not tested: <each `not_tested` entry that matters to this household>
Excluded (modelled as zero): <every Mode: none line, with its reason>

Not licensed financial advice.
```

Rules for the prose:

- Give the range with the figure, always.
- Name what was excluded. Every time. That covers whole lines and the accounts
  an `auto` line left out. Omit the `Left out of the estimate` row only when no
  line is on `auto`.
- Say which numbers are actuals (financial capital, accounting net worth) and
  which are model output (everything else).
- If the user asked a decision question ("should I retire early?"), answer with
  the scenario delta, not the level — and say plainly that the delta inherits
  every assumption both scenarios share.

### Writing it as a report

When the user wants a document to keep or send, run `ebs_report.py`, described
in `references/report.md`. It takes every figure from the tools' output and
refuses one typed into its notes. It says "Draft" until somebody has reviewed
it. Never enter a reviewer who has not.

### Keeping the plan

Config documents are meant to accumulate: `base.md`, `retire-early.md`,
`no-inheritance.md`. Suggest keeping them next to the ledger and out of any
repository the user pushes — a plan document states a retirement date, a
pension and an expected inheritance.

## References

- `references/interview.md` — the elicitation agenda, line by line: what to
  ask, what the answer maps to, and the follow-up that usually matters.
- `references/config-format.md` — the answers schema, the document format, the
  six headings, and the traps (ambiguous rates, lump sums vs schedules).
- `references/sensitivity.md` — how to read the sweeps, why the discount rate
  is non-monotonic, and what to do about inert parameters.
- `references/scenarios.md` — the standard scenarios, the facts each needs, and
  carrying a plan to a new year.
- `references/report.md` — the written report and its notes, and the check
  against portable.
- `scripts/`: `preflight.py`, `build_config.py`, `sensitivity.py`,
  `scenarios.py`, `roll_forward.py`, `check_holdings.py` and `ebs_report.py` all
  take `--help`. `plan_doc.py` changes one thing in a copy of a plan, and
  `econ_io.py` is the only way any of them runs beans. Covered by
  `tests/test_skill_scripts.py` and `tests/test_economic_procedures.py`.
