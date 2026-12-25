#!/usr/bin/env python3
"""The standard month-end, quarter-end and year-end report for a beans ledger.

Two subcommands, and a split of labour that is the point of the design:

``build`` writes the whole report except the executive summary: the key
figures, the three statements as of the period end with their comparisons,
ratios and risk measures, budget variance, an optional economic balance
sheet, the data-quality caveats and the commands that reproduce every figure.
It is code, so two runs over the same ledger produce the same document, and
every number in it came from a `beans --json` report or from arithmetic in
this file, which is tested.

``check`` is run after the skill writes the executive summary into the slot
``build`` left for it. It refuses a summary that cites a figure the report does
not contain (no money arithmetic in prose), a summary in the wrong shape, a
missing footer, and any edit to the generated sections (a digest covers them).

    ./period_report.py build --period 2026-11 -o report-2026-11.md
    ./period_report.py build --period 2026-Q3 -o report-2026-Q3.md
    ./period_report.py build --period 2025 --economic plan.md -o report-2025.md
    ./period_report.py check report-2026-11.md

Read-only: every `beans` command goes through ``beans_io``'s whitelist.
The format is specified in ../references/period-report.md.
"""

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import beans_io as bio
import report_charts

FORMAT = "beans-period-report/1.1"
# Reports this `check` still validates: 1.1 added charts, nothing else.
FORMATS = ("beans-period-report/1.0", FORMAT)
SUMMARY_BEGIN = "<!-- beans-report:summary:begin -->"
SUMMARY_END = "<!-- beans-report:summary:end -->"
PLACEHOLDER = ("_Not written yet. The beans-report skill writes this section; "
               "see references/period-report.md._")
CHART_RE = re.compile(r"^<!-- beans-report:chart (\S+) sha256=([0-9a-f]{64}) -->$",
                      re.MULTILINE)
DIGEST_RE = re.compile(r"^<!-- beans-report:digest sha256=([0-9a-f]{64}) -->\n?",
                       re.MULTILINE)
FOOTER = "Not licensed financial advice."
HEADLINE = "**Headline:**"
MAX_FINDINGS = 5

# Accounts that mean "not categorized yet" (shared with preflight.py).
UNCATEGORIZED = ("Expenses:Other", "Expenses:Uncategorized",
                 "Expenses:Misc", "Expenses:Miscellaneous")
UNCATEGORIZED_WARN_PCT = Decimal("12.5")

REPORT_TYPE = {"month": "Month-end", "quarter": "Quarter-end",
               "year": "Year-end"}

SECTIONS = ("1. Executive summary", "2. Key figures", "3. Income statement",
            "4. Balance sheet", "5. Statement of cash flows",
            "6. Ratios and risk", "7. Budget vs actual",
            "8. Economic balance sheet", "9. Data quality and caveats",
            "10. Sources")


class ReportError(Exception):
    """The report cannot be built as asked; the message says why."""


# -- periods -----------------------------------------------------------------

@dataclass(frozen=True)
class Period:
    key: str          # 2026-11, 2026-Q4 or 2026
    grain: str        # month, quarter or year
    start: date
    end: date

    @property
    def label(self) -> str:
        if self.grain == "month":
            return f"{calendar.month_name[self.start.month]} {self.start.year}"
        if self.grain == "quarter":
            return f"Q{self.key[-1]} {self.start.year}"
        return self.key

    def shifted(self, delta: int) -> "Period":
        if self.grain == "year":
            return make_period(str(int(self.key) + delta))
        return make_period(bio.shift(self.key, delta, self.grain))

    def year_ago(self) -> "Period | None":
        """The same period a year earlier; None for a year, whose prior
        period already is the year before."""
        if self.grain == "month":
            return self.shifted(-12)
        if self.grain == "quarter":
            return self.shifted(-4)
        return None


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def make_period(key: str) -> Period:
    if re.fullmatch(r"\d{4}-\d{2}", key):
        year, month = int(key[:4]), int(key[5:])
        if not 1 <= month <= 12:
            raise ReportError(f"no month {month} in {key!r}")
        return Period(key, "month", date(year, month, 1), _month_end(year, month))
    if re.fullmatch(r"\d{4}-Q[1-4]", key):
        year, quarter = int(key[:4]), int(key[-1])
        first = (quarter - 1) * 3 + 1
        return Period(key, "quarter", date(year, first, 1),
                      _month_end(year, first + 2))
    if re.fullmatch(r"\d{4}", key):
        year = int(key)
        return Period(key, "year", date(year, 1, 1), date(year, 12, 31))
    raise ReportError(
        f"unrecognised period {key!r}: use YYYY-MM, YYYY-QN, YYYY, "
        "last-month, last-quarter or last-year")


def resolve_period(spec: str, today: date) -> Period:
    """A period from its key or a relative name. Relative names mean the last
    *complete* period, never the one in progress."""
    if spec == "last-month":
        return make_period(bio.last_complete(today, "month"))
    if spec == "last-quarter":
        return make_period(bio.last_complete(today, "quarter"))
    if spec == "last-year":
        year = today.year if today >= date(today.year, 12, 31) else today.year - 1
        return make_period(str(year))
    return make_period(spec)


def is_complete(period: Period, today: date) -> bool:
    """Complete once its last day is reached: the same rule as
    beans_io.last_complete, so the briefing and the report agree."""
    return today >= period.end


