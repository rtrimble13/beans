#!/usr/bin/env python3
"""The same scenarios for every household, from one set of answers.

A base case says little until it is set beside what could happen to it, and
two households can only be compared when they were tested the same way. This
takes the answers `build_config.py` takes, writes the base case and one
document for each standard scenario, values them all, and prints one table.

What a scenario needs is of two kinds. A SIZE, such as 20% less income, is an
input with a default. A FACT about the household, such as what a survivor would
spend, has none: it is asked for, and until it is given the scenario is listed
as not run, with the reason. Nothing is ever filled in.

    ./scenarios.py answers.json -o ebs/ebs-2026-11-30 -f ledger.db

writes ebs-2026-11-30-base.md, ebs-2026-11-30-<scenario>.md for each one that
ran, and ebs-2026-11-30-scenarios.json. An existing file is never overwritten.
The `scenarios` part of the answers is in `references/scenarios.md`.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import build_config
import econ_io as eio
import plan_doc
from build_config import InvalidAnswers

SIZES = {
    "income_cut": "20%",            # lower income, by this much
    "early_years": 5,               # work stops this much sooner
    "spending_rise": "10%",         # higher spending, by this much
    "benefit_share": "78%",         # of scheduled benefits still paid
    "benefit_cut_from": "2032-01-01",
    "longer_years": 5,              # a longer life, by this much
    "rate_step": "1%",              # the discount rate, down and up
}
# The scenarios that need facts, and the lines those facts are about.
FACTS = ("consumption", "pension")
FACT_NAMES = {"consumption": "spending", "pension": "benefits"}
UNCHANGED = "unchanged"
STANDARD = ("lower_income", "early_stop", "higher_spending", "loss_of_earner",
            "lower_benefits", "longer_life", "lower_rate", "higher_rate")
LABELS = {key: key.replace("_", " ").replace("rate", "discount rate")
          .capitalize() for key in STANDARD}
RUN_RATES = {"income": "monthly_income_basis",
             "consumption": "monthly_expense_basis"}


class NotRun(Exception):
    """This scenario cannot be run, or does not apply. The message is why, in
    words a client can read; `to_run` tells the operator what is missing."""

    def __init__(self, why: str, to_run: str = ""):
        super().__init__(why)
        self.to_run = to_run


def _months(start: date, end: date) -> int:
    """Whole months between two dates, counted as beans counts them."""
    if end <= start:
        return 0
    return ((end.year - start.year) * 12 + end.month - start.month
            - (end.day < start.day))


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _pct(value: Decimal) -> str:
    return eio.rate_str(value)


class Household:
    """The answers, checked, and what each scenario changes in them."""

    def __init__(self, answers: dict):
        if not isinstance(answers, dict) or not answers.get("as_of"):
            raise InvalidAnswers("as_of is required: every scenario has to "
                                 "share one date")
        self.asked = dict(answers.get("scenarios") or {})
        self.answers = {k: v for k, v in answers.items() if k != "scenarios"}
        self.spec = build_config.validate(self.answers)
        self.as_of = self.spec["as_of"]
        self.sizes = self._sizes(self.asked.pop("sizes", None) or {})
        self.own = self.asked.pop("own", None) or []
        unknown = set(self.asked) - set(STANDARD)
        if unknown:
            raise InvalidAnswers(
                f"unknown scenario(s): {', '.join(sorted(unknown))}. Expected "
                f"sizes, own, or any of: {', '.join(STANDARD)}")
        self.run_rates: dict[str, str] = {}

    def _sizes(self, given: dict) -> dict:
        unknown = set(given) - set(SIZES)
        if unknown:
            raise InvalidAnswers(
                f"unknown size(s): {', '.join(sorted(unknown))}. Expected any "
                f"of: {', '.join(SIZES)}")
        out = {}
        for key, value in {**SIZES, **given}.items():
            where = f"scenarios.sizes.{key}"
            if key.endswith("_years"):
                if not str(value).isdigit() or int(value) < 1:
                    raise InvalidAnswers(f"{where}: {value!r} is not a whole "
                                         "number of years")
                out[key] = int(value)
            elif key == "benefit_cut_from":
                out[key] = build_config._date(value, where)
            else:
                out[key] = eio.parse_rate(value, field=where)
                if key in ("income_cut", "benefit_share") and out[key] > 1:
                    raise InvalidAnswers(f"{where} cannot be over 100%")
        return out

    # -- lines ---------------------------------------------------------------

    def line(self, kind: str) -> dict:
        return copy.deepcopy((self.answers.get("lines") or {}).get(kind)
                             or {"mode": "none", "note": "not discussed"})

    def mode(self, kind: str) -> str:
        return self.spec["lines"][kind]["mode"]

    def horizon_end(self, name: str) -> date:
        return self.spec["ends"].get(f"{name}_until") or plan_doc.add_years(
            self.as_of, self.spec["ints"][f"{name}_years"])

    def _estimated(self, kind: str) -> dict:
        """An `auto` line as the amount beans estimated for it."""
        line = self.line(kind)
        growth = self.spec["rates"][
            "income_growth" if kind == "income" else "inflation"]
        return {**line, "mode": "scalar", "amount": self.run_rates[kind],
                "growth": eio.rate_str(growth, 4)}

    def _scaled(self, kind: str, factor: Decimal) -> dict:
        """Every amount on the line times `factor`."""
        line = (self._estimated(kind) if self.mode(kind) == "auto"
                else self.line(kind))

        def scale(row: dict) -> dict:
            return {**row, "amount": eio.money_str(
                eio.dec(row.get("amount", 0)) * factor)}

        if line["mode"] == "scalar":
            return scale(line)
        for key in ("segments", "flows"):
            if line.get(key):
                line[key] = [scale(row) for row in line[key]]
        if line.get("people"):
            line["people"] = {name: [scale(row) for row in rows]
                              for name, rows in line["people"].items()}
        return line

    def schedules(self, kind: str) -> dict[str, list[dict]]:
        """A line as dated rows for each person, with '' for an unnamed one.
        A line with an amount and a length becomes the schedule it means."""
        line = (self._estimated(kind) if self.mode(kind) == "auto"
                else self.line(kind))
        if line["mode"] == "scalar":
            rows = [{"from": self.as_of.isoformat(), "amount": line["amount"],
                     "growth": line.get("growth", "0%")}]
            if line.get("years") is not None:
                end = plan_doc.add_years(self.as_of, int(line["years"]))
                rows.append({"from": plan_doc.first_day_without(
                    end).isoformat(), "amount": "0"})
            return {"": rows}
        if line.get("people"):
            return line["people"]
        return {"": line.get("segments") or []}

    @staticmethod
    def with_schedules(line: dict, schedules: dict) -> dict:
        kept = {k: v for k, v in line.items() if k in (
            "note", "growth_reason", "discount_premium", "premium_reason")}
        if list(schedules) == [""]:
            return {**kept, "mode": "stream", "segments": schedules[""]}
        return {**kept, "mode": "stream", "people": schedules}

    def stops(self) -> dict[str, date]:
        """The date each person's income ends: the date it falls to zero for
        good, or the end of the working horizon."""
        out = {}
        for name, rows in self.schedules("income").items():
            stop = None
            for row in rows:
                if eio.dec(row.get("amount", 0)):
                    stop = None
                else:
                    stop = stop or date.fromisoformat(str(row["from"]))
            stop = stop or self.horizon_end("work")
            if stop > self.as_of and any(eio.dec(row.get("amount", 0))
                                         for row in rows):
                out[name] = stop
        return out

    # -- what each scenario changes --------------------------------------------
    #
    # Each returns (label, what changes in words, lines, settings, cautions).

    def _working(self) -> dict[str, date]:
        if self.mode("income") == "none":
            raise NotRun("no income from work in the base case")
        if self.line("income").get("flows"):
            raise NotRun("income is a set of lump sums and not regular pay",
                         "put pay on a monthly schedule")
        stops = self.stops()
        if not stops:
            raise NotRun("nobody's work goes on after the as-of date")
        return stops

    def _facts(self, given: dict, where: str, when: str) -> dict:
        """The lines only the household can give. All of them, or none run."""
        lines = given.get("lines") or {}
        missing = [kind for kind in FACTS if lines.get(kind) is None]
        if missing:
            raise NotRun(
                f"{' and '.join(FACT_NAMES[k] for k in missing)} {when} "
                f"{'has' if missing == ['consumption'] else 'have'} not been "
                "given",
                f"ask, and add {where}.lines with {' and '.join(missing)}, or "
                f"\"{UNCHANGED}\" for one the household says would not "
                "change")
        for kind, line in lines.items():
            if line != UNCHANGED and not isinstance(line, dict):
                raise InvalidAnswers(f"{where}.lines.{kind} must be a line, "
                                     f"or \"{UNCHANGED}\"")
        return {kind: line for kind, line in lines.items()
                if line != UNCHANGED}

    def lower_income(self, given: dict):
        self._working()
        cut = self.sizes["income_cut"]
        return ("Lower income", f"Income from work is {_pct(cut)} lower "
                "throughout", {"income": self._scaled("income", 1 - cut)},
                {}, [])

    def early_stop(self, given: dict):
        years = self.sizes["early_years"]
        moved, said = {}, []
        stops = self._working()
        schedules = self.schedules("income")
        for name, stop in stops.items():
            new = max(plan_doc.add_years(stop, -years), self.as_of)
            moved[name] = [row for row in schedules[name]
                           if date.fromisoformat(str(row["from"])) < new] + [
                               {"from": new.isoformat(), "amount": "0"}]
            said.append((f"{name} " if name else "")
                        + (f"on {new}" if new > self.as_of else "now")
                        + f" and not {stop}")
        change = f"Work stops {years} years sooner: {'; '.join(said)}"
        lines = {"income": self.with_schedules(
            self.line("income"), {**schedules, **moved})}
        lines.update(self._facts(given, "scenarios.early_stop",
                                 f"after work stops ({'; '.join(said)})"))
        return ("Early stop", change + ". Spending and benefits as the "
                "household gave them for that", lines, {}, [])

    def higher_spending(self, given: dict):
        if self.mode("consumption") == "none":
            raise NotRun("no spending in the base case")
        rise = self.sizes["spending_rise"]
        return ("Higher spending", f"Spending is {_pct(rise)} higher "
                "throughout",
                {"consumption": self._scaled("consumption", 1 + rise)}, {}, [])

    def loss_of(self, name: str, given: dict):
        stops = self._working()
        if name not in stops:
            raise NotRun(f"{name}'s income has already ended")
        left = {who: rows for who, rows in self.schedules("income").items()
                if who != name}
        line = self.line("income")
        lines = {"income": self.with_schedules(line, left) if left else {
            "mode": "none", "note": f"{name}'s income was the only one."}}
        lines.update(self._facts(
            given, f"scenarios.loss_of_earner.{name}",
            f"of the survivor without {name}'s income"))
        return (f"Loss of an earner: {name}", f"{name}'s income ends now. "
                "Spending and benefits are the survivor's, as the household "
                "gave them", lines, {}, [])

    def lower_benefits(self, given: dict):
        mode = self.mode("pension")
        if mode == "none":
            raise NotRun("no benefits in the base case")
        share, cut = self.sizes["benefit_share"], self.sizes[
            "benefit_cut_from"]
        line, cautions = self.line("pension"), []
        names = given.get("applies_to")
        if line.get("flows"):
            if names:
                raise InvalidAnswers("scenarios.lower_benefits.applies_to "
                                     "needs named schedules on the pension "
                                     "line")
            line["flows"] = [
                {**row, "amount": eio.money_str(eio.dec(row["amount"]) * share)}
                if date.fromisoformat(str(row["date"])) >= cut else row
                for row in line["flows"]]
        else:
            schedules = self.schedules("pension")
            unknown = [n for n in names or [] if n not in schedules]
            if unknown:
                raise InvalidAnswers(
                    "scenarios.lower_benefits.applies_to: no schedule named "
                    f"{', '.join(unknown)} on the pension line")
            line = self.with_schedules(line, {
                name: self._cut(rows, share, cut)
                if not names or name in names else rows
                for name, rows in schedules.items()})
        whose = ", ".join(names) if names else "Every benefit on the line"
        if not names:
            cautions.append("every benefit was reduced, as if all of them "
                            "were Social Security")
        return ("Lower benefits", f"{whose} pays {_pct(share)} of the "
                f"scheduled amount from {cut}", {"pension": line}, {},
                cautions)

    @staticmethod
    def _cut(rows: list[dict], share: Decimal, cut: date) -> list[dict]:
        """The schedule at `share` of its amounts from `cut` on. A row that is
        running on that date is split, from the level it has grown to."""
        out = []
        starts = [date.fromisoformat(str(row["from"])) for row in rows]
        for index, (start, row) in enumerate(zip(starts, rows)):
            amount = eio.dec(row.get("amount", 0))
            if start >= cut:
                out.append({**row, "amount": eio.money_str(amount * share)})
                continue
            out.append(row)
            ends = starts[index + 1] if index + 1 < len(rows) else date.max
            if ends > cut and amount:
                growth = eio.parse_rate(row.get("growth", "0%"),
                                        allow_negative=True) / 12
                level = amount * (1 + growth) ** _months(start, cut)
                out.append({**row, "from": cut.isoformat(),
                            "amount": eio.money_str(level * share)})
        return out

    def longer_life(self, given: dict):
        years = self.sizes["longer_years"]
        if "live_until" in self.spec["ends"]:
            end = plan_doc.add_years(self.spec["ends"]["live_until"], years)
            settings = {"live_until": end.isoformat()}
        else:
            settings = {"live_years": self.spec["ints"]["live_years"] + years}
        cautions = []
        for kind in FACTS:
            line = self.spec["lines"][kind]
            schedules = [*line.get("people", {}).values(),
                         line.get("segments", [])]
            if line.get("years") or any(
                    rows and not eio.dec(rows[-1]["amount"])
                    for rows in schedules):
                cautions.append(f"{FACT_NAMES[kind]} end on a date of their "
                                "own in the base case, so a longer horizon "
                                "adds none")
        return ("Longer life", f"The horizon is {years} years longer", {},
                settings, cautions)

    def _rate(self, label: str, step: Decimal, words: str):
        base = self.spec["rates"]["discount_rate"]
        rate = base + step
        if rate + min((line["premium"] for line in
                       self.spec["lines"].values()), default=0) < 0:
            raise NotRun(f"{_pct(base)} less {_pct(-step)} is below zero")
        source = self.spec["discount_rate_source"] or "source not given"
        return (label, f"The discount rate is {_pct(rate)}, {words}", {}, {
            "discount_rate": eio.rate_str(rate, 4),
            "discount_rate_source":
                f"{words}, which is {_pct(base)} ({source})",
            "rate_reason": self.spec["rate_reason"] or
                "The step is a test and not a view on rates."}, [])

    def lower_rate(self, given: dict):
        step = self.sizes["rate_step"]
        return self._rate("Lower discount rate", -step,
                          f"{_points(step)} below the base case")

    def higher_rate(self, given: dict):
        step = self.sizes["rate_step"]
        return self._rate("Higher discount rate", step,
                          f"{_points(step)} above the base case")

    def question(self, given: dict):
        lines = given.get("lines") or {}
        settings = given.get("settings") or {}
        if not given.get("change") or not (lines or settings):
            raise InvalidAnswers(
                f"scenarios.own {given.get('name')!r} needs `change`, saying "
                "what is different, and `lines` or `settings`")
        # The report repeats these words, so a figure in them has to be one
        # the document holds.
        stray = eio.figures(str(given["change"])) - eio.figures(
            json.dumps([lines, settings, self.answers]))
        if stray:
            raise InvalidAnswers(
                f"scenarios.own {given['name']!r}: `change` says "
                f"{', '.join(map(str, sorted(stray)))}, which is not in its "
                "lines or settings")
        return (given["name"], str(given["change"]), lines, settings, [])

    # -- the documents -------------------------------------------------------

    def plan(self) -> list[dict]:
        """Every scenario: what it changes, or why it is not run."""
        todo = []
        for key in STANDARD:
            given = self.asked.get(key) or {}
            if not isinstance(given, dict):
                raise InvalidAnswers(f"scenarios.{key} must be an object")
            if key != "loss_of_earner":
                todo.append((key.replace("_", "-"), LABELS[key], given,
                             getattr(self, key)))
                continue
            names = [n for n in self.schedules("income") if n] \
                if self.mode("income") != "none" else []
            unknown = set(given) - set(names) - {"not_run"}
            if unknown:
                raise InvalidAnswers(
                    "scenarios.loss_of_earner: the income line has no "
                    f"schedule named {', '.join(sorted(unknown))}")
            if "not_run" in given or not names:
                def unnamed(_):
                    self._working()
                    raise NotRun(
                        "the base case does not say whose pay is whose",
                        "give each earner a schedule under "
                        "lines.income.people, or a reason in "
                        "scenarios.loss_of_earner.not_run")
                todo.append(("loss-of-earner", "Loss of an earner", given,
                             unnamed))
                continue
            for name in names:
                todo.append((f"loss-of-{_slug(name)}",
                             f"Loss of an earner: {name}",
                             given.get(name) or {},
                             lambda g, name=name: self.loss_of(name, g)))
        for given in self.own:
            if not _slug(str(given.get("name") or "")):
                raise InvalidAnswers("every entry in scenarios.own needs a "
                                     "name")
            todo.append((_slug(given["name"]), given["name"], given,
                         self.question))
        slugs = [slug for slug, *_ in todo] + ["base", "scenarios"]
        twice = {slug for slug in slugs if slugs.count(slug) > 1}
        if twice:
            raise InvalidAnswers(f"two scenarios would be named "
                                 f"{', '.join(sorted(twice))}: rename one")

        out = []
        for slug, label, given, build in todo:
            row = {"scenario": slug, "label": label}
            try:
                if given.get("not_run"):
                    raise NotRun(str(given["not_run"]))
                label, change, lines, settings, cautions = build(given)
            except NotRun as why:
                out.append({**row, "status": "not run", "reason": str(why),
                            **({"to_run": why.to_run} if why.to_run else {})})
                continue
            out.append({**row, "label": label, "status": "run",
                        "change": change, "cautions": cautions,
                        "_lines": lines, "_settings": settings})
        return out

    def document(self, row: dict, base_name: str) -> tuple[str, list[str]]:
        """A scenario's document, and any warning the base case did not have."""
        answers = copy.deepcopy(self.answers)
        answers["lines"] = {**(answers.get("lines") or {}), **row["_lines"]}
        settings = answers["settings"] = dict(answers.get("settings") or {})
        for key, value in row["_settings"].items():
            other = {**build_config.END_DATES, **{
                v: k for k, v in build_config.END_DATES.items()}}.get(key)
            settings.pop(other, None)
            settings[key] = value
        answers["scenario"] = (f"{row['label']}. {row['change']}. Everything "
                               f"else is as in `{base_name}`.")
        spec = build_config.validate(answers)
        return build_config.render(spec), [
            text for text in spec["warnings"]
            if text not in self.spec["warnings"]]


