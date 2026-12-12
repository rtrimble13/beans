# beans vignettes

Task-oriented walkthroughs of common personal-finance workflows in `beans`.

Where the [main README](../../README.md) is a *reference* — every command and
flag — these vignettes are *guided tours*. Each one follows a single realistic
job from start to finish, with copy-pasteable commands and the real output they
produce, so you can follow along against your own ledger.

Every command below is run against a throwaway ledger, so nothing here touches
your real books. To follow along the same way, point `beans` at a scratch file:

```sh
export BEANS_LEDGER=/tmp/demo.db   # or pass -f /tmp/demo.db to each command
beans init
```

When you're done, just delete the file.

## The vignettes

Read them in order — each builds on the habits of the one before — or jump to
whichever job you have in front of you.

1. **[Getting started](01-getting-started.md)** — Create a ledger, understand
   the starter chart of accounts, record opening balances, capture day-to-day
   spending and income, and read your first balance sheet, income statement, and
   cash flow statement.

2. **[Budgeting a month](02-budgeting-a-month.md)** — Set per-category budgets,
   track a month of spending against them, read the budget-vs-actual variance
   report, and tie it back to your income statement and savings rate.

3. **[Import & reconcile](03-import-and-reconcile.md)** — Import a bank CSV,
   auto-categorize transactions with rules, safely re-import overlapping
   exports, clear postings against a statement, reconcile to the cent, match a
   statement line by line to find the transaction behind a difference, and lock
   the period.

4. **[Recurring, goals & investing](04-recurring-goals-investing.md)** —
   Automate bills and paychecks with recurring rules, set savings and
   debt-payoff goals, track investments as FIFO lots with mark-to-market, and
   glance at a forecast.

5. **[Loans & liquidity](05-loans-and-liquidity.md)** — Classify assets and
   liabilities as current vs non-current, finance a car with an amortizing loan,
   read a classified balance sheet with the current portion of long-term debt
   split out, and compute the current, quick, and working-capital ratios.

6. **[The economic balance sheet](06-economic-balance-sheet.md)** — Look past
   today's net worth to your lifetime net worth: value human capital (the present
   value of future income) and future consumption, read an economic balance sheet
   that reconciles with the accounting one, and model a retirement date, a
   pension, and an inheritance with a markdown config document.

7. **[The AI assistant](07-ai-assistant.md)** — Turn on the optional, opt-in
   `beans ai` group: ask questions in plain English, run a CFO-style review,
   and use `--dry-run` and `--explain` to see exactly what is sent and every
   figure behind an answer — with hosted or fully local models.

8. **[Using beans from Claude (MCP)](08-mcp.md)** — Connect `beans` to Claude
   Desktop and Claude Code with the optional MCP server: run `beans mcp
   doctor`, register the server across the WSL/Windows boundary, and use the
   read-only tools and the `review` prompt from the host.

9. **[Importing a statement with Claude](09-claude-skill.md)** — Use the
   `beans-import` agent skill for Claude Code on a deliberately awkward bank
   export: derive the column mapping from the file, normalize non-ISO dates and
   split debit/credit columns, triage what the classifier is unsure about,
   dry-run, import, and prove the result against the statement to the cent.

10. **[A trend briefing and a month-end report with Claude](10-reporting-skill.md)**
    — Use the `beans-report` agent skill to read a year of history rather than
    one month: assemble the series `beans` does not keep, separate a real
    grocery drift from a one-off medical bill, catch an insurance payment that
    quietly stopped, and see why a month in progress must never be trended.
    Then produce August's month-end report in the standard format, with its
    summary checked figure by figure.

11. **[An economic balance sheet with Claude](11-economic-skill.md)** — Use the
    `beans-economic` agent skill to turn a plan into a document and then find
    out what it depends on: interview the six forward-looking lines, write a
    validated config, rank the assumptions by how much they move the answer,
    learn why an "inert" input is not a robust one, and price the cost of
    retiring five years earlier.

## Conventions used throughout

- Commands are shown in `sh` blocks; the output that follows is real, captured
  from running them in order.
- Transaction dates are fixed (the 2026 tax year) so the figures in the
  captured output match what you'll see. Two things still track the day you run
  them: reports with an "As of: <today>" header (`status`, `balances`,
  `goal list`, `invest list`) will show your current date, and `beans goal add
  --by` requires a date in the *future* — if you're following along after 2026,
  bump those `--by` dates forward.
- `beans` understands **fuzzy account names** — `groceries` resolves to
  `Expenses:Food:Groceries` — so the vignettes lean on the short forms once a
  workflow is established.
