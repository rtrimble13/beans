#!/usr/bin/env python3
"""The economic balance sheet as a report a reviewer checks and a client keeps.

Every figure in it is read from a tool's output: the base case is valued again
here, and the scenarios, the sensitivity report and the change since last time
come from the files their scripts wrote. If any of them describes another
document, or other books, the report is refused.

What a tool cannot know comes from a notes file: which assets are not meant to
be sold, which balances are estimates, the questions the results raise, and who
prepared and reviewed it. A figure typed into those notes is refused unless the
report already has it.

    ./ebs_report.py ebs-2026-11-30-base.md \\
        --scenarios ebs-2026-11-30-scenarios.json \\
        --sensitivity ebs-2026-11-30-sensitivity.json \\
        --notes notes.json -f ledger.db -o ebs-2026-11-30-report.md

An update adds `--change`, from `roll_forward.py explain`. An existing report is
never overwritten. Run again with nothing changed, it says so and writes
nothing, which is how a reviewer proves the report still matches its files.
What is left out can have a size, which no output has. It is then given apart,
as an amount with its source, and never inside a sentence.

The notes are described in `references/report.md`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

import econ_io as eio
import plan_doc
import sensitivity

FORMAT = "beans-economic-report/1.0"
DISCLAIMER = ("This is a planning estimate and not a prediction. Only the "
              "balances come from records. It is not a statement of net worth "
              "for a lender.")
FOOTER = "Not licensed financial advice."
LINE_NAMES = {"income": "Income from work", "consumption": "Spending",
              "pension": "Pensions and benefits",
              "inheritance": "Expected inheritance", "bequest": "Bequests",
              "other": "Other obligations"}
CHANGE_NAMES = {"human_capital": "future income",
                "future_consumption": "future spending",
                "other_benefits": "benefits",
                "other_obligations": "other obligations",
                "financial_capital": "assets",
                "financial_liabilities": "debts"}
NOTE_KEYS = {"household", "not_for_sale", "conditional",
             "estimated_balances", "left_out", "questions", "prepared_by",
             "prepared_on", "reviewed_by", "reviewed_on", "sop_version"}
QUESTIONS = {"financial_plan": "For the financial plan",
             "investment_policy": "For the investment policy statement"}
LEFT_OUT_KEYS = {"what", "amount", "every", "source"}
EVERY = {"once": "once", "month": "a month", "year": "a year"}
TOP_DRIVERS = 3


class ReportError(Exception):
    """The report cannot be written as asked. The message says why."""


# -- figures -----------------------------------------------------------------

def fmt(value) -> str:
    return f"{Decimal(str(value)):,}"


def signed(value) -> str:
    return f"{Decimal(str(value)):+,}"


def _text(value) -> str:
    """Notes go into paragraphs and tables: one line, and no pipes."""
    return " ".join(str(value).replace("|", "/").split())


def check_typed(notes: list[str], report: str) -> None:
    """A figure in a note has to be one the report already gives, exactly or
    to the nearest whole unit."""
    known = eio.figures(report)
    known |= {value.to_integral_value() for value in known}
    for text in notes:
        stray = sorted(eio.figures(text) - known)
        if stray:
            raise ReportError(
                f"the note {text!r} gives a figure that no output has: "
                f"{', '.join(map(str, stray))}. Every figure comes from a "
                "tool: cite one the report gives, or say it in words. For "
                "something left out, give `what`, `amount`, `every` and "
                "`source` apart")


# -- inputs ------------------------------------------------------------------

def _json(path: str, report: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReportError(f"{path} is not JSON ({exc})")
    if not isinstance(data, dict) or (report and data.get("report") != report):
        raise ReportError(f"{path} is not a {report or 'notes'} file")
    return data


def read_notes(path: str | None) -> dict:
    notes = _json(path, "") if path else {}
    unknown = set(notes) - NOTE_KEYS
    if unknown:
        raise ReportError(f"unknown note(s): {', '.join(sorted(unknown))}. "
                          f"Expected any of: {', '.join(sorted(NOTE_KEYS))}")
    unknown = set(notes.get("questions") or {}) - set(QUESTIONS)
    if unknown:
        raise ReportError(f"questions: expected {' or '.join(QUESTIONS)}, not "
                          f"{', '.join(sorted(unknown))}")
    for key in ("prepared_on", "reviewed_on"):
        if notes.get(key):
            try:
                notes[key] = date.fromisoformat(str(notes[key]))
            except ValueError:
                raise ReportError(f"{key}: {notes[key]!r} is not a YYYY-MM-DD "
                                  "date")
    return notes


def sized(row: dict) -> str:
    """What is left out, with how large it is and who says so."""
    unknown = set(row) - LEFT_OUT_KEYS
    if unknown:
        raise ReportError(f"left_out: unknown key(s) "
                          f"{', '.join(sorted(unknown))}. Expected "
                          f"{', '.join(sorted(LEFT_OUT_KEYS))}")
    what = _text(row.get("what") or "")
    if not what or not row.get("source"):
        raise ReportError("left_out: an amount needs `what` it is and its "
                          "`source`")
    if row.get("every") not in EVERY:
        raise ReportError(f"left_out, {what!r}: `every` must be "
                          f"{', '.join(EVERY)}")
    try:
        amount = Decimal(str(row.get("amount")).replace(",", ""))
    except InvalidOperation:
        amount = Decimal("NaN")
    if not amount.is_finite() or amount <= 0:
        raise ReportError(f"left_out, {what!r}: {row.get('amount')!r} is not "
                          "an amount")
    return (f"**{what}:** {amount:,f} {EVERY[row['every']]}, not counted "
            f"above. Source: {_text(row['source']).rstrip('.')}.")


def skill_digest() -> str:
    """Identifies the skill as installed: it has no version of its own."""
    root = Path(__file__).resolve().parent.parent
    digest = hashlib.sha256()
    for path in sorted([root / "SKILL.md", *root.glob("references/*.md"),
                        *root.glob("scripts/*.py")]):
        digest.update(f"{path.relative_to(root)}\0".encode())
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


def gather(args) -> dict:
    """Every input, checked to be about this document and these books."""
    base = eio.run_plan(args.config, beans=args.beans, ledger=args.ledger)
    sha, worth = eio.sha256(args.config), base["economic_net_worth"]
    scenarios = _json(args.scenarios, "beans-economic/scenarios")
    sensitivity = _json(args.sensitivity, "beans-economic/sensitivity")
    change = (_json(args.change, "beans-economic/change") if args.change
              else None)

    def same(path: str, found_sha: str | None, found_worth: str) -> None:
        if found_sha != sha:
            raise ReportError(f"{path} was made from another document than "
                              f"{args.config}: make it again")
        if found_worth != worth:
            raise ReportError(
                f"{path} has an economic net worth of {found_worth} for "
                f"{args.config}, and the books now give {worth}: make it "
                "again")

    same(args.scenarios, scenarios["base"]["sha256"],
         scenarios["base"]["economic_net_worth"])
    same(args.sensitivity, sensitivity.get("config_sha256"),
         sensitivity["base"]["economic_net_worth"])
    if change:
        same(args.change, change["new"]["sha256"],
             change["new"]["economic_net_worth"])
        if not change["adds_up"]:
            raise ReportError(f"the parts in {args.change} do not add up")
    folder = os.path.dirname(args.scenarios)
    for row in scenarios["scenarios"]:
        if row["status"] != "run":
            continue
        path = os.path.join(folder, row["document"])
        if not os.path.exists(path) or eio.sha256(path) != row["sha256"]:
            raise ReportError(f"{path} is missing, or has changed since it "
                              "was valued: run the scenarios again")
        if not row["adds_up"]:
            raise ReportError(f"the lines of {row['label']} do not add up")
    return {
        "base": base, "scenarios": scenarios, "sensitivity": sensitivity,
        "change": change, "notes": read_notes(args.notes),
        "plan": plan_doc.Plan(Path(args.config).read_text(encoding="utf-8")),
        "document": os.path.basename(args.config), "sha256": sha,
        "sheet": eio.run_json(["report", "balance", "--date", base["as_of"]],
                              beans=args.beans, ledger=args.ledger),
        "meta": eio.read_config_meta(args.beans, args.ledger),
        "version": eio.version(args.beans),
    }


# -- sections ----------------------------------------------------------------

def _listed(names: list, accounts: dict, key: str) -> list[str]:
    """The accounts a note names, a parent standing for those under it."""
    out = []
    for name in names:
        found = [account for account in accounts if
                 (account.lower() + ":").startswith(name.lower() + ":")]
        if not found:
            raise ReportError(f"{key}: no balance under {name!r}")
        out += found
    return out


def statement(data: dict) -> list[str]:
    base, notes, sheet = data["base"], data["notes"], data["sheet"]
    estimated = notes.get("estimated_balances") or {}
    if not isinstance(estimated, dict):
        raise ReportError("estimated_balances must give each account the "
                          "source of its estimate")
    conditions = notes.get("conditional") or {}
    if not isinstance(conditions, dict):
        raise ReportError("conditional must give each account its condition")
    everything = {**sheet["assets"], **sheet["liabilities"]}
    guessed = {account: _text(why) for name, why in estimated.items()
               for account in _listed([name], everything,
                                      "estimated_balances")}
    kept = _listed(notes.get("not_for_sale") or [], sheet["assets"],
                   "not_for_sale")
    tied: dict[str, str] = {}
    for name, why in conditions.items():
        for account in _listed([name], sheet["assets"], "conditional"):
            if account in kept or account in tied:
                raise ReportError(f"conditional: {account} is named twice, "
                                  "here or in not_for_sale")
            tied[account] = _text(why).rstrip(".")
    kept_total, tied_total = (sum((eio.dec(sheet["assets"][a]) for a in
                                   set(names)), Decimal(0))
                              for names in (kept, tied))
    capital = eio.dec(base["financial_capital"])
    if capital != sum(map(eio.dec, sheet["assets"].values())):
        raise ReportError("the balance sheet and the economic balance sheet "
                          "do not hold the same assets")

    out = ["| | Amount | From |", "|---|---:|---|"]

    def row(name: str, amount, source: str = "", bold: bool = False) -> None:
        if bold:
            out.append(f"| **{name}** | **{fmt(amount)}** | {source} |")
        else:
            out.append(f"| {name} | {fmt(amount)} | {source} |")

    def accounts(balances: dict, only) -> None:
        for name, amount in balances.items():
            if only(name):
                row(f"&nbsp;&nbsp;{name}", amount,
                    (f"Estimate: {guessed[name]}" if name in guessed
                     else "Records")
                    + (f". {tied[name]}" if name in tied else ""))

    row("Assets that could be used", capital - kept_total - tied_total)
    accounts(sheet["assets"], lambda name: name not in kept
             and name not in tied)
    if tied:
        row("Assets that can be used only under conditions", tied_total)
        accounts(sheet["assets"], lambda name: name in tied)
    if kept:
        row("Assets not meant to be sold", kept_total)
        accounts(sheet["assets"], lambda name: name in kept)
    labels = {"Human Capital": ("Future income from work", "income"),
              "Pension / Benefits": ("Pensions and benefits", "pension"),
              "Inheritance / Other": ("Expected inheritance", "inheritance")}
    for label, (name, kind) in labels.items():
        if eio.dec(base["assets"].get(label)):
            row(name, base["assets"][label], "Estimate")
            for person, part in base["by_person"].get(kind, {}).items():
                row(f"&nbsp;&nbsp;{_text(person)}", part, "Estimate")
    row("What the household has", base["total_economic_assets"], bold=True)
    row("Debts", base["financial_liabilities"])
    accounts(sheet["liabilities"], lambda name: True)
    labels = {"Future Consumption": "Future spending",
              "Bequests / Other": "Bequests",
              "Other Obligations": "Other obligations"}
    for label, name in labels.items():
        if eio.dec(base["liabilities"].get(label)):
            row(name, base["liabilities"][label], "Estimate")
    row("What the household owes", base["total_economic_liabilities"],
        bold=True)
    row("Economic net worth", base["economic_net_worth"], "Estimate",
        bold=True)
    if kept:
        row("Economic net worth without the assets not meant to be sold",
            eio.dec(base["economic_net_worth"]) - kept_total, "Estimate")
    row("Accounting net worth", base["accounting_net_worth"],
        "Records, with the estimates marked above" if guessed else "Records")
    return out


def describe(line: plan_doc.Line, kind: str, base: dict) -> str:
    """What a line assumes, in words, from the document's own table."""
    if line.mode == "auto":
        field = ("monthly_income_basis" if kind == "income"
                 else "monthly_expense_basis")
        rate = base["income_growth_pct" if kind == "income"
                    else "inflation_pct"]
        return (f"{fmt(base[field])} a month, estimated from the ledger"
                + (f", growing {rate}% a year" if rate else ""))

    def monthly(row: list[str]) -> str:
        growth = line.cell(row, line.col("growth"))
        moves = growth and eio.parse_rate(growth, allow_negative=True)
        start = line.start_col if line.is_schedule else None
        return f"{fmt(line.amount(row))} a month" + (
            f" from {line.cell(row, start)}" if start is not None else ""
        ) + (
            f", {'growing' if moves > 0 else 'shrinking'} "
            f"{growth.lstrip('-')} a year" if moves else "")

    if line.mode == "scalar":
        row = line.rows[0][1]
        years = line.cell(row, line.col("year"))
        return monthly(row) + (f", for {years} years" if years else "")
    if line.is_lump_sums:
        return "; ".join(
            f"{fmt(line.amount(row))} on {line.cell(row, line.start_col)}"
            + (f" ({line.priority_of(row)})" if line.priority_of(row) else "")
            for _, row in line.rows)
    out = []
    for name, rows in line.schedules().items():
        said = [monthly(row) if line.amount(row)
                else f"nothing from {line.cell(row, line.start_col)}"
                for _, row in rows]
        out.append((f"{_text(name)}: " if name else "") + "; ".join(said))
    return ". ".join(out)


