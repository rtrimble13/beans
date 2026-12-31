# The report, and the check against portable

## The report

```sh
./ebs_report.py ebs-2026-11-30-base.md \
    --scenarios ebs-2026-11-30-scenarios.json \
    --sensitivity ebs-2026-11-30-sensitivity.json \
    --notes notes.json -f ledger.db -o ebs-2026-11-30-report.md
```

It writes the briefing as a file to keep, in a fixed order: the balance sheet,
the assumptions, what could change it, what was left out, what changed since the
last one, what this raises, and the dates, review and sources. For an update,
add `--change` with the output of `roll_forward.py explain`.

**No figure in it is typed.** The base case is valued again as it is written.
The scenarios, the sweeps and the change come from the files their scripts
wrote, and one made from another document, or from books that have since
changed, is refused. Make that file again.

What no tool can know goes in the notes, all optional:

```json
{
  "household": "Example",
  "not_for_sale": ["Assets:Home"],
  "conditional": {"Assets:Investments:IRA": "Before 59½, usually a tax of 10% on top"},
  "estimated_balances": {"Assets:Home": "The owners' estimate, November 2026"},
  "left_out": [
    "Tax on the retirement accounts: the adviser has no estimate.",
    {"what": "Replacing the car", "amount": 38000, "every": "once",
     "source": "The household, in the interview of 3 December"}
  ],
  "questions": {
    "financial_plan": ["How would the household replace Alex's pay?"],
    "investment_policy": ["Does the pay depend on the market the portfolio holds?"]
  },
  "prepared_by": "J. Preparer", "prepared_on": "2026-12-23",
  "reviewed_by": "K. Reviewer", "reviewed_on": "2026-12-24",
  "sop_version": "1.1"
}
```

- `not_for_sale` shows those assets apart, and gives economic net worth without
  them. `estimated_balances` marks a balance in the books that is an estimate,
  with its source. A parent account covers those under it.
- `conditional` shows apart the accounts that can be used only under conditions,
  such as a retirement account before a certain age or money for college, each
  with its condition. Without it they are counted among the assets that could be
  used, which a reader takes to mean now.
- `left_out` takes a sentence, or an amount with its source. `every` is `once`,
  `month` or `year`. The report gives the amount as not counted, and a question
  may then refer to it. Always look at three costs that have no line of their
  own: the yearly tax on interest and dividends, an adviser's fee, and a tax
  credit that ends when a child reaches an age.
- A figure in a note is refused unless the report already has it. Dates are
  fine. Say anything else in words, or run the scenario that gives it. The size of
  something left out goes in `left_out`, as above.
- The scenarios raise the questions, and you write them. Ask what the household
  has to decide, and do not recommend a product.
- Without `reviewed_by` the report says it is a draft. If the preparer reviews
  their own work it must be on a later day, and the report says that no second
  person did. Never enter a review that did not happen.

An existing report is never overwritten. Adding the review means writing a new
file, or moving the draft away first. Run the same command again and it says the
report already says exactly this, which is how a reviewer proves that the report
still matches its files.

The skill has no version of its own, so the report prints the version of beans
and a digest of the skill's files.

## The check against portable

For an account whose record is a portable `.port` file, the ledger holds only a
copy of the value. Compare the two on the as-of date before valuing anything:

```sh
pt --port client.port --as-of 2026-11-30 holdings --format json > holdings.json
./check_holdings.py holdings.json --map accounts.json --as-of 2026-11-30 \
    -f ledger.db
```

The map gives the beans account, or accounts, for each portable account:

```json
{"Rollover IRA": "Assets:Investments:IRA",
 "Taxable Brokerage": ["Assets:Investments:Brokerage",
                       "Liabilities:Margin Loan"]}
```

| It lists | When |
|---|---|
| `agree` | The two are within $1 (`--tolerance`) |
| `differ` | They are not, or portable could not value the account, and why |
| `missing` | An account is in portable, beans or the map, and not in the others |
| `assets_not_checked` | An asset in beans that the map does not name |

Exit status 0 means that everything agrees and 3 that something does not. If the
two dates differ it says so, and that never passes.

**It posts nothing.** For a difference it shows an entry that would close it.
Find the cause first: a missing trade or a stale price is fixed in portable, and
the entry is for a market value that has moved. The user posts it.
