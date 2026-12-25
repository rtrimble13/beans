#!/usr/bin/env python3
"""What does this economic balance sheet actually depend on?

`beans economic bs` answers "what is my economic net worth". That number is a
model output, not a measurement: on one real ledger it ranges from -$114,890
to +$1,069,480 depending only on assumptions nobody validated. Quoting the
point estimate alone is the single output shape that misleads.

So this script quotes the range instead. It re-runs the model across each
assumption in turn and reports:

  * the span each input produces, ranked — which one to go and think about;
  * the SCHEDULES themselves. Once income or spending is a dated schedule the
    global settings no longer feed it, so each line's amounts, its growth and
    the date work stops are varied in a temporary copy of the document;
  * whether an input is INERT, because the config pins it and the global
    setting no longer does anything;
  * what was NOT TESTED, beside the sign flips, so that an empty list of flips
    is never read as a clean result;
  * whether the input is monotonic, because the discount rate is not: it
    discounts human capital AND future consumption, over different horizons,
    so "be conservative, raise the rate" moves the answer in a direction that
    depends on where you started;
  * the PREMIUM on income, apart from the base rate: raising the base rate
    moves every line and holds each line's own premium where it is;
  * the SIGN-FLIP boundary — the value at which economic net worth crosses
    zero — which is the most useful single sentence this analysis produces.

Costs one `beans economic npv` run per grid point (roughly 50-80 runs, ten
seconds or so). Everything is read-only, and the plan on disk is never changed.

    ./sensitivity.py --file plan.md
    ./sensitivity.py --file plan.md --compare retire-early.md
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import date
from decimal import Decimal

import econ_io as eio
import plan_doc

# Grids are absolute for rates (a plausible band) and relative for horizons
# (a life decision is "five years earlier", not "at 3%").
RATE_GRIDS = {
    "discount_rate": ["1%", "2%", "3%", "4%", "5%", "6%", "7%"],
    "income_growth": ["0%", "1%", "2%", "3%", "4%"],
    "inflation": ["0%", "1%", "2%", "3%", "4%"],
    "income_premium": ["0%", "1%", "2%", "3%", "4%"],
}
HORIZON_OFFSETS = (-10, -5, 0, 5, 10)

FLAGS = {"discount_rate": "--rate", "income_growth": "--growth",
         "inflation": "--inflation", "work_years": "--work-years",
         "live_years": "--live-years", "income_premium": "--income-premium"}
# What a horizon is swept with when the plan gives the date it ends.
DATED = {"work_years": ("work", "--work-until"),
         "live_years": ("live", "--live-until")}
LABELS = {"discount_rate": "discount rate", "income_growth": "income growth",
          "inflation": "inflation", "work_years": "years until you stop working",
          "live_years": "planning horizon",
          "income_premium": "premium for uncertain pay"}

# Varied in a copy of the document, because no flag reaches a schedule.
LEVEL_GRID = ("-20%", "-10%", "0%", "+10%", "+20%")
LEVELS = {"income_level": ("income", "income from work"),
          "spending_level": ("consumption", "spending"),
          "pension_level": ("pension", "pension and benefits"),
          "inheritance_level": ("inheritance", "expected inheritance"),
          "bequest_level": ("bequest", "bequests"),
          "other_level": ("other", "other obligations")}
GROWTH_GRID = ("-1%", "-0.5%", "0%", "+0.5%", "+1%")
GROWTHS = {"income_schedule_growth": ("income", "growth in income"),
           "spending_schedule_growth": ("consumption", "growth in spending"),
           "pension_schedule_growth": ("pension", "growth in benefits")}
RETIREMENT = "retirement_date"
PARAMETERS = (*FLAGS, *LEVELS, *GROWTHS, RETIREMENT)
# What an `auto` line is scaled by: its run-rate, passed back as an override.
RUN_RATES = {"income": ("--income", "monthly_income_basis"),
             "consumption": ("--expense", "monthly_expense_basis")}

TOGETHER = "changes that happen together"
INFLATION_CAUTION = (
    "moves the growth of spending and leaves the discount rate alone, so it "
    "tests spending that outruns prices, not inflation in general. General "
    "inflation raises the discount rate, income and spending together, and "
    "changes little.")


def run(flags: list[str], *, config: str | None, beans: str,
        ledger: str | None) -> dict:
    return eio.run_plan(config, *flags, beans=beans, ledger=ledger)


def base_assumptions(data: dict) -> dict:
    """The assumptions actually in force, read back from the report rather
    than from what we think we passed."""
    return {
        "as_of": data["as_of"],
        "discount_rate": Decimal(str(data["discount_rate_pct"])) / 100,
        "income_growth": Decimal(str(data["income_growth_pct"])) / 100,
        "inflation": Decimal(str(data["inflation_pct"])) / 100,
        "work_years": int(data["work_months"]) // 12,
        "live_years": int(data["live_months"]) // 12,
        "dated": {name: date.fromisoformat(data[f"{name}_until"])
                  for name in data.get("dated_horizons", [])},
        "premiums": {kind: (Decimal(str(rate))
                            - Decimal(str(data["discount_rate_pct"]))) / 100
                     for kind, rate in data.get("line_rates_pct",
                                                {}).items()},
    }


def _axis(parameter: str, base: dict) -> tuple[str, list, "callable"]:
    """The flag that varies a setting, its grid, and how a value is written."""
    if parameter in RATE_GRIDS:
        grid = [eio.parse_rate(v, field=parameter, allow_negative=True)
                for v in RATE_GRIDS[parameter]]
        if parameter == "discount_rate":
            # A line with a negative premium cannot go below a rate of zero.
            lowest = min(base.get("premiums", {}).values(), default=0)
            grid = [rate for rate in grid if rate + lowest >= 0]
        return FLAGS[parameter], grid, lambda x: eio.rate_str(x, places=4)
    name, flag = DATED[parameter]
    if name in base.get("dated", {}):
        end = base["dated"][name]
        return flag, list(HORIZON_OFFSETS), \
            lambda x: plan_doc.add_years(end, int(round(x))).isoformat()
    return FLAGS[parameter], \
        sorted({max(1, base[parameter] + off) for off in HORIZON_OFFSETS}), \
        lambda x: str(int(round(x)))


def _bisect_zero(flag: str, text_of, low, high, *, config, beans, ledger,
                 is_rate: bool, rounds: int = 14):
    """Find where economic net worth crosses zero between two grid points."""
    def value_at(x):
        text = text_of(x)
        result = run([flag, text], config=config, beans=beans, ledger=ledger)
        return text, eio.dec(result["economic_net_worth"])

    lo_text, lo_val = value_at(low)
    hi_text, hi_val = value_at(high)
    if (lo_val > 0) == (hi_val > 0):
        return None
    for _ in range(rounds):
        mid = (low + high) / 2
        mid_text, mid_val = value_at(mid)
        if (mid_val > 0) == (lo_val > 0):
            low, lo_val, lo_text = mid, mid_val, mid_text
        else:
            high, hi_val, hi_text = mid, mid_val, mid_text
        if not is_rate and abs(high - low) <= 1:
            break
    return {"crosses_between": [lo_text, hi_text],
            "boundary": hi_text if lo_val > 0 else lo_text,
            "direction": ("negative above" if lo_val > 0
                          else "negative below")}


def sweep(parameter: str, base: dict, *, config, beans, ledger,
          decimals: int) -> dict:
    flag, numeric, text_of = _axis(parameter, base)
    if "as_of" in base and flag.endswith("-until"):
        numeric = [x for x in numeric
                   if text_of(x) > base["as_of"]]
    values = [text_of(x) for x in numeric]

    points = []
    for text in values:
        result = run([flag, text], config=config, beans=beans, ledger=ledger)
        points.append({"value": text,
                       "economic_net_worth": result["economic_net_worth"]})

    out = summarize(parameter, LABELS[parameter], points, decimals)
    out["flag"] = flag
    if parameter == "inflation" and not out["inert"]:
        out["caution"] = INFLATION_CAUTION

    worths = [eio.dec(p["economic_net_worth"]) for p in points]
    for (a_text, a_val), (b_text, b_val) in zip(
            zip(values, worths), zip(values[1:], worths[1:])):
        if (a_val > 0) != (b_val > 0):
            found = _bisect_zero(
                flag, text_of, numeric[values.index(a_text)],
                numeric[values.index(b_text)], config=config, beans=beans,
                ledger=ledger, is_rate=parameter in RATE_GRIDS)
            if found:
                out["sign_flip"] = found
            break
    return out


def summarize(parameter: str, label: str, points: list[dict],
              decimals: int) -> dict:
    """The span, shape and inertness of one sweep."""
    worths = [eio.dec(p["economic_net_worth"]) for p in points]
    low, high = min(worths), max(worths)
    span = high - low
    rising = all(b >= a for a, b in zip(worths, worths[1:]))
    falling = all(b <= a for a, b in zip(worths, worths[1:]))

    out = {
        "parameter": parameter,
        "label": label,
        "points": points,
        "min": eio.money_str(low, decimals),
        "max": eio.money_str(high, decimals),
        "span": eio.money_str(span, decimals),
        "monotonic": bool(rising or falling),
        # A span of zero means the config pins this line — a stream-mode
        # schedule carries its own growth, so the global setting is dead.
        "inert": span == 0,
    }
    if not (rising or falling):
        peak = max(range(len(worths)), key=lambda i: worths[i])
        out["note"] = (
            f"not monotonic — economic net worth peaks at "
            f"{points[peak]['value']} and falls away on both sides, so "
            "moving this in the 'conservative' direction does not reliably "
            "lower the answer")
    return out


# -- sweeping the document itself --------------------------------------------

class Variants:
    """Runs changed copies of a plan. The copies live in a temporary
    directory and the plan itself is only ever read."""

    def __init__(self, config: str | None, base_run: dict, folder: str, *,
                 beans: str, ledger: str | None):
        self.config, self.base_run, self.folder = config, base_run, folder
        self.beans, self.ledger = beans, ledger
        text = ""
        if config:
            with open(config, encoding="utf-8") as handle:
                text = handle.read()
        self.plan = plan_doc.Plan(text)
        if not config:                       # the CLI estimates both lines
            for kind in RUN_RATES:
                self.plan.lines[kind].mode = "auto"
        self.as_of = date.fromisoformat(
            self.plan.settings.get("as_of") or date.today().isoformat())

    def mode(self, kind: str) -> str:
        return self.plan.lines[kind].mode

    def worth(self, text: str) -> Decimal:
        path = os.path.join(self.folder, "variant.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        result = run([], config=path, beans=self.beans, ledger=self.ledger)
        return eio.dec(result["economic_net_worth"])

    def at_level(self, kind: str, change: Decimal) -> Decimal:
        if self.mode(kind) == "auto":
            flag, field = RUN_RATES[kind]
            amount = eio.dec(self.base_run[field]) * (1 + change)
            result = run([flag, eio.money_str(amount)], config=self.config,
                         beans=self.beans, ledger=self.ledger)
            return eio.dec(result["economic_net_worth"])
        return self.worth(self.plan.scaled(kind, change))

    def applicable(self) -> list[str]:
        """The parameters that mean something for this plan."""
        names = [name for name, (kind, _) in LEVELS.items()
                 if self.mode(kind) != "none"]
        names += [name for name, (kind, _) in GROWTHS.items()
                  if self.plan.lines[kind].has_own_growth]
        if self.plan.work_stops():
            names.append(RETIREMENT)
        return names


def _direction(before: Decimal, after: Decimal) -> str:
    return "negative above" if before > after else "negative below"


def sweep_level(parameter: str, variants: Variants, decimals: int) -> dict:
    kind, label = LEVELS[parameter]
    changes = [eio.parse_rate(v, field=parameter, allow_negative=True)
               for v in LEVEL_GRID]
    worths = [variants.at_level(kind, change) for change in changes]
    points = [{"value": text, "economic_net_worth": eio.money_str(w, decimals)}
              for text, w in zip(LEVEL_GRID, worths)]
    out = summarize(parameter, label, points, decimals)
    if out["inert"]:
        return out
    # A line's value is its amount times a constant, so the crossing is on a
    # straight line and needs no search. Report it beyond the grid too: "income
    # would have to fall 57%" is worth knowing.
    slope = (worths[-1] - worths[0]) / (changes[-1] - changes[0])
    crossing = changes[0] - worths[0] / slope
    if -1 <= crossing <= 1:
        out["break_even"] = {
            "change": f"{crossing * 100:+.1f}%",
            "direction": _direction(worths[0], worths[-1])}
        for index in range(len(changes) - 1):
            if changes[index] <= crossing <= changes[index + 1]:
                out["sign_flip"] = {
                    "crosses_between": [LEVEL_GRID[index],
                                        LEVEL_GRID[index + 1]],
                    "boundary": out["break_even"]["change"],
                    "direction": out["break_even"]["direction"]}
                break
    return out


def _narrow(low, high, low_worth, high_worth, value_at, *, rounds, done):
    """Bisect a sign change between two points already known to straddle it."""
    for _ in range(rounds):
        if done(low, high):
            break
        middle = (low + high) / 2 if isinstance(low, Decimal) \
            else (low + high) // 2
        worth = value_at(middle)
        if (worth > 0) == (low_worth > 0):
            low, low_worth = middle, worth
        else:
            high, high_worth = middle, worth
    return low, high


def sweep_growth(parameter: str, variants: Variants, decimals: int) -> dict:
    kind, label = GROWTHS[parameter]

    def value_at(points: Decimal) -> Decimal:
        return variants.worth(variants.plan.growth_shifted(kind, points))

    changes = [eio.parse_rate(v, field=parameter, allow_negative=True)
               for v in GROWTH_GRID]
    worths = [value_at(change) for change in changes]
    points = [{"value": f"{text} a year",
               "economic_net_worth": eio.money_str(w, decimals)}
              for text, w in zip(GROWTH_GRID, worths)]
    out = summarize(parameter, label, points, decimals)
    for index in range(len(changes) - 1):
        if (worths[index] > 0) != (worths[index + 1] > 0):
            low, high = _narrow(
                changes[index], changes[index + 1], worths[index],
                worths[index + 1], value_at, rounds=8,
                done=lambda a, b: b - a < Decimal("0.0001"))
            edge = high if worths[index] > 0 else low
            out["sign_flip"] = {
                "crosses_between": [GROWTH_GRID[index],
                                    GROWTH_GRID[index + 1]],
                "boundary": f"{edge * 100:+.2f}% a year",
                "direction": _direction(worths[index], worths[index + 1])}
            break
    return out


def sweep_retirement(variants: Variants,
                     decimals: int) -> tuple[dict | None, list[str]]:
    """Move the date work stops. Returns the sweep, and why any point in the
    grid could not be run."""
    plan, stop, skipped = variants.plan, variants.plan.work_stops(), []

    def value_at(years: int) -> Decimal:
        return variants.worth(plan.work_stops_moved(years, variants.as_of))

    offsets, worths = [], []
    for years in HORIZON_OFFSETS:
        try:
            worths.append(value_at(years))
            offsets.append(years)
        except plan_doc.CannotVary as exc:
            skipped.append(f"{years:+d} years: {exc}")

    def when(years: int) -> str:
        """The date, or each person's when they stop on different ones."""
        stops = plan.stops()
        if len(set(stops.values())) == 1:
            return plan_doc.add_years(stop, years).isoformat()
        return ", ".join(f"{person} {plan_doc.add_years(end, years)}"
                         for person, end in stops.items())

    dates = [when(years) for years in offsets]
    points = [{"value": text, "years": years,
               "economic_net_worth": eio.money_str(w, decimals)}
              for text, years, w in zip(dates, offsets, worths)]
    if len(points) < 2:
        return None, skipped
    out = summarize(RETIREMENT, "date you stop working", points, decimals)
    out["moves_with_it"] = (["spending"] if plan.spending_steps_with_work()
                            else [])
    out["caution"] = (
        "only the income schedule moves" + (
            ", with the change in spending dated the same day"
            if out["moves_with_it"] else "; spending stays as written")
        + ". Benefits keep their own start dates and amounts. If they would "
        "change too, write a second document and use --compare.")
    for index in range(len(offsets) - 1):
        if (worths[index] > 0) != (worths[index + 1] > 0):
            try:
                low, high = _narrow(
                    offsets[index], offsets[index + 1], worths[index],
                    worths[index + 1], value_at, rounds=5,
                    done=lambda a, b: b - a <= 1)
            except plan_doc.CannotVary:
                low, high = offsets[index], offsets[index + 1]
            low, high = when(low), when(high)
            positive_first = worths[index] > 0
            out["sign_flip"] = {
                "crosses_between": [low, high],
                "boundary": high if positive_first else low,
                "direction": ("negative from" if positive_first
                              else "negative to")}
            break
    return out, skipped


