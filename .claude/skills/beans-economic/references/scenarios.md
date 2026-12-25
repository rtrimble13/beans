# The standard scenarios, and next year's update

A sweep moves one assumption. What happens to a household usually moves
several: losing an earner changes income, spending and benefits together. These
two scripts cover that, and what a year does to a plan.

## The standard scenarios

```sh
./scenarios.py answers.json -o ebs/ebs-2026-11-30 -f ledger.db
```

The answers are the ones `build_config.py` takes, with an optional `scenarios`
part. It writes the base case, one document for each scenario that ran, and
`…-scenarios.json` with the table.

| Scenario | What changes | Size, and its default | Facts it needs |
|---|---|---|---|
| Lower income | Every amount of pay | `income_cut`, 20% | None |
| Early stop | The date each person's pay ends | `early_years`, 5 | Spending and benefits after it |
| Higher spending | Every amount of spending | `spending_rise`, 10% | None |
| Loss of an earner, one for each | That person's pay ends now | None | The survivor's spending and benefits |
| Lower benefits | Benefits from a date on | `benefit_share`, 78%; `benefit_cut_from`, 2032-01-01 | None |
| Longer life | The end of the plan | `longer_years`, 5 | None |
| Lower and higher discount rate | The base rate, with any premium held | `rate_step`, 1% | None |

The benefit defaults are the 2026 Social Security Trustees Report's projection
for the retirement trust fund. Check them against the latest report.

**A size has a default. A fact does not.** Ask for each fact in the table. Until
it is given, the scenario is listed as not run, with the reason, and `to_run`
says what to add. Never fill one in to complete the table.

```json
"scenarios": {
  "sizes": {"income_cut": "25%"},
  "early_stop": {"lines": {
    "consumption": {"mode": "stream", "segments": [
      {"from": "2026-12-01", "amount": "8500"},
      {"from": "2041-12-01", "amount": "7500"}]},
    "pension": "unchanged"}},
  "loss_of_earner": {
    "Alex": {"lines": {
      "consumption": {"mode": "scalar", "amount": "7000"},
      "pension": {"mode": "stream", "segments": [
        {"from": "2048-12-01", "amount": "2800"}]}}},
    "Sam": {"not_run": "The household does not depend on Sam's pay."}},
  "lower_benefits": {"applies_to": ["Social Security"]},
  "own": [{"name": "Sell the house", "change": "The house is sold in 2047",
           "lines": {"other": {"mode": "stream", "flows": [
             {"date": "2047-06-01", "amount": "-400000"}]}}}]
}
```

- A line under `lines` replaces the whole line, in the same form as in the base
  case. `"unchanged"` says that the household was asked and it stays the same.
- `not_run` leaves any scenario out, with your reason.
- `loss_of_earner` needs pay split by name: `lines.income.people`. The names are
  the ones used there.
- `applies_to` names the schedules on the pension line that are Social Security.
  Without it every benefit is cut, and the table says so.
- `own` adds the household's own question. `change` is printed in the report, so
  a figure in it must be one the scenario holds.

Every document is compared with the base case, and one that differs anywhere it
was not meant to stops the run. Nothing is ever overwritten. Run again with the
same answers and the files are left as they are; with other answers, use a new
prefix.

## Rolling a plan forward

A yearly update has to show what time and the market did apart from what the
client changed. That takes last year's assumptions at this year's date.

```sh
./roll_forward.py roll ebs-2026-11-30-base.md --to 2027-11-30 \
    -o ebs-2027-11-30-rollforward.md -f ledger.db
```

Do not edit the date by hand. `live_years` counts from the as-of date, so 52
years left alone becomes a year longer. The copy keeps the end **date**
(`live_until`, `work_until`), and an amount that grows keeps the date it started
from. Before writing, the script values the copy at the old date and refuses it
unless it gives the old result to the cent. The original is never changed.

An `auto` line is fixed at the amount it was estimated at, because that was last
year's assumption. `gone_by` lists one-off amounts whose date has passed: each
should now be in the books, or be explained.

Then build this year's base case from new answers, and split the change:

```sh
./roll_forward.py explain --last ebs-2026-11-30-base.md \
    --rolled ebs-2027-11-30-rollforward.md --new ebs-2027-11-30-base.md \
    -f ledger.db -o ebs-2027-11-30-change.json
```

| Part | From | To |
|---|---|---|
| Time and balances | Last base case | The same plan, rolled forward |
| The market's rate | Rolled forward | At the new discount rate |
| The client's own facts | At the new rate | The new base case |

The parts add up to the whole change, and so do the lines in each. It stops if
the rolled document is not last year's plan at a later date. If entries before
last year's date have since changed in the books, give the copy filed then with
`--last-ledger`.

Give the new base case an end date and not a number of years, or the horizon
moves again and shows up as a change of the client's.
