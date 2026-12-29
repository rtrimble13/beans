# beans — the complete manual

This is the full command reference and instruction manual for `beans`, a
pure-stdlib, double-entry accounting tool for personal finance. It documents
every command, every flag, and the defaults and validation behind them, plus
best practices for using each one well.

If you're new to `beans`, start with the [README](../README.md) for a quick
tour or the [vignettes](vignettes/README.md) for guided, task-oriented
walkthroughs. This manual is the reference to come back to once you know the
shape of the tool and want the details on a specific command.

## Contents

1. [Global options and conventions](#global-options-and-conventions)
2. [`init` — create a ledger](#init--create-a-ledger)
3. [`account` — chart of accounts](#account--chart-of-accounts)
4. [`tx` — transactions](#tx--transactions)
5. [`spend` / `earn` / `transfer` — shortcuts](#spend--earn--transfer--shortcuts)
6. [`register` — account history](#register--account-history)
7. [`balances` — all balances](#balances--all-balances)
8. [`report` — financial statements](#report--financial-statements)
9. [`recur` — recurring transactions](#recur--recurring-transactions)
10. [`networth` — net worth trend](#networth--net-worth-trend)
11. [`budget` — budgets and variance](#budget--budgets-and-variance)
12. [`forecast` — projections](#forecast--projections)
13. [`analyze` — ratios and analysis](#analyze--ratios-and-analysis)
14. [`economic` — economic balance sheet](#economic--economic-balance-sheet)
15. [`import` — CSV import](#import--csv-import)
15. [`categorize` — suggest accounts for a bank export](#categorize--suggest-accounts-for-a-bank-export)
15. [`rule` — auto-categorization rules](#rule--auto-categorization-rules)
16. [`config` — ledger configuration](#config--ledger-configuration)
17. [`status` — dashboard](#status--dashboard)
18. [`undo` — undo the last transaction](#undo--undo-the-last-transaction)
19. [`search` — full-text search](#search--full-text-search)
20. [`clear` / `reconcile` — bank reconciliation](#clear--reconcile--bank-reconciliation)
21. [`period` — closing the books](#period--closing-the-books)
22. [`goal` — savings and payoff goals](#goal--savings-and-payoff-goals)
23. [`invest` / `price` — investments](#invest--price--investments)
24. [`loan` — amortizing loans](#loan--amortizing-loans)
24. [`currency` — multi-currency and FX](#currency--multi-currency-and-fx)
25. [`export` / `backup` / `restore`](#export--backup--restore)
26. [`archive` — rolling the ledger forward](#archive--rolling-the-ledger-forward)
27. [`completions` — shell completions](#completions--shell-completions)
28. [`ai` — AI assistant (optional)](#ai--ai-assistant-optional)
29. [`mcp` — MCP server (optional)](#mcp--mcp-server-optional)
30. [Releasing & publishing](#releasing--publishing)
31. [General best practices](#general-best-practices)

---

## Global options and conventions

These apply to every `beans` invocation, before the subcommand:

| Option | Description |
|---|---|
| `-f PATH`, `--file PATH` | Ledger file to operate on. Overrides `$BEANS_LEDGER`. |
| `--version` | Print the installed version and exit. |
| `-h`, `--help` | Show help. Also works on any subcommand: `beans <command> -h`. |

**Ledger location.** If `-f`/`--file` is not given, `beans` uses
`$BEANS_LEDGER` if set, otherwise `~/.beans/ledger.db`. Running `beans`
with no subcommand at all is the same as `beans status`.

**Amounts.** Any argument documented as an amount (e.g. `AMOUNT`, `PRICE`,
`BALANCE`) is parsed in the ledger's currency using its configured decimal
places (2 for USD, 0 for currencies like JPY, etc.) — write plain decimals
like `1800` or `450.25`, no currency symbols or thousands separators.

**Dates.** All `DATE` arguments are `YYYY-MM-DD`. Most commands default to
today if a date is omitted.

**Account names.** Anywhere an account is expected, `beans` uses fuzzy
matching (`find_account`), tried in this order, case-insensitively:

1. Exact full name (`Expenses:Food:Groceries`)
2. Unique leaf match (`groceries` → the one account whose last segment is
   "groceries")
3. Unique substring match (`food` → the one account containing "food"
   anywhere in its name)

If more than one account matches at a given stage, `beans` reports the
ambiguous candidates and asks you to be more specific rather than guessing.
If nothing matches, it tells you to check `beans account list`.

**Periods.** Commands that accept `-p`/`--period` (income statement, cash
flow, budget report, analyze, register, tx list) understand:

- `ytd` (year-to-date)
- `all` (every transaction in the ledger)
- `this-month`, `last-month`
- `this-quarter`, `last-quarter`
- `this-year`, `last-year`
- `YYYY` (a specific year, e.g. `2026`)
- `YYYY-MM` (a specific month, e.g. `2026-06`)
- `YYYY-QN` (a specific quarter, e.g. `2026-Q2`)

The default when `--period`/`--from`/`--to` are all omitted varies by
command: `report income`, `report cashflow`, and `analyze` default to
`ytd`; `tx list` and `register` default to `all`; `budget report` defaults
to `this-month`.

`--from DATE` and `--to DATE` give an explicit range and override
`--period` when present; `--to` alone defaults its end to today.

**JSON output.** Any command that supports `--json` prints a single
machine-readable JSON document instead of formatted text — pipe it to `jq`
or your own scripts. Prefer `--json` over parsing human-readable tables in
automation; the human format is not a stable contract, the JSON schema is.

**Exit codes.** `beans` exits `0` on success and non-zero on error, with the
error message on stderr — safe to check in scripts (`beans tx add ... || echo
failed`).

**Recurring-rule reminders.** After most commands, if you have recurring
rules that are due, `beans` prints a reminder to stderr (this is suppressed
after `init`, `recur`, `status`, and `completions`, since those already
surface that information or aren't the right moment for it).

### Best practices — global

- Keep `$BEANS_LEDGER` set in your shell profile if you use a non-default
  location, so you never have to remember `-f` for routine commands.
- Get comfortable with fuzzy account matching for everyday entry
  (`spend`/`earn`), but use full account paths in scripts, recurring rules,
  and anything you'll re-run later — substring matches can become ambiguous
  as your chart of accounts grows.
- Reach for `--json` the moment you're piping `beans` output into another
  program; don't scrape the formatted tables.

---

## `init` — create a ledger

```
beans init [--currency CODE] [--bare]
```

| Flag | Description |
|---|---|
| `--currency CODE` | ISO currency code for the ledger's base (functional) currency. Default `USD`. |
| `--bare` | Skip the starter chart of accounts; start with nothing. |

Creates a new SQLite ledger file at the resolved path (see [global
conventions](#global-options-and-conventions)). Fails if a ledger already
exists there.

Unless `--bare` is given, `init` populates a starter chart of ~23 accounts
covering the common asset, liability, equity, income, and expense
categories a household needs (checking/savings, credit cards, salary,
housing, food, transportation, etc.) — see `beans account list` right after
`init` to see the full starter set.

### Best practices

- Set `--currency` at `init` time; changing a ledger's base currency later
  isn't supported, so get it right before you start recording transactions.
- Use the starter chart unless you already know your account structure —
  it's cheap to rename (`account modify --rename`) or add to
  (`account add`), and having sensible defaults for the cash-flow
  classification of common accounts (checking/savings marked `--cash`) saves
  you having to reason about it manually later.
- If you manage multiple books (e.g. personal + a side business), use
  separate ledger files (`-f` or `$BEANS_LEDGER`) rather than one chart of
  accounts with a naming convention — it keeps each ledger's trial balance
  and statements meaningful on their own.

---

## `account` — chart of accounts

### `account add`

```
beans account add NAME --type TYPE [--cash] [--cashflow ACTIVITY]
                        [--currency CODE] [--noncurrent] [--desc TEXT]
```

| Argument/Flag | Description |
|---|---|
| `NAME` | Hierarchical account name, e.g. `Expenses:Pets`. Segments are separated by `:`. |
| `-t, --type TYPE` (required) | One of `asset`, `liability`, `equity`, `income`, `expense`. |
| `--cash` | Mark as cash/cash-equivalent (assets only). Drives the statement of cash flows. |
| `--cashflow {operating,investing,financing}` | Override which cash-flow activity this account's flows are classified under. |
| `--currency CODE` | Denominate the account in a foreign ISO currency (assets and liabilities only), e.g. `EUR`. |
| `--noncurrent` | Classify the account as non-current (long-term) on the balance sheet. Assets and liabilities only; everything defaults to `current`. |
| `--desc TEXT` | Free-text description. |

### `account list`

```
beans account list [--type TYPE] [--all] [--names] [--json]
```

| Flag | Description |
|---|---|
| `-t, --type TYPE` | Filter to one account type. |
| `--all` | Include closed accounts (omitted by default). |
| `--names` | Print bare account names only, one per line — used internally for shell completion, also handy for scripting. |
| `--json` | Machine-readable output. |

Lists accounts with current balances.

### `account close`

```
beans account close NAME
```

Closes an account. Requires a zero balance — `beans` refuses to close an
account you still have a balance in, so you can't accidentally lose track
of money. Closed accounts stay in history but drop out of `account list`
and balance-affecting commands unless `--all` is given.

### `account modify`

```
beans account modify NAME [--rename NEW_NAME] [--cash | --no-cash]
                          [--current | --noncurrent] [--cashflow ACTIVITY]
                          [--desc TEXT]
```

| Flag | Description |
|---|---|
| `--rename NEW_NAME` | Rename the account (all history follows). |
| `--cash` / `--no-cash` | Toggle the cash-equivalent flag (mutually exclusive). |
| `--current` / `--noncurrent` | Set the balance-sheet liquidity class (mutually exclusive; assets and liabilities only). |
| `--cashflow {operating,investing,financing}` | Reclassify the account's cash-flow activity. |
| `--desc TEXT` | Replace the description. |

### Best practices

- Default cash-flow classification follows corporate convention by account
  type: income/expense → operating, asset → investing, liability/equity →
  financing — this is the type's default regardless of the `--cash` flag.
  In practice this only matters for non-cash assets (investments), since
  accounts marked `--cash` are excluded from the cash-flow statement's
  bucketing entirely (they're the cash side the statement explains, not a
  counterparty). Only set `--cashflow` explicitly on a non-cash account
  that genuinely doesn't fit its type's default (e.g. an
  `Expenses:...` account you want bucketed as investing instead of
  operating).
- Mark every checking/savings/wallet account `--cash` at creation time —
  the cash flow statement is only as good as this flag. If a "reconciles
  the change in cash" figure on `report cashflow` looks wrong, check this
  flag first.
- Prefer a deep, descriptive hierarchy (`Expenses:Food:Groceries` over a
  flat `Groceries`) — it makes fuzzy matching more powerful (you can match
  on `food` for the whole category or `groceries` for the leaf) and makes
  reports easier to scan.
- Rename with `account modify --rename` instead of closing and re-adding —
  renaming preserves all transaction history under the new name; closing
  and re-adding fragments your history across two accounts.
- Never delete a mistakenly-created account by any means other than
  `close` (there is no destructive delete) — this guarantees the ledger's
  history is always intact and auditable.

---

## `tx` — transactions

Transactions are the core primitive: a list of postings that must sum to
zero (debits positive, credits negative).

### `tx add`

```
beans tx add [--date DATE] [--desc TEXT] [--payee TEXT] [--tag TAG ...]
             --post ACCOUNT [AMOUNT] [FOREIGN] [--post ...]
             [--like ID]
```

| Flag | Description |
|---|---|
| `-d, --date DATE` | Transaction date. Default: today. |
| `-m, --desc TEXT` | Description. |
| `--payee TEXT` | Payee/counterparty name. |
| `--tag TAG` | Repeatable; attach one or more tags. |
| `--post ACCOUNT [AMOUNT] [FOREIGN]` | One posting; repeatable, at least two required. Positive amount = debit, negative = credit. Omit the amount on **one** posting to have it auto-balance to whatever makes the transaction sum to zero. A third value gives the exact foreign-currency amount when that account is denominated in a foreign currency. |
| `--like ID` | Clone the postings and description from an existing transaction by id, then override any of `--date`/`--desc`/`--payee` as needed. |

Example (a paycheck with a 401(k) split):

```sh
beans tx add --desc "Paycheck" --date 2026-02-15 \
    --post Assets:Checking 4000 \
    --post Assets:Investments:Retirement 1000 \
    --post Income:Salary              # omitted amount auto-balances to -5000
```

### `tx list`

```
beans tx list [--period SPEC | --from DATE --to DATE] [--account ACCOUNT]
              [--limit N] [--all] [--json]
```

| Flag | Description |
|---|---|
| `--period`, `--from`/`--to` | Standard period filter (see [Periods](#global-options-and-conventions)). |
| `-a, --account ACCOUNT` | Only transactions with a posting to this account. |
| `-n, --limit N` | Show only the last N transactions. |
| `--all` | Include voided transactions (omitted by default). |
| `--json` | Machine-readable output. |

### `tx show`

```
beans tx show ID [--json]
```

Shows one transaction's full detail — date, description, payee, tags, and
every posting.

### `tx void`

```
beans tx void ID
```

Voids a transaction. Voiding **keeps the audit trail** — nothing is
deleted; the transaction is marked voided and excluded from balances and
reports (unless `--all`/`--json` explicitly include it). This is the only
supported way to "undo" an entry other than the specific `beans undo`
shortcut for the most recent transaction.

### Best practices

- Use the general `tx add --post ...` form whenever a transaction has more
  than two legs (split paychecks, transactions that touch three or more
  accounts). For simple two-leg entries, prefer `spend`/`earn`/`transfer` —
  they're shorter and default the cash side for you.
- Always omit the amount on exactly one posting rather than computing the
  balancing figure yourself — it's one less arithmetic mistake, and it's a
  built-in sanity check: if your entered amounts don't leave a sensible
  remainder, you'll immediately notice.
- Use `--tag` for cross-cutting labels that don't belong in your chart of
  accounts (`--tag reimbursable`, `--tag trip:hawaii-2026`) rather than
  creating one-off accounts for them.
- Use `tx void`, not deletion, to correct history — and reach for `--like`
  when you need to re-enter a corrected version of a voided transaction, so
  the new entry mirrors the old one exactly except for what changed.
- Use `tx list --account X --limit N` as your day-to-day "did this post
  correctly" check right after entering transactions for an account.

---

## `spend` / `earn` / `transfer` — shortcuts

Each of these is a balanced two-leg entry with the common case's ergonomics
built in — a shorter alternative to `tx add` for the vast majority of
day-to-day entries.

### `spend`

```
beans spend AMOUNT CATEGORY [--from ACCOUNT] [--desc TEXT] [--payee TEXT]
            [--date DATE] [--foreign AMOUNT]
```

| Argument/Flag | Description |
|---|---|
| `AMOUNT` | Amount spent. |
| `CATEGORY` | Expense account (fuzzy-matched). |
| `--from ACCOUNT` | Paying account. Default: `config default_account`, or `Checking`. |
| `-m, --desc TEXT` | Description. |
| `--payee TEXT` | Payee. |
| `-d, --date DATE` | Date. Default: today. |
| `--foreign AMOUNT` | Exact foreign amount when one leg is a foreign-currency account. |

```sh
beans spend 54.20 Dining --from "Credit Card" -m "Pizza night"
```

If `Dining` is budgeted, `spend` immediately prints feedback like
`Groceries: 92% of June budget used`, so you see budget impact the moment
you record the expense.

### `earn`

```
beans earn AMOUNT SOURCE [--to ACCOUNT] [--desc TEXT] [--date DATE]
           [--foreign AMOUNT]
```

| Argument/Flag | Description |
|---|---|
| `AMOUNT` | Amount earned. |
| `SOURCE` | Income account (fuzzy-matched). |
| `--to ACCOUNT` | Receiving account. Default: `config default_account`, or `Checking`. |
| `-m, --desc TEXT` | Description. |
| `-d, --date DATE` | Date. Default: today. |
| `--foreign AMOUNT` | Exact foreign amount when one leg is a foreign-currency account. |

```sh
beans earn 120 Interest --to Savings
```

### `transfer`

```
beans transfer AMOUNT FROM TO [--desc TEXT] [--date DATE] [--foreign AMOUNT]
```

| Argument/Flag | Description |
|---|---|
| `AMOUNT` | Amount moved. |
| `FROM` | Source account (fuzzy-matched). |
| `TO` | Destination account (fuzzy-matched). |
| `-m, --desc TEXT` | Description. |
| `-d, --date DATE` | Date. Default: today. |
| `--foreign AMOUNT` | Exact foreign amount when one leg is a foreign-currency account, e.g. EUR received. |

```sh
beans transfer 1000 Checking Savings
```

### Best practices

- Set `beans config set default_account Savings` (or whichever account you
  pay from most) once, up front, so you can drop `--from`/`--to` from most
  `spend`/`earn` calls.
- Use `--foreign` whenever you know the exact foreign-currency amount from
  a receipt or statement (e.g. `beans transfer 1100 Checking "EUR Savings"
  --foreign 1000`) instead of letting `beans` derive it from the latest
  recorded rate — the derived amount is only as accurate as your last
  `currency set`.
- Let the automatic budget feedback from `spend` be your primary
  early-warning system; if you're consistently surprised by
  `budget report` at month end, you're not looking at the `spend` feedback
  closely enough.
- Reserve `transfer` for moving money between your own accounts; use
  `spend`/`earn` for anything that crosses into income or expense — this
  keeps the income statement accurate (transfers are correctly invisible to
  it).

---

## `register` — account history

```
beans register ACCOUNT [--period SPEC | --from DATE --to DATE] [--json]
```

Shows one account's transaction history with a running balance — the
classic checkbook register view. Accepts the standard period filters.

### Best practices

- Use `register` (not `tx list --account`) when you specifically want the
  running balance column — it's the fastest way to spot exactly where a
  reconciliation discrepancy first appears.
- Run `beans register Checking --period this-month` right before
  `reconcile` as a final visual check before comparing to your statement.

---

## `balances` — all balances

```
beans balances [--date DATE] [--json]
```

| Flag | Description |
|---|---|
| `-d, --date DATE` | As-of date. Default: today. |
| `--json` | Machine-readable output. |

All account balances grouped by type (assets, liabilities, equity, income,
expense) as of a point in time.

### Best practices

- Use `--date` to answer "what did I have on hand as of [date]" questions
  (e.g. reconstructing net worth on a specific day for taxes) rather than
  computing it by hand from `register`.

---

## `report` — financial statements

```
beans report {income|balance|cashflow|trial} ...
```

Statements list accounts as a tree, with amounts on the innermost lines
only, so the lines in a section add up to its total. An account that has
sub-accounts *and* postings of its own (`Expenses:Food` beside
`Expenses:Food:Groceries`) shows its own amount on a `Food (direct)` line
under it.

### `report income` (alias `is`)

```
beans report income [--period SPEC | --from/--to] [--compare] [--level N]
                    [--json]
```

The income statement, with each line shown as a percent of total income
(common-size view). `--compare` adds a column comparing against the prior
period of equal length.

`--level N` rolls the statement up to the first `N` segments of each
account name, summing the accounts below into them:

| `--level` | Shows | e.g. |
|---|---|---|
| `1` | Total Income, Total Expenses and Net Income only | — |
| `2` | one level below each section | `Expenses:Activities`, `Income:Salary` |
| `3` | one level further | `Expenses:Activities:Music Lessons` |
| *(omitted)* | every account in full (the default) | |

```sh
beans report is --period 2026-09 --level 2   # category subtotals
beans report is --period ytd --level 1       # the three lines that matter
```

The totals are identical at every level; only the lines above them change.
An account shallower than `N` is shown as it is, and a rolled-up line that
nets to zero is omitted, as a zero account is. `--json` returns the
rolled-up lines (keyed `Expenses:Activities`) and echoes `"level"`, which
is `null` for the full statement.

### `report balance` (alias `bs`)

```
beans report balance [--date DATE] [--flat] [--json]
```

The balance sheet as of a date (default: today). Computes **retained
earnings** on the fly — cumulative net income never formally closed — so
Assets = Liabilities + Equity always holds without requiring you to
manually close the books each period.

By default the sheet is **classified**: assets and liabilities are each split
into **current** and **non-current** sections. Assets follow their liquidity
tag (`account add/modify --current/--noncurrent`); a liability with an attached
loan (see `loan add`) is split by its amortization schedule — the principal due
within twelve months is current, the rest non-current — and other liabilities
follow their tag. The split is applied to the true ledger balance, so the two
buckets always sum to the type total. Pass `--flat` for the old by-type-only
listing. The `--json` output always carries both the flat totals (`assets`,
`liabilities`, …) and the split keys (`assets_current`, `liabilities_noncurrent`,
…).

### `report cashflow` (alias `cf`)

```
beans report cashflow [--period SPEC | --from/--to] [--json]
```

The statement of cash flows, direct method, classified into operating,
investing, and financing activities based on each account's cash-flow
category. The net change reconciles to beginning and ending cash.
Non-cash transactions (e.g. groceries charged to a credit card) correctly
appear on the income statement but not here until the card is paid.

### `report trend`

```
beans report trend [--periods N] [--grain month|quarter] [--end PERIOD]
                   [--include-partial] [--json] [--chart FILE] [--chart-kind KIND]
```

Income, expenses, net and per-account flows **across N periods** — the one
report here that is a series rather than a snapshot. Every other statement
covers a single period, and `report income --compare` reaches exactly one
period back, so a question about drift ("are groceries creeping up?") had
nowhere to go before this.

Defaults to the last 12 complete months. The text output is a per-period
summary plus a by-account table ranked by largest change; **`--json` carries
the full per-period figure for every account**, which is what you want for
plotting or further analysis.

```sh
beans report trend                            # last 12 complete months
beans report trend --periods 8 --grain quarter
beans report trend --end 2026-06 --periods 6  # a fixed, reproducible window
beans report trend --json | jq '.accounts[0]'
```

**The window ends at the last *complete* period.** This is the important
default. Four days into a month, that month has rent posted and no paycheck:
`report income --period this-month` will honestly report income of 0.00 and a
net loss, and putting that at the end of a twelve-month series reads as an
income collapse that reverses on the 15th. `trend` therefore stops at the last
period that fully elapsed and names the one it left out (`excluded_partial`).

`--include-partial` opts back in. The period is then marked `*` in the text
output, carries `"partial": true` in JSON, and is **left out of the averages** —
a part-elapsed period dragging a mean is the same error wearing a hat.

Averages are over complete periods only (`totals.complete_periods` says how
many). The savings rate is computed the same way `analyze` computes it, so the
two agree for the same window.

### Charts: `--chart FILE`

```
beans report trend    ... --chart FILE [--chart-kind income-expenses|net|savings-rate|accounts]
beans report income   ... --chart FILE      # with --compare: against the prior period
beans report cashflow ... --chart FILE
beans networth        ... --chart FILE [--chart-kind net-worth|assets-liabilities]
beans budget report   ... --chart FILE
beans chart render SPEC.json [-o FILE.svg]
```

`--chart` writes a chart of the report as an SVG file, for a markdown document
or a web page: `![Income and expenses](trend.svg)`. The report itself still
prints as before, text or `--json`, unchanged; the chart is an extra file.

| Report | Chart |
|---|---|
| `report trend` | Income and expenses as grouped bars (default); `net`: net income, losses marked; `savings-rate`: a line; `accounts`: the six largest changes as small multiples |
| `report income` | The largest expense lines, as horizontal bars; with `--compare`, against the prior period |
| `report cashflow` | A waterfall from beginning cash through operating, investing and financing to ending cash |
| `networth` | Month-end net worth as a line; `assets-liabilities`: both lines |
| `budget report` | Each expense budget's % used, with the 100% mark and any overspend in red |

The charts are built not to mislead: bars start at zero, there is only ever one
y-axis, a period still in progress is hatched (bars) or dashed (lines) and
footnoted, and a missing value is a gap, never a zero. Figures are printed the
way the reports print them. Every chart has a title and a text description of
every figure for screen readers, and carries its own dark-mode colours, so it
follows a viewer's light or dark theme. Output is deterministic: the same
ledger and window give a byte-identical file, which diffs cleanly from one
month to the next.

Give `--chart` a `.json` path instead of `.svg` to write the chart's **spec**:
the plain JSON that says what to draw. `beans chart render` turns a spec into
SVG, so a script that has its own figures draws them in the same style. A spec
names a `chart` (`bars`, `line`, `hbars`, `waterfall`, `bullet` or
`multiples`), a `title`, an optional `subtitle` and `decimals`, and the data
for that kind; the easiest way to learn the shape is to write one with
`--chart spec.json` and read it.

No dependency is added: the SVG is written by the standard library.

### `report trial` (alias `tb`)

```
beans report trial [--date DATE] [--json]
```

The trial balance — the accountant's sanity check that total debits equal
total credits across every account. Aliased as `tb`.

### Best practices

- Run `report trial` after any bulk operation (a large CSV import, a
  `restore`) as a fast integrity check before trusting the other
  statements.
- Use `--compare` on the income statement routinely, not just when
  something looks off — trend visibility is most useful before a problem
  is big enough to notice by eye. When one period back is not enough, that
  is what `report trend` is for.
- Prefer an explicit `--end` when you want a `report trend` window you can
  reproduce tomorrow; without it the window moves as periods complete.
- Get your cash/cashflow account flags right (see `account add --cash`)
  before relying on `report cashflow` — it's the statement most sensitive
  to misconfigured accounts.
- Use the short aliases (`is`, `bs`, `cf`, `tb`) once they're muscle
  memory; they're identical in behavior to the full names.

---

## `recur` — recurring transactions

Define a bill, paycheck, or subscription once; post it on demand or ahead
of time.

### `recur add`

```
beans recur add NAME --freq FREQ [--start DATE] [--end DATE]
                [--desc TEXT] [--payee TEXT] [--tag TAG ...]
                --post ACCOUNT [AMOUNT] [--post ...]
```

| Flag | Description |
|---|---|
| `NAME` | Unique rule name, e.g. `rent`. |
| `-F, --freq FREQ` (required) | One of `daily`, `weekly`, `biweekly`, `monthly`, `quarterly`, `yearly`. |
| `--start DATE` | First occurrence. Default: today. |
| `--end DATE` | Last possible occurrence (optional — open-ended if omitted). |
| `-m, --desc TEXT` | Description. Default: the rule name. |
| `--payee TEXT` | Payee. |
| `--tag TAG` | Repeatable; instances also automatically get the `recurring` tag. |
| `--post ACCOUNT [AMOUNT]` | Posting template, repeatable, same syntax as `tx add --post`. |

```sh
beans recur add rent --freq monthly --start 2026-07-01 \
    --post Expenses:Housing:Rent 1800 --post Assets:Checking
```

Monthly-style rules anchor to the start date's day-of-month and clamp to
short months (a rule started Jan 31 posts Feb 28, then Mar 31).

### `recur list`

```
beans recur list [--json]
```

Lists all rules and whether each is currently due.

### `recur show`

```
beans recur show NAME
```

Full detail on one rule.

### `recur run`

```
beans recur run [--to DATE] [--dry-run] [--json]
```

| Flag | Description |
|---|---|
| `--to DATE` | Post everything due through DATE. Default: today. |
| `--dry-run` | Preview without writing. |
| `--json` | Machine-readable output. |

Posts all due occurrences. **Idempotent** — safe to run as often as you
like; already-posted occurrences are never duplicated. Use `--to` with a
future date to post ahead for planning purposes.

### `recur pause` / `recur resume` / `recur remove`

```
beans recur pause NAME
beans recur resume NAME
beans recur remove NAME
```

`pause` suspends a rule (it stops appearing as due); `resume` reactivates
it; `remove` deletes the rule definition. Already-posted transactions
always remain in the ledger (tagged `recurring`), regardless of the rule's
current state.

### Best practices

- Always `recur run --dry-run` before the real run when you're not certain
  what's due, especially the first time you set up a new rule — it's free
  insurance against a wrong amount or account posting for real.
- Run `recur run` (no `--to`) as a habit at the start of every `beans`
  session — since it's idempotent, there's no cost to running it more
  often than strictly necessary, and it keeps your dashboard/reports
  current.
- Use `recur run --to <future-date>` combined with `forecast
  --use-recurring` to sanity-check a plan (e.g. "will I have enough cash
  through the end of the quarter") without permanently posting anything —
  do the projection first, then decide whether to actually run ahead.
- Prefer `pause`/`resume` over `remove` for a bill that's temporarily
  suspended (e.g. a subscription on hold) — `remove` is meant for a rule
  that's gone for good; both preserve history either way, but `pause`
  keeps the rule ready to resume with its original schedule intact.
- Set `--end` on any rule with a known final date (a loan payoff date, a
  lease end) so it naturally stops nagging you as due once it's over,
  instead of relying on remembering to `remove` it.

---

## `networth` — net worth trend

```
beans networth [--months N] [--json] [--chart FILE] [--chart-kind KIND]
```

| Flag | Description |
|---|---|
| `-n, --months N` | Months of history to show. Default: 12. |
| `--json` | Machine-readable output. |
| `--chart FILE` | Also write a chart: `net-worth` (default) or `assets-liabilities`. See [Charts](#charts---chart-file). |

Month-end net worth trend with deltas between months.

### Best practices

- Check `networth` monthly rather than daily — net worth is a lagging,
  low-frequency indicator; daily checking mostly just shows market noise if
  you hold investments.
- Widen `--months` when a single number looks off, to see whether it's a
  one-month blip or the start of a trend.

---

## `budget` — budgets and variance

### `budget set`

```
beans budget set ACCOUNT AMOUNT [--period {weekly,monthly,quarterly,yearly}]
```

Sets or updates a budget for an account (expense **or** income — income
targets work too, e.g. a minimum salary goal). `--period` defaults to
`monthly`; amounts are automatically normalized to whatever period a report
is run over (a `$600`/month grocery budget shows as `$1,800` for a quarter,
and is pro-rated for partial periods).

```sh
beans budget set Groceries 600
beans budget set Insurance 1200 --period yearly
```

### `budget list`

```
beans budget list [--json]
```

### `budget remove`

```
beans budget remove ACCOUNT
```

### `budget report`

```
beans budget report [--period SPEC | --from/--to] [--json]
```

Budget vs. actual for a period (default: this month), scaled to whatever
period you ask for.

### Best practices

- Set budgets at whatever cadence a bill or category naturally recurs at
  (`--period yearly` for annual insurance, `--period weekly` for a
  discretionary allowance) rather than forcing everything to monthly and
  doing the math yourself — normalization handles the conversion for any
  report period.
- Budget income targets, not just expenses, when you want `budget report`
  to flag a shortfall on the income side too (e.g. a minimum freelance
  revenue goal).
- Let `spend`'s inline budget feedback be your day-to-day signal; use
  `budget report --period <quarter/year>` periodically to see the
  cumulative picture, since normalization means a category that looks fine
  week to week can still drift over a quarter.

---

## `forecast` — projections

```
beans forecast [--months N] [--method {average,trend}] [--lookback N]
               [--use-budget] [--use-recurring]
               [--report {summary,is,bs,cf,all}] [--flat] [--level N]
               [--json]
```

| Flag | Description |
|---|---|
| `-n, --months N` | Months to project. Default: 6. |
| `--method {average,trend}` | Projection method. Default: `average`. |
| `--lookback N` | Months of history to learn from. Default: 6. |
| `--use-budget` | Use budgeted amounts for accounts that have a budget. |
| `--use-recurring` | Project scheduled recurring transactions at their exact amounts and dates. Takes priority over budgets and history for those accounts. |
| `--report WHICH` | `summary` (default), or a full financial statement: `income`/`is`, `balance`/`bs`, `cashflow`/`cf`, or `all`. |
| `--flat` | With `--report bs`, drop the current vs non-current split. |
| `--level N` | Roll income and expense accounts up to `N` segments of name, as `report income --level` does: the summary's projection drivers and the projected income statement (alone or in `--report all`). `1` leaves only the totals. Refused with `--report bs` or `cf`. |
| `--json` | Machine-readable output. |

The default `summary` projects income, expenses, net savings, cash
position, and net worth forward, with a breakdown of which accounts drive
the projection and whether each is driven by history, budget, or a
recurring schedule. **Source priority per account: recurring schedule >
budget > history.**

### Projected financial statements

```sh
beans forecast -n 1  --report bs     # the balance sheet one month out
beans forecast -n 12 --report is     # the next twelve months' income
beans forecast -n 6  --report all    # all three, off one projection
beans forecast -n 12 --report is --level 2   # next year's income, by category
```

`--report` prints a **projected** income statement, balance sheet or
statement of cash flows, in exactly the layout `beans report` uses for
the historical ones — because it is the same code. The heading says
`PROJECTED`, and a basis line under it records the horizon, the source
priority and any caveat; `--json` carries the same thing in a `forecast`
block with `"projected": true`, so a machine consumer can never mistake a
projection for an actual.

How the period is defined:

- The **balance sheet** is dated the last day of the month `N` months out
  (`-n 1` on any day in March gives 30 April).
- The **income statement** and **cash-flow statement** cover the window
  from tomorrow to that date. That window is wider than `N` whole months
  when the current month is part-elapsed — deliberately, because it is
  what makes the three statements tie: net income over the window is
  exactly the rise in the balance sheet's retained earnings, and net
  change in cash is exactly the change in the cash line.

To do this, the forecast projects **balanced transactions** rather than
totals, which is also how it knows where the money lands:

- **Funding is read off your books.** Every past transaction with an
  income or expense leg also records what paid for it, so the projection
  knows that groceries go on the card and salary lands in checking —
  nothing to configure.
- **Transfers are projected too.** A savings sweep, a brokerage
  contribution and a card payoff never touch an income statement, so the
  summary's older `Proj. Cash` arithmetic could not see them. They are
  projected as their own run-rate, which is why projected cash is a real
  cash figure and not just accumulated net income.
- **Loans amortize.** Where a liability has a loan attached, the
  projection keeps the payment at your run-rate but splits it by the
  amortization schedule, so interest falls and principal rises the way it
  actually will. Those accounts show a basis of `amortized`.
- **What it will not pretend to know.** Investments are carried at their
  last mark plus projected contributions — no market return — and foreign
  balances at the last known rate, with no FX revaluation. Both are said
  on the face of the statement when they apply.

A run-rate is a claim that something repeats, so two things are kept out
of it: anything touching an equity account (opening balances, a period
close), and a transfer seen in only one month of the lookback window — a
house deposit is not a monthly outgoing.

### Best practices

- Use `--method trend` instead of the `average` default when your spending
  or income has a clear directional trend (a raise that just took effect, a
  bill that's growing) — `average` will lag a real trend change for as long
  as `--lookback` months.
- Layer `--use-recurring` and `--use-budget` together for your most
  accurate forecast: recurring rules nail the accounts you've scheduled
  exactly, budgets cover the categories you've planned but not automated,
  and history fills in the rest.
- Increase `--lookback` for a noisy or seasonal category (e.g. utilities,
  which vary by season) so the average smooths across a full cycle rather
  than a few atypical months.
- Read `--report bs` next to `beans report bs` when you want to see what a
  plan does to the *shape* of your position — whether the debt actually
  comes down, whether the liquid buffer holds — rather than only to the
  bottom line.

---

## `analyze` — ratios and analysis

```
beans analyze [--period SPEC | --from/--to] [--json]
```

Financial ratios and expense breakdown for a household, computed the way
you'd compute them for a company: savings rate (margin), **working capital**
(current assets − current liabilities) with the **current ratio** (current
assets / current liabilities) and **quick ratio** (cash / current liabilities),
liquidity runway in months of expenses, debt-to-assets, debt-to-annual-income,
and top expense categories as a percent of income. The current/quick ratios use
the same current vs non-current split as the classified balance sheet, so they
sharpen as you tag long-term accounts and attach loans.

### Best practices

- Run `analyze --period ytd` (the default) as your regular financial
  check-in rather than trying to eyeball these ratios from the raw
  statements — they're already computed and comparable period to period.
- Compare `analyze` across `--period` values (e.g. this quarter vs. last
  quarter) to see whether your savings rate and runway are improving or
  eroding, not just their current absolute value.

---

## `economic` — economic balance sheet

The accounting balance sheet (`report balance`) shows what you own and owe
*today*. The **economic balance sheet** extends it with the present value of the
*future*: your **human capital** (the discounted value of the income you expect
to earn) as an asset, and your **future consumption** (the discounted value of
your lifetime spending) as a liability, alongside optional pensions, expected
inheritances, and planned bequests.

```
beans economic bs   [--file DOC] [assumptions] [--json]
beans economic npv  [--file DOC] [assumptions] [--json]
beans economic schedule [--file DOC] [assumptions] [--by year|month] [--json]
beans economic create-template [--output PATH] [--force]
```

`bs` renders the full statement; `npv` renders just the headline economic net
worth and the components behind it. Both compute the same thing. `schedule`
lists the [amounts behind it, year by year](#schedule--the-amounts-year-by-year).

By construction the result reconciles with the accounting balance sheet:

```
economic net worth = accounting net worth
                   + human capital + pensions/benefits
                   - future consumption - bequests/obligations
```

The financial-capital side always comes from your ledger (it is your actual
position). The forward-looking parts are **assumptions** — they are never posted
to your books. Supply them with flags for a quick estimate, or with a config
document (`--file`) for a detailed, versionable plan.

### Assumption flags (for `bs`, `npv` and `schedule`)

| Flag | Description |
|---|---|
| `--as-of DATE` | Value everything as of this date: the position and the run-rates. Default: the document's `as_of`, else today. |
| `-r, --rate PERCENT` | Annual discount rate. Default: `3` (or the `economic.discount_rate` config value). |
| `--work-years N` | Human-capital horizon — years of future income to value. Default: 25. |
| `--live-years N` | Consumption horizon — years of future spending to value. Default: 40. |
| `--work-until DATE` | End the human-capital horizon on a date, in place of `--work-years`. |
| `--live-until DATE` | End the consumption horizon on a date, in place of `--live-years`. |
| `--income-premium PERCENT` | Points added to the discount rate for income alone. Default: the document's, else 0. |
| `--growth PERCENT` | Annual growth of future income. Default: 0. May be negative. |
| `--inflation PERCENT` | Annual growth of future consumption. Default: 0. May be negative. |
| `--lookback N` | Months of history used to estimate the income/expense run-rate. Default: 12. |
| `--income AMOUNT` | Override the estimated monthly income run-rate. |
| `--expense AMOUNT` | Override the estimated monthly consumption run-rate. |
| `--exclude ACCOUNT` | Leave an income or expense account, and any under it, out of the run-rate. Repeatable. |
| `--include ACCOUNT` | Count an account the run-rate leaves out by default. Repeatable. |
| `--use-budget` | Fold budgets into the run-rate estimate (as in `forecast`). |
| `--use-recurring` | Fold scheduled recurring transactions into the run-rate estimate. |
| `--up-to need\|want\|wish` | Count only what matters at least this much: `need` is the needs alone, `want` the needs and the wants. Default: everything. See [priorities](#create-template--the-config-document). |
| `--file PATH` | Read assumptions and cashflow streams from a config document (below). |
| `--json` | Machine-readable output. |

Without a `--file`, human capital and future consumption are estimated from your
recent income and expense **run-rate** (the same engine `forecast` uses),
projected over the horizons and discounted. One discount rate applies to every
line unless a line has a premium of its own, and both statements print every rate
they used.

### What the estimate leaves out

Nothing may be counted twice. The balance sheet already holds your investments
and your debts at their full value, so the estimate leaves out what they pay and
what they cost:

| Left out | Recognised by |
|---|---|
| Investment income | An income account with the word `dividend`, `interest`, `gain` or `investment` (or its plural) in its name, and the ledger's `unrealized_account` |
| Interest on debt | An expense account with the word `interest` in its name, such as the `Expenses:Interest` that `beans loan pay` posts to |

Both statements list what was left out, under *Estimated from the ledger*, and
`bs` also lists each account counted. `--json` has the same lists in
`run_rate_accounts`. **Read them**: the match is on names, so dividends booked to
`Income:Other` are still counted as pay. Correct that with `--exclude` and
`--include`:

```
beans economic bs --exclude Income:Other --include Income:Interest
```

A parent stands for every account under it, and the longest name wins when two
apply. If your books hold no such debt, include its interest, because nothing
else counts it. An amount you give yourself, with `--income`, `--expense` or a
`scalar` or `stream` line, is used as it is.

Two things no account name can show. If pay is booked before tax, with the tax
as an expense, the estimate values both; use take-home pay for income and
exclude the tax. And a loan payment booked entirely as an expense, principal
included, counts the debt twice; use `beans loan pay`.

### `create-template` — the config document

```
beans economic create-template -o economic.md
```

Writes a self-documenting markdown file, pre-filled with your current
run-rates. Edit it, then feed it to `bs`/`npv` with `--file`. Keep several files
for scenarios (`base.md`, `optimistic.md`, …) — the document is the audit trail
of your assumptions, and it never touches your ledger.

The document has a `## Settings` table (discount rate, horizons, growth,
inflation, `as_of`, and optionally `exclude` and `include`, each a list of
accounts separated by commas; `work_until` and `live_until` are dates that can
stand in for `work_years` and `live_years`; `basis` and `expected_inflation` are
described under [`schedule`](#schedule--the-amounts-year-by-year)) and one section per line of the statement — **Human
capital**, **Future consumption**, **Pension / benefits**, **Expected
inheritance**, **Bequests / obligations**. Each section has a `Mode:` line:

| Mode | Meaning |
|---|---|
| `auto` | Estimate the line from your ledger run-rate (income and consumption only). |
| `scalar` | A flat/growing monthly amount over a horizon — one `Amount / Growth / Years` row. |
| `stream` | A piecewise-constant schedule — a table of `From-date / Amount / Growth` rows, where each value prevails until the next date. A `Date / Amount` table instead models one-off lump sums (an inheritance received, tuition paid). |
| `none` | Exclude the line. |

**A schedule for each person.** Add a `Person` column to a `stream` schedule and
each name has its own rows, with its own dates. The line is their sum. `bs`
prints each part, and `--json` has them in `by_person`:

```
| Person | From (date) | Amount (monthly) | Growth |
|---|---|---|---|
| Alex   | 2026-12-01  | 7500             | 1%     |
| Alex   | 2046-12-01  | 0                | 0%     |
| Sam    | 2026-12-01  | 5000             | 1%     |
| Sam    | 2048-06-01  | 0                | 0%     |
```

**Needs, wants and wishes.** Spending, bequests and obligations can each say how
much they matter: `need`, `want` or `wish`. Add a `Priority` column to a
`stream` table, monthly or one-off:

```
| Priority | From (date) | Amount (monthly) | Growth |
|---|---|---|---|
| need     | 2026-12-01  | 7000             | 0%     |
| need     | 2046-12-01  | 6000             | 0%     |
| want     | 2026-12-01  | 1500             | 0%     |
```

Each priority is a schedule of its own, and they run side by side: here the
household spends 8,500 a month at first. So every row of a table with the column
needs one. For a line on `auto` or `scalar`, or to mark a whole table, write
`Priority: need` under its `Mode:` instead.

One document then gives three totals. `bs` and `npv` print economic net worth for
the needs, for the needs and wants, and for everything, and `--json` has them in
`levels`, with each part in `by_priority`. `--up-to need` prints the whole
statement for the needs alone. A line without a priority is counted at every
level, and the statement names it. So are debts, which are owed either way.

**A rate for one line.** Write `Discount premium: 2.5%` under a line's `Mode:` to
discount that line at the document's rate plus 2.5 points. `--rate` then moves
every line and keeps the premium. A total below zero is refused. `--json` lists
the rate of each line in `line_rates_pct`.

**An end date or a number of years.** `live_years: 40` counts from `as_of`, so the
same document valued a year later runs a year longer. `live_until: 2066-09-30`
does not move. Giving both is an error. A final partial month is not counted.

**Precedence:** an explicit CLI flag overrides the document field, which
overrides the `auto` estimate. `--exclude` and `--include` add to the document's
lists, and win where both name the same account.

**A back-dated `as_of` sees only its own past.** Set `as_of`, or pass `--as-of`,
with an earlier date, such as a quarter end, to restate the economic balance sheet as it stood then.
Both the position and the `auto` run-rates are taken as of that date. The
lookback window ends with the last month *before* the `as_of` month, the same
way `forecast` treats the month it is run in. Nothing booked after `as_of`
affects the result, so a report produced months later matches one produced on
the day. Budgets and recurring rules are stored settings rather than history,
so `--use-budget` and `--use-recurring` apply them as they stand today.

### `schedule` — the amounts, year by year

```
beans economic schedule --file plan.md
beans economic schedule --file plan.md --by month --json
```

| Flag | Description |
|---|---|
| `--by year\|month` | A row for each year from the as-of date, or for each month. Default: `year`. |
| `--basis real\|nominal` | What the document's amounts are in: `real` is today's dollars. Default: the document's `basis` setting. |
| `--expected-inflation PERCENT` | How fast prices are expected to rise. Used only to put loan payments into today's dollars. Default: the document's `expected_inflation` setting. |

It takes every assumption flag above as well. It prints pay, benefits, spending,
obligations and debts for each year, with spending and obligations apart by
priority, and the present value of each column. Those present values are the
statement's own figures.

**What is not in it.** What you own today, so that a plan can add its own
investments without counting them twice.

**Which year.** A year is twelve months from the as-of date, not a calendar
year. Monthly payments are counted in whole months, as the statement counts them,
so a change in a schedule can show up to a month before its date. A one-off is in
the year its date falls in.

**The basis.** beans cannot tell whether a document is in today's dollars, so say
so with a `basis` setting. Without one the schedule says that it was not stated,
and `--json` has `"basis": null`. The setting changes no figure on the statement.

**Debts.** The statement counts a debt at the balance owed. A loan with terms
(`beans loan add`) appears here as the payments that clear that balance on its
remaining dates, discounted at the loan's own rate, which gives the balance
back. Those payments are fixed in dollars, so in today's dollars they shrink each
month, and a `real` plan with a loan needs `expected_inflation`. A debt without
terms has no dates: it is named under the table and is in no year.

**Checking it by hand.** Payments fall through the year, so use `--by month`. For
each of the `rows` in the JSON, divide each amount by
(1 + `discount_rate_pct` ÷ 1200)ⁿ, where n is the `number` of the period, or for a
one-off the row's `months`. The sum is the row's `present_value`, give or take the
rounding of each amount to a cent.

**In `--json`** every amount and rate is decimal text, never a float:

| Field | Holds |
|---|---|
| `as_of`, `basis`, `expected_inflation_pct`, `discount_rate_pct`, `up_to` | What the schedule assumes. `null` when not stated |
| `periods` | One entry for each year or month, up to and including `to`: `pay`, `benefits`, `inheritance`, `spending` and `obligations` (each by `need`, `want`, `wish` and `unmarked`), `debts` and `net` |
| `present_value` | The same columns, discounted |
| `rows` | One entry for each person, source of income, priority, one-off and loan, with its `line`, `name`, `priority`, `date`, `discount_rate_pct` and `present_value`. `amounts` and `present_values` run beside `periods` |
| `debts_without_dates` | Each debt in no period: `account`, `balance` and `why` |
| `financial_liabilities` | Every debt, as on the statement |

To keep Social Security apart from a company pension, give each a name in the
pension line's `Person` column. Each is then a row of its own.

### Best practices

- Start with `beans economic bs` (no file) for a one-line-of-thought estimate,
  then graduate to `create-template` when you want to model a real retirement
  date, a pension, or a future tuition bill.
- Use a `stream` with a retirement row of `0` to stop human capital at the age
  you plan to stop working — that is more honest than a flat annuity that runs
  income to the horizon.
- Use `--income-premium` for a volatile or commission-based income. Raising
  `--rate` instead discounts future spending harder too, which can make a risky
  income look *better*.
- Prefer `work_until` and `live_until` in a document you mean to keep: they stay
  put when you value it again next year.
- Keep separate config files for scenarios and diff them — the economic net
  worth delta between `base.md` and `retire-early.md` is exactly the cost of the
  decision in today's dollars.

---

## `import` — CSV import

```
beans import CSVFILE --account ACCOUNT [--category ACCOUNT]
             [--date-col NAME] [--desc-col NAME] [--amount-col NAME]
             [--category-col NAME] [--dry-run] [--no-dedupe] [--learn]
```

| Flag | Description |
|---|---|
| `CSVFILE` | Path to the CSV file. |
| `-a, --account ACCOUNT` (required) | Target account being imported into (e.g. the bank account you exported). |
| `--category ACCOUNT` | Fallback counter-account for rows with no category and no matching rule. |
| `--date-col NAME` | Date column name. Default: `date`. |
| `--desc-col NAME` | Description column name. Default: `description`. |
| `--amount-col NAME` | Signed amount column; positive = money in. Default: `amount`. |
| `--category-col NAME` | Category column name. Default: `category`. |
| `--dry-run` | Parse and report without writing anything. |
| `--no-dedupe` | Import rows even if a matching transaction (same date, account, amount) already exists. |
| `--learn` | For rows no column or rule resolves, fall back to how you categorized the same merchant before. Off by default — see below. |

The counter-account is resolved in order: **the row's category column**,
then a saved [import rule](#rule--auto-categorization-rules), then — only
with `--learn` — **the ledger's own history** for that merchant, and
finally `--category`.

History inference is opt-in here on purpose. `import` writes to the
ledger, and an inferred account nobody reviewed is exactly the mistake you
find a month later. The reviewable path is
[`categorize`](#categorize--suggest-accounts-for-a-bank-export), which
applies the same classifier and hands you a file to check first; reach for
`--learn` only when you want the one-step version and accept that.

Deduplication is count-aware: re-importing the same file is a no-op, but
two genuinely distinct rows sharing a date and amount (e.g. two identical
coffee purchases in one day) both import rather than collapsing into one.

### Best practices

- Always `--dry-run` a CSV the first time you see its shape from a given
  bank, to check column mapping before writing anything.
- Set up [`rule add`](#rule--auto-categorization-rules) entries for
  recurring merchants before your first real import of a statement — rules
  apply automatically on every future import, so the upfront cost pays off
  immediately at the next statement.
- Once the ledger has a few months of history, run
  [`categorize`](#categorize--suggest-accounts-for-a-bank-export) over the
  export first and import the file it produces. It fills in what your
  register already knows, so the list of rules you maintain by hand stops
  growing.
- Leave deduplication on (the default) for routine re-imports of
  overlapping statement periods; only reach for `--no-dedupe` when you
  specifically know you're re-importing something you intentionally voided
  or need duplicated.
- Remap columns (`--date-col`, `--amount-col`, etc.) rather than
  hand-editing your bank's export to match `beans`'s defaults — it's less
  error-prone and repeatable for every future export from that bank.

---

## `categorize` — suggest accounts for a bank export

```
beans categorize CSVFILE --account ACCOUNT [-o PATH] [--since DATE]
                 [--invert] [--force] [--date-col NAME] [--desc-col NAME]
                 [--amount-col NAME] [--category-col NAME] [--json]
```

| Flag | Description |
|---|---|
| `CSVFILE` | The bank export to categorize. |
| `-a, --account ACCOUNT` (required) | Target account the export belongs to. |
| `-o, --output PATH` | Write the suggestions as an editable CSV ready for `import`. Default: preview only, write nothing. |
| `--since DATE` | Only learn from transactions on or after DATE — useful after reorganizing your chart of accounts. |
| `--invert` | Flip the sign of every amount, for card exports that report a purchase as positive. |
| `--force` | Overwrite an existing `-o` file. |
| `--date-col`, `--desc-col`, `--amount-col`, `--category-col` | Remap the export's column names (same flags as `import`). |
| `--json` | Machine-readable output. |

A bank export carries a date, a description and an amount — never a beans
account name. `categorize` supplies that name for every row and says how
sure it is, **writing nothing to the ledger**. The only thing it can write
is the optional `-o` file, which is a draft for you to edit.

```sh
beans categorize bank.csv --account Checking            # preview
beans categorize bank.csv --account Checking -o prep.csv
$EDITOR prep.csv                                        # fill the blanks
beans import prep.csv --account Checking
```

### Where the answer comes from

Three sources, in order of how much they know:

| Source | Confidence | Meaning |
|---|---|---|
| **column** | 1.00 | The row already had a category. A decision already made, never second-guessed. |
| **rule** | 1.00 | A saved [import rule](#rule--auto-categorization-rules) matched. Standing intent, so it beats inference. |
| **history** | computed | How you categorized this same merchant before, read out of the register. |
| *(none)* | 0.00 | Nothing resolved it — this row needs you. |

History is what makes rules optional rather than mandatory: a rule is a
hand-maintained cache of a decision your books already record. It only
works once there *is* history, though, so rules still carry a new ledger
and still express intent history cannot know yet.

Merchants are matched with digits removed — `BLUE RIDGE DENTAL ASSOC 41`
and `BLUE RIDGE DENTAL ASSOC` are one merchant — because store and
reference numbers would otherwise fragment one shop across dozens of
buckets. Only clean two-posting transactions are learned from; a split
across three or more accounts has no single answer, so it is left out
rather than guessed at.

### Reading confidence — and the `basis` column

Confidence rises with the weight of the evidence and falls when the
evidence disagrees. **Read the `basis` column, not just the score**, because
one number hides an important distinction:

```
AMAZON MKTPLACE 442   Expenses:Shopping  0.64  20 prior: 14 Shopping / 6 Cloud
UNITED AIRLINES 900   Expenses:Travel    0.60  3 prior
```

Those score alike for opposite reasons. The first has plenty of evidence
that *disagrees* — a merchant that genuinely goes two ways, which no
amount of extra history will settle. The second has barely any evidence
yet, and will firm up on its own. Same number, different action; the basis
is what tells them apart, which is why both are always emitted.

The report lists rows **least certain first**, so it is meant to be read
from the top and abandoned once the rows stop being interesting.

> **Confidence is a ranking heuristic, not a calibrated probability.** It
> sorts your attention. There is deliberately no auto-accept threshold:
> the point of producing a file is that a person reads it before the
> ledger does.

### The output file

```
date,description,amount,category,confidence,basis
2026-07-01,WHOLE FOODS MARKET #781,-86.40,Expenses:Food:Groceries,0.91,20 prior
2026-07-05,TOTALLY NEW MERCHANT LLC,-31.00,,0.00,no match
```

`import` ignores columns it doesn't recognize, so `confidence` and `basis`
ride along for you to read and need no stripping before use. Amounts are
written in import convention (positive = money into the account), already
un-inverted if you read the export with `--invert`.

The file is **re-runnable**: running `categorize` over its own output keeps
every category already filled in and only fills the blanks. Because it is
meant to be edited between being written and being imported, an existing
one is not overwritten without `--force`.

The same classifier fills in
[`reconcile --unmatched-out`](#clear--reconcile--bank-reconciliation), so a
row prepared by either route gets the same answer and the same stated
confidence.

### Best practices

- Preview first (no `-o`), then write the file once you're happy with the
  column mapping and the sign convention.
- Work the list from the top. Everything at 1.00 was decided by you or by
  a rule; the rows that need judgement are the ones sorted to the front.
- When a merchant keeps coming back with low confidence *because its
  evidence disagrees*, that's a merchant that genuinely goes two ways —
  no rule will fix it, and it needs deciding every time. When it's low
  because the evidence is thin, just categorize it again and it settles
  itself.
- Add a rule only for what history can't know: a brand-new merchant whose
  account you already know, or a deliberate change of mind going forward.
- Use `--since` after reorganizing your chart of accounts, so the
  classifier doesn't keep proposing accounts you've retired.

---

## `rule` — auto-categorization rules

### `rule add`

```
beans rule add PATTERN ACCOUNT
```

Routes future CSV-imported rows whose description contains `PATTERN`
(case-insensitive substring match) to `ACCOUNT`.

```sh
beans rule add "WHOLE FOODS" Groceries
beans rule add "SHELL" Transportation
```

When several rules match one description, **the longest pattern wins** —
the most specific rule, regardless of the order you added them. So
`"AMAZON WEB SERVICES" -> Cloud` correctly beats a broader
`"AMAZON" -> Shopping` even though the broad one was added first.

### `rule list`

```
beans rule list [--json]
```

### `rule remove`

```
beans rule remove PATTERN
```

### Best practices

- Add a rule the first time you see an uncategorized merchant in an
  import, rather than fixing the same merchant by hand on every future
  statement.
- Keep patterns as specific as you need to avoid false matches (e.g.
  `"SHELL OIL"` instead of `"SHELL"` if you also shop at a store with
  "shell" in its name), but no more specific than that — over-specific
  patterns break the moment a merchant's statement descriptor changes
  slightly.
- Reserve rules for what history can't infer: a brand-new merchant whose
  account you already know, and deliberate changes of mind ("from now on,
  Amazon is Shopping"). Rules are prescriptive and always beat inference;
  for merchants you've already categorized a few times,
  [`categorize`](#categorize--suggest-accounts-for-a-bank-export) reads the
  answer out of the register and no rule is needed.

---

## `config` — ledger configuration

```
beans config get KEY
beans config set KEY VALUE
beans config list
```

Gets, sets, or lists ledger-level configuration stored in the ledger file
itself (not global — it travels with the ledger). Known keys include
`currency`, `decimals`, `default_account` (used by `spend`/`earn`/`invest
buy`/`invest sell` when `--from`/`--to`/`--account` aren't given),
`unrealized_account` (where `invest mark` books mark-to-market; see
[`invest mark`](#invest-mark)), and `created`.

### Best practices

- Set `default_account` right after `init` if your primary cash account
  isn't named `Checking` — it's the single setting that most reduces
  typing on everyday `spend`/`earn` calls.
- Use `config list` when picking up a ledger you didn't set up yourself
  (e.g. after a `restore`) to quickly see its currency and default account
  before entering transactions.

---

## `status` — dashboard

```
beans status [--json]
```

The default command — running bare `beans` is equivalent to `beans
status`. One-screen dashboard: cash position, net worth, month-to-date vs.
budget, due recurring rules, and goal progress.

### Best practices

- Make `beans` (bare) your daily-driver entry point — it's designed to be
  the first thing you run in a session, surfacing what's due or off-track
  before you go looking for it in individual reports.

---

## `undo` — undo the last transaction

```
beans undo
```

Voids the most recent transaction in the ledger — typo insurance for the
entry you just made. Equivalent to `tx void` on the latest transaction id,
but you don't need to know or look up the id.

### Best practices

- Use `undo` immediately after a `spend`/`earn`/`transfer`/`tx add` you
  realize was wrong, before entering anything else — it only ever targets
  the single most recent transaction, so acting immediately is what makes
  it useful.
- For anything other than the very last entry, use `tx show ID` +
  `tx void ID` instead — `undo` won't reach further back.

---

## `search` — full-text search

```
beans search QUERY [--limit N] [--json]
```

| Flag | Description |
|---|---|
| `QUERY` | Text to search for. |
| `-n, --limit N` | Show only the last N matches. |
| `--json` | Machine-readable output. |

Full-text search over transaction descriptions, payees, and tags.

```sh
beans search "whole foods"
```

### Best practices

- Reach for `search` instead of scrolling `tx list` output when you
  remember roughly what a transaction was about but not when it happened.
- Search by payee or a tag (e.g. `beans search reimbursable`) to
  reconstruct an ad hoc group of transactions that spans account and
  category boundaries.

---

## `clear` / `reconcile` — bank reconciliation

### `clear`

```
beans clear ACCOUNT [ID ...] [--through DATE] [--undo]
```

| Argument/Flag | Description |
|---|---|
| `ACCOUNT` | Account to clear postings in. |
| `ID ...` | Specific transaction ids to mark cleared. |
| `--through DATE` | Clear everything dated on or before DATE (sweep a whole statement at once). |
| `--undo` | Un-clear instead of clear. |

Marks postings as cleared against a bank statement. Cleared entries show a
`*` in `register`.

```sh
beans clear Checking 12 14 15
beans clear Checking --through 2026-05-31
```

### `reconcile`

```
beans reconcile ACCOUNT [--balance BALANCE] [--date DATE] [--json]
                        [--statement CSV] [--window DAYS] [--invert]
                        [--unmatched-out PATH] [--force]
                        [--date-col C] [--desc-col C] [--amount-col C]
```

| Flag | Description |
|---|---|
| `-b, --balance BALANCE` | The statement's ending balance. Required unless `--statement` is given. |
| `-d, --date DATE` | Statement date. Default: today, or the statement's last row with `--statement`. |
| `-s, --statement CSV` | Statement export to reconcile line by line. |
| `--window DAYS` | Days either side of a ledger entry in which a same-amount statement line still counts as the same transaction. Default: 5. |
| `--invert` | Flip the sign of every statement amount, for card exports that report a purchase as positive. |
| `--unmatched-out PATH` | Write the in-bank-not-in-ledger rows to an editable CSV ready for `beans import`. |
| `--force` | Overwrite an existing `--unmatched-out` file. |
| `--date-col`, `--desc-col`, `--amount-col` | Remap the statement's column names (same flags as `import`). |
| `--json` | Machine-readable output. |

`reconcile` answers the same question at two levels of detail.

**Balance level** — pass `--balance` alone and it compares the account's
cleared balance against the statement's ending balance. A nonzero
difference with no uncleared postings points straight at a missing or
duplicated transaction.

```sh
beans reconcile Checking --balance 4512.33
```

**Line level** — pass `--statement` and it reads the statement export
itself and pairs each row off against the register, so you find out
*which* line is wrong rather than only that something is. Add `--balance`
as well to get the tie-out and the line detail from one run.

```sh
beans reconcile Checking --statement may.csv --balance 4512.33
```

Both are **read-only**: `reconcile` never posts a transaction and never
marks anything cleared. The only thing it can write is the optional
`--unmatched-out` file, and that is a draft for you to edit.

#### How rows are matched

The matcher is strict about money and forgiving about dates. **Amounts
must be equal** for a row and a posting to pair up — in double-entry an
amount difference is a finding, not a match, so it is never absorbed by
fuzzy matching. The give is on the two axes where drift is legitimate:
the posting date (banks settle a day or several after you record an
entry) and the description (`WHOLE FOODS MARKET #412` and `Whole Foods`
are the same merchant).

Matching runs in ordered passes, and each pass claims its pairs before
the next starts, so the same file always produces the same report:

1. equal amount **and** equal date → matched
2. equal amount, date within `--window` → matched, reported as date drift
3. similar description, date within `--window`, **different** amount →
   amount mismatch
4. anything left over → bank-only or ledger-only

#### The discrepancy classes

| Class | What it means |
|---|---|
| **Matched** | Row and posting agree. Split into exact-date and date-drifted, both of which are matches. |
| **Amount mismatch** | Same payee and date, different amount — usually a typo in the ledger. |
| **In bank, not in ledger** | On the statement but never recorded. Feed these to `import` (see below). |
| **In ledger, not in bank** | An outstanding check or a deposit in transit — or a duplicate or typo. `beans` can't tell which; seeing them separately is what lets you. |
| **Cleared, absent from statement** | Already ticked off against a statement that doesn't contain it. Always worth a look. |

Splits and combines (one ledger entry against two statement lines, or the
reverse) are deliberately *not* guessed at — they land in the two
unmatched classes, and the report points it out when their totals agree.

#### Recurring entries and `--window`

If you book recurring transactions to a fixed day — the 1st of the month
is the common choice — the bank will settle most of them a few days
either side, including across a month boundary. That is what the date
window is for: a rent entry dated the 1st matches a statement line on the
4th, and a June entry dated the 1st matches a 29 May statement line, both
as **matches** rather than discrepancies. The default of 5 days covers
both the usual settlement lag and the month boundary. Where several
entries share an amount, the nearest date wins.

Widen it with `--window 7` if your bank is slow; set `--window 0` to
require exact dates.

#### The hand-off to `import`

`--unmatched-out` writes the bank-only rows as a CSV in exactly the shape
`import` reads — `date,description,amount,category` — with the category
pre-filled from your saved rules wherever one matches and left blank
where none does. Those blanks are the edit the file is asking for.

```sh
beans reconcile Checking --statement may.csv --unmatched-out new.csv
$EDITOR new.csv                      # fill in the blank categories
beans import new.csv --account Checking
beans reconcile Checking --statement may.csv --balance 4512.33
```

Amounts are written in import convention (positive = money into the
account), already un-inverted if you read the statement with `--invert`,
so the file imports as-is with no extra flags. Because the file is meant
to be edited between being written and being imported, `reconcile`
refuses to overwrite an existing one unless you pass `--force`.

#### Credit cards

Most card exports report a purchase as a **positive** number, the
opposite of the convention `beans` reads. Pass `--invert` and everything
— matching, the report, and the generated import file — lines up:

```sh
beans reconcile "Credit Card" --statement card.csv --invert \
    --unmatched-out new.csv
```

> **Foreign-currency accounts.** Statement matching is base-currency only
> for now; `reconcile --statement` on a foreign-denominated account
> refuses rather than comparing a foreign statement against base-currency
> postings.

### Best practices

- Reconcile every account against every statement, every period — small,
  regular reconciliation catches errors while they're still easy to find;
  a large backlog makes tracing a discrepancy much harder.
- Use `clear --through DATE` to sweep an entire statement period at once
  when the statement matches cleanly, and fall back to clearing individual
  ids only for the entries that need special attention.
- When `reconcile` shows a nonzero difference, check for **uncleared**
  postings first (a transaction you haven't cleared yet) before assuming
  something is missing from the ledger entirely — the difference usually
  points at one specific transaction, not a systemic problem.
- When the difference doesn't resolve by eye, hand `reconcile` the
  statement export with `--statement`. The balance-level report tells you
  *that* something is wrong; the line-level one tells you *which* line.
- Run the line-level pass **before** clearing anything. It is read-only,
  so it costs nothing, and it is much easier to read against an
  uncleared register than to unpick a bad `clear --through` sweep
  afterwards.
- Run `period close` right after a clean reconciliation (see below) so the
  reconciled period can't accidentally be altered later.

---

## `period` — closing the books

### `period close`

```
beans period close DATE
```

Locks all transactions on or before `DATE` — they can no longer be added,
voided, or modified. Use this the way an accountant locks a closed month or
quarter.

### `period status`

```
beans period status
```

Shows the current period-close state (the date through which the books are
locked, if any).

### `period reopen`

```
beans period reopen
```

Removes the period lock entirely.

### Best practices

- Close a period only after you've reconciled every account through that
  date — closing is meant to lock in *verified* history, not just old
  history.
- Treat `period reopen` as an exceptional action, not a routine one — if
  you find yourself reopening often, you're closing too early or too
  aggressively.
- Check `period status` before bulk operations like `restore` or a large
  backdated `import`, since a closed period will reject any transaction
  dated on or before the lock.

---

## `goal` — savings and payoff goals

### `goal add`

```
beans goal add NAME --account ACCOUNT [--target AMOUNT] --by DATE
```

| Flag | Description |
|---|---|
| `NAME` | Goal name. |
| `-a, --account ACCOUNT` (required) | Asset account to grow toward a target, or liability account to pay down. |
| `--target AMOUNT` | Target balance. Omit for a liability payoff goal (implied target of 0). |
| `--by DATE` (required) | Target date. |

```sh
beans goal add house --account Savings --target 20000 --by 2028-01-01
beans goal add car-free --account Liabilities:Loans --by 2027-06-01  # payoff
```

### `goal list`

```
beans goal list [--json]
```

Shows progress bars and the required monthly contribution to stay on
track.

### `goal remove`

```
beans goal remove NAME
```

### Best practices

- Omit `--target` for any liability account goal — it's a payoff goal by
  design (target balance zero), and setting an explicit target there would
  be redundant.
- Revisit `goal list`'s required-monthly figure whenever your `--by` date
  approaches or your balance moves unexpectedly — the required contribution
  recalculates from wherever you currently stand, so it's the fastest way
  to see whether you need to accelerate.
- Point goals at the actual account the money accumulates in (not a
  category), since goals track account balances, not spending categories.

---

## `invest` / `price` — investments

Investments are held as FIFO lots with a price history; every trade stays
balanced double-entry.

### `invest buy`

```
beans invest buy SYMBOL QUANTITY --price PRICE --account ACCOUNT
                 [--from ACCOUNT] [--date DATE]
```

| Flag | Description |
|---|---|
| `SYMBOL` | Ticker/security symbol. |
| `QUANTITY` | Shares/units purchased. |
| `-p, --price PRICE` (required) | Price paid per share/unit. |
| `-a, --account ACCOUNT` (required) | Investment (asset) account holding the lot. |
| `--from ACCOUNT` | Paying cash account. Default: `config default_account`, or `Checking`. |
| `-d, --date DATE` | Trade date. Default: today. |

```sh
beans invest buy VTI 10 --price 280 --account Brokerage
```

### `invest sell`

```
beans invest sell SYMBOL QUANTITY --price PRICE --account ACCOUNT
                  [--to ACCOUNT] [--date DATE]
```

| Flag | Description |
|---|---|
| `-p, --price PRICE` (required) | Sale price per share/unit. |
| `-a, --account ACCOUNT` (required) | Investment account the lots are sold from. |
| `--to ACCOUNT` | Receiving cash account. Default: `config default_account`, or `Checking`. |
| `-d, --date DATE` | Trade date. Default: today. |

Sells FIFO (oldest lots first) and books the realized gain or loss.

```sh
beans invest sell VTI 5 --price 300 --account Brokerage
```

### `invest list`

```
beans invest list [--json]
```

Holdings with quantity, cost basis, market value, and unrealized
gain/loss.

### `invest mark`

```
beans invest mark [--date DATE] [--dry-run] [--json]
```

Posts a mark-to-market adjustment so each investment account's book value
equals its market value, assuming the account is driven by `invest`
commands. This is what keeps the balance sheet reading like a real
brokerage statement while Assets = Liabilities + Equity still holds.

The other side of each adjustment is the ledger's `unrealized_account`:

| Setting | Effect |
|:---|:---|
| `Equity:Unrealized Gains` (set by `beans init` since 1.4) | Market moves change net worth but not income, so income, net income and savings rate stay about money earned and spent. The household convention, and the one personal financial statements follow. |
| `Income:Unrealized Gains` (a ledger without the setting) | Market moves are reported as income. Every ledger behaved this way before 1.4. |

Switch with `beans config set unrealized_account "Equity:Unrealized
Gains"`. Only an `Income:` or `Equity:` account is accepted. The setting
moves future marks only: to move past ones too, re-post them against the
new account (reopening any closed period they fall in), or the income
statements before the switch still carry them.

### `price set`

```
beans price set SYMBOL PRICE [--date DATE]
```

Records a price observation for a symbol. Default date: today.

### `price list`

```
beans price list [SYMBOL] [--json]
```

Lists recorded prices, optionally filtered to one symbol.

### Best practices

- Record a `price set` for every symbol you hold at least as often as you
  want your balance sheet's market values to be current — `invest mark`
  only marks-to-market using the latest price you've recorded, it doesn't
  fetch prices itself.
- Run `invest mark --dry-run` before the real run the first time you use
  it on a new ledger, to confirm which accounts and amounts it's about to
  touch.
- Let FIFO lot selling do its job for tax-lot accuracy — don't try to
  specify which lot to sell; if you need specific-lot selling for tax
  purposes, track that externally and only use `beans` for the aggregate
  investment picture.
- Keep `invest buy`/`sell` as the only way money moves into or out of an
  investment account you're tracking this way — mixing in plain
  `tx add`/`transfer` postings against the same account will make `invest
  mark`'s book-vs-market assumption incorrect.

---

## `loan` — amortizing loans

Attach amortization terms to a liability account. `beans` derives the payment
schedule and, for the classified balance sheet, splits the account's balance
into a current portion (principal due within a year) and a non-current
remainder.

### `loan add`

```
beans loan add --account ACCOUNT --principal AMOUNT --rate PERCENT
               (--term N | --payment AMOUNT) [--start DATE]
```

| Flag | Description |
|---|---|
| `-a, --account ACCOUNT` (required) | Liability account the loan is drawn against (fuzzy match). |
| `-p, --principal AMOUNT` (required) | Original loan amount. |
| `-r, --rate PERCENT` (required) | Nominal annual interest rate as a percent, e.g. `6.25`. |
| `-n, --term N` | Number of monthly payments. Omit to derive it from `--payment`. |
| `--payment AMOUNT` | Monthly payment. Omit to derive it from `--term`. |
| `-s, --start DATE` | Date of the first payment. Default: today. |

Give either `--term` or `--payment`; `beans` solves for the other (a payment
that doesn't cover the first month's interest is rejected, since it would never
amortize). Attaching a loan whose term runs beyond a year marks the account
non-current and says so; a loan due within a year is short-term and leaves the
account's classification untouched. One loan per account.

### `loan list`

```
beans loan list [--json]
```

Every loan with its rate, payment, current balance, current portion,
non-current portion, and payments remaining.

### `loan show`

```
beans loan show ACCOUNT [--json]
```

The full amortization schedule — per payment: date, payment, interest,
principal, and remaining balance — plus total interest over the life of the loan.

### `loan pay`

```
beans loan pay ACCOUNT [--amount AMOUNT] [--from ACCOUNT] [--date DATE]
```

Posts one payment as a balanced transaction: interest (computed on the actual
outstanding balance) to `Expenses:Interest`, the remaining principal against the
liability, and the total out of a cash account (`--from`, else your default cash
account). `--amount` overrides the scheduled payment (e.g. an extra-principal
month). The final payment trues up to the exact remaining balance.

### Best practices

- Attach a loan instead of hand-tagging a mortgage or auto loan `--noncurrent`:
  the schedule splits the *current portion of long-term debt* precisely, which a
  single tag can't.
- The balance sheet always splits the real ledger balance, so use `loan pay`
  (or ordinary postings) to keep that balance accurate; a variable rate or extra
  principal only makes the current/non-current *split point* approximate, never
  the totals or the books.

---

## `currency` — multi-currency and FX

`beans` keeps its books in one base (functional) currency; foreign-currency
asset/liability accounts carry both a base amount and a foreign amount on
each posting.

### `currency set`

```
beans currency set CODE RATE [--date DATE]
```

| Argument/Flag | Description |
|---|---|
| `CODE` | ISO currency code, e.g. `EUR`. |
| `RATE` | Base-currency units per one unit of the foreign currency. |
| `-d, --date DATE` | Rate date. Default: today. |

```sh
beans currency set EUR 1.0832   # base units per 1 EUR
```

### `currency list`

```
beans currency list [--json]
```

Foreign-currency accounts with their balances and unrealized FX gain/loss.

### `currency rates`

```
beans currency rates [CODE] [--json]
```

Recorded exchange-rate history, optionally filtered to one currency.

### `currency revalue`

```
beans currency revalue [--date DATE] [--dry-run] [--json]
```

Posts FX adjustments (against `Income:FX Gains`) so each foreign account's
base value matches the current rate — the FX twin of `invest mark`.

The foreign amount on a posting comes from the latest rate on or before
the transaction date unless given explicitly (`--foreign` on
`spend`/`earn`/`transfer`, or a third value on `tx add --post ACCOUNT
AMOUNT FOREIGN`).

### Best practices

- Record `currency set` rates at least as often as you make transactions
  in that currency — a stale rate means `beans` derives foreign amounts
  from an out-of-date rate for anything you don't specify explicitly with
  `--foreign`.
- Prefer explicit `--foreign` amounts from real receipts/statements over
  letting the rate derive them, the same way you would for `invest buy`/`sell`
  prices — it keeps your books exact rather than approximate.
- Run `currency revalue --dry-run` before the real run for the same reason
  as `invest mark --dry-run` — confirm the accounts and amounts before
  posting.
- Use `account add --currency CODE` only for assets/liabilities actually
  denominated in that currency (a foreign bank account, a foreign loan) —
  income/expense accounts always stay in the ledger's base currency.

---

## `export` / `backup` / `restore`

### `export`

```
beans export {json|csv} [--output FILE]
```

| Argument/Flag | Description |
|---|---|
| `FORMAT` | `json` (everything: accounts, transactions, budgets, rules, goals, lots, rates) or `csv` (one row per posting, for spreadsheets). |
| `-o, --output FILE` | Write to a file instead of stdout. |

Both formats include voided transactions (the CSV carries a `void` column
alongside `cleared`), so archived data matches the ledger rather than
silently dropping voids.

```sh
beans export json -o ledger.json
beans export csv
```

### `backup`

```
beans backup [DEST]
```

| Argument | Description |
|---|---|
| `DEST` | File or directory to write to. Default: alongside the ledger file, timestamped. |

Creates a consistent point-in-time SQLite copy using SQLite's online
backup API — consistent even if taken mid-write.

```sh
beans backup
beans backup ~/backups/
```

Restore a binary snapshot by just pointing `beans` at it directly:
`beans -f backup.db`.

### `restore`

```
beans restore FILE
```

Rebuilds a ledger from a `beans export json` file by replaying every
record through the normal write path — so every transaction is
re-validated to balance. **Restores into an empty ledger only** — it will
not overwrite an already-initialized ledger, which makes it safe for
moving a ledger between machines or restoring from a text backup.

```sh
beans -f new.db restore ledger.json
```

### Best practices

- Use `backup` for routine, frequent snapshots (before large imports, on a
  schedule) — it's cheap, consistent even mid-write, and restoring is just
  pointing `-f` at the file.
- Use `export json` for portable, human-inspectable archival and for
  moving a ledger between machines or `beans` versions — it's the only
  format that round-trips through `restore`'s full validation.
- Use `export csv` specifically for spreadsheet analysis, not as a backup
  format — it's a flattened, posting-per-row view, not something `beans`
  can restore from.
- Never point `restore` at an existing ledger expecting it to merge or
  overwrite — it only works into an empty ledger; create a fresh file with
  `-f` first if you need to test a restore.

---

## `archive` — rolling the ledger forward

```
beans archive --through DATE [--out FILE] [--drop-detail] [--dry-run]
              [--force] [--json]
```

| Flag | Description |
|---|---|
| `--through DATE` | Archive everything dated on or before `DATE`. Required, and must be in the past. |
| `-o, --out FILE` | Destination ledger. Default: alongside the source, named for the cutover (`ledger-from-2025-12-31.db`). |
| `--drop-detail` | Keep only balances, discarding the monthly flows too. Prefer the default — see below. |
| `--dry-run` | Report what would be archived and write nothing. |
| `--force` | Overwrite the destination if it exists. |
| `--json` | Machine-readable output. |

A register grows for as long as you keep books. Twenty-five years of daily
household activity is around 28,000 transactions, and while `beans` reads
that perfectly happily, at some point you want a fresh, smaller file to
work in — a new "volume", the way a company opens new books each year.

`archive` writes that file. Every transaction on or before the cutover is
replaced by **one summary transaction per month**, whose postings are that
month's per-account totals. The source ledger is never modified.

```sh
beans archive --through 2025-12-31 --dry-run     # look first
beans archive --through 2025-12-31 -o ~/.beans/ledger-2026.db
```

### What is preserved, and why

Everything that reports by period. `balances`, `flows`, `monthly_flows`
and `monthly_type_totals` are all sums, and a sum of monthly sums is the
monthly sum — so the balance sheet, income statement, statement of cash
flows, `report trend`, `networth`, `forecast`'s income and expense
projections and every ratio in `analyze` return **identical figures**
before and after, including retained earnings. The one exception is what
`beans forecast` derives from the *funding mix* — its projected cash
column and its projected statements — because a summary bundles a whole
month into one entry. The mix is therefore read only from months that
still hold line-item detail, and the forecast says so when that shortens
its window. On a 25-year ledger that costs about 93% of the file:
28,564 transactions become 300, and 4.6 MB becomes 0.34 MB.

Every side table comes along untouched: your chart of accounts, budgets,
recurring rules, import rules, goals, loans, investment lots, prices and
exchange rates. Only the register is compacted.

The archive verifies itself before it hands you the file: every balance
as of the cutover and every archived month's per-account flow must match
the source exactly, or nothing is written.

### What is lost

Line-item detail for archived months — payees, descriptions, individual
amounts, cleared flags and void history — and with it `search`, `tx show`,
`register` and `reconcile` for those months. Two consequences worth
planning around:

- **Mid-month questions become approximate.** A month's activity now sits
  on a single date, so a window that starts or ends mid-month no longer
  ties to the cent. Every default in `beans` is period-aligned, so this
  does not bite in ordinary use. (The grain is deliberately not
  configurable: weekly buckets straddle month ends and would break
  `trend`, `networth` and `forecast`, which is worse than the edge it
  fixes.)
- **`beans categorize` forgets archived merchants.** The classifier learns
  from two-legged transactions, and a summary has many legs. `--dry-run`
  lists the merchants whose only evidence is about to be archived — the
  annual ones especially, since an archive every January is exactly out of
  phase with a bill paid every January. Write those down with `rule add`
  *before* archiving; import rules survive intact.

The archive also closes the books through the cutover, since the detail
that would justify editing those months no longer exists in that file.
`period reopen` lifts it if you must.

### `--drop-detail`

Keeps balances only, as a single opening entry, discarding the monthly
flows. Assets, liabilities and net worth are unchanged and total equity is
unchanged, but cumulative net income is closed into contributed capital:
`Retained Earnings` becomes zero and `Opening Balances` absorbs it.

This is the version most people picture when they imagine "a new file with
just the balances", and it is not the default because of what it costs:
with no flows behind the cutover there is no savings rate, no liquidity
runway, no trend and no forecast for the archived span. `beans` records
`history_begins` so those reports say "history begins 2025-12-31" instead
of printing zeros — but the answers are genuinely gone. Use it only when
you want the balances and nothing else.

### Best practices

- **Keep the source ledger.** It is the full-detail archive of record, and
  `archive` is only safe because it never touches it. Put it somewhere you
  keep things — most jurisdictions want line-level records for three to
  seven years.
- Run `--dry-run` first, and act on the merchant warnings with `rule add`
  before the real run.
- Archive on a month boundary (`--through 2025-12-31`), not mid-month, so
  no summary covers a partial period.
- There is no hurry. `beans` reports a 25-year ledger in well under a
  tenth of a second; archive when you *want* a fresh file, not because the
  register is "too big".

---

## `completions` — shell completions

```
beans completions {bash|zsh}
```

Prints a shell completion script for the given shell, completing commands,
subcommands, and account names (via `account list --names`).

```sh
beans completions bash > ~/.local/share/bash-completion/completions/beans
beans completions zsh  > ~/.zfunc/_beans    # with fpath+=(~/.zfunc)
```

### Best practices

- Install completions once, right after `pip install`, rather than
  waiting until you're annoyed by typing full account names — they
  complete account names dynamically from your actual chart of accounts.
- Regenerate/re-source completions after a `beans` upgrade that adds new
  commands, since the script is generated from the installed version's
  command set.

---

## `ai` — AI assistant (optional)

`beans ai` is an **opt-in, off-by-default** command group and the only part of
the tool that reaches the network. It maps a natural-language layer and a
financial-analyst narrative onto the same read-only reporting commands
documented above: the model never computes money — it reads the JSON that
`beans <command> --json` already produces, so its figures cannot drift from
your statements.

### Installation and availability

```sh
pip install "beans-ledger[ai]"
```

The `[ai]` extra adds **no** third-party dependency — the LLM client uses the
standard library (`urllib`). It exists as the install-time opt-in signal.
Because there is no dependency to detect, availability is a matter of
*configuration*: `beans ai ask` and `beans ai review` need a resolved provider
key (or a local endpoint). Without one, they print a short install/configure
notice and exit 0; the rest of the tool is entirely unaffected.

### Group-level options

These flags are shared by every `ai` verb — pass them after the subcommand
(`beans ai ask --provider openai …`):

| Option | Meaning | Default |
|---|---|---|
| `--provider {anthropic,openai}` | LLM provider. `openai` also covers any OpenAI-compatible endpoint (local models). | `anthropic` |
| `--model NAME` | Model name (provider-specific). | `claude-sonnet-5` / `gpt-4o` |
| `--base-url URL` | API base URL; point at a local model (Ollama, LM Studio, vLLM) to keep data on-box. | provider default |
| `--dry-run` | Print exactly what *would* be sent and send nothing to any provider. | off |

### `beans ai` (bare)

With a provider configured, prints the active provider/model, the data-flow
line, and the available subcommands. Unconfigured, prints the graceful
install/configure notice.

### `ai ask`

```
beans ai ask [QUESTION ...] [--allow-writes] [--explain]
```

Ask in plain English. An agent loop plans, calls whitelisted **read-only**
`beans` commands in-process, reads their JSON, and answers. With no question,
starts an interactive REPL that keeps context across turns.

| Option | Meaning | Default |
|---|---|---|
| `QUESTION` | The question. Omit for an interactive REPL. | — |
| `--allow-writes` | Allow the agent to propose writes (`spend`/`earn`/`transfer`). Each is shown as its exact command and confirmed `[y/N]` before running. | off (read-only) |
| `--explain` | After the answer, print every command the agent ran and the JSON it returned — an auditable trace. | off |

The agent loop is capped (`ai.max_iterations`, default 8) as a runaway guard,
mirroring the tool's other bounds. Examples:

```sh
beans ai ask "how much did I spend on eating out last quarter vs the one before?"
beans ai ask "am I over budget anywhere this month?"
beans ai ask --explain "what's my runway if I lost my job today?"
beans ai ask                       # interactive REPL
```

### `ai review`

```
beans ai review [-p PERIOD] [--compare PERIOD] [--focus economic|trend]
                [--brief] [--json]
```

Assembles a fixed, deterministic bundle of read-only reports — income
statement (with prior-period comparison), classified balance sheet, cash
flow, `analyze` ratios, budget variance, and the net-worth trend — and asks
the model for a CFO-style briefing: a headline read, what changed and why,
ranked concerns, and concrete suggestions tied to the actual numbers. Purely
read-only; there is no write path.

| Option | Meaning | Default |
|---|---|---|
| `-p`, `--period SPEC` | Reporting period (same specs as elsewhere: `ytd`, `this-month`, `2026-Q1`, …). | each report's own default |
| `--from` / `--to DATE` | Explicit period bounds; override `--period`. | — |
| `--compare PERIOD` | Also gather this period's income statement for an explicit side-by-side. | — |
| `--focus economic` | Additionally narrate the economic balance sheet (human-capital NPV, lifetime consumption, economic net worth). | — |
| `--focus trend` | Additionally gather a 12-period `report trend` series, so the briefing can tell a standing drift from a one-off instead of only comparing two periods. Opt-in because the series is the largest item in the bundle. | — |
| `--brief` | A 3-bullet TL;DR instead of a full briefing. | off |
| `--json` | Emit structured findings (period, health, changes, concerns, suggestions) instead of prose, for scripting. | off |

```sh
beans ai review
beans ai review --period ytd --compare last-quarter
beans ai review --focus economic
beans ai review --focus trend
beans ai review --json | jq .concerns
```

The briefing is prose, and its layout is the model's. For a document in a
fixed format to file at each month, quarter or year end, use the
`beans-report` agent skill's period report instead. A script generates its
tables, and the skill writes only a short summary that is checked figure by
figure against them. See the [skill setup guide](claude-skill-setup.md).

### `ai config`

```
beans ai config {list|get|set} [KEY] [VALUE]
```

Reads and writes settings under the `ai.*` keyspace (stored in the ledger's
metadata, separate from the global `config`).

| Key | Meaning |
|---|---|
| `ai.provider` | `anthropic` or `openai`. |
| `ai.model` | Model name. |
| `ai.base_url` | API base URL (set a local endpoint here). |
| `ai.max_tokens` | Max tokens per response (default 2048). |
| `ai.max_iterations` | Agent-loop cap for `ask` (default 8). |
| `ai.redact` | `true` to scrub payee/description text before sending. |
| `ai.privacy_ack` | Set automatically once the one-time privacy notice has been shown. |

### Provider setup and resolution order

Every setting resolves **most-specific-first**: a CLI flag, then a stored
`ai.*` setting, then the environment, then the built-in default.

| Provider | Env var(s) | Default endpoint |
|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` or `BEANS_AI_KEY` | `https://api.anthropic.com` |
| `openai` (and compatible) | `OPENAI_API_KEY` or `BEANS_AI_KEY` | `https://api.openai.com/v1` |

For a **local model**, set `ai.base_url` (or `--base-url`) to your endpoint;
no hosted key is required:

```sh
beans ai config set ai.provider openai
beans ai config set ai.base_url http://localhost:11434/v1   # Ollama
beans ai config set ai.model llama3.1
```

### Privacy & data flow

- **What leaves the machine:** only the JSON output of the read-only commands
  the assistant runs (for `review`, the fixed bundle). The ledger file itself
  is never uploaded.
- **When, and to whom:** at the moment you run `ask`/`review`, to the
  configured provider over HTTPS — or to your local endpoint, in which case
  nothing leaves the machine. A one-time notice states this the first time.
- **The escape hatch:** `--dry-run` prints exactly what would be sent and
  contacts no one. `ai.redact true` replaces payee/description text with
  stable placeholders before sending.
- **Writes stay gated:** even with `--allow-writes`, every mutation is shown
  as its exact command line and confirmed `[y/N]` before it runs.

### Best practices

- Start with `--dry-run` on a new setup to see precisely what a question or
  review would send before it sends anything.
- Use `--explain` when you want to trust-but-verify an answer — it shows the
  exact `beans` commands and JSON behind every figure.
- Prefer a local model (`ai.base_url`) if you'd rather no financial data
  leave your machine; the feature is provider-agnostic.
- Keep `ask` read-only for exploration; add `--allow-writes` only when you
  intend to record something, and read each confirmation prompt.

---

## `mcp` — MCP server (optional)

`beans mcp` runs an **opt-in** MCP (Model Context Protocol) server that exposes
your ledger as read-only tools and a `review` prompt, so hosts like **Claude
Desktop** and **Claude Code** can drive `beans` directly. The host owns the
model; `beans` only answers tool calls. There is no API key and no embedded
LLM here — that is the separate `[ai]` feature.

Like `[ai]`, the `[mcp]` extra adds **no** third-party dependency: the JSON-RPC
stdio transport is hand-rolled on the standard library.

```sh
pip install "beans-ledger[mcp]"
```

This installs a stable console script, **`beans-mcp`**, which is the server
entry point host configs should target (a fixed absolute path, launched with no
shell). `beans mcp run` is the same server for convenience.

For the full WSL/Windows setup — the `claude_desktop_config.json` block, the
`claude mcp add` command, and a troubleshooting table — see
[`docs/mcp-setup-wsl.md`](mcp-setup-wsl.md).

### `beans-mcp` / `beans mcp run` — the server

Runs the stdio server (newline-delimited JSON-RPC 2.0) against one ledger. All
logging goes to **stderr**; stdout carries only protocol frames.

| Flag | Meaning | Default |
|---|---|---|
| `--file PATH`, `-f` | Ledger file — a **Linux** path. Rejected if under `/mnt/` (SQLite over the Windows mount is slow/unreliable). Falls back to `$BEANS_LEDGER`, then `~/.beans/ledger.db`. | — |
| `--allow-writes` | Enable mutating tools (record expense/income/transfer). The host still approves every call. | off |
| `--read-only` | Explicit read-only (the default; for clarity in configs). | on |
| `--log-level LEVEL` | stderr verbosity: `debug`/`info`/`warning`/`error`. | `warning` |

### `beans mcp doctor` — setup self-check

Run inside WSL. Turns opaque "server disconnected" failures into specific,
fixable messages. It:

1. resolves and prints the absolute `beans-mcp` path;
2. checks the ledger is readable and **not** under `/mnt/`;
3. **starts the server** and asserts stdout carries only JSON-RPC (catches
   shell-init/MOTD leakage before a host ever sees it);
4. prints your `wsl -l -v` reminder and a ready-to-paste
   `claude_desktop_config.json` snippet with your paths filled in;
5. confirms the transport and prints the negotiated protocol version.

### Tools and the `review` prompt

Read-only tools, each wrapping a `beans … --json` command and returning
structured output (`readOnlyHint: true`): `beans_income_statement`,
`beans_balance_sheet`, `beans_cashflow`, `beans_trend` (a multi-period
series — the others are all snapshots), `beans_analyze`,
`beans_list_transactions`, `beans_search`, `beans_register`,
`beans_budget_report`, `beans_forecast` (pass `report` for a
projected statement), `beans_networth`,
`beans_list_accounts`, `beans_economic_balance_sheet`, and
`beans_review_bundle` (assembles the full analyst report set in one call;
pass `focus: "trend"` to include the series). Bad
account names come back with the closest real matches so the host can
self-correct.

The **`review`** prompt carries the CFO-style analyst framing (health read,
what changed, ranked concerns, actionable suggestions; actuals vs assumptions;
a "not licensed advice" note). Invoke it in the host; the model calls
`beans_review_bundle`, then narrates.

### Privacy & posture

- **Local-first.** The server runs on your machine next to the ledger and never
  reaches the network. It is the host, not `beans`, that talks to a model.
- **Read-only by default.** Writes require `--allow-writes` *and* per-call host
  approval.
- Keep the ledger on the Linux filesystem (`~/.beans/…`), not under `/mnt/`.

### Relationship to `beans ai`

Both surfaces share one transport-agnostic core (`beans/_toolcore`: the
read-only tool whitelist, the in-process runner, and the review bundle), so
tool behavior is identical. `beans ai` is an in-process agent loop (useful
headless/scriptable); `beans mcp` hands the loop to a full host with a real UI.
The deterministic `beans review --json` remains a plain, non-AI CLI command for
reproducible scripting.

---

## Releasing & publishing

This section is for maintainers. Day-to-day users only ever need
`beans --version` to see what they're running.

### `beans --version`

```sh
beans --version
```

Prints `beans X.Y.Z`. The version lives in exactly one place, the
`__version__` string in `beans/__init__.py`; `pyproject.toml` reads it, so the
build, the installed package, the PyPI release and the git tag always agree.

### How a release happens

Releases are declared in pull requests and published by CI. Nobody tags by
hand.

1. A pull request that changes what `beans` ships (anything under `beans/`,
   `LICENSE`, or the packaging tables of `pyproject.toml`) raises
   `__version__` and adds a `## [X.Y.Z] - YYYY-MM-DD` section to
   [`CHANGELOG.md`](../CHANGELOG.md). `python scripts/release.py bump X.Y.Z`
   does both.
2. CI's **Version and changelog** job refuses the pull request if either is
   missing, or if the version is not above the one on `main`.
3. Merging to `main` runs
   [`.github/workflows/release.yml`](../.github/workflows/release.yml). If
   `vX.Y.Z` is not tagged yet, it tests and builds the distributions,
   publishes them to [PyPI](https://pypi.org/project/beans-ledger/) through
   Trusted Publishing, and then creates the tag and the GitHub release with
   the changelog section as the notes. A version that is already tagged is
   skipped, so re-running the workflow is always safe.

```sh
python scripts/release.py show            # current version
python scripts/release.py check-versions  # the CI gate, against origin/main
python scripts/release.py plan            # what merging would release
python scripts/release.py notes           # the release notes it would use
```

[docs/versioning-and-releases.md](versioning-and-releases.md) is the full
reference: what MAJOR, MINOR and PATCH mean for `beans`, pre-releases
(`1.3.0rc1`), fixing a bad release, and the one-time PyPI and GitHub setup.

---

## General best practices

- **Let every transaction balance itself.** Omit the amount on one posting
  in multi-leg entries and let `beans` compute it; it's a free
  double-check that your numbers add up to what you intended.
- **Use `spend`/`earn`/`transfer` for the 95% case, `tx add` for the rest.**
  Reserve the general form for genuinely multi-leg transactions (split
  paychecks, three-way splits); the shortcuts are shorter and safer for
  everything else because they default the cash side for you.
- **Reconcile often, close periods after reconciling.** Small, frequent
  reconciliation catches errors while they're cheap to trace; `period
  close` then locks in verified history so it can't drift later.
- **Never delete — void, close, or reopen instead.** `tx void`, `account
  close`, and `period reopen` are all the "undo" primitives `beans`
  offers; there's no destructive delete, which is what makes the ledger
  trustworthy as an audit trail.
- **Back up before anything irreversible-feeling.** A CSV import with
  unfamiliar column mappings, a `restore`, a big batch of `recur run --to`
  postings — `beans backup` first, `--dry-run` when available, then do it
  for real.
- **Keep `--cash` and `--cashflow` accurate on every account.** They're the
  quiet inputs behind the statement of cash flows; get them right at
  `account add` time and you'll rarely think about them again.
- **Prefer `--json` for anything you're not reading yourself.** The
  formatted tables are for humans and can change; the JSON schema is the
  stable contract for scripts and other tools.
- **Start every session with bare `beans`.** The dashboard is designed to
  surface what needs attention (due bills, off-track budgets and goals)
  before you go looking for it command by command.
- **Use full account paths in anything you'll re-run.** Fuzzy matching is
  great for one-off, interactive entry; recurring rules, scripts, and
  import rules should use exact account names so they don't silently break
  or become ambiguous as your chart of accounts grows.