def trailing_start(end: date) -> date:
    """The first day of the twelve calendar months that end with ``end``'s
    month."""
    index = end.year * 12 + (end.month - 1) - 11
    return date(index // 12, index % 12 + 1, 1)


def _month_key(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


# -- number formatting -------------------------------------------------------

def fmt(value, decimals: int) -> str:
    """A money amount with thousands separators, at the ledger's precision."""
    if value is None:
        return "n/a"
    return format(Decimal(bio.money_str(bio.dec(value), decimals)),
                  f",.{decimals}f")


def fmt_change(value, decimals: int) -> str:
    if value is None:
        return "n/a"
    value = Decimal(bio.money_str(value, decimals))
    if value == 0:
        return fmt(0, decimals)
    return ("+" if value > 0 else "-") + fmt(abs(value), decimals)


def pct(value, places: int = 1) -> str:
    if value is None:
        return "n/a"
    return f"{Decimal(str(value)):.{places}f}%"


def share(part: Decimal, whole: Decimal):
    """part as a percentage of whole, to 0.1; None when whole is zero."""
    if not whole:
        return None
    return (part / whole * 100).quantize(Decimal("0.1"))


def ratio(value, places: int = 2) -> str:
    return "n/a" if value is None else f"{Decimal(str(value)):.{places}f}"


def months(value) -> str:
    return "n/a" if value is None else f"{Decimal(str(value)):.1f}"


def table(headers: list[str], rows: list[list[str]], align: str = "") -> str:
    """A markdown table. ``align`` is one letter per column, l or r; by
    default the first column is left-aligned and the rest, figures, right."""
    def line(cells):
        return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"
    align = align or "l" + "r" * (len(headers) - 1)
    rule = "|" + "|".join(":---" if a == "l" else "---:" for a in align) + "|"
    return "\n".join([line(headers), rule] + [line(row) for row in rows])


def bold(cells: list[str]) -> list[str]:
    return [f"**{c}**" if c and c != "n/a" else c for c in cells]


# -- gathering ---------------------------------------------------------------

class Gatherer:
    """Runs the read-only reports and keeps the exact commands, so the
    Sources section can list them."""

    def __init__(self, beans: str, ledger: str | None):
        self.beans, self.ledger = beans, ledger
        self.commands: list[str] = []

    def run(self, argv: list[str], *, required: bool = True):
        command = "beans " + " ".join(argv + ["--json"])
        if command not in self.commands:
            self.commands.append(command)
        try:
            return bio.run_json(argv, beans=self.beans, ledger=self.ledger)
        except bio.BeansCommandError as exc:
            if required:
                raise ReportError(f"`{command}` failed: {exc.stderr or exc}")
            return None

    def span(self, report: str, start: date, end: date, *, required=True):
        return self.run(report.split() + ["--from", start.isoformat(),
                                          "--to", end.isoformat()],
                        required=required)


def has_flows(statement: dict) -> bool:
    """True when an income statement records any income or expense."""
    return bool(statement.get("income") or statement.get("expenses"))


def economic_config_at(path: str, as_of: date, workdir: str) -> str:
    """A copy of an economic config document with its as_of moved to the
    report date. The original is never modified."""
    text = Path(path).read_text(encoding="utf-8")
    pattern = re.compile(r"^(\|\s*as_of\s*\|)\s*[^|\n]*(\|)", re.MULTILINE)
    if not pattern.search(text):
        raise ReportError(f"{path} has no `| as_of | ... |` row in its "
                          "Settings table; is it a beans economic config?")
    copy = Path(workdir) / "economic-as-of.md"
    copy.write_text(pattern.sub(rf"\g<1> {as_of.isoformat()} \g<2>", text, 1),
                    encoding="utf-8")
    return str(copy)


def gather(period: Period, *, today: date, beans: str = "beans",
           ledger: str | None = None, economic: str | None = None,
           allow_partial: bool = False, charts: bool = False) -> dict:
    complete = is_complete(period, today)
    if not complete and not allow_partial:
        raise ReportError(
            f"{period.label} is not over (it ends {period.end.isoformat()}; "
            f"today is {today.isoformat()}). A period report covers a "
            "complete period. Use --period last-month, or pass "
            "--allow-partial to produce one marked PARTIAL.")
    end = period.end if complete else today
    run = Gatherer(beans, ledger)
    config = _read_config(beans, ledger)

    prior = period.shifted(-1)
    year_ago = period.year_ago()
    data: dict = {
        "format": FORMAT,
        "period": {"key": period.key, "grain": period.grain,
                   "label": period.label, "start": period.start.isoformat(),
                   "end": end.isoformat(), "partial": not complete},
        "generated": today.isoformat(),
        "currency": config["currency"],
        "decimals": config["decimals"],
        "ledger": os.path.basename(ledger or os.environ.get("BEANS_LEDGER")
                                   or "~/.beans/ledger.db"),
        "beans_version": _beans_version(beans),
    }

    analysis = run.span("analyze", period.start, end)
    begins = analysis.get("history_begins")
    history = date.fromisoformat(begins) if begins else None
    if history is None:
        raise ReportError("the ledger has no transactions to report on")
    if end < history:
        raise ReportError(f"{period.label} ends before this ledger's history "
                          f"begins ({history.isoformat()})")
    data["history_begins"] = history.isoformat()

    def comparable(other: Period | None):
        if other is None:
            return None
        info = {"key": other.key, "label": other.label,
                "start": other.start.isoformat(), "end": other.end.isoformat()}
        if other.end < history:
            info["coverage"] = "none"
        elif other.start < history:
            info["coverage"] = "partial"
        else:
            info["coverage"] = "full"
        return info

    data["prior"] = comparable(prior)
    data["year_ago"] = comparable(year_ago)

    data["income"] = run.span("report income", period.start, end)
    data["balance"] = run.run(["report", "balance", "--date", end.isoformat()])
    data["cashflow"] = run.span("report cashflow", period.start, end)
    data["analysis"] = analysis

    # A comparison period inside the ledger's history can still hold no
    # income or expense at all: a ledger whose opening balances are dated a
    # month before its first activity, say. Its income statement is all
    # zeros and no baseline, so it is dropped from the flow comparisons; its
    # balance sheet, which the opening balances do make real, is kept.
    if data["prior"]["coverage"] != "none":
        data["prior"]["income"] = run.span("report income", prior.start,
                                           prior.end)
        data["prior"]["balance"] = run.run(
            ["report", "balance", "--date", prior.end.isoformat()])
        data["prior"]["flows"] = has_flows(data["prior"]["income"])
        if data["prior"]["flows"]:
            data["prior"]["analysis"] = run.span("analyze", prior.start,
                                                 prior.end)
    if data["year_ago"] and data["year_ago"]["coverage"] != "none":
        statement = run.span("report income", year_ago.start, year_ago.end)
        if has_flows(statement):
            data["year_ago"]["income"] = statement
        else:
            data["year_ago"]["coverage"] = "none"
            data["year_ago"]["reason"] = "no_flows"

    if period.grain != "year":
        data["trailing"] = run.span("analyze", trailing_start(end), end)
        data["trailing_start"] = trailing_start(end).isoformat()

    # Monthly net income over the twelve months to the period's last complete
    # month: the series the stability measures read. Absent on beans < 1.1.
    last_month = min(_month_key(end), bio.last_complete(today, "month"))
    data["monthly"] = run.run(["report", "trend", "--grain", "month",
                               "--periods", "12", "--end", last_month],
                              required=False)

    if charts:
        # The series the charts plot beyond what the tables use: net worth
        # at 13 month ends (9 quarter ends) to the period end, from the same
        # `report balance` the balance sheet uses, so the points agree with
        # it; and for a quarter report, income and expenses by quarter.
        step, count = (3, 9) if period.grain == "quarter" else (1, 13)
        points = []
        for back in range(count - 1, -1, -1):
            key = bio.shift(_month_key(period.end), -back * step, "month")
            as_of = min(_month_end(int(key[:4]), int(key[5:])), end)
            if as_of < history:
                continue
            sheet = run.run(["report", "balance", "--date", as_of.isoformat()],
                            required=False)
            if sheet is not None:
                points.append({"month": key, "as_of": as_of.isoformat(),
                               "net_worth": sheet["net_worth"]})
        data["networth"] = {"rows": points}
        if period.grain == "quarter":
            data["flow_trend"] = run.run(
                ["report", "trend", "--grain", "quarter", "--periods", "8",
                 "--end", period.key], required=False)

    data["budget"] = run.span("budget report", period.start, end,
                              required=False)
    status = run.run(["status"], required=False) or {}
    data["closed_through"] = status.get("closed_through")
    data["accounts"] = run.run(["account", "list"], required=False) or []

    if economic:
        with tempfile.TemporaryDirectory() as workdir:
            copy = economic_config_at(economic, end, workdir)
            data["economic"] = run.run(["economic", "bs", "--file", copy])
        data["economic_config"] = os.path.basename(economic)
        run.commands[-1] = (f"beans economic bs --file {data['economic_config']}"
                            f" --json   # with as_of set to {end.isoformat()}")
    data["commands"] = run.commands
    return data


def _read_config(beans: str, ledger: str | None) -> dict:
    out = {"currency": "USD", "decimals": 2}
    try:
        text = bio.run_text(["config", "list"], beans=beans, ledger=ledger)
    except bio.BeansCommandError:
        return out
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        if key == "currency" and value:
            out["currency"] = value
        elif key == "decimals" and value.isdigit():
            out["decimals"] = int(value)
    return out


def _beans_version(beans: str) -> str | None:
    if not shutil.which(beans):
        return None
    # A global flag, not a ledger command: it touches nothing.
    out = subprocess.run([beans, "--version"], capture_output=True, text=True)
    return out.stdout.strip().removeprefix("beans ").strip() or None


# -- derived measures (the only arithmetic, and it is tested) ----------------

def _total(statement: dict, key: str) -> Decimal:
    return bio.dec(statement.get(key))


def concentration(data: dict) -> dict:
    income = data["income"]
    total_in = _total(income, "total_income")
    total_out = _total(income, "total_expenses")
    incomes = sorted(((bio.dec(v), k) for k, v in income["income"].items()),
                     reverse=True)
    expenses = sorted(((bio.dec(v), k) for k, v in income["expenses"].items()),
                      reverse=True)
    parked = sum((bio.dec(v) for k, v in income["expenses"].items()
                  if k in UNCATEGORIZED), Decimal(0))
    out = {
        "largest_income": None, "largest_expense": None,
        "top3_expenses_pct": share(sum(a for a, _ in expenses[:3]), total_out)
        if expenses else None,
        "uncategorized": parked,
        "uncategorized_pct": share(parked, total_out),
    }
    if incomes:
        out["largest_income"] = (incomes[0][1], share(incomes[0][0], total_in))
    if expenses:
        out["largest_expense"] = (expenses[0][1], share(expenses[0][0], total_out))
    return out


def stability(data: dict) -> dict | None:
    """Robust spread of monthly net income over the trailing twelve months:
    the median, the median absolute deviation (one bad month cannot inflate
    it), the weakest month and how many months ran at a loss."""
    trend = data.get("monthly")
    rows = [r for r in (trend or {}).get("rows", []) if not r.get("partial")]
    if not rows:
        return None
    nets = [(bio.dec(r["net_income"]), r["period"]) for r in rows]
    values = [v for v, _ in nets]
    ordered = sorted(values)
    mid = len(ordered) // 2
    median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
    deviations = sorted(abs(v - median) for v in values)
    dmid = len(deviations) // 2
    mad = deviations[dmid] if len(deviations) % 2 else \
        (deviations[dmid - 1] + deviations[dmid]) / 2
    low_value, low_period = min(nets)
    return {"months": len(rows), "first": rows[0]["period"],
            "last": rows[-1]["period"], "median": median, "mad": mad,
            "lowest": low_value, "lowest_period": low_period,
            "negative_months": sum(1 for v in values if v < 0)}


def tie_out(data: dict) -> list[str]:
    """Problems with the statements' own arithmetic. Empty when they tie."""
    problems = []
    if not data["balance"].get("balanced", True):
        problems.append("The balance sheet does not balance: the ledger may "
                        "be corrupted. Run `beans report trial`.")
    cf = data["cashflow"]
    nets = sum(bio.dec(cf.get(k)) for k in
               ("net_operating", "net_investing", "net_financing"))
    if nets != bio.dec(cf.get("net_change")):
        problems.append("Operating, investing and financing do not sum to the "
                        "net change in cash.")
    if bio.dec(cf.get("cash_beginning")) + bio.dec(cf.get("net_change")) != \
            bio.dec(cf.get("cash_ending")):
        problems.append("Beginning cash plus the net change does not equal "
                        "ending cash.")
    if bio.dec(cf.get("cash_ending")) != bio.dec(data["analysis"].get("cash")):
        problems.append("Ending cash on the cash-flow statement differs from "
                        "cash on the balance sheet date.")
    return problems


def caveats(data: dict) -> list[str]:
    period = data["period"]
    notes = []
    if period["partial"]:
        notes.append(f"**PARTIAL period.** {period['label']} is not over: "
                     f"figures run to {period['end']} only and are not "
                     "comparable with whole periods.")
    closed = data.get("closed_through")
    if closed and closed >= period["end"]:
        notes.append(f"The books are closed through {closed}: this period's "
                     "figures are locked.")
    elif period["partial"]:
        notes.append("The books are open: figures will change as the period "
                     "goes on.")
    else:
        notes.append("The books are open for this period: its figures can "
                     "still change. Close them with "
                     f"`beans period close {period['end']}` once reconciled.")
    notes.extend(tie_out(data))
    if data["history_begins"] > period["start"]:
        notes.append(f"The ledger's history begins {data['history_begins']}, "
                     "partway through this period: monthly averages, the "
                     "savings rate and runway cover "
                     f"{data['history_begins']} to {period['end']} only.")
    for name in ("prior", "year_ago"):
        other = data.get(name)
        if other and other["coverage"] == "none":
            why = ("the ledger records no income or expenses in it"
                   if other.get("reason") == "no_flows"
                   else "it predates the ledger's history")
            notes.append(f"No comparison with {other['label']}: {why}.")
        elif other and other.get("flows") is False:
            notes.append(f"{other['label']} records no income or expenses, so "
                         "it is compared on the balance sheet only.")
        elif other and other["coverage"] == "partial":
            notes.append(f"{other['label']} is only partly covered by the "
                         f"ledger (history begins {data['history_begins']}); "
                         "compare with care.")
    if data.get("trailing", {}).get("rate_start"):
        notes.append("Trailing twelve-month rates cover "
                     f"{data['trailing']['rate_start']} onward only: the "
                     "ledger has less than a year of history.")
    conc = concentration(data)
    if conc["uncategorized_pct"] is not None and \
            conc["uncategorized_pct"] >= UNCATEGORIZED_WARN_PCT:
        notes.append(f"{pct(conc['uncategorized_pct'])} of this period's "
                     "expenses are uncategorized; expense lines understate "
                     "whatever is hiding there.")
    current_liabilities = {a["name"] for a in data.get("accounts", [])
                           if a.get("type") == "liability"
                           and a.get("liquidity") == "current"}
    if any(name in current_liabilities and bio.dec(v) < 0
           for name, v in data["cashflow"].get("financing", {}).items()):
        notes.append("Spending charged to a credit card reaches the cash-flow "
                     "statement when the card is paid, as a financing "
                     "outflow, so operating cash flow excludes it. Tag the "
                     "card `--cashflow operating` to count it there.")
    if period["grain"] == "month":
        notes.append("One month's savings rate and runway can swing on a "
                     "single large bill, so the key figures use the trailing "
                     "twelve months for both.")
    if "economic" in data:
        notes.append("The economic balance sheet rests on assumptions, not "
                     "the ledger: see its assumptions table.")
    if not data.get("monthly"):
        notes.append("Monthly stability measures are unavailable: they need "
                     "`beans report trend` (beans 1.1 or later).")
    if data.get("charts_note"):
        notes.append(data["charts_note"])
    return notes


# -- rendering ---------------------------------------------------------------

def render(data: dict, charts: list[dict] | None = None) -> str:
    """The report text. `charts` are the chart files written beside it, as
    {"section", "path", "title", "sha256"}: each is linked at the top of its
    section, above the table it summarises, with its hash, so the digest
    covers the charts too."""
    d = data["decimals"]

    def figure(n: int) -> list[str]:
        lines = []
        for chart in charts or []:
            if chart["section"] == n:
                lines += [f"![{chart['title']}]({chart['path']})",
                          f"<!-- beans-report:chart {chart['path']} "
                          f"sha256={chart['sha256']} -->", ""]
        return lines

    period = data["period"]
    title = f"# {REPORT_TYPE[period['grain']]} financial report — {period['label']}"
    if period["partial"]:
        title += f" (PARTIAL, through {period['end']})"
    parts = [title, "", _render_header(data), ""]

    parts += [f"## {SECTIONS[0]}", "", SUMMARY_BEGIN, PLACEHOLDER, SUMMARY_END, ""]
    parts += [f"## {SECTIONS[1]}", ""] + figure(2) + [
        _render_key_figures(data, d), ""]
    parts += [f"## {SECTIONS[2]}", ""] + figure(3) + [
        _render_income(data, d), ""]
    parts += [f"## {SECTIONS[3]}", "", _render_balance(data, d), ""]
    parts += [f"## {SECTIONS[4]}", ""] + figure(5) + [
        _render_cashflow(data, d), ""]
    parts += [f"## {SECTIONS[5]}", "", _render_ratios(data, d), ""]
    parts += [f"## {SECTIONS[6]}", ""] + figure(7) + [
        _render_budget(data, d), ""]
    parts += [f"## {SECTIONS[7]}", "", _render_economic(data, d), ""]
    parts += [f"## {SECTIONS[8]}", ""]
    parts += [f"- {note}" for note in caveats(data)] + [""]
    parts += [f"## {SECTIONS[9]}", "",
              "Every figure above comes from these read-only commands, run "
              f"against `{data['ledger']}`, or from arithmetic on them in "
              "`period_report.py`:", "", "```sh"] + data["commands"] + ["```", ""]
    parts += ["---", "", FOOTER, ""]
    text = "\n".join(parts)
    return text + digest_line(text)


def _render_header(data: dict) -> str:
    period = data["period"]
    rows = [["Period", f"{period['label']} ({period['start']} to {period['end']})"
             + (" — PARTIAL" if period["partial"] else "")]]
    comparisons = []
    if data["prior"] and data["prior"]["coverage"] != "none":
        comparisons.append(f"{data['prior']['label']} (prior period"
                           + ("" if data["prior"].get("flows", True)
                              else ", balance sheet only") + ")")
    if data["year_ago"] and data["year_ago"]["coverage"] != "none":
        comparisons.append(f"{data['year_ago']['label']} (same period last year)")
    rows.append(["Compared with", "; ".join(comparisons) or "none available"])
    rows.append(["Currency", data["currency"]])
    closed = data.get("closed_through")
    rows.append(["Books", f"closed through {closed}"
                 if closed and closed >= period["end"] else "open"])
    rows.append(["Ledger", f"`{data['ledger']}`"])
    rows.append(["Generated", f"{data['generated']} with beans "
                 f"{data.get('beans_version') or '(unknown version)'}"])
    rows.append(["Format", FORMAT])
    return table(["Report", ""], rows, "ll")


def _render_key_figures(data: dict, d: int) -> str:
    inc, an = data["income"], data["analysis"]
    trailing = data.get("trailing")
    prior = data.get("prior") or {}
    rows = [
        ["Income", fmt(inc["total_income"], d), "this period"],
        ["Expenses", fmt(inc["total_expenses"], d), "this period"],
        ["Net income", fmt(inc["net_income"], d), "this period"],
        ["Savings rate", pct(an.get("savings_rate_pct")), "this period"],
    ]
    if trailing:
        rows.append(["Savings rate", pct(trailing.get("savings_rate_pct")),
                     "trailing 12 months"])
    rows.append(["Net worth", fmt(an["net_worth"], d),
                 f"as of {data['period']['end']}"])
    if "balance" in prior:
        change = bio.dec(an["net_worth"]) - bio.dec(prior["balance"]["net_worth"])
        rows.append(["Change in net worth", fmt_change(change, d),
                     f"since {prior['end']}"])
    rows.append(["Cash and equivalents", fmt(an["cash"], d),
                 f"as of {data['period']['end']}"])
    runway = trailing if trailing else an
    rows.append(["Liquidity runway", f"{months(runway.get('liquidity_months'))} "
                 "months", "trailing 12-month expenses" if trailing
                 else "this period's expenses"])
    rows.append(["Debt / assets", pct(an.get("debt_to_assets_pct")),
                 f"as of {data['period']['end']}"])
    return table(["Measure", "Value", "Basis"], rows, "lrl")


def _lines(statements: list[dict | None], section: str) -> list[str]:
    names: list[str] = []
    for statement in statements:
        for name in (statement or {}).get(section, {}):
            if name not in names:
                names.append(name)
    return sorted(names)


def _render_income(data: dict, d: int) -> str:
    current = data["income"]
    columns = [("current", current, None)]
    for name in ("prior", "year_ago"):
        other = data.get(name)
        if other and other["coverage"] != "none" and other.get("flows", True):
            columns.append((name, other["income"], other["label"]))
    headers = ["Account", data["period"]["label"], "% of income"]
    for _, _, label in columns[1:]:
        headers += [label, "Change"]
    total_income = _total(current, "total_income")

    def row(label, key=None, section=None, emphasis=False):
        def amount(statement):
            if section:
                return bio.dec(statement[section].get(key))
            return _total(statement, key)
        now = amount(current)
        cells = [label, fmt(now, d),
                 pct(share(now, total_income)) if total_income else "n/a"]
        for _, statement, _ in columns[1:]:
            then = amount(statement)
            cells += [fmt(then, d), fmt_change(now - then, d)]
        return bold(cells) if emphasis else cells

    blank = [""] * len(headers)
    rows = [bold(["Income"]) + [""] * (len(headers) - 1)]
    statements = [s for _, s, _ in columns]
    rows += [row(name, name, "income") for name in _lines(statements, "income")]
    rows.append(row("Total income", "total_income", emphasis=True))
    rows.append(blank)
    rows.append(bold(["Expenses"]) + [""] * (len(headers) - 1))
    rows += [row(name, name, "expenses") for name in _lines(statements, "expenses")]
    rows.append(row("Total expenses", "total_expenses", emphasis=True))
    rows.append(blank)
    rows.append(row("Net income", "net_income", emphasis=True))
    return table(headers, rows)


def _render_balance(data: dict, d: int) -> str:
    current = data["balance"]
    prior = (data.get("prior") or {}).get("balance")
    headers = ["Line", data["period"]["end"]]
    if prior:
        headers += [data["prior"]["end"], "Change"]

    def row(label, now, then=None, emphasis=False):
        cells = [label, fmt(now, d)]
        if prior:
            cells += [fmt(then, d), fmt_change(bio.dec(now) - bio.dec(then), d)]
        return bold(cells) if emphasis else cells

    def group(section, title=None, total_key=None):
        out = []
        if title:
            out.append([f"*{title}*"] + [""] * (len(headers) - 1))
        names = sorted(set(current.get(section, {})) |
                       set((prior or {}).get(section, {})))
        for name in names:
            out.append(row(name, bio.dec(current.get(section, {}).get(name)),
                           bio.dec((prior or {}).get(section, {}).get(name))))
        if total_key:
            out.append(row(f"{title} total", current.get(total_key),
                           (prior or {}).get(total_key)))
        return out

    rows = [bold(["Assets"]) + [""] * (len(headers) - 1)]
    if current.get("classified"):
        rows += group("assets_current", "Current assets", "total_assets_current")
        rows += group("assets_noncurrent", "Non-current assets",
                      "total_assets_noncurrent")
    else:
        rows += group("assets")
    rows.append(row("Total assets", current["total_assets"],
                    (prior or {}).get("total_assets"), True))
    rows.append(bold(["Liabilities"]) + [""] * (len(headers) - 1))
    if current.get("classified"):
        rows += group("liabilities_current", "Current liabilities",
                      "total_liabilities_current")
        rows += group("liabilities_noncurrent", "Non-current liabilities",
                      "total_liabilities_noncurrent")
    else:
        rows += group("liabilities")
    rows.append(row("Total liabilities", current["total_liabilities"],
                    (prior or {}).get("total_liabilities"), True))
    rows.append(bold(["Equity"]) + [""] * (len(headers) - 1))
    rows += group("equity")
    rows.append(row("Retained earnings", current["retained_earnings"],
                    (prior or {}).get("retained_earnings")))
    rows.append(row("Total equity", current["total_equity"],
                    (prior or {}).get("total_equity"), True))
    rows.append(row("Net worth", current["net_worth"],
                    (prior or {}).get("net_worth"), True))
    return table(headers, rows)


def _render_cashflow(data: dict, d: int) -> str:
    cf = data["cashflow"]
    rows = []
    for section, title in (("operating", "Operating activities"),
                           ("investing", "Investing activities"),
                           ("financing", "Financing activities")):
        rows.append([f"*{title}*", ""])
        rows += [[name, fmt(value, d)]
                 for name, value in sorted(cf.get(section, {}).items())]
        rows.append(bold([f"Net cash from {section} activities",
                          fmt(cf[f"net_{section}"], d)]))
    rows.append(bold(["Net change in cash", fmt(cf["net_change"], d)]))
    rows.append(["Cash at beginning of period", fmt(cf["cash_beginning"], d)])
    rows.append(bold(["Cash at end of period", fmt(cf["cash_ending"], d)]))
    tied = "Ties out: beginning cash plus the net change equals ending cash, " \
           "which equals cash on the balance sheet." if not tie_out(data) \
        else "**Does not tie out — see section 9.**"
    return table(["Line", "Amount"], rows) + "\n\n" + tied


def _render_ratios(data: dict, d: int) -> str:
    an = data["analysis"]
    trailing = data.get("trailing")
    prior = (data.get("prior") or {}).get("analysis")
    headers = ["Measure", "This period"]
    if trailing:
        headers.append("Trailing 12 months")
    if prior:
        headers.append(data["prior"]["label"])
    sources = [an] + ([trailing] if trailing else []) + ([prior] if prior else [])
    measures = (("Savings rate", "savings_rate_pct", pct),
                ("Liquidity runway (months)", "liquidity_months", months),
                ("Current ratio", "current_ratio", ratio),
                ("Quick ratio", "quick_ratio", ratio),
                ("Debt / assets", "debt_to_assets_pct", pct),
                ("Debt / annual income", "debt_to_annual_income_pct", pct))
    rows = [[label] + [render_(s.get(key)) for s in sources]
            for label, key, render_ in measures]
    out = [table(headers, rows), "",
           "Runway is cash divided by average monthly expenses over the "
           "column's span. Position ratios (current, quick, debt) are as of "
           "each span's end.", "", "**Concentration and stability**", ""]

    conc = concentration(data)
    risk = []
    if conc["largest_income"]:
        name, p = conc["largest_income"]
        risk.append(["Largest income source", f"{name}: {pct(p)} of income"])
    if conc["largest_expense"]:
        name, p = conc["largest_expense"]
        risk.append(["Largest expense", f"{name}: {pct(p)} of expenses"])
        risk.append(["Three largest expenses", f"{pct(conc['top3_expenses_pct'])}"
                     " of expenses"])
    risk.append(["Uncategorized expenses",
                 f"{fmt(conc['uncategorized'], d)} "
                 f"({pct(conc['uncategorized_pct'])} of expenses)"])
    stable = stability(data)
    if stable:
        span = f"{stable['months']} months, {stable['first']} to {stable['last']}"
        risk.append(["Median monthly net income", f"{fmt(stable['median'], d)}"
                     f" ({span})"])
        risk.append(["Typical deviation (MAD)", fmt(stable["mad"], d)])
        risk.append(["Weakest month", f"{fmt(stable['lowest'], d)} "
                     f"({stable['lowest_period']})"])
        risk.append(["Months with negative net income",
                     f"{stable['negative_months']} of {stable['months']}"])
    out.append(table(["Measure", "Value"], risk, "ll"))
    return "\n".join(out)


def _render_budget(data: dict, d: int) -> str:
    budget = data.get("budget")
    if not budget or not budget.get("rows"):
        return "No budgets are set for this period."
    rows = []
    for item in sorted(budget["rows"], key=lambda r: (r["type"], r["account"])):
        rows.append([item["account"], item["type"], fmt(item["budget"], d),
                     fmt(item["actual"], d), fmt_change(bio.dec(item["remaining"]), d),
                     pct(item.get("pct_used"))])
    rows.append(bold(["Total expenses", "expense",
                      fmt(budget["total_expense_budget"], d),
                      fmt(budget["total_expense_actual"], d),
                      fmt_change(bio.dec(budget["total_expense_budget"])
                                 - bio.dec(budget["total_expense_actual"]), d),
                      pct(share(bio.dec(budget["total_expense_actual"]),
                                bio.dec(budget["total_expense_budget"])))]))
    return table(["Account", "Type", "Budget", "Actual", "Remaining", "Used"],
                 rows, "llrrrr") + ("\n\nRemaining is budget minus actual: negative means "
                          "over budget for expenses, ahead of plan for income.")


def _render_economic(data: dict, d: int) -> str:
    econ = data.get("economic")
    if not econ:
        return ("Not included. Pass `--economic CONFIG` with a `beans economic` "
                "config document to add it; once a year is usually enough, "
                "because on unchanged assumptions it moves only as net worth "
                "does.")
    lines = [("Financial capital (assets)", "financial_capital"),
             ("Human capital", "human_capital"),
             ("Pension and other benefits", "other_benefits"),
             ("Total economic assets", "total_economic_assets"),
             ("Financial liabilities", "financial_liabilities"),
             ("Future consumption", "future_consumption"),
             ("Bequests and other obligations", "other_obligations"),
             ("Total economic liabilities", "total_economic_liabilities"),
             ("Accounting net worth", "accounting_net_worth"),
             ("Economic net worth", "economic_net_worth")]
    rows = [bold([label, fmt(econ.get(key), d)]) if key.startswith(("total", "economic"))
            else [label, fmt(econ.get(key), d)] for label, key in lines]
    assumptions = [
        ["As of", str(econ.get("as_of"))],
        ["Config", f"`{data.get('economic_config')}`"],
        ["Discount rate", pct(econ.get("discount_rate_pct"), 2)],
        ["Income growth", pct(econ.get("income_growth_pct"), 2)],
        ["Inflation", pct(econ.get("inflation_pct"), 2)],
        ["Working horizon (months)", str(econ.get("work_months"))],
        ["Living horizon (months)", str(econ.get("live_months"))],
        ["Monthly income basis", fmt(econ.get("monthly_income_basis"), d)],
        ["Monthly spending basis", fmt(econ.get("monthly_expense_basis"), d)],
    ]
    # beans 1.5 and later say what an estimated line leaves out, and why.
    for split in econ.get("run_rate_accounts", {}).values():
        assumptions += [[f"Left out: {row['account']} ({row['why']})",
                         fmt(row["monthly"], d)] for row in split["left_out"]]
    return (table(["Line", "Amount"], rows) + "\n\n*Assumptions*\n\n"
            + table(["Assumption", "Value"], assumptions, "lr"))


# -- the summary slot and the check ------------------------------------------

def _without_summary(text: str) -> str:
    begin, end = text.find(SUMMARY_BEGIN), text.find(SUMMARY_END)
    if begin == -1 or end == -1 or end < begin:
        return text
    return text[: begin + len(SUMMARY_BEGIN)] + "\n" + text[end:]


def _digest(text: str) -> str:
    body = DIGEST_RE.sub("", _without_summary(text)).rstrip()
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def digest_line(text: str) -> str:
    return f"<!-- beans-report:digest sha256={_digest(text)} -->\n"


FIGURE_RE = re.compile(r"(?<![\w.])[-+−]?\$?(?:\d{1,3}(?:,\d{3})+|\d+)"
                       r"(?:\.\d+)?%?(?![\w])")


def figures(text: str) -> set[str]:
    """Numbers that read as figures: anything with a decimal point, a
    thousands separator or a percent sign. Plain integers (years, counts, day
    numbers) are not figures. Sign, currency symbol and separators are
    dropped, so `+1,086.00` and `$1086.00` are the same figure."""
    out = set()
    for token in FIGURE_RE.findall(text):
        if not any(mark in token for mark in ".,%"):
            continue
        out.add(token.lstrip("+-−$").replace(",", ""))
    return out


def _json_figures(path: str) -> set[str]:
    def walk(value, acc):
        if isinstance(value, dict):
            for v in value.values():
                walk(v, acc)
        elif isinstance(value, list):
            for v in value:
                walk(v, acc)
        elif isinstance(value, (int, float, str)) and not isinstance(value, bool):
            acc |= figures(str(value))
            if isinstance(value, (int, float)):
                acc |= figures(f"{value}%")
    acc: set[str] = set()
    walk(json.loads(Path(path).read_text(encoding="utf-8")), acc)
    return acc | {f.rstrip("%") for f in acc}


def check(text: str, extra_sources: list[str] = (),
          report_dir: str | None = None) -> list[str]:
    """Problems with a report, or [] if it may be handed over. With
    `report_dir`, the folder the report is in, each chart it links is also
    checked against the hash `build` recorded."""
    problems = []
    if not any(f in text for f in FORMATS):
        problems.append(f"not a {FORMAT} document")
        return problems
    if text.count(SUMMARY_BEGIN) != 1 or text.count(SUMMARY_END) != 1:
        problems.append("the executive summary markers are missing or "
                        "duplicated; regenerate the report with `build`")
        return problems
    match = DIGEST_RE.search(text)
    if not match:
        problems.append("the digest line is missing; regenerate the report "
                        "with `build`")
    elif match.group(1) != _digest(text):
        problems.append("a generated section was edited. Only the executive "
                        "summary may change; regenerate with `build` and "
                        "rewrite the summary")

    begin = text.index(SUMMARY_BEGIN) + len(SUMMARY_BEGIN)
    summary = text[begin: text.index(SUMMARY_END)].strip()
    if not summary or PLACEHOLDER in summary:
        problems.append("the executive summary has not been written")
        return problems
    headline = [line for line in summary.splitlines()
                if line.startswith(HEADLINE)]
    if len(headline) != 1 or not headline[0][len(HEADLINE):].strip():
        problems.append(f"the summary needs exactly one `{HEADLINE} ...` line")
    findings = re.findall(r"^\d+\.\s+\S", summary, re.MULTILINE)
    if not 1 <= len(findings) <= MAX_FINDINGS:
        problems.append(f"the summary needs 1 to {MAX_FINDINGS} numbered "
                        f"findings; it has {len(findings)}")

    citable = figures(_without_summary(text))
    citable |= {f.rstrip("%") for f in citable}
    for source in extra_sources:
        citable |= _json_figures(source)
    for figure in sorted(figures(summary)):
        if figure not in citable and figure.rstrip("%") not in citable:
            problems.append(f"the summary cites {figure}, which appears "
                            "nowhere in the report: cite a figure the report "
                            "shows instead of computing one")
    if FOOTER not in _without_summary(text):
        problems.append(f"the footer `{FOOTER}` is missing")
    if report_dir is not None:
        for path, digest in CHART_RE.findall(_without_summary(text)):
            chart = Path(report_dir) / path
            if not chart.is_file():
                problems.append(f"the chart {path} is missing; keep the "
                                "charts folder beside the report, or rebuild")
            elif hashlib.sha256(chart.read_bytes()).hexdigest() != digest:
                problems.append(f"the chart {path} has changed since the "
                                "report was built; rebuild the report")
    return problems


# -- charts ------------------------------------------------------------------

def chart_dir(report: Path) -> Path:
    """Where a report's charts go: `report-2026-11.md` ->
    `report-2026-11-charts/`, beside it."""
    return report.with_name(report.stem + "-charts")


def make_charts(data: dict, report: Path, *, beans: str = "beans") -> list:
    """Draw the report's charts into its charts folder and return what
    `render` needs to link them. If this beans cannot draw charts, the
    report is built without them and section 9 says why."""
    folder = chart_dir(report)
    drawn = []
    for section, name, spec in report_charts.period_specs(data):
        try:
            drawn.append((section, name, spec["title"],
                          report_charts.render_svg(spec, beans=beans)))
        except bio.BeansCommandError as exc:
            data["charts_note"] = (
                "Charts are omitted: drawing them needs `beans chart render` "
                f"(beans {report_charts.MIN_BEANS} or later), which failed: "
                f"{(exc.stderr or str(exc)).strip()[:200]}")
            return []
    if not drawn:
        return []
    # A rebuild replaces the charts; a stale one must not linger.
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("[0-9][0-9]-*.svg"):
        old.unlink()
    out = []
    for number, (section, name, title, svg) in enumerate(drawn, start=1):
        filename = f"{number:02d}-{name}.svg"
        (folder / filename).write_text(svg, encoding="utf-8", newline="\n")
        out.append({"section": section, "title": title,
                    "path": f"{folder.name}/{filename}",
                    "sha256": hashlib.sha256(svg.encode("utf-8")).hexdigest()})
    return out


# -- command line ------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build or check the standard beans period report.")
    sub = parser.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build", help="write the report (all but the summary)")
    b.add_argument("--period", "-p", required=True,
                   help="YYYY-MM, YYYY-QN, YYYY, last-month, last-quarter "
                        "or last-year")
    b.add_argument("--economic", metavar="CONFIG",
                   help="a `beans economic` config document; adds section 8, "
                        "valued as of the period end")
    b.add_argument("--allow-partial", action="store_true",
                   help="report a period still in progress, marked PARTIAL")
    b.add_argument("--as-of", metavar="YYYY-MM-DD", help="override today")
    b.add_argument("--file", "-f", metavar="PATH", help="ledger file")
    b.add_argument("--beans", default="beans")
    b.add_argument("-o", "--out", metavar="PATH", help="default: stdout")
    b.add_argument("--facts", metavar="PATH",
                   help="also write the gathered reports as JSON")
    b.add_argument("--no-charts", action="store_true",
                   help="leave the charts out (they are written to a "
                        "<report>-charts folder beside the report, and only "
                        "with -o)")

    c = sub.add_parser("check", help="validate a report and its summary")
    c.add_argument("report")
    c.add_argument("--source", action="append", default=[], metavar="JSON",
                   help="a trend.py or series.py output whose figures the "
                        "summary may also cite (repeatable)")
    return parser


def _default(value):
    if isinstance(value, (date, Decimal)):
        return str(value)
    raise TypeError(type(value).__name__)


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.command == "check":
        text = Path(args.report).read_text(encoding="utf-8")
        problems = check(text, args.source,
                         report_dir=str(Path(args.report).parent))
        for problem in problems:
            print(f"✗ {problem}")
        if not problems:
            print(f"✓ {args.report} is a valid period report")
        return 1 if problems else 0

    today = (datetime.strptime(args.as_of, "%Y-%m-%d").date()
             if args.as_of else date.today())
    want_charts = bool(args.out) and not args.no_charts
    try:
        period = resolve_period(args.period, today)
        data = gather(period, today=today, beans=args.beans, ledger=args.file,
                      economic=args.economic, allow_partial=args.allow_partial,
                      charts=want_charts)
    except ReportError as exc:
        print(f"period_report: {exc}", file=sys.stderr)
        return 2
    charts = (make_charts(data, Path(args.out), beans=args.beans)
              if want_charts else None)
    text = render(data, charts)
    if args.facts:
        Path(args.facts).write_text(json.dumps(data, indent=2, default=_default)
                                    + "\n", encoding="utf-8")
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}: {data['period']['label']}"
              + (" (PARTIAL)" if data["period"]["partial"] else "")
              + ". Next: write the executive summary, then run "
              f"`period_report.py check {args.out}`.")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
