import json
import xml.etree.ElementTree as ET
from datetime import date

import pytest

from beans import budget, charts, reports
from beans.cli import main
from beans.utils import BeansError
from tests.conftest import post

SVG_NS = "{http://www.w3.org/2000/svg}"


def parse(svg: str) -> ET.Element:
    root = ET.fromstring(svg)
    assert root.tag == f"{SVG_NS}svg"
    return root


def desc(svg: str) -> str:
    return parse(svg).find(f"{SVG_NS}desc").text or ""


def bars_spec(**over):
    spec = {
        "chart": "bars", "title": "Income and expenses",
        "subtitle": "Monthly", "decimals": 2,
        "categories": ["2026-01", "2026-02", "2026-03"],
        "series": [{"name": "Income", "values": ["6000.00", "6000", 6600]},
                   {"name": "Expenses", "values": [2900, "3100.50", 2800]}],
    }
    spec.update(over)
    return spec


SPECS = {
    "bars": bars_spec(),
    "line": {"chart": "line", "title": "Net worth",
             "categories": ["2026-01", "2026-02", "2026-03"],
             "series": [{"name": "Net worth",
                         "values": [40000, 42500.5, 45000]}]},
    "hbars": {"chart": "hbars", "title": "Largest expenses",
              "categories": ["Rent", "Groceries"],
              "series": [{"name": "Aug", "values": [1800, 746]},
                         {"name": "Jul", "values": [1800, 755]},
                         {"name": "Average", "values": [1800, 644.5]}]},
    "waterfall": {"chart": "waterfall", "title": "Cash flow", "steps": [
        {"label": "Beginning cash", "kind": "total", "value": 1000},
        {"label": "Operating", "value": 400},
        {"label": "Financing", "value": -150},
        {"label": "Ending cash", "kind": "total", "value": 1250}]},
    "bullet": {"chart": "bullet", "title": "Budget used", "rows": [
        {"label": "Groceries", "actual": 746, "target": 700},
        {"label": "Dining", "actual": 187, "target": 250}]},
    "multiples": {"chart": "multiples", "title": "What changed", "panels": [
        {"title": "Groceries", "badge": "drift", "note": "+21.35 a month",
         "values": [530, 553, 558, 600], "fit": [525, 21.35], "zero": False},
        {"title": "Health", "badge": "one-off", "note": "2,400 in March",
         "values": [0, 0, 2400, 0], "mark": 2}]},
}


@pytest.mark.parametrize("kind", charts.KINDS)
def test_every_kind_renders_well_formed_svg(kind):
    svg = charts.render(SPECS[kind])
    root = parse(svg)
    assert root.get("role") == "img"
    assert root.find(f"{SVG_NS}title").text == SPECS[kind]["title"]


@pytest.mark.parametrize("kind", charts.KINDS)
def test_rendering_is_deterministic(kind):
    assert charts.render(SPECS[kind]) == charts.render(SPECS[kind])


def test_light_and_dark_colours_are_both_chosen():
    svg = charts.render(SPECS["bars"])
    assert "@media (prefers-color-scheme: dark)" in svg
    light, dark = charts.THEME["s1"]
    assert light in svg and dark in svg


def test_figures_are_printed_as_the_reports_print_them():
    text = desc(charts.render(SPECS["bars"]))
    assert "Income 6,000.00" in text
    assert "Expenses 3,100.50" in text
    assert charts.fmt(charts._num("1234567.891"), 2) == "1,234,567.89"
    assert charts.fmt_signed(charts._num("-5"), 2) == "-5.00"
    assert charts.fmt_signed(charts._num("5"), 0) == "+5"


def test_bars_start_at_zero():
    ticks = charts.nice_ticks(0, 6600)
    assert ticks[0] == 0 and ticks[-1] >= 6600
    _, ticks = charts._y_scale([charts._num(5000), charts._num(6000)],
                               0, 100, zero=True)
    assert ticks[0] == 0


def test_negative_bars_get_an_axis_at_zero():
    spec = bars_spec(series=[{"name": "Net", "values": [300, -200, 100]}],
                     signed=True)
    svg = charts.render(spec)
    assert 'class="f-bad"' in svg     # the loss month is marked as one
    assert "Net -200.00" in desc(svg)


def test_a_missing_value_is_a_gap_not_a_zero():
    spec = dict(SPECS["line"])
    spec["series"] = [{"name": "Net worth", "values": [40000, None, 45000]}]
    svg = charts.render(spec)
    assert "2026-02: Net worth n/a" in desc(svg)
    # Two one-point runs: no line segment is drawn through the gap.
    assert 'stroke-width="2.5" stroke-linejoin' not in svg

    bars = charts.render(bars_spec(series=[
        {"name": "Income", "values": [100, None, 300]}]))
    assert bars.count("<path d=") == 2


def test_a_partial_period_is_hatched_and_footnoted():
    svg = charts.render(bars_spec(partial=[False, False, True]))
    assert 'fill="url(#hatch-' in svg
    assert "still in progress" in svg
    assert "Mar ’" not in svg   # x labels: Jan '26, Feb, Mar *
    assert "Mar *" in svg
    assert "2026-03 (partial)" in desc(svg)