def assumptions(data: dict) -> list[str]:
    plan, base = data["plan"], data["base"]
    stated = plan.stated("Discount rate") \
        or f"{base['discount_rate_pct']}%, source not given"
    basis = {"real": "Every amount is in today's dollars, and no rate "
                     "includes inflation.",
             "nominal": "Every amount is in the dollars of its own year, and "
                        "every rate includes inflation.",
             None: "**The document does not say whether its rates include "
                   "inflation.**"}[plan.basis]
    horizon = plan.stated("Horizon")
    out = [basis, "", f"- **Discount rate:** {_text(stated)}",
           f"- **The plan runs until** {base['live_until']}."
           + (f" {_text(horizon)}" if horizon else ""), "",
           "| Line | Assumed | Source and notes |", "|---|---|---|"]
    for kind, name in LINE_NAMES.items():
        line = plan.lines[kind]
        if line.mode == "none":
            continue
        own = base["line_rates_pct"].get(kind)
        extra = (f". Discounted at {own}%"
                 if own != base["discount_rate_pct"] else "")
        extra += f". Priority: {line.priority}" if line.priority else ""
        out.append(f"| {name} | {describe(line, kind, base)}{extra} | "
                   f"{_text(' '.join(line.notes)) or 'No source given'} |")
    return out


