# The interview

Six lines. Two can be estimated from the ledger; four exist only in the user's
head. This is the agenda, in the order that works — the two ledger-backed lines
first, because seeing their own run-rate calibrates every answer that follows.

Nothing here is a form. If an answer is "I don't know", that is a legitimate
answer and it maps to `Mode: none` **with the reason recorded** — never to a
plausible-looking default.

---

## Before you start

Open with the two numbers from preflight that anchor everything:

> Your ledger says you take home about **$6,300/month** and spend about
> **$3,150/month**, based on the last 12 months. Accounting net worth is
> **$63,142**. Everything else we're about to do is assumptions on top of that.

Those figures count pay and living costs. If preflight's `left_out` names
anything, say so here, because the user may expect a bigger number:

> I've left out $1,000/month of dividends and $1,500 of mortgage interest. The
> investments and the mortgage are already on the balance sheet, so counting
> those too would count them twice.

Then read the `counted` accounts with the user. An account whose name does not
say what it holds, such as `Income:Other`, may need `settings.exclude`.

If the run-rate is drifting (preflight says so), name it now, because it
changes what "use the run-rate" means:

> Your grocery spend rose about 40% across that window, so a flat annuity off
> today's number will drift too. Do you want the current level, or something
> closer to where it's heading?

**Then settle the basis:** *Shall we do this in today's dollars?* Almost always
yes. Set `settings.basis` to `real`, and from here on every amount is in today's
dollars and every rate has inflation taken off. If the user insists on future
dollars, set `nominal`, include inflation in every rate, and restate every
amount that starts later in the dollars of that year.

---

## 1. Human capital — future income

**Ask:** *When do you expect to stop working, and does your income change
before then?*

| Answer | Mode | Shape |
|---|---|---|
| "Same as now until I retire in 2046" | `stream` | two segments: today's amount, then `0` at the retirement date |
| "About what I earn now, I haven't thought about the end date" | `auto` | with `work_years` — but push once, see below |
| "It steps up when I make partner in 2029" | `stream` | three segments |
| "I'm already retired" | `none` | and say so |

**Then ask:** *Is that after tax?* Human capital is take-home pay, plus anything
saved from pay for retirement. If the books record pay before tax with the tax as
an expense, `auto` values both sides; use a `stream` or `scalar` with the
after-tax amount, and put the tax account in `settings.exclude` if spending stays
on `auto`. Dividends, interest and rent from property on the balance sheet are not
pay, whatever the user calls them.

**With two earners, take each one's pay and stopping date separately**, and give
each a schedule under `people`. Losing one of them is the scenario that matters
most to many households, and it cannot be tested on a combined figure.

**The follow-up that matters:** an `auto` human capital runs income flat to the
`work_years` horizon and then stops abruptly. A `stream` with an explicit `0`
segment at the retirement date says the same thing more honestly and makes the
date visible — which matters, because it is usually the second-largest driver
in the whole model. Prefer `stream` whenever the user has a date at all.

**Growth:** on a real basis, ask how much faster than prices the pay will rise.
A 3% raise with 2% inflation is 1%. Pay growing more than 2% a year above
inflation for a whole career is unusual, and `build_config.py` asks about it.

---

## 2. Future consumption — spending

**Ask:** *Does your spending change when you stop working?*

| Answer | Mode | Shape |
|---|---|---|
| "Roughly what I spend now" | `auto` | fine for a first pass |
| "About 70% of now, after the mortgage ends" | `stream` | two segments |
| "More at first, then less" | `stream` | three segments |

**Then ask:** *Does that include loan or mortgage payments, or tax on your pay?*
Take both out. The whole debt is already a liability, so neither its principal nor
its interest is spending, and tax on pay comes off income. Retirement saving is not
spending either. Property tax and insurance paid with the mortgage are spending:
keep them. `auto` leaves out interest accounts, but not a payment booked entirely
to an account such as `Expenses:Housing:Mortgage`.

**Push back once on `auto` over a long horizon.** `auto` with `live_years: 40`
models someone whose spending never changes for forty years — no mortgage
ending, no children leaving, no care costs. It is a reasonable *first* pass and
a poor final answer. Say that.

**This is usually the largest single line on the statement.** On the worked
example it is $1.24m against $1.30m of human capital. Treat it with the same
care as income.

**Growth:** on a real basis this is `0%` unless this household's costs will
outrun prices, as health or care costs may. That is a claim worth a reason: put
it in `growth_reason`. Writing inflation here, against a real discount rate, is
the mistake that makes a sound plan look insolvent.

---

## 3. Pension / benefits

**Ask:** *Is there a pension, annuity or state benefit — from when, how much,
and is it indexed?*