def not_tested(plan: plan_doc.Plan, wanted: list[str], asked: bool,
               applicable: list[str], skipped: list[str],
               inert: list[str]) -> list[dict]:
    """What the sweeps say nothing about. Read with `sign_flips`."""
    gaps = []
    if asked:
        missing = [n for n in (*FLAGS, *applicable) if n not in wanted]
        if missing:
            gaps.append({"what": ", ".join(missing),
                         "why": "left out by --sweep"})
    if skipped:
        gaps.append({"what": RETIREMENT, "why": "; ".join(skipped)})
    if RETIREMENT not in applicable and plan.lines["income"].mode != "none" \
            and (RETIREMENT in wanted or "work_years" in inert):
        gaps.append({"what": RETIREMENT,
                     "why": "the plan gives no date for the end of income. "
                            + ("Its length is fixed on the income line; "
                               "change it in a second document and use "
                               "--compare" if "work_years" in inert
                               else "work_years sets it instead")})
    dated = [LEVELS[f"{kind}_level"][1] for kind in
             ("pension", "inheritance", "bequest", "other")
             if plan.lines[kind].mode == "stream"]
    if dated:
        gaps.append({"what": f"dates of: {', '.join(dated)}",
                     "why": "only the amounts are varied; move a date in a "
                            "second document and use --compare"})
    gaps.append({"what": TOGETHER,
                 "why": "each assumption is varied alone; losing an earner, "
                        "for example, changes income, spending and benefits. "
                        "scenarios.py runs the standard ones"})
    return gaps


