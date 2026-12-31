# Changelog

Every release of `beans` (published on PyPI as `beans-ledger`), newest first. The format is [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/) as described in [docs/versioning-and-releases.md](docs/versioning-and-releases.md). Each version's section is published as its GitHub release notes.

## [Unreleased]

## [1.7.1] - 2026-12-31

### Fixed

- **`beans economic` no longer drops the last month of a schedule that begins on the 1st when the plan ends on the last day of a month. This moves reported figures.** A plan from 30 November 2026 to 30 November 2078 has 624 months, and a line starting on 1 December 2026 was given 623 payments. On a household spending 3,000 a month more than its benefits in the last year, economic net worth falls by about 800 at 2.5%. The same line entered as one amount, or starting on the as-of date, was counted correctly and does not change. `bs`, `npv` and `schedule` are all affected ([#62](https://github.com/rtrimble13/beans/issues/62)).
- The `beans-economic` skill's report can say how large something left out is. `left_out` takes an amount with its source, which was refused before.
- The `beans-economic` skill's report shows apart the accounts that can be used only under conditions, named in `conditional`. They were counted among the assets that could be used.

### Changed

- The `beans-economic` skill asks which balance an estimate of tax on retirement accounts is for. An estimate on today's balance is dated today, because the account grows as fast as the estimate is discounted.

## [1.7.0] - 2026-12-29

### Added

- `beans economic schedule` lists the amounts behind the economic balance sheet for each year, or each month with `--by month`: pay, benefits, spending, obligations and loan payments, and the present value of each. Discounted, they give the statement's own figures. In `--json` every amount and rate is decimal text. What you own today is left out.
- Spending, bequests and obligations in a config document can have a priority: `need`, `want` or `wish`, in a `Priority` column or on a `Priority:` line under `Mode:`. `beans economic bs` and `npv` then print economic net worth for the needs, for the needs and wants, and for everything, and `--up-to need` or `--up-to want` values that much alone. The `--json` output gains `levels`, `by_priority` and `up_to`. Documents without a priority give the same results as before.
- `basis` (`real` or `nominal`) and `expected_inflation` in a config document's Settings say what its amounts are in, and how fast prices are expected to rise. The second puts loan payments into today's dollars in the schedule. Neither changes the statement's figures. The `--json` output of `bs` and `npv` gains `basis`.
- The `beans-economic` skill writes priorities, the basis and expected inflation from the answers it collects.

### Changed

- The `beans-economic` skill now needs this version of `beans`.

## [1.6.0] - 2026-12-25

### Added

- A config document's schedule can have a `Person` column, which gives each person on a line their own rows. `beans economic bs` prints each part, and the `--json` output gains `by_person`.
- A line in a config document can add to the discount rate for itself alone, with `Discount premium: 2.5%` under its `Mode:`. `--income-premium` does the same for income. Both statements print every rate used, and the `--json` output gains `line_rates_pct`. Documents without a premium give the same results as before.
- `--work-until DATE` and `--live-until DATE`, and `work_until` and `live_until` in a config document's Settings, end a horizon on a date in place of a number of years. The `--json` output gains `work_until`, `live_until` and `dated_horizons`.
- The `beans-economic` skill writes and values a base case and a standard set of scenarios from one answers file, and lists each scenario it could not run with the reason.
- The `beans-economic` skill rolls a plan forward to a new date with the same end date, and splits the change since the last one into parts that add up.
- The `beans-economic` skill compares ledger balances with portable's holdings file. It lists differences and posts nothing.
- The `beans-economic` skill writes its result as a Markdown report whose figures all come from the tools' output.

### Changed

- The `beans-economic` skill now needs this version of `beans`. Its sensitivity report also tests a discount premium on income.

### Fixed

- `beans economic` counts the payments of a schedule correctly when the as-of date is 29 February. It counted one too few.

## [1.5.0] - 2026-12-25

### Fixed

- `beans economic bs` and `npv` no longer count investment income or loan interest twice. A line on `auto` now leaves out dividends, interest, and realized and unrealized gains, because the investments are already an asset, and interest on debt, because the debt is already a liability. **Results estimated from a ledger with any of these accounts will move**: human capital falls by the value of the investment income, and future consumption falls by the value of the interest. The run-rates `create-template` fills in move the same way. A line with an amount or a schedule of its own is unchanged.
- The `beans-economic` skill's preflight reads net worth and the run-rates at its `--as-of` date. It read them as of today. It now needs this version of `beans`.
- The `beans-economic` skill's scenario comparison includes debts, and says whether its lines add up to the change in economic net worth.

### Added

- `beans economic bs` and `npv` list the accounts an estimate left out and why, and `bs` lists the ones it counted. The `--json` output gains `run_rate_accounts`.
- `--exclude ACCOUNT` and `--include ACCOUNT` on `beans economic bs` and `npv`, and `exclude` and `include` in a config document's Settings, choose which accounts an estimate counts.
- `--as-of DATE` on `beans economic bs` and `npv`, which overrides the document's `as_of`.

## [1.4.0] - 2026-12-13

### Added

- `beans config set unrealized_account ACCOUNT` chooses where `beans invest mark` books mark-to-market adjustments: an `Equity:` account keeps market moves off the income statement, so income and savings rate reflect money earned and spent; an `Income:` account reports them as income. Any other root is refused. The `invest mark --json` output gains an `unrealized_account` field, and `export`/`restore` carry the setting.
- `beans init` sets `unrealized_account` to `Equity:Unrealized Gains` on a new ledger.

A ledger without the setting, including every existing ledger and one restored from an older export, still books to `Income:Unrealized Gains`: its reported figures do not change until you set it.

## [1.3.0] - 2026-12-13

### Added

- `--chart FILE` on `beans report trend`, `report income`, `report cashflow`, `networth` and `budget report` writes an SVG chart of the report for markdown documents: grouped bars, lines, horizontal bars, a cash waterfall, budget bullets or small multiples. `--chart-kind` picks among the trend and net worth charts. The report output itself is unchanged. No dependency is added.
- `beans chart render SPEC.json` draws any chart from a JSON spec, in the same style; `--chart FILE.json` writes a report's spec.

## [1.2.1] - 2026-12-04

### Fixed

- `beans economic bs` and `npv` with an earlier `as_of` in the config document no longer value the balance sheet on later history. The income and consumption run-rates now come from the lookback window ending before `as_of`, the same date the position is taken on. Before this fix they always came from the window ending today. **Back-dated economic balance sheets move as a result.** Balance sheets dated today are unchanged.

### Added

- `forecast.forecast()` accepts `base_date`, the day a projection starts from. The default is still today.

## [1.2.0] - 2026-10-16

### Added

- `beans forecast --report income|balance|cashflow|all`: the financial statements a projection implies, in the same layout as `beans report`, balancing to the cent and tying to one another.
- `--level N` on `beans report income` and `beans forecast` rolls the statement's lines up to N segments of account name.

### Changed

- A parent account with its own balance now shows that balance on its own line in the statements.

## [1.1.0] - 2026-09-07

### Added

- `beans archive`: rolls the books forward into a new, smaller ledger file, replacing each archived month with one summary entry while every period report returns the same figures. The original file is never touched.
- `beans report trend`: income, expenses and per-account flows across N months or quarters, ending at the last complete period.
- `beans categorize`: suggests a counter-account for each row of a bank CSV from the ledger's own history, with a confidence score.
- Line-level statement reconciliation: `beans reconcile --statement FILE`.
- `--json` on `beans import`.
- The optional AI assistant, `beans ai ask` and `beans ai review` (`pip install beans-ledger[ai]`).
- The optional MCP server, `beans mcp` and `beans-mcp`, for Claude Desktop, Claude Code and other MCP hosts (`pip install beans-ledger[mcp]`).
- Agent skills for Claude Code: `beans-import`, `beans-report` and `beans-economic`.
- The MIT license.

### Fixed

- Malformed AI tool calls no longer crash the `beans ai ask` loop, and tool errors are captured and reported.
- Argument errors inside the shared tool runner are caught instead of exiting the AI or MCP process.

## [1.0.1] - 2026-07-09

### Changed

- Published on PyPI as `beans-ledger`. The name `beans` was already taken. The import package and the `beans` command are unchanged.

## [1.0.0] - 2026-07-09

### Added

- The first versioned release: the double-entry ledger; the income statement, balance sheet and direct-method statement of cash flows; budgets; forecasting; ratio analysis; reconciliation; recurring transactions; goals; period close; investments with FIFO lots; multi-currency accounts; CSV import; JSON and CSV export; backups and restore from a JSON export.
- Current and non-current classification on the balance sheet, and amortizing loans.
- The economic balance sheet: the present value of human capital and of future consumption, beside the accounting balance sheet.
