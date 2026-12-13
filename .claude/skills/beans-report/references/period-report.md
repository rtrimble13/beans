# The period report — format and the executive summary

The standard month-end, quarter-end and year-end report. The point is that it
is **standard**: the same sections, in the same order, with the same figures
computed the same way, every time and for every ledger, so one report can be
read against the last and against the next.

## Contents

- [Who writes what](#who-writes-what)
- [The format, section by section](#the-format-section-by-section)
- [Writing the executive summary](#writing-the-executive-summary)
- [Reading a single period without misleading anyone](#reading-a-single-period-without-misleading-anyone)
- [What `check` enforces](#what-check-enforces)
- [Changing the format](#changing-the-format)

## Who writes what

| Part | Written by | Can change between runs on the same ledger? |
|---|---|---|
| Title, header, sections 2–10, footer | `period_report.py build` | No. Same ledger and date, same document. |
| The charts in `report-<period>-charts/` | `period_report.py build`, drawn by `beans chart render` | No. Byte-identical on a rebuild. |
| Section 1, the executive summary | You, the skill | Wording only. Its figures must come from sections 2–10. |
| The digest line at the end | `build`, checked by `check` | Only by rebuilding |

Never edit a table, re-round a number, reorder sections or add one. If the
report is wrong, the fix belongs in `period_report.py` (and its tests) or in
the ledger, followed by a rebuild. `check` fails on any edit outside the
summary.

## The format, section by section

The title names the type and the period: `# Month-end financial report —
November 2026`, `Quarter-end … — Q3 2026`, `Year-end … — 2025`. A period still
in progress is refused unless `--allow-partial` is passed, and then the title,
the header and section 9 all say **PARTIAL**.

The header table gives the period's dates, the comparison periods actually
available, the currency, whether the books are closed through the period end,
the ledger file, the generation date and beans version, and the format
version (`beans-period-report/1.1`).

### Charts

`build -o PATH` draws a fixed set of charts into a folder beside the report,
`report-2026-11.md` → `report-2026-11-charts/`, and links each one at the top
of its section, above the table it summarises:

| Section | Chart | Window |
|---|---|---|
| 2 | `01-net-worth.svg`: net worth, a line | 13 month ends to the period end (9 quarter ends for a quarter report), never before the ledger's history; a partial period's last point is dashed |
| 2 | `02-income-expenses.svg`: income and expenses, grouped bars | The twelve months to the last complete month (8 quarters for a quarter report; the months of the year for a year report) |
| 3 | `03-largest-expenses.svg`: horizontal bars | The period's eight largest expense lines, against the prior period and the same period a year ago where the report compares them |
| 5 | `04-cash-flow.svg`: a waterfall | Beginning cash through operating, investing and financing to ending cash |
| 7 | `05-budget.svg`: % of each expense budget used | The period; omitted when no expense budgets are set |

A chart with nothing to draw is left out and the rest are renumbered. Each
link is followed by a `beans-report:chart` comment with the file's SHA-256;
the digest covers those comments, and `check` re-hashes the files. The net
worth points come from one `report balance --date` per month end, listed in
section 10 like every other source. Charts need beans 1.3 or later; without
it the report is built without them and section 9 says why. `--no-charts`, or
writing to stdout, builds the report without them.

| # | Section | Contents |
|---|---|---|
| 1 | Executive summary | Yours. See below. |
| 2 | Key figures | Income, expenses, net income, savings rate (period, and trailing 12 months for a month or quarter), net worth and its change since the prior period end, cash, liquidity runway, debt/assets. Each with its basis. |
| 3 | Income statement | Every income and expense account; % of income; the prior period and its change; for a month or quarter, the same period a year earlier and its change. A comparison period before the ledger's history, or one that records no income or expense at all, is left out of the income statement and the ratios, and section 9 says so. A prior period with opening balances but no activity is still compared on the balance sheet. |
| 4 | Balance sheet | As of the period end, classified (current / non-current) when beans classifies it, against the prior period end, with changes. Equity includes retained earnings. |
| 5 | Statement of cash flows | Direct method: operating, investing, financing, net change, beginning and ending cash, and a tie-out sentence (or a pointer to section 9 when it does not tie). |
| 6 | Ratios and risk | Savings rate, runway, current and quick ratios, debt/assets and debt/income for the period, the trailing 12 months and the prior period. Then concentration and stability: largest income source, largest expense, the three largest expenses, the uncategorized share, and over the twelve months to the period end, the median monthly net income, its median absolute deviation, the weakest month and how many months ran at a loss. |
| 7 | Budget vs actual | Every budget line for the period and the expense total; or "No budgets are set". |
| 8 | Economic balance sheet | Only with `--economic CONFIG`, valued as of the period end, with its assumptions table. Otherwise a one-line note. Include it at year end; monthly it moves only as net worth does unless an assumption changed. |
| 9 | Data quality and caveats | Generated, never trimmed: partial period, open books, statements that fail to tie, history starting inside the period, comparison periods the ledger cannot cover, a thin trailing window, uncategorized spending of 12.5% or more, card spending shown as financing, the one-month-ratio warning, economic assumptions. |
| 10 | Sources | Every `beans … --json` command the figures came from, in order. Anyone can re-run them. |

Then a rule, `Not licensed financial advice.`, and the digest line.

## Writing the executive summary

Replace the placeholder between the two `beans-report:summary` markers, and
nothing else. The shape is fixed:

```markdown
**Headline:** <one sentence: the single most important thing about this period, with its figure>

1. <finding> — <figure, and what it is compared with> → <what it implies> → <a proposed command, if one follows>
2. …
3. …
```

- **One headline**, then **one to five numbered findings**, ranked by what
  matters most to the household, not by section order. Optionally a short
  closing paragraph, never more findings.
- **Every figure comes from the report.** Copy it exactly as printed:
  `3,534.00`, `54.4%`, `+22.00`, `19.9`. Do not round, convert, add, subtract
  or average. If the comparison you want is not in a table, describe it in
  words without a number, or leave it out. `check` refuses any figure that the
  report does not show. Figures from a trend briefing are allowed only when
  `check` is given that briefing's `trend.py` output with `--source`.
- **Name the comparison with every change**: "up +22.00 on October", "+264.00
  on November 2025". A change with no reference point is not a finding.
- **Say which basis a rate is on.** The key figures use the trailing twelve
  months for runway and the trailing savings rate; section 6 shows the
  period's own. Lead with the trailing figure for a month; quote the period's
  own only when explaining why it differs.
- **Lead with what the user asked about**, if they asked about something, even
  if it ranks lower; then the rest.
- **"Nothing material changed" is a complete summary** when it is true: a
  headline that says so, and one finding with the figure that proves it.
- **Carry the caveats that change the reading.** If section 9 says the period
  is partial, the books are open and the reconciliation is not done, or the
  statements do not tie, the headline or the first finding must say so. Do not
  restate the routine ones.
- Propose commands; do not run them. Keep advice tied to a figure.

A good one, for the November 2026 test ledger:

```markdown
**Headline:** A steady month: net income of 3,534.00 kept the savings rate at 54.4%, and net worth rose +3,534.00 to 97,978.00.

1. Groceries are the only line that moved: 786.00, up +22.00 on October and +264.00 on November 2025, and 112.3% of its 700.00 budget. Twelve months of steady increases is drift, not a bad month; run the trend briefing to size it, and consider `beans budget set Groceries <amount>` once you have.
2. Liquidity is deep: 19.9 months of runway on trailing 12-month expenses, with no month at a loss in the last 12.
3. Operating cash flow of 4,620.00 excludes card-paid groceries and dining, which appear as the -1,086.00 card payment under financing.
```

## Reading a single period without misleading anyone

- **One month is noisy.** A single vet bill can cut one month's runway by a
  third while cash has not moved. That is why the key figures use the trailing
  twelve months. If the period's own rate and the trailing rate disagree, the
  finding is the one-off that explains it, which section 6's weakest month
  usually names.
- **Prior period or a year ago?** The prior period shows what just changed. The
  same period a year earlier removes seasonality: a December against November
  always looks expensive. When the two disagree, say which you are leaning on.
- **Net worth moves for two reasons.** Net income for the period, and changes
  that never touch the income statement, such as market marks and FX
  revaluation. When the balance sheet's change in net worth differs from the
  period's net income, say that the difference is something other than
  savings, and point at the balance-sheet lines that moved.
- **Cash flow is not net income.** Card spending appears when the card is paid,
  as financing. Principal repayments are financing too. Investing outflows are
  usually savings, not spending.
- **Budget variance is one period.** Over budget once is variance; over budget
  every month is a budget that is wrong. A single-period report can show the
  first. Only the trend briefing can show the second, so say which you know.
- **Open books.** A period that is not closed can still change: a late import
  or reconciliation will move it. Recommend `beans period close` only once the
  user has reconciled.
- **The economic balance sheet is assumptions.** Name the discount rate and
  horizons whenever you quote it, and do not treat its month-to-month change
  as news.

## What `check` enforces

`./period_report.py check REPORT.md [--source trend.json ...]` exits 0 only if:

1. It is a `beans-period-report/1.0` document with exactly one pair of summary
   markers.
2. The digest matches: nothing outside the summary has changed since `build`.
3. The summary has been written: there is exactly one `**Headline:**` line and
   one to five numbered findings.
4. Every figure in the summary appears in sections 2–10, or in a `--source`
   file. A figure is any number with a decimal point, a thousands separator
   or a percent sign. Signs, `$` and separators are ignored when matching, so
   `+1,086.00` matches `-1,086.00`. Dates, years and counts are not figures.
5. The footer is present.
6. Every chart the report links is beside it, unchanged since `build`.

`check` validates 1.0 reports too; they simply have no charts.

Hand a report over only after `check` passes. If it fails, fix the summary;
if it fails on the digest, rebuild and rewrite the summary.

## Changing the format

The format is a contract: people diff these files across months and may parse
them. Change it only in `period_report.py`, with tests in
`tests/test_skill_scripts.py`, and bump `FORMAT` (`beans-period-report/1.2`
for an addition, `2.0` for a removed or reordered section or a changed
definition). 1.1 added the charts. Update this file in the same change.
