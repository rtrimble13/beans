# Charts for beans reports: evaluation and proposed design

*13 December 2026. Roger chose the stdlib SVG approach. Part 1 (the chart
module and the CLI options) shipped in beans 1.3.0; part 2 (the skill) is
implemented as described below.*

## Recommendation in one paragraph

Generate charts as **SVG files written by a new standard-library module,
`beans/charts.py`**, exposed as a `--chart FILE` option on the reports that
have a natural picture. Then make charts a fixed, standard part of the
beans-report skill's period report (format `beans-period-report/1.1`) and of a
saved trend briefing. SVG gives full control over a professional look, needs
no new dependency (beans has none today, and this keeps it that way), renders
in GitHub, VS Code, Obsidian and pandoc/PDF alike, and is deterministic, so the
same ledger always produces byte-identical charts. Mermaid was the obvious
alternative, but it cannot draw the charts a financial report needs, and the
sample below shows why.

## What exists today

- `beans report income|balance|cashflow|trend|trial`, `beans networth` and
  `beans budget report` print aligned plain-text tables (`beans/render.py`) or
  `--json`. **The CLI has no markdown output.** Markdown is produced only by the
  skill's `period_report.py`, which assembles `beans … --json` results into a
  fixed ten-section document protected by a SHA-256 digest and a `check` that
  verifies every figure in the summary.
- The trend briefing (`series.py` → `trend.py`) classifies each account as
  `drift`, `step`, `one-off`, `new`, `stopped` or `stable`. That
  classification lives in the skill, not in beans.
- `pyproject.toml` has **zero runtime dependencies**, deliberately, even for
  the AI and MCP extras.

## The options

| | Hand-written SVG (stdlib) | Mermaid `xychart-beta` | PNG via matplotlib | Unicode text sparklines |
|---|---|---|---|---|
| New dependency | None | None to emit; the viewer renders it | matplotlib + numpy (~50 MB) | None |
| Renders on GitHub | Yes (relative image link) | Yes, natively | Yes | Yes |
| VS Code built-in preview | Yes | **No**, needs an extension | Yes | Yes |
| Obsidian / pandoc to PDF | Yes / Yes | Yes / needs a filter and a headless browser | Yes / Yes | Yes / Yes |
| Grouped bars, waterfall, bullet, small multiples | All | **None**: bar and line only; two bar series overlap rather than group | All | Sparklines only |
| Styling control | Total | A colour palette and a few theme variables | Total | None |
| Light and dark mode | Yes, a media query inside the SVG | Follows the viewer | No | n/a |
| Deterministic, diffable | Yes, text | Yes, text | No, binary and varies by version | Yes |
| Self-contained single `.md` | No, sidecar files (GitHub will not show `data:` images) | Yes | No | Yes |
| Effort | Medium: a ~600-line module | Low | Low code, but a heavy dependency | Very low |

**Mermaid, tested.** We rendered a 12-month income vs expenses chart with
Mermaid 11.4 using its own palette option. The two bar series are drawn on top
of each other instead of side by side, so expenses look like a slice of
income, and there is no legend. There is no
stacked or horizontal-grouped bar, no waterfall, no reference marker, and the
syntax is still marked beta. That rules it out as the primary renderer.

**matplotlib** looks fine, but it would be the project's first runtime
dependency, and a large one, for a reporting nicety. It also produces binary
files that differ across library versions, which breaks the "same ledger, same
document" contract the period report relies on.

**Text sparklines** are worth keeping in mind as a small terminal-friendly
extra, not as the answer to "professional and visually appealing":

| Account | Sep–Aug | Last |
|---|---|--:|
| Income:Salary | `▁▁▁▁▁▁██████` | 6,600.00 |
| Expenses:Food:Groceries | `▁▁▁▃▃▄▅▄▆▆█▇` | 746.00 |
| Expenses:Insurance | `████████▁▁▁▁` | 0.00 |

## What SVG looks like

These are written by the implemented `--chart` option against the vignette's
sample trend ledger (`docs/vignettes/sample-trend-ledger.sh`) with a few
budgets added, for the 12 months to August 2026.

![Income and expenses](images/charts/income-expenses.svg)

![Largest changes by account](images/charts/accounts.svg)

![Largest expenses](images/charts/largest-expenses.svg)

![Budget used](images/charts/budget.svg)

![Cash flow](images/charts/cash-flow.svg)

![Net worth](images/charts/net-worth.svg)

## Proposed design

### 1. `beans/charts.py` (core, standard library only; implemented)

