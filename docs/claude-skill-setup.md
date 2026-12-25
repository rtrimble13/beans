# The beans skills for Claude Code — install & setup

Three [Claude Code](https://claude.com/claude-code) **agent skills** ship with
this repository. A skill is a set of instructions Claude loads when a job
matches it; all of them drive the ordinary `beans` CLI, so their figures are the
ones your own statements show.

- **`beans-import`** — gets statement activity into your ledger via
  `categorize`, `rule`, `import`, `reconcile`, through a review-first workflow.
  It writes, but never without showing you a dry run first.
- **`beans-report`** — reads what is already there. It produces a standard
  month-, quarter- or year-end report in a fixed markdown format, and it reads
  *across periods*: it assembles a series `beans` does not keep, separates real
  drift from one-off spikes and noise, and writes a short ranked briefing.
  Strictly read-only.
- **`beans-economic`** — looks *forward*: interviews you for the assumptions an
  economic balance sheet needs, writes a validated config document from your
  answers, and reports what the resulting figure actually depends on. Read-only
  against the ledger; the only thing it writes is a plan document you approve.

Neither is the same thing as the [MCP server](mcp-setup-wsl.md). All three are
complementary and can be installed together:

| | What it is | What it does | Writes? |
|---|---|---|---|
| **MCP server** (`beans mcp`) | A set of tools Claude can call | Answers questions about one period: a statement, a budget, a forecast, a ratio | Read-only by default |
| **`beans-import` skill** | A procedure Claude follows | Gets a bank or card CSV into the ledger, categorized and reconciled | Yes — after you approve a dry run |
| **`beans-report` skill** | A procedure Claude follows | Produces the standard month-, quarter- or year-end report; reads trends across many periods and briefs you on what changed | Never |
| **`beans-economic` skill** | A procedure Claude follows | Builds an economic balance sheet from an interview and stress-tests it | Only a config document you approve |

The dividing line is what each one is looking at: the **server reads** a period
on demand, `beans-import` **writes** a statement in, `beans-report` **reports
on a closed period and reads across time**, and `beans-economic` **reads forward** — the only one whose
inputs are assumptions rather than records. A question about one figure is the
server's job; a formal report on a month, quarter or year, or a question about
the last twelve months, is `beans-report`'s; about the next twenty
years, `beans-economic`'s.

---

## 0. Prerequisites

You need `beans` installed and a ledger to import into.

```bash
pip install beans-ledger        # or pip install -e . from a checkout
beans --version
beans init                      # if you don't have a ledger yet
```

Claude Code must be able to run `beans` — so install both in the same place. If
you use WSL (see [§4](#4-wsl-notes)), that means **inside WSL**, and you run
`claude` inside WSL too.

---

## 1. Install the skills

From a `beans` checkout:

```bash
git clone https://github.com/rtrimble13/beans.git
cd beans
./scripts/install_skill.sh              # all three skills
./scripts/install_skill.sh beans-report # or name just one
./scripts/install_skill.sh --list       # what this repo ships
```

That symlinks each `.claude/skills/<skill>` into `~/.claude/skills/`, which is
your **personal** skills directory. Two things follow from that:

- The skill is available in **every** directory you run Claude Code from — not
  just the repository. This matters, because your ledger and your statement
  downloads almost certainly live somewhere else.
- Because it is a symlink, edits in the checkout take effect immediately. Pull
  the repo and you have the new version; no reinstall.

Prefer a copy that does not depend on the checkout staying where it is:

```bash
./scripts/install_skill.sh --copy      # re-run after pulling to update
```

Other options:

```bash
./scripts/install_skill.sh --dir /path/to/skills   # somewhere else entirely
./scripts/install_skill.sh --uninstall             # remove it
```

The script reports whether `beans` is on your PATH and whether it can find a
ledger, so a broken setup shows up now rather than mid-import.

### Doing it by hand

The script does no magic. This is all it is:

```bash
mkdir -p ~/.claude/skills
ln -s "$PWD/.claude/skills/beans-import" ~/.claude/skills/beans-import
ln -s "$PWD/.claude/skills/beans-report" ~/.claude/skills/beans-report
ln -s "$PWD/.claude/skills/beans-economic" ~/.claude/skills/beans-economic
```

### Project-scoped instead

If you only ever want the skills while working *in* the beans repository, skip
the install entirely — Claude Code already discovers `.claude/skills/` in the
current project. This is the right choice for developing them and the wrong one
for using them, since that is not where your statements or your ledger live.

---

## 2. Verify

```bash
cd ~                       # deliberately not the repo
claude
```

Then, inside Claude Code:

```
/skills
```

`beans-import`, `beans-report` and `beans-economic` should all be listed. If
any is missing, see [§5](#5-troubleshooting).

---

## 3. Use them

Just ask. A skill's description is what triggers it, so ordinary phrasing works
— and phrasing is also how you choose between them: a *file* going in is
`beans-import`, a report on a period or a question about the *past* is `beans-report`, a question about
the *future* is `beans-economic`.

### `beans-import`

```
import my October checking statement from ~/statements/oct.csv
```
```
categorize this credit card export and tell me what needs a decision
```
```
reconcile my checking account against the statement I just imported
```

What Claude will do, in order:

1. **Preflight** — check which ledger it is about to touch, confirm the account
   name resolves, and check whether the period is closed.
2. **Read the file** — work out the column mapping, date format and sign
   convention from the file itself, and tell you what it found. Statements
   whose shape `beans` cannot read directly (`MM/DD/YYYY` dates, split
   debit/credit columns) are normalized into a working copy first; your
   original is never modified.
3. **Categorize** — `beans categorize`, which writes nothing to the ledger, and
   produces a prepared CSV.
4. **Triage** — the part worth having help with. Claude groups the uncertain
   rows by merchant, searches your register for context, tells thin evidence
   apart from genuinely conflicting evidence, and flags the traps that a
   confidence score cannot catch — transfers between your own accounts,
   refunds, and credit-card payments booked as income.
5. **Propose** — a table of every suggested account and rule. **Nothing has
   been written at this point.** You approve, amend or reject.
6. **Import** — a dry run first, shown to you, then the real import once you
   say go.
7. **Prove it** — reconcile line by line against the original statement, so
   what got written is checked against what the bank says.

### What `beans-import` will not do

These are guardrails written into the skill, not preferences:

- No import without showing you a dry run and getting a go-ahead **in that same
  turn**. Approving one statement does not approve the next.
- Never `--learn`, which would write history-inferred accounts nobody reviewed.
- Never `--no-dedupe` unless you have said a duplicate is intended.
- Never an account name that is not already in your chart of accounts.
- Never an edit to your original export.
- Never reopening a closed accounting period on its own.

Confidence scores rank your attention; `beans` deliberately has no auto-accept
threshold, and the skill does not invent one.

### `beans-report`

The skill has two modes. Ask for a **report** and you get the standard period
report; ask what has been **happening** and you get a trend briefing. If a
request could be either, such as "my monthly review", Claude asks which one
you want.

#### The period report

```
run my month-end report for November
```
```
produce the Q3 2026 report
```
```
year-end report for 2025, with my economic balance sheet from ~/plan.md
```

What Claude will do, in order:

1. **Build** — run `period_report.py build`, which gathers the period, the
   prior period, the same period a year earlier and the trailing twelve months
   from `beans --json` and writes the report in a fixed format: key figures,
   income statement, balance sheet, cash flow, ratios and risk measures,
   budget variance, the economic balance sheet when you name a config, caveats
   and the exact commands used. A period that has not ended is refused, and the
   last complete one is offered instead.
2. **Read it** — the generated sections, caveats first.
3. **Write the executive summary** — one headline and up to five ranked
   findings, in the one slot the script leaves open. Every figure is copied from
   the tables below it; nothing is computed in prose.
4. **Check** — run `period_report.py check`, which fails the report if the
   summary quotes a figure the report does not show, if its shape is wrong, or
   if any generated section was edited. Claude hands over the file only once
   it passes.

You can run the script yourself, without Claude:

```bash
python ~/.claude/skills/beans-report/scripts/period_report.py build --period 2026-11 -o report-2026-11.md
```

The summary slot then reads "Not written yet", and `check` fails until it is
filled.

#### The trend briefing

```
what's been happening with my money over the last year?
```
```
are my expenses creeping up, or was that just a bad month?
```
```
how has my savings rate moved this year, and what's driving it?
```

What Claude will do, in order:

1. **Preflight** — resolve the ledger, work out today's date and therefore the
   last *complete* period, check how far your history reaches, and measure how
   much spending is sitting uncategorized. Blockers are reported before any
   analysis, not after.
2. **Gather** — assemble many periods of `report income`, `analyze`, `networth`
   and `budget report` into one series, in a single pass. The figures are
   copied verbatim from `beans --json`; nothing is recomputed.
3. **Classify** — fit each account robustly and label it `drift`, `step`,
   `one-off`, `new`, `stopped` or `stable`. Median-based statistics throughout,
   so a single large bill never becomes a trend.
4. **Infer** — cross the findings against your recurring rules, budgets and
   goals: subscription creep, a payment that quietly lapsed, a budget that is
   wrong rather than a month that was bad, what a drift does to a goal date.
5. **Brief** — three to five ranked findings, each tied to a figure and a
   window, each with a proposed action, plus the caveats.

### What `beans-report` will not do

Also guardrails, not preferences:

- **Never hand-write or edit the period report's tables.** They come from the
  script, so every report has the same format; a change to the format is a
  change to the script.
- **Never put a figure in the summary that the report does not show.** `check`
  enforces it.

- **Never trend a period that has not fully elapsed.** On the 4th of the month,
  that month shows four days of spending and often no salary at all. Run it into
  a twelve-month series and it reads as an income collapse and a runway falling
  by three quarters — both false. The current period is excluded, and if it is
  ever shown it is labelled partial every time.
- **Never write to your ledger.** Not a budget, not a rule, not a period close.
  Recommendations are printed as commands for you to run.
- **Never call one bill a trend**, and never report a lapsed recurring payment
  as a welcome drop in spending.
- **Never present category trends over a ledger that cannot support them.** If
  too much spending sits in `Expenses:Other`, it says so and offers totals.
- **Never manufacture a concern.** "Nothing much changed" is a valid answer, and
  the right one most months.
- **Never assert a trend from fewer than six periods** without saying the
  finding is directional, and never from fewer than three at all.

### `beans-economic`

```
build my economic balance sheet
```
```
can I afford to retire at 60?
```
```
how much could my income fall before the plan fails?
```

What Claude will do, in order:

1. **Preflight** — resolve the ledger and report the only figures that are not
   assumptions: accounting net worth, and the income/spending run-rate `auto`
   would use. It also states the **projection leverage** — thirteen months of
   history projected twenty-five years forward is 1:23 — and whether that
   run-rate is drifting, because a flat annuity taken off a moving base is
   wrong for the whole horizon.
2. **Interview** — six lines, four of which the ledger cannot help with at all:
   future income, future spending, pension, inheritance, bequests, other
   obligations. Anything you do not mention is modelled as zero, and Claude
   tells you which ones those are before producing a number.
3. **Build** — writes a `beans economic` config document from your answers,
   validated by actually running beans against it before the file lands. That
   document is the audit trail of your assumptions; keep it, and keep more than
   one for scenarios.
4. **Stress-test** — re-runs the model across each assumption and reports which
   one moves the answer most, the point at which economic net worth crosses
   zero, and what was not tested. Income, spending, benefits and the retirement
   date are tested even when you gave them as dated schedules.
5. **Brief** — the figure, its assumptions, the range, and every excluded line.

Ask for more when you need it:

- **Standard scenarios** — the same eight for every household, from one answers
  file: lower income, an early stop, higher spending, the loss of each earner,
  lower benefits, a longer life, and a lower and higher discount rate. One that
  needs a fact you have not given is listed as not run.
- **Next year's update** — last year's plan carried to the new date with the same
  end date, and the change split into time and balances, the market's rate, and
  what you changed.
- **A written report** — a Markdown file in a fixed order, with every figure taken
  from the tools' output.
- **A check against portable** — ledger balances compared with the output of
  `pt holdings --format json`. It lists differences and posts nothing.

### What `beans-economic` will not do

- **Never state a figure without its assumptions in the same breath.** On one
  worked ledger the same books produce anywhere from −$114,890 to +$1,069,480
  depending on inputs nobody validated. A bare number is the one output shape
  that misleads.
- **Never let silence become a modelling choice.** A pension you did not
  mention is a claim that you have no pension, and it is recorded as one.
- **Never invent a life fact** — no assumed retirement age, no assumed
  lifespan, no assumed inheritance.
- **Never accept an ambiguous rate.** `beans` reads a bare `0.03` as 0.03%, not
  3%, which roughly doubles future consumption without complaining. Rates must
  carry a `%`.
- **Never overwrite an existing plan document**, and never run
  `beans economic create-template`, which would.
- **Never write to your ledger.** Forward-looking inputs are assumptions and
  are deliberately never posted.

### Keeping working files private

A prepared CSV lists every merchant you paid that month; a series file lists
your account totals; an economic config document states your retirement date,
your pension and any inheritance you expect. Keep all three in a directory your
version control ignores — the beans repo ignores `work/` and `*-prepared.csv`
for exactly this reason — and keep your ledger out of any repository you push.

---

## 4. WSL notes

The skill runs `beans` as a subprocess, so **`beans` and `claude` must be on
the same side of the WSL boundary.** Install both inside WSL and run `claude`
from a WSL shell. That is the supported path, and there is nothing further to
configure.

If you run Claude Code on native Windows against a ledger inside WSL, the skill
cannot reach `beans` — the CLI calls would need a `wsl.exe` wrapper the skill
does not add. Use Claude Code inside WSL instead. (The **MCP server** does
support the boundary, via a wrapper in the host config;
[`docs/mcp-setup-wsl.md`](mcp-setup-wsl.md) covers it.)

Windows-side statement downloads are reachable from WSL under `/mnt/c/`:

```bash
ls /mnt/c/Users/YOU/Downloads/*.csv
```

Copy the file into your WSL home before working on it if you would rather not
have Claude reading around your Windows profile.

---

## 5. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `/skills` does not list a skill | Check `ls -l ~/.claude/skills/`. A dangling symlink means the checkout moved — re-run the install script, or use `--copy`. Restart Claude Code after installing. |
| Claude answers about importing but does not follow the workflow | The skill did not trigger. Say what you want in terms of the ledger — "import this into beans", "categorize this statement" — rather than asking about the file in the abstract. |
| A month-end report is refused | The month has not ended yet: the report covers complete periods only. Ask for the previous month, or ask explicitly for "the month so far", which builds a report marked PARTIAL. |
| `check` fails on a report you edited | The tables are fingerprinted. Rebuild with `period_report.py build` and rewrite the summary; to change the format itself, change the script. |
| Claude answers a trend question from one period | `beans-report` did not trigger. Ask about a span of time — "over the last year", "what's been changing" — rather than naming a single month. |
| `beans-report` says most of your window predates the first transaction | Expected on a young ledger. Ask for fewer periods; a trend needs three at minimum and reads reliably from six. |
| `beans-report` refuses to give category trends | Too much spending is in `Expenses:Other`. Categorize it (`beans categorize`, or the `beans-import` skill) and re-run; totals-level findings are still available meanwhile. |
| A trend briefing looks wrong for the current month | It excludes the month in progress on purpose — a part-elapsed period is not comparable. See §3. |
| `beans-economic` refuses a rate like `0.03` | Deliberate. `beans` would read it as 0.03%, not 3%. Write `3%`. |
| Two economic figures differ and nothing changed | `beans economic bs` with no config and `beans economic create-template` use different growth/inflation defaults (0%/0% vs 1%/2%). Preflight reports both; set them explicitly. |
| `beans-economic` says a parameter is "inert" | Your config pins that line — a `stream` schedule carries its own growth and end date, so the global setting no longer feeds it. The schedule itself is tested instead: see `income_level`, `income_schedule_growth` and `retirement_date` in the same output. |
| `beans-economic` lists a scenario as "not run" | It needs a fact only you have, such as what a survivor would spend. The table says which. Give it, or leave it: nothing is filled in for you. |
| `beans-economic` will not write over a file | Deliberate. Use a new name, or move the old file yourself. A rerun that would write the same thing is allowed. |
| `beans-economic` warns that a line "grows above inflation" | Your plan is in today's dollars, so its rates exclude inflation. Set the growth to `0%`, or give the reason it outruns prices. |
| `beans: command not found` in Claude's output | `beans` is not on the PATH Claude Code inherits. Check `command -v beans` in the *same shell* you launch `claude` from; if you use a virtualenv, activate it before launching. |
| Claude is importing into the wrong ledger | The skill reports which ledger it resolved during preflight. Set `BEANS_LEDGER`, or tell Claude the path — it passes `beans -f PATH`. |
| `invalid date: '10/02/2026'` | Expected: `beans` accepts only `YYYY-MM-DD`. The skill's `normalize_csv.py` rewrites the file; ask Claude to normalize it first. |
| `column 'date' not found` | Your export uses different header names. The skill's `inspect_csv.py` derives the right `--date-col`/`--desc-col`/`--amount-col` flags from the file. |
| Every amount has the wrong sign | A card export reporting purchases as positive. `--invert` fixes it; the skill detects this and asks you to confirm. |
| Duplicates skipped that you wanted imported | Deduplication keys on `(date, account, amount)`. It is doing its job on an overlapping statement period. If you genuinely want the duplicate, say so — the skill will not pass `--no-dedupe` on its own. |

### Running the skill's helpers by hand

They are ordinary scripts and work outside Claude Code, which is the fastest way
to check whether a problem is the statement or the setup:

```bash
SKILL=~/.claude/skills/beans-import
python3 $SKILL/scripts/inspect_csv.py statement.csv
python3 $SKILL/scripts/normalize_csv.py statement.csv -o work/clean.csv
python3 $SKILL/scripts/triage.py work/prepared.csv

SKILL=~/.claude/skills/beans-report
python3 $SKILL/scripts/preflight.py --months 12       # exit 1 means a blocker
python3 $SKILL/scripts/series.py --months 12 -o work/series.json
python3 $SKILL/scripts/trend.py work/series.json
python3 $SKILL/scripts/period_report.py build --period last-month -o work/report.md
python3 $SKILL/scripts/period_report.py check work/report.md   # after the summary is written

SKILL=~/.claude/skills/beans-economic
python3 $SKILL/scripts/preflight.py                    # what is known vs assumed
python3 $SKILL/scripts/build_config.py answers.json -o plan.md
python3 $SKILL/scripts/sensitivity.py --file plan.md   # what it depends on
python3 $SKILL/scripts/scenarios.py answers.json -o ebs/ebs-2026-11-30
python3 $SKILL/scripts/roll_forward.py roll last.md --to 2027-11-30 -o rolled.md
python3 $SKILL/scripts/check_holdings.py holdings.json --map accounts.json --as-of 2026-11-30
python3 $SKILL/scripts/ebs_report.py --help
```

All of them take `--help`. `preflight.py` is the useful one to run first: it
tells you whether your ledger can support a trend read at all.

---

## 6. What's in the skills

```
.claude/skills/beans-import/
├── SKILL.md                        the workflow and its guardrails
├── references/
│   ├── csv-shapes.md               export shapes and the flags each needs
│   ├── triage-playbook.md          reading confidence vs. basis; the traps
│   ├── recurring-overlap.md        rules that collide with a statement
│   └── command-reference.md        exact flags for the commands used
└── scripts/
    ├── inspect_csv.py              derive the column mapping from a file
    ├── normalize_csv.py            rewrite an export into the shape beans reads
    ├── recur_match.py              find recurring rules a statement duplicates
    └── triage.py                   group uncertain rows by merchant

.claude/skills/beans-report/
├── SKILL.md                        the workflow and its guardrails
├── references/
│   ├── method.md                   reading a series without lying to yourself
│   ├── inference-playbook.md       named patterns and what each implies
│   ├── period-report.md            the report format, and writing its summary
│   └── command-reference.md        the read-only report surface
└── scripts/
    ├── beans_io.py                 read-only command whitelist, periods, money
    ├── period_report.py            build and check the standard period report
    ├── preflight.py                can this ledger support a trend read?
    ├── series.py                   gather N periods into one series
    └── trend.py                    classify drift / step / one-off / …

.claude/skills/beans-economic/
├── SKILL.md                        the workflow and its guardrails
├── references/
│   ├── interview.md                the six lines, and what to ask for each
│   ├── config-format.md            the answers schema and document format
│   ├── sensitivity.md              reading the sweeps; the non-monotonic rate
│   ├── scenarios.md                the standard scenarios; carrying a plan forward
│   └── report.md                   the written report; the check against portable
└── scripts/
    ├── econ_io.py                  read-only whitelist, the ambiguous-rate guard
    ├── preflight.py                what is known before anything is assumed
    ├── build_config.py             answers -> a validated config document, on one basis
    ├── plan_doc.py                 change one thing in a copy of a plan
    ├── sensitivity.py              sweeps, sign-flip boundary, scenario diff
    ├── scenarios.py                the base case and every standard scenario
    ├── roll_forward.py             last year's plan at a new date, and the change
    ├── check_holdings.py           ledger balances against portable's holdings
    └── ebs_report.py               the result as a Markdown report
```

Everything is plain text. Read a `SKILL.md` if you want to know exactly what
Claude has been told to do — and edit it if you want different behaviour. The
scripts are covered by the project's test suite
(`tests/test_skill_scripts.py`, `tests/test_economic_procedures.py`), including the arithmetic behind every trend
classification and the read-only whitelist that keeps `beans-report` from
writing.

For start-to-finish walkthroughs with runnable sample data, see the
[import vignette](vignettes/09-claude-skill.md), the
[reporting vignette](vignettes/10-reporting-skill.md) and the
[economic balance sheet vignette](vignettes/11-economic-skill.md).
