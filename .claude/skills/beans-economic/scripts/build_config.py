#!/usr/bin/env python3
"""Turn answers about someone's life into a `beans economic` config document.

The six lines of an economic balance sheet are assumptions, not measurements —
four of them cannot be derived from the ledger at all. Eliciting them is a
conversation; this script is only the part that must not be done by hand:
choosing the right table shape for each mode, writing every rate in a form
`beans` reads the way it was meant, and proving the result parses before
anyone relies on it.

It never overwrites an existing document (that is someone's plan) and never
lets a broken one land: the file is rendered, validated by actually running
`beans economic npv --file`, and only then moved into place.

    ./build_config.py answers.json -o plan.md
    cat answers.json | ./build_config.py - -o plan.md --ledger ~/.beans/ledger.db

The answers schema is in `references/config-format.md`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import date, datetime
from decimal import Decimal

import econ_io as eio

# kind -> (heading, side). The headings are chosen so beans' own
# `_heading_kind` keyword match lands on the intended line — including "Other
# obligations", which the stock `create-template` has no section for at all.
LINES: dict[str, str] = {
    "income": "Human capital — future income",
    "consumption": "Future consumption — spending",
    "pension": "Pension / benefits",
    "inheritance": "Expected inheritance",
    "bequest": "Bequests",
    "other": "Other obligations",
}
# `auto` estimates from the ledger run-rate, which only exists for these two.
AUTO_KINDS = ("income", "consumption")
MODES = ("auto", "scalar", "stream", "none")
# How much a goal matters, and the lines that can say.
PRIORITIES = ("need", "want", "wish")
PRIORITY_KINDS = ("consumption", "bequest", "other")

REQUIRED_SETTINGS = ("discount_rate",)
RATE_SETTINGS = {"discount_rate": False, "income_growth": True,
                 "inflation": True}
INT_SETTINGS = ("work_years", "live_years", "lookback_months")
# An end date in place of a number of years. A date stays put when the plan is
# rolled forward, which a number of years does not.
END_DATES = {"work_until": "work_years", "live_until": "live_years"}
# Accounts an `auto` line leaves out, or counts although beans would not.
ACCOUNT_SETTINGS = ("exclude", "include")

DEFAULTS = {"discount_rate": "3%", "income_growth": "0%", "inflation": "0%",
            "work_years": 25, "live_years": 40, "lookback_months": 12}

# Every rate and amount in a plan is on one basis. `real`: today's dollars, and
# rates that exclude inflation. `nominal`: the dollars of each future year.
BASES = {
    "real": "today's dollars; every rate excludes inflation",
    "nominal": "future dollars; every rate includes inflation",
}
# Above these, a rate stated as real is more likely to be a nominal one. They
# only prompt a question, so they are set to catch the usual mistake: a bond
# yield or a pay rise quoted as people normally hear it.
REAL_DISCOUNT_ABOVE = Decimal("0.04")
REAL_PAY_GROWTH_ABOVE = Decimal("0.02")


class InvalidAnswers(Exception):
    """The answers do not describe a config that could be written."""


def _clean(text) -> str:
    """Notes go into the document body; a pipe would be read as a table."""
    return " ".join(str(text).replace("|", "/").split())


def _date(value, field: str) -> date:
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except ValueError:
        raise InvalidAnswers(f"{field}: {value!r} is not a YYYY-MM-DD date")


def _amount(value, field: str) -> str:
    try:
        return eio.money_str(eio.dec(value))
    except Exception:
        raise InvalidAnswers(f"{field}: {value!r} is not an amount")


def _priority(value, field: str) -> str:
    priority = str(value or "").strip().lower()
    if priority and priority not in PRIORITIES:
        raise InvalidAnswers(f"{field}: {value!r} is not a priority "
                             f"(expected {', '.join(PRIORITIES)})")
    return priority


def _check_priorities(kind: str, line: dict) -> None:
    """Only a goal has a priority, and rows have one each or none. A row that
    did not say would run beside the others and be counted as well as them."""
    rows = [*line.get("segments", []), *line.get("flows", []),
            *(row for part in line.get("people", {}).values()
              for row in part)]
    said = [bool(row["priority"]) for row in rows]
    if (line["priority"] or any(said)) and kind not in PRIORITY_KINDS:
        raise InvalidAnswers(f"lines.{kind}: only spending, bequests and "
                             "obligations can have a priority")
    if any(said) and not all(said):
        raise InvalidAnswers(f"lines.{kind}: give every row a priority, or "
                             "none of them")
    if any(said) and line["priority"]:
        raise InvalidAnswers(f"lines.{kind}: give a priority to the line or "
                             "to its rows, not both")


def _segments(segments, where: str) -> list[dict]:
    """A monthly schedule, checked and in date order. Each priority in it is a
    schedule of its own."""
    rows = []
    for index, seg in enumerate(segments):
        rows.append({
            "from": _date(seg.get("from"), f"{where}[{index}].from"),
            "amount": _amount(seg.get("amount", 0), f"{where}[{index}].amount"),
            "growth": eio.parse_rate(seg.get("growth", "0%"),
                                     field=f"{where}[{index}].growth",
                                     allow_negative=True),
            "priority": _priority(seg.get("priority"),
                                  f"{where}[{index}].priority"),
        })
    for priority in ("", *PRIORITIES):
        own = [row for row in rows if row["priority"] == priority]
        for earlier, later in zip(own, own[1:]):
            if later["from"] <= earlier["from"]:
                raise InvalidAnswers(
                    f"{where}: stream dates must strictly ascend"
                    + (f" for each {priority}" if priority else "")
                    + f" ({earlier['from']} then {later['from']})")
    return rows


def _people(people, where: str) -> dict[str, list[dict]]:
    """One schedule for each name."""
    if not isinstance(people, dict):
        raise InvalidAnswers(f"{where} must give each name its schedule")
    out = {}
    for name, segments in people.items():
        if not _clean(name) or _clean(name) != name:
            raise InvalidAnswers(f"{where}: {name!r} cannot be written as a "
                                 "name (no blanks at the ends, and no pipes)")
        if not segments:
            raise InvalidAnswers(f"{where}.{name} has no schedule")
        out[name] = _segments(segments, f"{where}.{name}")
    return out


def validate(answers: dict) -> dict:
    """Normalize and check the answers, raising on anything beans would
    reject later — or worse, accept and misread."""
    if not isinstance(answers, dict):
        raise InvalidAnswers("answers must be a JSON object")

    settings = dict(DEFAULTS)
    settings.update(answers.get("settings") or {})
    stated = settings.get("basis")
    basis = str(stated or "real").strip().lower()
    if basis not in BASES:
        raise InvalidAnswers(f"settings.basis={stated!r} (expected "
                             f"{' or '.join(BASES)})")
    for key in REQUIRED_SETTINGS:
        if not settings.get(key):
            raise InvalidAnswers(f"settings.{key} is required")
    rates = {}
    for key, signed in RATE_SETTINGS.items():
        rates[key] = eio.parse_rate(settings[key], field=f"settings.{key}",
                                    allow_negative=signed)
    if settings.get("expected_inflation") is not None:
        rates["expected_inflation"] = eio.parse_rate(
            settings["expected_inflation"], allow_negative=True,
            field="settings.expected_inflation")
    ends = {}
    for key, years in END_DATES.items():
        if not settings.get(key):
            continue
        if (answers.get("settings") or {}).get(years) is not None:
            raise InvalidAnswers(f"settings.{key} and settings.{years} say "
                                 "the same thing two ways: give one")
        ends[key] = _date(settings[key], f"settings.{key}")
    ints = {}
    for key in INT_SETTINGS:
        try:
            ints[key] = int(settings[key])
        except (TypeError, ValueError):
            raise InvalidAnswers(f"settings.{key}: {settings[key]!r} is not a "
                                 "whole number")
        if ints[key] < 1:
            raise InvalidAnswers(f"settings.{key} must be at least 1")

    accounts = {}
    for key in ACCOUNT_SETTINGS:
        names = settings.get(key) or []
        if not isinstance(names, list):
            raise InvalidAnswers(f"settings.{key} must be a list of account "
                                 "names")
        accounts[key] = [str(name).strip() for name in names]
        for name in accounts[key]:
            if not name or "," in name or "|" in name:
                raise InvalidAnswers(
                    f"settings.{key}: {name!r} cannot be written in the "
                    "document (no blanks, commas or pipes)")

    as_of = (_date(answers["as_of"], "as_of") if answers.get("as_of")
             else date.today())
    if ends.get("live_until", date.max) <= as_of:
        raise InvalidAnswers(f"settings.live_until ({ends['live_until']}) is "
                             f"not after as_of ({as_of})")

    lines = answers.get("lines") or {}
    unknown = set(lines) - set(LINES)
    if unknown:
        raise InvalidAnswers(
            f"unknown line(s): {', '.join(sorted(unknown))}. "
            f"Expected any of: {', '.join(LINES)}")

    resolved = {}
    for kind in LINES:
        # A line nobody mentioned is excluded — but that is a claim about
        # someone's life, so it is recorded as one, never left implicit.
        spec = dict(lines.get(kind) or {"mode": "none",
                                        "note": "not discussed"})
        mode = str(spec.get("mode", "none")).lower()
        if mode not in MODES:
            raise InvalidAnswers(
                f"lines.{kind}.mode={mode!r} (expected {', '.join(MODES)})")
        if mode == "auto" and kind not in AUTO_KINDS:
            raise InvalidAnswers(
                f"lines.{kind}: mode 'auto' works only for "
                f"{' and '.join(AUTO_KINDS)} — nothing in the ledger "
                "estimates this line. Use scalar, stream, or none.")
        entry = {"mode": mode, "note": _clean(spec.get("note", "")),
                 "growth_reason": _clean(spec.get("growth_reason", "")),
                 "premium": Decimal(0),
                 "priority": _priority(spec.get("priority"),
                                       f"lines.{kind}.priority")
                 if mode != "none" else "",
                 "premium_reason": _clean(spec.get("premium_reason", ""))}
        if spec.get("discount_premium") and mode != "none":
            entry["premium"] = eio.parse_rate(
                spec["discount_premium"], allow_negative=True,
                field=f"lines.{kind}.discount_premium")
            if rates["discount_rate"] + entry["premium"] < 0:
                raise InvalidAnswers(
                    f"lines.{kind}.discount_premium takes the discount rate "
                    "below zero")

        if mode == "scalar":
            if spec.get("amount") is None:
                raise InvalidAnswers(f"lines.{kind}: scalar needs an amount")
            entry["amount"] = _amount(spec["amount"], f"lines.{kind}.amount")
            entry["growth"] = eio.parse_rate(
                spec.get("growth", "0%"), field=f"lines.{kind}.growth",
                allow_negative=True)
            # `spec.get("years")` would treat 0 as absent and silently fall
            # back to the default horizon; 0 is a mistake, not an omission.
            if spec.get("years") is None:
                entry["years"] = None
            else:
                try:
                    entry["years"] = int(spec["years"])
                except (TypeError, ValueError):
                    raise InvalidAnswers(
                        f"lines.{kind}.years: {spec['years']!r} is not a "
                        "whole number")
                if entry["years"] < 1:
                    raise InvalidAnswers(
                        f"lines.{kind}.years must be at least 1")

        elif mode == "stream":
            segments, flows = spec.get("segments"), spec.get("flows")
            people = spec.get("people")
            if sum(map(bool, (segments, people, flows))) != 1:
                raise InvalidAnswers(
                    f"lines.{kind}: stream needs exactly one of `segments` (a "
                    "monthly schedule), `people` (one for each name) or "
                    "`flows` (dated lump sums)")
            if segments:
                entry["segments"] = _segments(segments,
                                              f"lines.{kind}.segments")
            elif people:
                entry["people"] = _people(people, f"lines.{kind}.people")
            else:
                entry["flows"] = [
                    {"date": _date(flow.get("date"),
                                   f"lines.{kind}.flows[{index}].date"),
                     "amount": _amount(flow.get("amount", 0),
                                       f"lines.{kind}.flows[{index}].amount"),
                     "priority": _priority(
                         flow.get("priority"),
                         f"lines.{kind}.flows[{index}].priority")}
                    for index, flow in enumerate(flows)
                ]
        _check_priorities(kind, entry)
        resolved[kind] = entry

    spec = {"as_of": as_of, "rates": rates, "ints": ints, "lines": resolved,
            "accounts": accounts, "ends": ends,
            "horizon_note": _clean(settings.get("horizon_note") or ""),
            "scenario": _clean(answers.get("scenario") or ""),
            "basis": basis, "basis_stated": bool(stated),
            "discount_rate_source": _clean(
                settings.get("discount_rate_source") or ""),
            "rate_reason": _clean(settings.get("rate_reason") or "")}
    spec["warnings"] = basis_warnings(spec)
    return spec


def _growths(line: dict) -> list[Decimal]:
    """The growth rates that act on money: a zero row grows nothing."""
    if line["mode"] == "scalar":
        return [line["growth"]]
    rows = [*line.get("segments", []),
            *(row for part in line.get("people", {}).values()
              for row in part)]
    return [row["growth"] for row in rows
            if eio.dec(row["amount"]) != 0]


def basis_warnings(spec: dict) -> list[str]:
    """Where the rates look as if they are on two bases.

    Mixing them is the easiest way to get a wrong answer that looks right: a
    real discount rate with spending that grows by inflation makes a sound plan
    look insolvent. Growth above inflation can be a real belief, though, so
    this asks for the reason and does not refuse. A `growth_reason` on the
    line, or a `rate_reason` in the settings, is the answer; it is written into
    the document.
    """
    out, lines, rates = [], spec["lines"], spec["rates"]
    used = [kind for kind, line in lines.items() if line["mode"] == "auto"]
    if not spec["basis_stated"]:
        out.append("settings.basis was not given, so this plan is read as "
                   "real: today's dollars, and rates that exclude inflation. "
                   "Say which it is.")
    if not spec["discount_rate_source"]:
        out.append("settings.discount_rate_source is missing: name where the "
                   "discount rate comes from, and its date.")

    def ask(kind: str, growth: Decimal, why: str) -> None:
        if not lines[kind]["growth_reason"]:
            out.append(f"{kind} grows {eio.rate_str(growth)} a year {why} "
                       f"Correct it, or give lines.{kind}.growth_reason.")

    if spec["basis"] == "real":
        above = "above inflation, because this plan is in today's dollars."
        if (rates["discount_rate"] > REAL_DISCOUNT_ABOVE
                and not spec["rate_reason"]):
            out.append(
                f"the discount rate is {eio.rate_str(rates['discount_rate'])}"
                " and the plan is in today's dollars. Is that rate before "
                "inflation is taken off? Correct it, or give "
                "settings.rate_reason.")
        for kind in ("consumption", "pension", "bequest", "other"):
            growth = max(_growths(lines[kind]), default=Decimal(0))
            if kind == "consumption" and kind in used:
                growth = rates["inflation"]
            if growth > 0:
                ask(kind, growth, above)
        growth = max(_growths(lines["income"]), default=Decimal(0))
        if "income" in used:
            growth = rates["income_growth"]
        if growth > REAL_PAY_GROWTH_ABOVE:
            ask("income", growth, above)
    else:
        growths = _growths(lines["consumption"])
        if "consumption" in used:
            growths = [rates["inflation"]]
        if growths and min(growths) <= 0:
            ask("consumption", min(growths), "and the plan is in future "
                "dollars, so spending never keeps up with prices.")
    return out


def _table(columns: list[str], rows: list[dict], cells) -> list[str]:
    """A pipe table, with a Priority column when the rows have one."""
    marked = any(row["priority"] for row in rows)
    head = [*columns, *(["Priority"] if marked else [])]
    return [f"| {' | '.join(head)} |", "|" + "---|" * len(head),
            *("| " + " | ".join(
                [*cells(row), *([row["priority"]] if marked else [])]) + " |"
              for row in rows), ""]


def render(spec: dict) -> str:
    """Render the validated answers as a beans economic config document."""
    rates, ints = spec["rates"], spec["ints"]
    excluded = [kind for kind, line in spec["lines"].items()
                if line["mode"] == "none"]
    out = [
        "# Economic balance sheet — inputs",
        "",
        "<!-- Written by the beans-economic skill from answers you gave, and",
        "     validated by running `beans economic npv --file` against it.",
        "     Every figure below is an ASSUMPTION. None of it is posted to",
        "     your ledger; only Financial Capital comes from the books.",
        f"     Re-run with:  beans economic bs --file <this file>  -->",
        "",
        *([f"Scenario: {spec['scenario']}", ""] if spec["scenario"] else []),
        f"Basis: {spec['basis']} — {BASES[spec['basis']]}.",
        "",
        f"Discount rate: {eio.rate_str(rates['discount_rate'])}, "
        f"{spec['discount_rate_source'] or 'source not given'}."
        + (f" {spec['rate_reason']}" if spec["rate_reason"] else ""),
        "",
        *([f"Horizon: {spec['horizon_note']}", ""] if spec["horizon_note"]
          else []),
        "## Settings",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| as_of | {spec['as_of'].isoformat()} |",
        # Only if they said: the default is a reading, not the user's answer.
        *([f"| basis | {spec['basis']} |"] if spec["basis_stated"] else []),
        f"| discount_rate | {eio.rate_str(rates['discount_rate'])} |",
        f"| lookback_months | {ints['lookback_months']} |",
        *(f"| {until} | {spec['ends'][until].isoformat()} |"
          if until in spec["ends"] else f"| {years} | {ints[years]} |"
          for until, years in END_DATES.items()),
        f"| income_growth | {eio.rate_str(rates['income_growth'])} |",
        f"| inflation | {eio.rate_str(rates['inflation'])} |",
        *([f"| expected_inflation | "
           f"{eio.rate_str(rates['expected_inflation'])} |"]
          if "expected_inflation" in rates else []),
        *(f"| {key} | {', '.join(names)} |"
          for key, names in spec["accounts"].items() if names),
        "",
    ]
    if spec["warnings"]:
        out += ["<!-- NOT ANSWERED when this was written:"]
        out += [f"       {text}" for text in spec["warnings"]] + ["  -->", ""]
    if excluded:
        out += [
            "<!-- EXCLUDED LINES. Each of these is modelled as zero, which is",
            "     a claim about this household, not an absence of one:",
        ] + [f"       {LINES[kind]}"
             + (f" — {spec['lines'][kind]['note']}"
                if spec["lines"][kind]["note"] else "")
             for kind in excluded] + ["  -->", ""]

    for kind, heading in LINES.items():
        line = spec["lines"][kind]
        out += [f"## {heading}", ""]
        if line["note"]:
            out += [line["note"], ""]
        if line["growth_reason"]:
            out += [f"Growth: {line['growth_reason']}", ""]
        if line["premium_reason"]:
            out += [f"Premium: {line['premium_reason']}", ""]
        out += [f"Mode: {line['mode']}", ""]
        if line["premium"]:
            out += [f"Discount premium: {eio.rate_str(line['premium'], 4)}",
                    ""]
        if line["priority"]:
            out += [f"Priority: {line['priority']}", ""]

        if line["mode"] == "scalar":
            until, years = (("work_until", "work_years") if kind == "income"
                            else ("live_until", "live_years"))
            if line["years"] is not None:
                years = line["years"]
            else:                      # blank: the line runs to the end date
                years = "" if until in spec["ends"] else ints[years]
            out += ["| Amount (monthly) | Growth | Years |",
                    "|---|---|---|",
                    f"| {line['amount']} | {eio.rate_str(line['growth'])} "
                    f"| {years} |", ""]
        elif line["mode"] == "stream" and line.get("segments"):
            out += _table(["From (date)", "Amount (monthly)", "Growth"],
                          line["segments"], lambda row: [
                              row["from"].isoformat(), row["amount"],
                              eio.rate_str(row["growth"])])
        elif line["mode"] == "stream" and line.get("people"):
            out += _table(["Person", "From (date)", "Amount (monthly)",
                           "Growth"],
                          [{**row, "person": name}
                           for name, rows in line["people"].items()
                           for row in rows], lambda row: [
                              row["person"], row["from"].isoformat(),
                              row["amount"], eio.rate_str(row["growth"])])
        elif line["mode"] == "stream":
            # A lump-sum table must NOT carry a Growth column — that is how
            # beans tells one-off flows from a monthly schedule.
            out += _table(["Date", "Amount"], line["flows"], lambda row: [
                row["date"].isoformat(), row["amount"]])
    return "\n".join(out).rstrip() + "\n"


def validate_against_beans(text: str, *, beans: str, ledger: str | None):
    """Prove the document parses, by running the real command against it."""
    handle, path = tempfile.mkstemp(suffix=".md", text=True)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            fh.write(text)
        return eio.run_plan(path, beans=beans, ledger=ledger)
    finally:
        os.unlink(path)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Write a validated `beans economic` config from answers.")
    parser.add_argument("answers", nargs="?", default="-",
                        help="answers JSON (default: stdin)")
    parser.add_argument("-o", "--out", required=True, metavar="PATH",
                        help="where to write the config document")
    parser.add_argument("--force", action="store_true",
                        help="overwrite an existing document (it is somebody's "
                             "plan; prefer a new name)")
    parser.add_argument("--no-validate", action="store_true",
                        help="skip the beans round-trip (for tests)")
    parser.add_argument("--file", "-f", dest="ledger", metavar="PATH",
                        help="ledger file")
    parser.add_argument("--beans", default="beans", help="beans executable")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    raw = (sys.stdin.read() if args.answers == "-"
           else open(args.answers, encoding="utf-8").read())
    try:
        answers = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"error: answers are not JSON ({exc})", file=sys.stderr)
        return 2

    if os.path.exists(args.out) and not args.force:
        print(f"error: {args.out} already exists — that is someone's plan. "
              "Write a new file, or pass --force if you are sure.",
              file=sys.stderr)
        return 2

    try:
        spec = validate(answers)
        text = render(spec)
    except (InvalidAnswers, eio.AmbiguousRate) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    result = None
    if not args.no_validate:
        try:
            result = validate_against_beans(text, beans=args.beans,
                                            ledger=args.ledger)
        except eio.BeansCommandError as exc:
            print("error: beans refused the document this produced. Unless "
                  "it names an account in settings.exclude or include, or "
                  "beans is too old, that is a bug in the skill, not in your "
                  "answers.",
                  file=sys.stderr)
            print(f"  {exc.stderr}", file=sys.stderr)
            return 1

    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(text)

    excluded = [LINES[kind] for kind, line in spec["lines"].items()
                if line["mode"] == "none"]
    print(f"wrote {args.out}", file=sys.stderr)
    if result:
        print(f"  economic net worth: {result['economic_net_worth']} "
              f"(accounting: {result['accounting_net_worth']})",
              file=sys.stderr)
        for split in result.get("run_rate_accounts", {}).values():
            for row in split["left_out"]:
                print(f"  left out of auto: {row['account']}, "
                      f"{row['monthly']} a month ({row['why']})",
                      file=sys.stderr)
    if excluded:
        print(f"  modelled as zero: {', '.join(excluded)}", file=sys.stderr)
    print(f"  basis: {spec['basis']} — {BASES[spec['basis']]}",
          file=sys.stderr)
    for text in spec["warnings"]:
        print(f"  warning: {text}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