def test_line_partial_period_is_dashed():
    spec = dict(SPECS["line"], partial=[False, False, True])
    svg = charts.render(spec)
    assert 'stroke-dasharray="4 3"' in svg
    assert "still in progress" in svg


def test_text_is_escaped():
    svg = charts.render(bars_spec(title="Food & <drink>"))
    assert parse(svg).find(f"{SVG_NS}title").text == "Food & <drink>"


def test_month_keys_read_as_month_names():
    cats = ["2025-11", "2025-12", "2026-01", "2026-02"]
    labels = [charts._x_label(c, i, cats) for i, c in enumerate(cats)]
    assert labels == ["Nov ’25", "Dec", "Jan ’26", "Feb"]
    assert charts._x_label("2026-Q3", 0, ["2026-Q3"]) == "2026-Q3"


@pytest.mark.parametrize("spec, message", [
    ({"chart": "pie", "title": "x"}, "unknown chart"),
    ({"chart": "bars"}, "needs a title"),
    (bars_spec(categories=["a"]), "has 3 values for 1 categories"),
    (bars_spec(series=[{"values": [1, 2, 3]}] * 4), "1 to 3 series"),
    (bars_spec(series=[{"values": [1, "x", 3]}]), "not a number"),
    (bars_spec(series=[{"values": [1, "NaN", 3]}]), "not a number"),
    (bars_spec(partial=[True]), "one flag per category"),
    ({"chart": "waterfall", "title": "x", "steps": [{"value": 1}]},
     "at least two steps"),
    ({"chart": "multiples", "title": "x", "panels": [{"values": [1]}]},
     "at least two values"),
])
def test_bad_specs_are_refused(spec, message):
    with pytest.raises(BeansError, match=message):
        charts.render(spec)


def test_render_json_reports_bad_json():
    with pytest.raises(BeansError, match="not valid JSON"):
        charts.render_json("{nope")


# -- builders against a real ledger -----------------------------------------


def seed(led):
    post(led, date(2026, 1, 1), "opening",
         ("Assets:Checking", 500000), ("Equity:Opening Balances", -500000))
    for month in range(1, 7):
        post(led, date(2026, month, 15), "pay",
             ("Assets:Checking", 600000), ("Income:Salary", -600000))
        post(led, date(2026, month, 20), "groceries",
             ("Expenses:Food:Groceries", 50000 + 2000 * month),
             ("Assets:Checking", -(50000 + 2000 * month)))
    post(led, date(2026, 3, 9), "vet",
         ("Expenses:Health", 240000), ("Assets:Checking", -240000))


def test_trend_charts(led):
    seed(led)
    data = reports.trend(led, count=6, end_key="2026-06",
                         today=date(2026, 7, 10))
    spec = charts.trend_chart(data, led.decimals)
    assert spec["chart"] == "bars"
    assert spec["categories"] == data["periods"]
    text = desc(charts.render(spec))
    assert "2026-03: Income 6,000.00, Expenses 2,960.00" in text

    net = charts.render(charts.trend_chart(data, led.decimals, "net"))
    assert "2026-03: Net income 3,040.00" in desc(net)
    rate = charts.trend_chart(data, led.decimals, "savings-rate")
    assert rate["percent"] is True
    accounts = charts.trend_chart(data, led.decimals, "accounts", top=2)
    # The report's own order: largest change, first to last, first.
    assert [p["title"] for p in accounts["panels"]] == [
        "Food · Groceries", "Health"]
    with pytest.raises(BeansError, match="unknown chart kind"):
        charts.trend_chart(data, led.decimals, "pie")


def test_trend_chart_flags_the_period_in_progress(led):
    seed(led)
    data = reports.trend(led, count=3, today=date(2026, 6, 10),
                         include_partial=True)
    spec = charts.trend_chart(data, led.decimals)
    assert spec["partial"] == [False, False, True]


def test_net_worth_charts(led):
    seed(led)
    data = reports.net_worth_trend(led, 6, end=date(2026, 6, 30))
    spec = charts.net_worth_chart(data, led.decimals)
    assert spec["categories"][0] == "2026-01"
    assert spec["series"][0]["values"][-1] == charts._num("35180")
    both = charts.net_worth_chart(data, led.decimals, "assets-liabilities")
    assert [s["name"] for s in both["series"]] == ["Assets", "Liabilities"]
    charts.render(both)


def test_income_chart_with_and_without_comparison(led):
    seed(led)
    data = reports.income_statement(led, date(2026, 3, 1),
                                    date(2026, 3, 31), "March 2026",
                                    compare=True)
    spec = charts.income_chart(data, led.decimals)
    assert spec["categories"] == ["Health", "Food · Groceries"]
    assert len(spec["series"]) == 2
    assert spec["series"][1]["values"] == [charts._num(0),
                                           charts._num("540")]
    plain = reports.income_statement(led, date(2026, 3, 1),
                                     date(2026, 3, 31), "March 2026")
    assert len(charts.income_chart(plain, led.decimals)["series"]) == 1