def _driver(sweep: dict) -> str:
    first, last = sweep["points"][0], sweep["points"][-1]
    edge = sweep.get("break_even", {}).get("change") \
        or sweep.get("sign_flip", {}).get("boundary")
    label = sweep["label"][0].upper() + sweep["label"][1:]
    return (f"{label}: {fmt(sweep['min'])} to {fmt(sweep['max'])}, "
            f"tested from {first['value']} to {last['value']}"
            + (f". Economic net worth reaches zero at {edge}" if edge else ""))


def scenario_table(data: dict) -> list[str]:
    found, sweeps = data["scenarios"], {
        s["parameter"]: s for s in data["sensitivity"]["sweeps"]}
    ran = [row for row in found["scenarios"] if row["status"] == "run"]
    ran.sort(key=lambda row: -abs(eio.dec(row["effect"])))
    out = ["Changed one at a time, these assumptions matter most:", ""]
    out += [f"{n}. {_driver(sweeps[name])}." for n, name in enumerate(
        data["sensitivity"]["drivers"][:TOP_DRIVERS], 1)]
    out += ["", "The scenarios change what would change together, the largest "
            "effect first.", "",
            "| If this happens | Economic net worth | Change |",
            "|---|---:|---:|",
            f"| **Base case** | **{fmt(found['base']['economic_net_worth'])}**"
            " | |"]
    out += [f"| **{_text(row['label'])}.** {_text(row['change'])} | "
            f"{fmt(row['economic_net_worth'])} | {signed(row['effect'])} |"
            for row in ran]
    remarks = [f"- {_text(row['label'])}: {_text(text)}." for row in ran
               for text in (*row["cautions"], *row["warnings"])]
    if remarks:
        out += ["", "Read with the table:", "", *remarks]
    if found["not_run"]:
        out += ["", "**Not run:**", ""]
        out += [f"- {_text(row['label'])}: {_text(row['reason'])}."
                for row in found["not_run"]]
    # The scenarios are the answer to "changes that happen together", and one
    # that was not run is named above. The rest is for the reader too.
    labels = {name: sweep["label"] for name, sweep in sweeps.items()}
    gaps = [", ".join(labels.get(what, what).replace("_", " ")
                      for what in gap["what"].split(", "))
            for gap in data["sensitivity"]["not_tested"]
            if gap["what"] != sensitivity.TOGETHER]
    if gaps:
        out += ["", "**Not tested**, which does not mean safe:", ""]
        out += [f"- {_text(gap)[0].upper()}{_text(gap)[1:]}." for gap in gaps]
    return out


