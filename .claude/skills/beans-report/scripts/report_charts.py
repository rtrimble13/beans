"""Chart specs for the period report and the trend briefing.

The drawing is `beans chart render`'s job (beans 1.3 or later): one renderer
and one style for the CLI and the skill alike. This module only decides
*which* charts a report carries and fills their specs with figures copied
verbatim from the `beans --json` reports the report was built from, or from
`series.py` and `trend.py` output. It does no money arithmetic: a value is
either passed through as the string beans printed, or is a fitted line that
`trend.py` itself computed.

The set of charts is fixed, like the report's sections, so one month's report
can be laid beside the last:

| Section | Chart | Kind |
|---|---|---|
| 2 Key figures | Net worth at each month end (quarter end for a quarter) | line |
| 2 Key figures | Income and expenses, per month (per quarter for a quarter) | bars |
| 3 Income statement | Largest expense lines against the comparisons | hbars |
| 5 Cash flows | Beginning cash to ending cash | waterfall |
| 7 Budget | % of each expense budget used | bullet |

A chart whose data is missing is left out, never drawn empty.
"""

from __future__ import annotations

import calendar
import json

import beans_io as bio

MIN_BEANS = "1.3.0"
TOP_EXPENSES = 8
MAX_PANELS = 6


def render_svg(spec: dict, *, beans: str = "beans") -> str:
    """Draw a spec with `beans chart render -`."""
    return bio.run_input(["chart", "render", "-"], json.dumps(spec),
                         beans=beans)


def _short(name: str) -> str:
    """'Expenses:Food:Groceries' -> 'Food · Groceries'."""
    parts = name.split(":")
    if len(parts) > 1 and parts[0] in ("Expenses", "Income", "Assets",
                                       "Liabilities", "Equity"):
        parts = parts[1:]
    return " · ".join(parts)


def _window(keys: list[str]) -> str:
    return keys[0] if len(keys) == 1 else f"{keys[0]} to {keys[-1]}"


# -- the period report -------------------------------------------------------

def net_worth_points(networth: dict | None, period: dict) -> list[dict]:
    """The month-end (or quarter-end) net worth rows `gather` collected,
    none after the period end."""
    if not networth or not networth.get("rows"):
        return []
    return [r for r in networth["rows"] if r["as_of"] <= period["end"]]


def period_specs(data: dict) -> list[tuple[int, str, dict]]:
    """(section number, file name, spec) for every chart this report can
    carry, in the order they appear."""
    d = int(data["decimals"])
    period = data["period"]
    out: list[tuple[int, str, dict]] = []

    points = net_worth_points(data.get("networth"), period)
    if len(points) >= 2:
        grain = "Quarter-end" if period["grain"] == "quarter" else "Month-end"
        keys = [p["month"] for p in points]
        out.append((2, "net-worth", {
            "chart": "line", "title": "Net worth", "decimals": d,
            "subtitle": f"{grain}, {_window(keys)}",
            "categories": keys,
            "partial": [p["as_of"] < _month_last_day(p["month"])
                        for p in points],
            "series": [{"name": "Net worth",
                        "values": [p["net_worth"] for p in points]}]}))

    flows = data.get("flow_trend") or data.get("monthly")
    if flows and flows.get("rows"):
        rows = flows["rows"]
        keys = [r["period"] for r in rows]
        grain = "Quarterly" if flows.get("grain") == "quarter" else "Monthly"
        out.append((2, "income-expenses", {
            "chart": "bars", "title": "Income and expenses", "decimals": d,
            "subtitle": f"{grain}, {_window(keys)}",
            "categories": keys,
            "partial": [bool(r.get("partial")) for r in rows],
            "series": [
                {"name": "Income", "values": [r["income"] for r in rows]},
                {"name": "Expenses", "values": [r["expenses"] for r in rows]},
            ]}))

    spec = _expenses_spec(data, d)
    if spec:
        out.append((3, "largest-expenses", spec))

    cash = data.get("cashflow")
    if cash:
        out.append((5, "cash-flow", {
            "chart": "waterfall", "title": "Cash flow", "decimals": d,
            "subtitle": f"Where cash went, {period['label']}",
            "steps": [
                {"label": "Beginning cash", "kind": "total",
                 "value": cash["cash_beginning"]},
                {"label": "Operating", "value": cash["net_operating"]},
                {"label": "Investing", "value": cash["net_investing"]},
                {"label": "Financing", "value": cash["net_financing"]},
                {"label": "Ending cash", "kind": "total",
                 "value": cash["cash_ending"]},
            ]}))

    budget = data.get("budget") or {}
    lines = sorted((r for r in budget.get("rows", [])
                    if r.get("type") == "expense"),
                   key=lambda r: r["account"])
    if lines:
        out.append((7, "budget", {
            "chart": "bullet", "title": "Budget used", "decimals": d,
            "subtitle": f"Expense budgets, {period['label']}",
            "rows": [{"label": _short(r["account"]), "actual": r["actual"],
                      "target": r["budget"]} for r in lines]}))
    return out