| Answer | Mode | Shape |
|---|---|---|
| "$2,400/month from 2046, index-linked" | `stream` | one segment at the start date; growth `0%` on a real basis, inflation on a nominal one |
| "State pension, I don't know the amount" | `none` | and say it is excluded |
| "A lump sum at 65" | `stream` | a `flows` table (Date/Amount), not a schedule |

**Indexed or not is a real question.** An unindexed pension over a 40-year
horizon loses most of its value, often six figures. On a real basis an
unindexed pension has *negative* growth, minus the inflation you assume, and its
starting amount is brought back to today's dollars. Ask rather than assume.

---

## 4. Expected inheritance

**Ask:** *Is there an inheritance you would genuinely plan around?*

This one needs the most care, and the honest default is `none`. Include it only
if the user would actually change a decision because of it. Two reasons:

- It is other people's money and other people's timing.
- Including it makes the plan look robust in exactly the scenario where it may
  not be.

If included: `stream` with a `flows` table — a dated lump sum, not a monthly
schedule. If the user is unsure of the date, model it later rather than
earlier, and say that you did.

---

## 5. Bequests

**Ask:** *Do you intend to leave a specific amount?*

Most answers are "no" → `none`. If yes, it is a liability: a `scalar` monthly
provision, or a `flows` lump sum at the end of the horizon. Note that a bequest
and a long `live_years` are partly the same statement, so do not let the user
double-count "leave something behind" and "plan to age 100".

---

## 6. Other obligations

**Ask:** *Anything else large and in the future — care costs for a parent,
tuition, a settlement, a known repair?*

The stock `beans economic create-template` has **no section for this line at
all**; `build_config.py` writes one. It is worth asking about explicitly for
that reason — it is the line most likely never to have been considered.

**Then ask:** *What tax will be due on your retirement accounts, and on gains you
have not sold?* Both are on the balance sheet at full value, and part of that
belongs to the tax authority. Ask for the user's or their tax adviser's estimate,
and enter it as a `flows` lump sum or a schedule of payments. Do not work out a
rate for them. If they do not know, or it is small, say in the note that the tax
is not modelled and why.

**Ask which balance the estimate is for.** An estimate on today's balance is
dated the as-of date, although the tax is paid later: the account grows until
then, the tax grows with it, and at one discount rate the two cancel. Dated 20
years away, today's estimate is discounted and nothing has grown, so it counts
too little. An estimate on the later balance keeps its own date.

`scalar` for a recurring commitment with an end (`years`), `flows` for dated
one-offs.

---

## The scenarios

Two of the standard scenarios need facts, and only the household has them:

- *If you stopped work five years sooner, what would you spend after that, and
  what would your benefits be?*
- For each earner: *if Alex's pay ended now, what would the household spend,
  and what benefits would the survivor have?* Pay covers a death and a lasting
  disability alike, so ask it plainly and once.

"I don't know" leaves the scenario not run, and the table says so. See
`scenarios.md` for where the answers go.

---

## Closing the interview

Read back the excluded lines before building anything:

> To be clear about what we're *not* modelling: no bequest, and no other
> obligations. Both are treated as zero. Is that right?

That sentence is the guardrail. An excluded pension is a claim that there is no
pension, and it is far easier to correct now than after the number exists.

## Settings

These need a decision, not a default:

- **`basis`** — `real` unless the user says otherwise. Every rate below, and
  every growth rate on a line, follows it.
- **`expected_inflation`** — only for a real plan whose books hold a loan with
  terms, and only for the yearly schedule. Ask for the figure and its source. It is
  not `inflation`, below.
- **`discount_rate`** — read `sensitivity.md` before advising on this one. It
  discounts *both* sides, and the answer is not monotonic in it. On a real
  basis use a real yield, such as the 20-year TIPS yield. On a nominal basis use
  a Treasury yield. Record where it came from and its date in
  `discount_rate_source`.
- **`live_until`**, or `live_years` — a planning horizon, not a life expectancy.
  Longer is more conservative for consumption and less conservative for a
  pension. Prefer the date: it stays put when the plan is updated next year.
  Record why in `horizon_note`.
- **`discount_premium`**, on a line — only when the user has a reason to treat
  that income as less certain than the rest. See `config-format.md`.
- **`exclude`** and **`include`** — accounts for `auto` to leave out, or to count
  although it would not. Needed only when an account's name does not say what it
  holds, or when the books hold no debt behind the interest.
- **`inflation`** and **`income_growth`** — these feed only lines on `auto`. On a
  real basis `inflation` is `0%`, whatever inflation is expected to be. On a
  nominal basis both include it, and so does the discount rate.
