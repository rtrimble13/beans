#!/usr/bin/env python3
"""Carry last year's plan to a new date, and explain what changed since.

The yearly update has to separate what time and the markets did from what the
client changed. That needs last year's assumptions valued at the new date, and
the copy is easy to get wrong by hand: a number of years counts from the as-of
date, so 52 years left alone quietly becomes a year longer.

``roll`` writes the copy. Every number of years becomes the date it ends, and
an amount that grows keeps the date it started from. Before anything is
written, the copy is valued at the OLD date too and has to give the old result
to the cent, which is the proof that nothing but the date moved.

``explain`` splits the whole change into three parts, each line by line:

  1. time and balances             last base case -> rolled forward
  2. the market's rate             rolled forward -> at the new discount rate
  3. the client's own facts        that           -> new base case

    ./roll_forward.py roll ebs-2026-11-30-base.md --to 2027-11-30 \\
        -o ebs-2027-11-30-rollforward.md -f ledger.db
    ./roll_forward.py explain --last ebs-2026-11-30-base.md \\
        --rolled ebs-2027-11-30-rollforward.md \\
        --new ebs-2027-11-30-base.md -f ledger.db -o ebs-2027-11-30-change.json

Read-only against the ledger, and the original document is never changed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import econ_io as eio
import plan_doc

STEPS = (("time and balances",
          "a later date, and what the household now has and owes, with last "
          "time's assumptions"),
         ("the market's rate",
          "the new discount rate, and nothing else. It says nothing about "
          "the household's own position"),
         ("the client's facts and assumptions",
          "everything the client confirmed or changed this time"))


class CannotRoll(Exception):
    """The plan cannot be carried forward, or the copy is not the same plan."""


def _read(path: str) -> plan_doc.Plan:
    plan = plan_doc.Plan(Path(path).read_text(encoding="utf-8"))
    if "as_of" not in plan.settings:
        raise CannotRoll(f"{path} has no as_of date in its Settings")
    return plan


def same_result(left: dict, right: dict) -> bool:
    return all(left[field] == right[field]
               for field in ("economic_net_worth", *eio.PARTS))


def roll(path: str, to: date, *, beans: str, ledger: str | None,
         last_ledger: str | None = None) -> tuple[str, dict]:
    plan = _read(path)
    old = plan.settings["as_of"]
    if to.isoformat() <= old:
        raise CannotRoll(f"{to} is not after the plan's date, {old}")
    before = eio.run_plan(path, beans=beans, ledger=last_ledger or ledger)
    text, said = plan.rolled(
        to, {"income": before["monthly_income_basis"],
             "consumption": before["monthly_expense_basis"]},
        f"Rolled forward from `{os.path.basename(path)}`, as of {old}, to "
        f"{to}. The assumptions are those of {old}: only the date and the "
        "balances are new.")

    with tempfile.TemporaryDirectory(prefix="beans-economic-") as folder:
        copy = os.path.join(folder, "rolled.md")
        Path(copy).write_text(text, encoding="utf-8")
        again = eio.run_plan(copy, "--as-of", old, beans=beans,
                             ledger=last_ledger or ledger)
        if not same_result(before, again):
            raise CannotRoll(
                f"valued at {old}, the copy gives "
                f"{again['economic_net_worth']} and the original "
                f"{before['economic_net_worth']}. Something other than the "
                "date changed, so nothing was written.")
        after = eio.run_plan(copy, beans=beans, ledger=ledger)
    return text, {
        "report": "beans-economic/roll-forward",
        "from": {"document": os.path.basename(path), "as_of": old,
                 "economic_net_worth": before["economic_net_worth"]},
        "to": {"as_of": to.isoformat(), "live_until": after["live_until"],
               "work_until": after["work_until"],
               "economic_net_worth": after["economic_net_worth"]},
        "written_differently": said,
        "gone_by": plan.gone_by(to),
    }


def explain(last: str, rolled: str, new: str, *, beans: str,
            ledger: str | None, last_ledger: str | None = None,
            decimals: int = 2) -> dict:
    old, middle, now = _read(last), _read(rolled), _read(new)
    if middle.settings["as_of"] != now.settings["as_of"]:
        raise CannotRoll(
            f"{rolled} is as of {middle.settings['as_of']} and {new} as of "
            f"{now.settings['as_of']}: roll forward to the new date")
    first = eio.run_plan(last, beans=beans, ledger=last_ledger or ledger)
    check = eio.run_plan(rolled, "--as-of", old.settings["as_of"],
                         beans=beans, ledger=last_ledger or ledger)
    if not same_result(first, check):
        raise CannotRoll(
            f"{rolled} is not {last} at a later date: valued at "
            f"{old.settings['as_of']} it gives {check['economic_net_worth']},"
            f" not {first['economic_net_worth']}. Roll it forward again, or "
            "give the books it was valued on with --last-ledger.")
    final = eio.run_plan(new, beans=beans, ledger=ledger)
    rate = f"{final['discount_rate_pct']}%"
    runs = [first, eio.run_plan(rolled, beans=beans, ledger=ledger),
            eio.run_plan(rolled, "--rate", rate, beans=beans, ledger=ledger),
            final]

    parts, total = [], Decimal(0)
    for (name, meaning), left, right in zip(STEPS, runs, runs[1:]):
        found = eio.compare_runs(left, right, decimals)
        change = eio.dec(right["economic_net_worth"]) \
            - eio.dec(left["economic_net_worth"])
        total += change
        parts.append({"part": name, "meaning": meaning,
                      "from": left["economic_net_worth"],
                      "to": right["economic_net_worth"],
                      "change": eio.signed_str(change, decimals), **found})
    whole = eio.dec(final["economic_net_worth"]) \
        - eio.dec(first["economic_net_worth"])
    return {
        "report": "beans-economic/change",
        "last": {"document": os.path.basename(last), "sha256": eio.sha256(last),
                 "as_of": first["as_of"],
                 "discount_rate": f"{first['discount_rate_pct']}%",
                 "economic_net_worth": first["economic_net_worth"]},
        "rolled": {"document": os.path.basename(rolled),
                   "sha256": eio.sha256(rolled)},
        "new": {"document": os.path.basename(new), "sha256": eio.sha256(new),
                "as_of": final["as_of"], "discount_rate": rate,
                "economic_net_worth": final["economic_net_worth"]},
        "parts": parts,
        "change": eio.signed_str(whole, decimals),
        "adds_up": total == whole and all(p["adds_up"] for p in parts),
        "differs_in": now.differs_from(middle),
        "gone_by": old.gone_by(date.fromisoformat(now.settings["as_of"])),
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Carry a plan to a later date, and explain the change.")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("roll", help="write the plan as of a later date")
    p.add_argument("config", help="the last base-case document")
    p.add_argument("--to", required=True, metavar="YYYY-MM-DD",
                   type=date.fromisoformat, help="the new as-of date")
    p.add_argument("-o", "--out", required=True, metavar="PATH",
                   help="the new document; an existing file is never "
                        "overwritten")
    q = commands.add_parser("explain", help="split the change into its parts")
    q.add_argument("--last", required=True, metavar="PATH",
                   help="the last base case")
    q.add_argument("--rolled", required=True, metavar="PATH",
                   help="what `roll` wrote")
    q.add_argument("--new", required=True, metavar="PATH",
                   help="the new base case")
    q.add_argument("-o", "--out", metavar="PATH")
    for each in (p, q):
        each.add_argument("-f", "--ledger", metavar="PATH", help="ledger file")
        each.add_argument("--last-ledger", metavar="PATH",
                          help="the copy of the books filed with the last "
                               "base case, if entries before its date have "
                               "changed since")
        each.add_argument("--beans", default="beans", help="beans executable")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    kwargs = {"beans": args.beans, "ledger": args.ledger,
              "last_ledger": args.last_ledger}
    try:
        if args.command == "roll":
            text, result = roll(args.config, args.to, **kwargs)
            eio.write_new({args.out: text})
            print(f"wrote {args.out}", file=sys.stderr)
            print(json.dumps(result, indent=2))
            return 0
        meta = eio.read_config_meta(args.beans, args.ledger)
        result = explain(args.last, args.rolled, args.new,
                         decimals=meta["decimals"], **kwargs)
        text = json.dumps(result, indent=2) + "\n"
        if args.out:
            eio.write_new({args.out: text})
            print(f"wrote {args.out}", file=sys.stderr)
        else:
            print(text, end="")
    except (CannotRoll, plan_doc.CannotVary, eio.AmbiguousRate,
            eio.WouldOverwrite, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except eio.BeansCommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not result["adds_up"]:
        print("warning: the parts do not add up. Do not brief from this.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