def _points(step: Decimal) -> str:
    value = eio.rate_str(step).rstrip("%")
    return f"{value} point{'' if value == '1' else 's'}"


def check_changes(base: str, text: str, row: dict) -> list[str]:
    """The settings and lines that differ, which have to be the intended ones."""
    found = plan_doc.Plan(text).differs_from(plan_doc.Plan(base))
    allowed = {f"lines.{kind}" for kind in row["_lines"]}
    for key in row["_settings"]:
        allowed |= {f"settings.{key}",
                    f"settings.{build_config.END_DATES.get(key, key)}"}
        allowed |= {f"settings.{until}" for until, years
                    in build_config.END_DATES.items() if years == key}
    stray = [name for name in found if name not in allowed]
    if stray:                                           # a bug, not an input
        raise RuntimeError(f"{row['scenario']} also changes "
                           f"{', '.join(stray)}")
    return found


def build(answers: dict, prefix: str, *, beans: str,
          ledger: str | None) -> tuple[dict, dict]:
    """Every file to write, and the table."""
    home = Household(answers)
    stem = os.path.basename(prefix)
    base_name = f"{stem}-base.md"
    base_text = build_config.render(home.spec)
    decimals = eio.read_config_meta(beans, ledger)["decimals"]
    files = {f"{prefix}-base.md": base_text}

    with tempfile.TemporaryDirectory(prefix="beans-economic-") as folder:
        def value(name: str, text: str) -> tuple[dict, str]:
            path = Path(folder) / name
            path.write_text(text, encoding="utf-8")
            return (eio.run_plan(str(path), beans=beans, ledger=ledger),
                    eio.sha256(path))

        base, digest = value(base_name, base_text)
        home.run_rates = {kind: base[field]
                          for kind, field in RUN_RATES.items()}
        rows = []
        for row in home.plan():
            if row["status"] == "run":
                name = f"{stem}-{row['scenario']}.md"
                text, warnings = home.document(row, base_name)
                differs = check_changes(base_text, text, row)
                if not differs:
                    row["cautions"].append("the document reads the same as "
                                           "the base case")
                result, sha = value(name, text)
                found = eio.compare_runs(base, result, decimals)
                files[f"{prefix}-{row['scenario']}.md"] = text
                row.update(
                    document=name, sha256=sha, differs_in=differs,
                    warnings=warnings,
                    economic_net_worth=result["economic_net_worth"],
                    effect=next(r["delta"] for r in found["rows"]
                                if r["field"] == "economic_net_worth"),
                    lines=[r for r in found["rows"] if "effect" in r],
                    adds_up=found["adds_up"])
            rows.append({k: v for k, v in row.items() if k[0] != "_"})

    result = {
        "report": "beans-economic/scenarios",
        "as_of": home.as_of.isoformat(),
        "base": {"document": base_name, "sha256": digest,
                 "economic_net_worth": base["economic_net_worth"],
                 "accounting_net_worth": base["accounting_net_worth"],
                 "warnings": home.spec["warnings"]},
        "sizes": {key: value.isoformat() if isinstance(value, date)
                  else _pct(value) if isinstance(value, Decimal) else value
                  for key, value in home.sizes.items()},
        "scenarios": rows,
        "not_run": [{"label": row["label"], "reason": row["reason"]}
                    for row in rows if row["status"] == "not run"],
    }
    files[f"{prefix}-scenarios.json"] = json.dumps(
        result, indent=2, ensure_ascii=False) + "\n"
    return files, result