def compare(base_config, other_config, *, beans, ledger, decimals) -> dict:
    """Two plans, line by line."""
    left = run([], config=base_config, beans=beans, ledger=ledger)
    right = run([], config=other_config, beans=beans, ledger=ledger)
    return {"base_config": base_config or "(no config)",
            "other_config": other_config,
            "base_as_of": left["as_of"], "other_as_of": right["as_of"],
            **eio.compare_runs(left, right, decimals)}


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Report what an economic balance sheet depends on.")
    parser.add_argument("--file", dest="config", metavar="PATH",
                        help="economic config document (else CLI defaults)")
    parser.add_argument("--sweep", metavar="LIST",
                        help="comma-separated parameters to sweep (default: "
                             "every one that applies to the plan, of "
                             f"{', '.join(PARAMETERS)})")
    parser.add_argument("--compare", metavar="PATH",
                        help="also diff against a second config document")
    parser.add_argument("-f", "--ledger", metavar="PATH", help="ledger file")
    parser.add_argument("--beans", default="beans", help="beans executable")
    parser.add_argument("-o", "--out", metavar="PATH")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    meta = eio.read_config_meta(args.beans, args.ledger)
    decimals = meta["decimals"]

    asked = args.sweep is not None
    wanted = [p.strip() for p in (args.sweep or "").split(",") if p.strip()]
    unknown = [p for p in wanted if p not in PARAMETERS]
    if unknown:
        print(f"error: unknown parameter(s): {', '.join(unknown)}. "
              f"Choose from {', '.join(PARAMETERS)}.", file=sys.stderr)
        return 2

    try:
        base_run = run([], config=args.config, beans=args.beans,
                       ledger=args.ledger)
    except eio.BeansCommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    base = base_assumptions(base_run)

    sweeps, skipped = [], []
    with tempfile.TemporaryDirectory(prefix="beans-economic-") as folder:
        variants = Variants(args.config, base_run, folder, beans=args.beans,
                            ledger=args.ledger)
        applicable = variants.applicable()
        if not asked:
            wanted = [*FLAGS, *applicable]
        for parameter in wanted:
            if parameter in FLAGS:
                sweeps.append(sweep(parameter, base, config=args.config,
                                    beans=args.beans, ledger=args.ledger,
                                    decimals=decimals))
            elif parameter not in applicable:
                if parameter != RETIREMENT:
                    print(f"note: {parameter} does not apply to this plan",
                          file=sys.stderr)
            elif parameter in LEVELS:
                sweeps.append(sweep_level(parameter, variants, decimals))
            elif parameter in GROWTHS:
                sweeps.append(sweep_growth(parameter, variants, decimals))
            else:
                found, skipped = sweep_retirement(variants, decimals)
                if found:
                    sweeps.append(found)
    ranked = sorted((s for s in sweeps if not s["inert"]),
                    key=lambda s: eio.dec(s["span"]), reverse=True)

    result = {
        "report": "beans-economic/sensitivity",
        "config": args.config,
        "config_sha256": eio.sha256(args.config) if args.config else None,
        "base": {
            "economic_net_worth": base_run["economic_net_worth"],
            "accounting_net_worth": base_run["accounting_net_worth"],
            "assumptions": {
                "discount_rate": eio.rate_str(base["discount_rate"]),
                "income_growth": eio.rate_str(base["income_growth"]),
                "inflation": eio.rate_str(base["inflation"]),
                "work_years": base["work_years"],
                "live_years": base["live_years"],
                **{f"{name}_until": end.isoformat()
                   for name, end in base["dated"].items()},
                "line_rates": {kind: eio.rate_str(
                    base["discount_rate"] + premium)
                    for kind, premium in base["premiums"].items()},
            },
            "basis": variants.plan.basis or "not stated",
            "monthly_income_basis": base_run.get("monthly_income_basis"),
            "monthly_expense_basis": base_run.get("monthly_expense_basis"),
            "run_rate_accounts": base_run.get("run_rate_accounts", {}),
        },
        "sweeps": sweeps,
        "drivers": [s["parameter"] for s in ranked],
        "inert": [s["parameter"] for s in sweeps if s["inert"]],
        "sign_flips": {s["parameter"]: s["sign_flip"] for s in sweeps
                       if "sign_flip" in s},
        "not_tested": not_tested(variants.plan, wanted, asked, applicable,
                                 skipped,
                                 [s["parameter"] for s in sweeps
                                  if s["inert"]]),
        "currency": meta["currency"],
    }
    if args.compare:
        result["comparison"] = compare(args.config, args.compare,
                                       beans=args.beans, ledger=args.ledger,
                                       decimals=decimals)
        if "note" in result["comparison"]:
            print(f"warning: {result['comparison']['note']}", file=sys.stderr)

    text = json.dumps(result, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
        print(f"wrote {args.out} — {len(sweeps)} sweeps, "
              f"{len(result['sign_flips'])} sign flip(s)", file=sys.stderr)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