def test_cashflow_chart_ties_beginning_to_ending(led):
    seed(led)
    data = reports.cash_flow_statement(led, date(2026, 3, 1),
                                       date(2026, 3, 31), "March 2026")
    spec = charts.cashflow_chart(data, led.decimals)
    values = [s["value"] for s in spec["steps"]]
    assert values[0] + sum(values[1:-1]) == values[-1]
    charts.render(spec)


def test_budget_chart(led):
    seed(led)
    with pytest.raises(BeansError, match="no expense budgets"):
        charts.budget_chart(budget.budget_report(
            led, date(2026, 3, 1), date(2026, 3, 31), "March 2026"),
            led.decimals)
    led.set_budget(led.find_account("Expenses:Food:Groceries"), 50000,
                   "monthly")
    data = budget.budget_report(led, date(2026, 3, 1), date(2026, 3, 31),
                                "March 2026")
    svg = charts.render(charts.budget_chart(data, led.decimals))
    assert "112.0%" in svg
    assert "Food · Groceries: 560.00 of 500.00" in desc(svg)


# -- CLI ---------------------------------------------------------------------


@pytest.fixture
def ledger_file(tmp_path):
    path = str(tmp_path / "ledger.db")
    assert main(["-f", path, "init"]) == 0
    for args in (["earn", "6000", "Salary", "--date", "2026-01-15"],
                 ["spend", "1800", "Rent", "--date", "2026-01-16"],
                 ["earn", "6000", "Salary", "--date", "2026-02-15"],
                 ["spend", "1900", "Rent", "--date", "2026-02-16"]):
        assert main(["-f", path, *args]) == 0
    return path


def run(capsys, ledger_file, *argv):
    code = main(["-f", ledger_file, *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


@pytest.mark.parametrize("argv", [
    ["report", "trend", "--periods", "2", "--end", "2026-02"],
    ["report", "trend", "--periods", "2", "--end", "2026-02",
     "--chart-kind", "accounts"],
    ["report", "income", "--period", "2026-02", "--compare"],
    ["report", "cashflow", "--period", "2026-02"],
    ["networth", "--months", "3"],
    ["networth", "--months", "3", "--chart-kind", "assets-liabilities"],
])
def test_chart_option_writes_svg_and_leaves_the_report_alone(
        capsys, ledger_file, tmp_path, argv):
    capsys.readouterr()
    code, plain, _ = run(capsys, ledger_file, *argv)
    assert code == 0
    path = tmp_path / "chart.svg"
    code, out, err = run(capsys, ledger_file, *argv, "--chart", str(path))
    assert code == 0
    assert out == plain
    assert f"Chart written to {path}" in err
    parse(path.read_text(encoding="utf-8"))


def test_chart_option_with_json_keeps_stdout_valid_json(capsys, ledger_file,
                                                         tmp_path):
    capsys.readouterr()
    path = tmp_path / "trend.svg"
    code, out, _ = run(capsys, ledger_file, "report", "trend", "--periods",
                       "2", "--end", "2026-02", "--json", "--chart",
                       str(path))
    assert code == 0
    json.loads(out)
    assert path.exists()


def test_spec_round_trips_through_chart_render(capsys, ledger_file,
                                               tmp_path):
    capsys.readouterr()
    spec_path, direct, rendered = (tmp_path / "t.json", tmp_path / "t.svg",
                                   tmp_path / "r.svg")
    argv = ["report", "trend", "--periods", "2", "--end", "2026-02"]
    run(capsys, ledger_file, *argv, "--chart", str(spec_path))
    run(capsys, ledger_file, *argv, "--chart", str(direct))
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    assert spec["chart"] == "bars"
    assert spec["series"][1]["values"] == ["1800.00", "1900.00"]
    code, _, _ = run(capsys, ledger_file, "chart", "render", str(spec_path),
                     "-o", str(rendered))
    assert code == 0
    assert rendered.read_text() == direct.read_text()


def test_chart_render_to_stdout_and_errors(capsys, tmp_path):
    spec = tmp_path / "s.json"
    spec.write_text(json.dumps(SPECS["waterfall"]), encoding="utf-8")
    assert main(["chart", "render", str(spec)]) == 0
    parse(capsys.readouterr().out)
    assert main(["chart", "render", str(tmp_path / "missing.json")]) == 1
    assert "cannot read" in capsys.readouterr().err
    spec.write_text('{"chart": "pie", "title": "x"}', encoding="utf-8")
    assert main(["chart", "render", str(spec)]) == 1
    assert "unknown chart" in capsys.readouterr().err


def test_budget_chart_without_budgets_is_an_error(capsys, ledger_file,
                                                  tmp_path):
    code, _, err = run(capsys, ledger_file, "budget", "report", "--period",
                       "2026-02", "--chart", str(tmp_path / "b.svg"))
    assert code == 1
    assert "no expense budgets" in err