def _month_last_day(month: str) -> str:
    year, mon = int(month[:4]), int(month[5:])
    return f"{month}-{calendar.monthrange(year, mon)[1]:02d}"


def _expenses_spec(data: dict, d: int) -> dict | None:
    period = data["period"]
    current = data["income"].get("expenses") or {}
    comparisons = []
    prior = data.get("prior") or {}
    if prior.get("flows") and prior.get("income"):
        comparisons.append((prior["label"], prior["income"]["expenses"]))
    year_ago = data.get("year_ago") or {}
    if year_ago.get("income"):
        comparisons.append((year_ago["label"],
                            year_ago["income"]["expenses"]))
    names = sorted(current, key=lambda n: (-bio.dec(current[n]), n))
    names = [n for n in names if bio.dec(current[n]) > 0][:TOP_EXPENSES]
    if not names:
        return None
    zero = "0"
    series = [{"name": period["label"],
               "values": [current[n] for n in names]}]
    for label, lines in comparisons:
        series.append({"name": label,
                       "values": [lines.get(n, zero) for n in names]})
    subtitle = f"The {len(names)} largest expense lines, {period['label']}"
    if comparisons:
        subtitle += ", against " + " and ".join(c[0] for c in comparisons)
    return {"chart": "hbars", "title": "Largest expenses", "decimals": d,
            "subtitle": subtitle, "categories": [_short(n) for n in names],
            "series": series}


# -- the trend briefing ------------------------------------------------------

TOTAL_TITLES = {"total_income": "Total income",
                "total_expenses": "Total expenses",
                "net_income": "Net income"}


def trend_spec(series: dict, result: dict) -> dict | None:
    """A small multiple per reported finding: the series as gathered, its
    classification, and what the classification rests on (the fitted line
    for drift, the outlier for a one-off)."""
    import trend as tr   # the fit lives there; imported lazily to avoid a cycle

    decimals = int(series.get("decimals", 2))
    grain = series.get("grain") or "month"
    totals = series.get("totals", {})
    accounts = series.get("accounts", {})
    panels = []
    for finding in result.get("findings", [])[:MAX_PANELS]:
        name = finding["name"]
        values = totals.get(name) if finding["kind"] == "total" \
            else accounts.get(name)
        if not values or sum(v is not None for v in values) < 2:
            continue
        verdict = finding["classification"]
        panel = {"title": TOTAL_TITLES.get(name, _short(name)),
                 "badge": verdict, "values": values,
                 "note": _trend_note(finding, grain),
                 "zero": verdict not in (tr.DRIFT, tr.STEP)}
        if verdict == tr.DRIFT:
            points = [(i, bio.dec(v)) for i, v in enumerate(values)
                      if v is not None]
            slope, intercept, _ = tr.linear_fit(points)
            panel["fit"] = [bio.money_str(intercept, decimals + 2),
                            bio.money_str(slope, decimals + 2)]
        if verdict == tr.ONE_OFF and finding.get("outliers"):
            worst = max(finding["outliers"],
                        key=lambda o: abs(bio.dec(o["deviation"])))
            panel["mark"] = worst["index"]
        panels.append(panel)
    if not panels:
        return None
    window = result.get("window") or {}
    span = (f"{window.get('first')} to {window.get('last')}"
            if window else "")
    return {"chart": "multiples", "title": "What changed",
            "decimals": decimals,
            "subtitle": f"Trend findings, {span} · each panel on its "
                        "own scale", "panels": panels}


def _trend_note(finding: dict, grain: str) -> str:
    verdict = finding["classification"]
    if verdict == "drift":
        return (f"{finding['per_period']} a {grain}; "
                f"now {finding['latest']}")
    if verdict == "step":
        return f"{finding['before']} → {finding['after']}"
    if verdict == "one-off":
        return (f"{finding['change']} against a typical "
                f"{finding['median']}")
    if verdict == "new":
        return f"new: {finding['magnitude']} a {grain}"
    if verdict == "stopped":
        return (f"{finding['prior_typical']} a {grain}, none for the last "
                f"{finding['zero_periods']}")
    return finding.get("change", "")