- A small chart model (`bar`, `grouped-bar`, `line`, `hbar-compare`,
  `waterfall`, `bullet`, `multiples`) and one renderer, `to_svg()`.
- One theme, in one place: the validated categorical palette from the dataviz
  reference (blue `#257de0`, orange `#f47230`, aqua `#00b894`), status red and
  green reserved for over-budget and loss months and always paired with a
  label, a system font stack, a 760 px canvas, recessive grid lines, thin bars
  with rounded data ends, and a direct label on the latest value.
- Dark mode chosen properly: a `prefers-color-scheme` block inside each SVG
  with its own stepped colours, so GitHub's dark theme gets dark charts.
- Accessibility: `<title>` and `aria-label` on every chart, a legend for two
  or more series, and the table it summarises always printed next to it.
- Determinism: no timestamps or random ids, fixed number formatting.
  Byte-identical output for identical input, enforced by snapshot tests.
- Honesty rules built in: bars start at zero, one y-axis only (never dual
  axis), a partial period is hatched and labelled "partial", a gap (`null`) is
  a break in the line and never a zero, and months before the ledger's history
  are not drawn.

### 2. CLI: `--chart FILE` on the reports that have a picture (implemented)

| Command | Default chart | `--chart-kind` alternatives |
|---|---|---|
| `beans networth` | Net worth, month-end line | `assets-liabilities` |
| `beans report trend` | Income vs expenses, grouped bars | `net`, `savings-rate`, `accounts` (top N movers as small multiples) |
| `beans report income --compare` | Largest expenses, this period vs prior | |
| `beans report cashflow` | Cash waterfall: beginning, operating, investing, financing, ending | |
| `beans budget report` | Bullet bars, % of budget used, 100% marker | |
| `beans chart render SPEC.json` | Any chart from a JSON spec | |

The text or JSON output is unchanged; `--chart` only adds a file. `beans chart
render` is what lets the skill draw charts from data only it has, such as
trend classifications, while keeping one renderer and one style.

### 3. Skill: charts as a standard part of the report (implemented)

**Period report, format 1.1** (an addition, so a minor bump). `build` writes
the report plus a sibling folder, `report-2026-11-charts/`, with a fixed set
of charts at fixed places:

| Section | Chart | Window |
|---|---|---|
| 2 Key figures | Net worth | 13 month ends (month and year reports), 9 quarter ends (quarter) |
| 2 Key figures | Income vs expenses | Trailing 12 months, or 8 quarters for a quarter report |
| 3 Income statement | Largest expenses vs prior period and a year ago | The period |
| 5 Cash flows | Cash waterfall | The period |
| 7 Budget | Bullet bars | The period; omitted when no budgets are set |

- Charts sit **above** the table they summarise, with alt text naming the
  chart. Tables stay the source of truth.
- The digest covers each chart file's SHA-256, so `check` fails if a chart is
  missing, stale or edited. Charts plot some figures the tables do not print
  (each month's income, say), so the summary rule is unchanged: every figure
  the summary cites must come from a table, never from a chart.
- `--no-charts` builds the 1.0-style report for anyone who wants a single file.

**Trend briefing.** When a briefing is saved, `trend.py --chart` writes a
"What changed" panel: one small multiple per reported finding, each with its
verdict badge, the fitted line for `drift` and the outlier marked for
`one-off`. Drift and step panels use a zoomed baseline, labelled, because on
a zero baseline a 10% salary step looks flat. Stable accounts are never
drawn, and there are at most six panels.

**SKILL.md** gains one guardrail: charts are generated, never drawn or edited
by Claude, and the summary may refer to a chart but not read a number off it.

### 4. Delivery

Two pull requests, each with tests:

1. `beans/charts.py`, the `--chart` options and `beans chart render`, with
   snapshot, determinism and honesty-rule tests, and a vignette update.
2. The skill: period report 1.1, trend briefing charts, `check` and digest
   changes, `references/period-report.md` and `SKILL.md`.

## Open questions (defaults taken for now)

1. **Where do you read the reports?** If it is mainly GitHub, sidecar SVGs are
   right. If it is VS Code, Obsidian or PDF, an `--embed` option that inlines
   the charts as `data:` images gives a single self-contained file (GitHub will
   not show those).
2. **Charts on by default in the skill?** Proposed: yes, with `--no-charts`
   to opt out.
3. **Palette.** The proposal uses a neutral, validated blue/orange palette. If
   you want a particular brand colour, it is one place to change.