def left_out(data: dict) -> list[str]:
    plan, base = data["plan"], data["base"]
    out = [f"- **{name}:** counted as zero. "
           + (_text(" ".join(plan.lines[kind].notes))
              or "No reason was recorded.")
           for kind, name in LINE_NAMES.items()
           if plan.lines[kind].mode == "none"]
    out += [f"- **{row['account']}:** {fmt(row['monthly'])} a month, left out "
            f"of the estimate as {row['why']}."
            for split in base["run_rate_accounts"].values()
            for row in split["left_out"]]
    out += [f"- {sized(row) if isinstance(row, dict) else _text(row)}"
            for row in data["notes"].get("left_out") or []]
    warnings = data["scenarios"]["base"]["warnings"]
    if warnings:
        out += ["", "**Not answered when the document was written:**", ""]
        out += [f"- {_text(text)}" for text in warnings]
    return out or ["Nothing: every line has an amount."]


def changed(data: dict) -> list[str]:
    change = data["change"]
    if not change:
        return ["No earlier economic balance sheet was compared with this "
                "one."]
    last, new = change["last"], change["new"]
    out = [f"Economic net worth was {fmt(last['economic_net_worth'])} on "
           f"{last['as_of']} and is {fmt(new['economic_net_worth'])} now, a "
           f"change of {signed(change['change'])}.", "",
           "| Because of | Change | Of which |", "|---|---:|---|"]
    for part in change["parts"]:
        lines = "; ".join(
            f"{CHANGE_NAMES[row['field']]} {signed(row['effect'])}"
            for row in part["rows"]
            if "effect" in row and eio.dec(row["effect"]))
        name = part["part"][0].upper() + part["part"][1:]
        out.append(f"| {name} | {signed(part['change'])} | {lines or 'none'} "
                   "|")
    out.append(f"| **Together** | **{signed(change['change'])}** | |")
    out += ["", f"The discount rate went from {last['discount_rate']} to "
            f"{new['discount_rate']}. Its part says nothing about the "
            "household's own position."]
    if change["gone_by"]:
        out += ["", "The last plan expected these before now. Each should be "
                "in the books, or explained: " + "; ".join(
                    f"{LINE_NAMES[row['line']].lower()}, "
                    f"{fmt(row['amount'])} on {row['date']}"
                    for row in change["gone_by"]) + "."]
    return out