def table(result: dict) -> str:
    """The results as text, in the standard order."""
    lines = [("Base case", result["base"]["economic_net_worth"], "")]
    lines += [(row["label"], row.get("economic_net_worth", "not run"),
               row.get("effect", "")) for row in result["scenarios"]]
    wide = max(len(label) for label, *_ in lines)
    out = [f"{'As of ' + result['as_of']:<{wide}}  "
           f"{'Economic net worth':>18}  {'Change':>15}"]
    for label, worth, effect in lines:
        out.append(f"{label:<{wide}}  {_commas(worth):>18}  "
                   f"{_commas(effect):>15}".rstrip())
    for row in result["scenarios"]:
        if row["status"] == "not run":
            out.append(f"not run: {row['label']}: {row['reason']}"
                       + (f" ({row['to_run']})" if "to_run" in row else ""))
        for text in (*row.get("cautions", ()), *row.get("warnings", ())):
            out.append(f"note: {row['label']}: {text}")
    out += [f"warning: {text}" for text in result["base"]["warnings"]]
    return "\n".join(out)


def _commas(text: str) -> str:
    if not re.fullmatch(r"[-+]?\d+(\.\d+)?", text):
        return text
    sign = "+" if text.startswith("+") else ""
    return f"{sign}{Decimal(text):,}"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Write and value the base case and the standard scenarios.")
    parser.add_argument("answers", nargs="?", default="-",
                        help="answers JSON (default: stdin)")
    parser.add_argument("-o", "--out", required=True, metavar="PREFIX",
                        help="start of every file name, with its folder, "
                             "such as ebs/ebs-2026-11-30")
    parser.add_argument("-f", "--ledger", metavar="PATH", help="ledger file")
    parser.add_argument("--beans", default="beans", help="beans executable")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        raw = (sys.stdin.read() if args.answers == "-"
               else Path(args.answers).read_text(encoding="utf-8"))
        files, result = build(json.loads(raw), args.out, beans=args.beans,
                              ledger=args.ledger)
        eio.write_new(files)
    except json.JSONDecodeError as exc:
        print(f"error: answers are not JSON ({exc})", file=sys.stderr)
        return 2
    except (InvalidAnswers, eio.AmbiguousRate, eio.WouldOverwrite,
            OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except eio.BeansCommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(table(result))
    for path in files:
        print(f"wrote {path}", file=sys.stderr)
    return 0 if all(row.get("adds_up", True)
                    for row in result["scenarios"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