def questions(data: dict) -> list[str]:
    given, out = data["notes"].get("questions") or {}, []
    for key, title in QUESTIONS.items():
        asked = [f"- {_text(text)}" for text in given.get(key) or []]
        out += [f"**{title}:**", "", *(asked or ["- None recorded."]), ""]
    return out[:-1]


def review(notes: dict) -> str:
    by, on = notes.get("prepared_by"), notes.get("prepared_on")
    prepared = f"Prepared by {_text(by)}" + (f" on {on}" if on else "") \
        if by else "The preparer is not recorded"
    reviewer, when = notes.get("reviewed_by"), notes.get("reviewed_on")
    if not reviewer:
        return f"{prepared}. **Draft: not yet reviewed.**"
    if not (by and on and when):
        raise ReportError("a review needs prepared_by, prepared_on, "
                          "reviewed_by and reviewed_on")
    if when < on:
        raise ReportError(f"reviewed on {when}, before it was prepared")
    if _text(reviewer).lower() != _text(by).lower():
        return (f"{prepared}. Reviewed by {_text(reviewer)}, who did not "
                f"prepare it, on {when}.")
    if when == on:
        raise ReportError("the preparer cannot review it on the same day")
    return (f"{prepared}. The firm has no second person to review it, so "
            f"{_text(reviewer)} reviewed it on a later day, {when}, against "
            "the procedure's checks.")


def sources(data: dict) -> list[str]:
    base, notes, scenarios = data["base"], data["notes"], data["scenarios"]
    out = [f"- **As of:** {base['as_of']}. Amounts in "
           f"{data['meta']['currency']}.",
           f"- **Review:** {review(notes)}",
           f"- **Versions:** {data['version'] or 'beans, version unknown'}; "
           f"beans-economic skill {skill_digest()[:12]}, for beans "
           f"{eio.NEEDS_BEANS} or later; report format {FORMAT}"
           + (f"; procedure version {_text(notes['sop_version'])}"
              if notes.get("sop_version") else "") + ".",
           "", "| Document | Used for | SHA-256 |", "|---|---|---|"]
    used = [(data["document"], "Base case", data["sha256"])]
    used += [(row["document"], row["label"], row["sha256"])
             for row in scenarios["scenarios"] if row["status"] == "run"]
    if data["change"]:
        used += [(data["change"][key]["document"], name,
                  data["change"][key]["sha256"]) for key, name in (
                      ("last", "Last base case"),
                      ("rolled", "Last base case, rolled forward"))]
    out += [f"| `{name}` | {_text(why)} | `{sha[:12]}` |"
            for name, why, sha in used]
    return out + ["", DISCLAIMER, "", FOOTER]


def render(data: dict) -> str:
    notes, base = data["notes"], data["base"]
    who = f": {_text(notes['household'])}" if notes.get("household") else ""
    sections = (("The balance sheet", statement), ("Assumptions", assumptions),
                ("What could change it", scenario_table),
                ("What was left out", left_out),
                ("What changed since the last one", changed),
                ("What this raises", questions),
                ("Dates, review and sources", sources))
    worths = [eio.dec(row["economic_net_worth"])
              for row in data["scenarios"]["scenarios"]
              if row["status"] == "run"]
    worths.append(eio.dec(base["economic_net_worth"]))
    out = [f"# Economic balance sheet{who}", "", f"As of {base['as_of']}.",
           "", f"Economic net worth is about "
           f"**{fmt(base['economic_net_worth'])}** in the base case, and "
           f"between {fmt(min(worths))} and {fmt(max(worths))} across the "
           "scenarios below. It rests on the assumptions in section 2.", ""]
    for number, (title, section) in enumerate(sections, 1):
        out += [f"## {number}. {title}", "", *section(data), ""]
    text = "\n".join(out).rstrip() + "\n"

    # An amount given apart, and an age or a share in a condition, are stated
    # as such with their source. The sentences are held to the outputs.
    typed = [_text(note) for note in (
        *(row if isinstance(row, str) else row.get("what", "")
          for row in notes.get("left_out") or []),
        *(notes.get("estimated_balances") or {}).values(),
        *(q for asked in (notes.get("questions") or {}).values()
          for q in asked))]
    without = text
    for note in typed:
        without = without.replace(note, "")
    check_typed(typed, without)
    return text


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Write the economic balance sheet as a Markdown report.")
    parser.add_argument("config", metavar="BASE.md",
                        help="the base-case document")
    parser.add_argument("--scenarios", required=True, metavar="PATH",
                        help="the results scenarios.py wrote, beside its "
                             "documents")
    parser.add_argument("--sensitivity", required=True, metavar="PATH",
                        help="the output of sensitivity.py --file BASE.md")
    parser.add_argument("--change", metavar="PATH",
                        help="for an update: the output of roll_forward.py "
                             "explain")
    parser.add_argument("--notes", metavar="PATH",
                        help="JSON: what no tool can know (see "
                             "references/report.md)")
    parser.add_argument("-o", "--out", required=True, metavar="PATH",
                        help="the report; an existing one is never "
                             "overwritten")
    parser.add_argument("-f", "--ledger", metavar="PATH", help="ledger file")
    parser.add_argument("--beans", default="beans", help="beans executable")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        text = render(gather(args))
        there = os.path.exists(args.out)
        eio.write_new({args.out: text})
    except (ReportError, eio.WouldOverwrite, eio.AmbiguousRate,
            OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except eio.BeansCommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{args.out} already says exactly this" if there
          else f"wrote {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
