"""The beans-economic scripts that a firm's written procedure runs: the
standard scenarios, the yearly roll-forward, the check against portable's book
of record, and the report.

The household is the invented one of that procedure, so the expected figures
are the ones it publishes. Everything runs the real `beans` against a real
ledger, because the promise of each script is about beans' own results.
"""

import json
import shutil
from datetime import date
from decimal import Decimal

import pytest

from beans import economic
from tests.conftest import post
from tests.test_skill_scripts import (ECONOMIC_SCRIPTS, _load, build_config,
                                      econ_io, econ_preflight, plan_doc,
                                      sensitivity)

scenarios = _load("scenarios", ECONOMIC_SCRIPTS)
roll_forward = _load("roll_forward", ECONOMIC_SCRIPTS)
check_holdings = _load("check_holdings", ECONOMIC_SCRIPTS)
ebs_report = _load("ebs_report", ECONOMIC_SCRIPTS)

pytestmark = pytest.mark.skipif(
    shutil.which("beans") is None,
    reason="the `beans` console script is not installed")


def _pay(amount, stop="2046-12-01"):
    return [{"from": "2026-12-01", "amount": amount, "growth": "1%"},
            {"from": stop, "amount": "0"}]


def _steps(*rows):
    return {"mode": "stream",
            "segments": [{"from": when, "amount": a} for when, a in rows]}


HOUSEHOLD = {
    "as_of": "2026-11-30",
    "settings": {"basis": "real", "discount_rate": "2.5%",
                 "discount_rate_source": "20-year TIPS yield, 2026-11-30",
                 "work_years": 20, "live_years": 52,
                 "horizon_note": "The younger adult to age 95."},
    "lines": {
        "income": {"mode": "stream", "note": "Pay statements.", "people": {
            "Alex": _pay("7500"), "Sam": _pay("5000")}},
        "consumption": {**_steps(("2026-12-01", "8500"),
                                 ("2046-12-01", "7500")),
                        "note": "The household's budget."},
        "pension": {**_steps(("2048-12-01", "4500")),
                    "note": "Social Security statements."},
        "inheritance": {"mode": "none", "note": "Left out by policy."},
        "bequest": {"mode": "none", "note": "None intended."},
        "other": {"mode": "stream", "flows": [
            {"date": "2031-09-01", "amount": "120000"},
            {"date": "2034-09-01", "amount": "120000"},
            {"date": "2046-12-01", "amount": "110000"}]}}}
SURVIVOR = {"lines": {
    "consumption": _steps(("2026-12-01", "7650"), ("2046-12-01", "6750")),
    "pension": _steps(("2048-12-01", "2800"))}}
FACTS = {
    "early_stop": {"lines": {
        "consumption": _steps(("2026-12-01", "8500"), ("2041-12-01", "7500")),
        "pension": "unchanged"}},
    "loss_of_earner": {"Alex": SURVIVOR, "Sam": SURVIVOR}}


def _copy(value, **over):
    return {**json.loads(json.dumps(value)), **over}


@pytest.fixture
def books(tmp_path):
    from beans.ledger import Ledger
    from beans.models import AccountType
    path = tmp_path / "books.db"
    led = Ledger(path, create=True)
    led.initialize(currency="USD")
    for name in ("Assets:Investments:IRA", "Assets:Home"):
        led.add_account(name, AccountType.ASSET)
    led.add_account("Liabilities:Mortgage", AccountType.LIABILITY)
    post(led, date(2026, 11, 30), "Opening", ("Assets:Checking", 340_000_00),
         ("Assets:Investments:IRA", 620_000_00), ("Assets:Home", 650_000_00),
         ("Liabilities:Mortgage", -295_000_00),
         ("Equity:Opening Balances", -1_315_000_00))
    led.close()
    return str(path)


def _run(answers, folder, books, name="ebs"):
    source = folder / f"{name}-answers.json"
    source.write_text(json.dumps(answers))
    prefix = folder / name
    code = scenarios.main([str(source), "-o", str(prefix), "-f", books])
    results = folder / f"{name}-scenarios.json"
    return code, json.loads(results.read_text()) if results.exists() else None


def _by_name(result):
    return {row["scenario"]: row for row in result["scenarios"]}


# -- the standard scenarios --------------------------------------------------

def test_one_file_gives_every_scenario_and_one_table(books, tmp_path, capsys):
    code, result = _run(_copy(HOUSEHOLD, scenarios=FACTS), tmp_path, books)
    assert code == 0
    assert result["not_run"] == []
    rows = _by_name(result)

    def thousands(text):
        return round(Decimal(text) / 1000)

    assert thousands(result["base"]["economic_net_worth"]) == 1483
    # The figures the procedure publishes for this household.
    assert {name: thousands(row["economic_net_worth"])
            for name, row in rows.items() if "loss" not in name} == {
        "lower-income": 965, "early-stop": 945, "higher-spending": 1202,
        "lower-benefits": 1338, "longer-life": 1436, "lower-rate": 1349,
        "higher-rate": 1563}
    assert Decimal(rows["loss-of-alex"]["economic_net_worth"]) < 0
    # Each document changes what it says it changes, and nothing else.
    assert {name: row["differs_in"] for name, row in rows.items()} == {
        "lower-income": ["lines.income"],
        "early-stop": ["lines.income", "lines.consumption"],
        "higher-spending": ["lines.consumption"],
        "loss-of-alex": ["lines.income", "lines.consumption",
                         "lines.pension"],
        "loss-of-sam": ["lines.income", "lines.consumption", "lines.pension"],
        "lower-benefits": ["lines.pension"],
        "longer-life": ["settings.live_years"],
        "lower-rate": ["settings.discount_rate"],
        "higher-rate": ["settings.discount_rate"]}
    for row in rows.values():
        assert row["adds_up"] is True and row["warnings"] == []
        text = (tmp_path / row["document"]).read_text()
        assert f"Scenario: {row['label']}. {row['change']}." in text
    survivor = plan_doc.Plan((tmp_path / "ebs-loss-of-alex.md").read_text())
    assert list(survivor.lines["income"].schedules()) == ["Sam"]
    table = capsys.readouterr().out
    assert "Loss of an earner: Alex" in table and "1,482,555.41" in table


def test_facts_not_given_are_reported_and_never_filled_in(books, tmp_path):
    given = {"early_stop": {"lines": {"pension": "unchanged"}},
             "loss_of_earner": {"Sam": {"not_run": "Nobody lives on it."}}}
    code, result = _run(_copy(HOUSEHOLD, scenarios=given), tmp_path, books)
    assert code == 0
    reasons = {row["label"]: row["reason"] for row in result["not_run"]}
    assert set(reasons) == {"Early stop", "Loss of an earner: Alex",
                            "Loss of an earner: Sam"}
    assert reasons["Early stop"].startswith("spending after work stops")
    assert "2041-12-01" in reasons["Early stop"]     # what to ask about
    assert reasons["Loss of an earner: Sam"] == "Nobody lives on it."
    assert "lines with consumption and pension" in \
        _by_name(result)["loss-of-alex"]["to_run"]
    assert not (tmp_path / "ebs-early-stop.md").exists()


def test_scenarios_that_do_not_apply_say_why(books, tmp_path):
    answers = _copy(HOUSEHOLD)
    answers["lines"]["income"] = {"mode": "none", "note": "Retired."}
    answers["lines"]["pension"] = {"mode": "none", "note": "None."}
    answers["settings"]["discount_rate"] = "0.75%"
    _, result = _run(answers, tmp_path, books)
    reasons = {row["label"]: row["reason"] for row in result["not_run"]}
    assert reasons["Lower income"] == reasons["Early stop"] == \
        reasons["Loss of an earner"] == \
        "no income from work in the base case"
    assert reasons["Lower benefits"] == "no benefits in the base case"
    assert "below zero" in reasons["Lower discount rate"]


def test_a_single_schedule_cannot_say_whose_pay_is_lost(books, tmp_path):
    answers = _copy(HOUSEHOLD)
    answers["lines"]["income"] = {"mode": "stream", "segments": _pay("12500")}
    _, result = _run(answers, tmp_path, books)
    (row,) = [r for r in result["scenarios"]
              if r["scenario"] == "loss-of-earner"]
    assert "whose pay" in row["reason"] and "people" in row["to_run"]


def test_work_that_ends_within_five_years_stops_now(books, tmp_path):
    answers = _copy(HOUSEHOLD, scenarios={
        "early_stop": {"lines": {"consumption": "unchanged",
                                 "pension": "unchanged"}}})
    answers["lines"]["income"]["people"]["Sam"] = _pay("5000", "2029-12-01")
    _, result = _run(answers, tmp_path, books)
    row = _by_name(result)["early-stop"]
    assert "Alex on 2041-12-01 and not 2046-12-01; Sam now" in row["change"]
    plan = plan_doc.Plan((tmp_path / "ebs-early-stop.md").read_text())
    assert [r for _, r in plan.lines["income"].schedules()["Sam"]] == [
        ["Sam", "2026-11-30", "0.00", "0%"]]


def test_lower_benefits_start_on_their_date_and_can_spare_a_pension(
        books, tmp_path):
    answers = _copy(HOUSEHOLD, scenarios={
        "lower_benefits": {"applies_to": ["Social Security"]}})
    answers["lines"]["pension"] = {"mode": "stream", "people": {
        "Social Security": [{"from": "2030-01-01", "amount": "1000",
                             "growth": "1.2%"}],
        "Company pension": [{"from": "2030-01-01", "amount": "900"}]}}
    _, result = _run(answers, tmp_path, books)
    row = _by_name(result)["lower-benefits"]
    assert row["cautions"] == []
    plan = plan_doc.Plan((tmp_path / "ebs-lower-benefits.md").read_text())
    rows = plan.lines["pension"].schedules()
    # Two years of growth at 0.1% a month, and then 78%.
    level = 1000 * (Decimal("1.001") ** 24) * Decimal("0.78")
    assert [r[1:3] for _, r in rows["Social Security"]] == [
        ["2030-01-01", "1000.00"], ["2032-01-01", econ_io.money_str(level)]]
    assert len(rows["Company pension"]) == 1


def test_an_estimated_line_is_varied_from_its_estimate(tmp_path):
    from beans.ledger import Ledger
    from beans.utils import add_months
    path = tmp_path / "flows.db"
    led = Ledger(path, create=True)
    led.initialize(currency="USD")
    for index in range(12):
        post(led, add_months(date(2025, 11, 1), index), "Pay",
             ("Assets:Checking", 6_000_00), ("Income:Salary", -6_000_00))
    led.close()
    _, result = _run({
        "as_of": "2026-11-30",
        "settings": {"discount_rate": "3%", "basis": "real",
                     "income_growth": "1%", "work_until": "2046-11-30"},
        "lines": {"income": {"mode": "auto"}}}, tmp_path, str(path))
    row = _by_name(result)["lower-income"]
    text = (tmp_path / row["document"]).read_text()
    assert "| 4800.00 | 1% |  |" in text
    (income,) = [r for r in row["lines"] if r["field"] == "human_capital"]
    assert abs(Decimal(income["other"]) - Decimal(income["base"])
               * Decimal("0.8")) <= Decimal("0.01")


def test_a_flat_amount_runs_to_the_end_of_the_plan_in_every_scenario(
        books, tmp_path):
    """No years on the line means the plan's own horizon, also when a scenario
    makes that longer. The scenario changes the setting and not the line."""
    flat = _copy(HOUSEHOLD, lines={
        **HOUSEHOLD["lines"],
        "consumption": {"mode": "scalar", "amount": "8000"},
        "bequest": {"mode": "scalar", "amount": "100", "years": 10}})
    code, result = _run(flat, tmp_path, books)
    assert code == 0
    row = _by_name(result)["longer-life"]
    assert row["differs_in"] == ["settings.live_years"]
    base, longer = (econ_io.run_plan(str(tmp_path / name), ledger=books)
                    for name in ("ebs-base.md", row["document"]))
    # Spending goes on for the five years more, and the ten-year line does not.
    for data, years in ((base, 52), (longer, 57)):
        assert Decimal(data["future_consumption"]) == Decimal(
            economic.pv_annuity(8000_00, Decimal("0.025"), years * 12)) / 100
    assert base["other_obligations"] == longer["other_obligations"]


def test_scenarios_never_overwrite_and_can_be_run_again(books, tmp_path):
    answers = _copy(HOUSEHOLD)
    assert _run(answers, tmp_path, books)[0] == 0
    before = {p.name: p.read_bytes() for p in tmp_path.glob("ebs-*.md")}
    assert _run(answers, tmp_path, books)[0] == 0
    answers["lines"]["consumption"]["segments"][0]["amount"] = "9000"
    assert _run(answers, tmp_path, books)[0] == 2
    assert {p.name: p.read_bytes()
            for p in tmp_path.glob("ebs-*.md")} == before


@pytest.mark.parametrize("given,why", [
    ({"sizes": {"income_cut": "0.2"}}, "ambiguous"),
    ({"sizes": {"incom_cut": "20%"}}, "unknown size"),
    ({"lower_incomes": {}}, "unknown scenario"),
    ({"loss_of_earner": {"Kim": {}}}, "no schedule named Kim"),
    ({"own": [{"name": "Gift", "change": "A gift of 90,000", "lines": {
        "inheritance": {"mode": "stream", "flows": [
            {"date": "2040-01-01", "amount": "80000"}]}}}]}, "90000"),
])
def test_a_scenario_request_that_cannot_be_meant_is_refused(
        books, tmp_path, capsys, given, why):
    assert _run(_copy(HOUSEHOLD, scenarios=given), tmp_path, books) == (
        2, None)
    assert why in capsys.readouterr().err


# -- the answers, and the sensitivity report ---------------------------------

def test_answers_with_people_dates_and_a_premium_reach_beans(books, tmp_path):
    answers = _copy(HOUSEHOLD)
    del answers["settings"]["work_years"], answers["settings"]["live_years"]
    answers["settings"].update(work_until="2046-11-30",
                               live_until="2078-11-30")
    answers["lines"]["income"].update(
        discount_premium="2.5%", premium_reason="Pay is less certain.")
    source, plan = tmp_path / "a.json", tmp_path / "plan.md"
    source.write_text(json.dumps(answers))
    assert build_config.main([str(source), "-o", str(plan), "-f",
                              books]) == 0
    data = econ_io.run_plan(str(plan), ledger=books)
    assert data["line_rates_pct"]["income"] == 5.0
    assert set(data["by_person"]["income"]) == {"Alex", "Sam"}
    assert data["live_until"] == "2078-11-30"
    assert "Pay is less certain." in plan.read_text()

    out = tmp_path / "sens.json"
    assert sensitivity.main([
        "--file", str(plan), "-f", books, "-o", str(out), "--sweep",
        "discount_rate,income_premium,live_years,retirement_date"]) == 0
    sweeps = {s["parameter"]: s for s in json.loads(out.read_text())["sweeps"]}
    # The base rate carries the premium with it; the premium moves alone.
    at_three = econ_io.run_plan(str(plan), "--rate", "3%", ledger=books)
    assert at_three["line_rates_pct"]["income"] == 5.5
    assert sweeps["discount_rate"]["points"][2]["economic_net_worth"] == \
        at_three["economic_net_worth"]
    assert sweeps["income_premium"]["inert"] is False
    assert sweeps["income_premium"]["points"][0]["economic_net_worth"] == \
        econ_io.run_plan(str(plan), "--income-premium", "0%",
                         ledger=books)["economic_net_worth"]
    # A horizon given as a date is tested as one, around the plan's own.
    assert sweeps["live_years"]["flag"] == "--live-until"
    assert sweeps["live_years"]["points"][2] == {
        "value": "2078-11-30",
        "economic_net_worth": data["economic_net_worth"]}


def test_moving_retirement_moves_each_person(tmp_path):
    answers = _copy(HOUSEHOLD)
    answers["lines"]["income"]["people"]["Sam"] = _pay("5000", "2048-06-01")
    answers["lines"]["consumption"] = _steps(
        ("2026-12-01", "8500"), ("2046-12-01", "8000"), ("2048-06-01", "7500"))
    plan = plan_doc.Plan(build_config.render(build_config.validate(answers)))
    assert plan.work_stops() == date(2048, 6, 1)
    for years in (-5, 5):
        moved = plan_doc.Plan(plan.work_stops_moved(years,
                                                    date(2026, 11, 30)))
        assert moved.stops() == {"Alex": date(2046 + years, 12, 1),
                                 "Sam": date(2048 + years, 6, 1)}
        assert [r[0] for _, r in moved.lines["consumption"].rows] == [
            "2026-12-01", f"{2046 + years}-12-01", f"{2048 + years}-06-01"]


@pytest.mark.parametrize("settings,lines,why", [
    ({"live_until": "2078-11-30", "live_years": 52}, {}, "two ways"),
    ({"live_until": "2026-11-30"}, {}, "not after as_of"),
    ({}, {"mode": "scalar", "amount": "1", "discount_premium": "-4%"},
     "below zero"),
    ({}, {"mode": "stream", "people": {"A | B": _pay("1")}}, "as a name"),
    ({}, {"mode": "stream", "people": {"A": []}}, "no schedule"),
])
def test_answers_that_cannot_be_written_are_refused(settings, lines, why):
    with pytest.raises(build_config.InvalidAnswers, match=why):
        build_config.validate({
            "as_of": "2026-11-30",
            "settings": {"discount_rate": "3%", **settings},
            "lines": {"income": lines} if lines else {}})


def test_an_older_beans_is_refused_not_half_read(monkeypatch):
    """It would ignore a premium or a person's name without a word."""
    monkeypatch.setattr(econ_io, "run_json",
                        lambda *a, **k: {"economic_net_worth": "1.00"})
    with pytest.raises(econ_io.BeansCommandError, match="upgrade to beans"):
        econ_io.run_plan("plan.md")
    assert econ_preflight._too_old("beans 1.5.0") == (
        "beans 1.5.0 is too old for this skill: upgrade to beans 1.7.0 or "
        "later")


# -- needs, wants and wishes --------------------------------------------------

GOALS = {"consumption": {"mode": "stream", "segments": [
             {"from": "2026-12-01", "amount": "7000", "priority": "need"},
             {"from": "2046-12-01", "amount": "6000", "priority": "need"},
             {"from": "2026-12-01", "amount": "1500", "priority": "want"},
             {"from": "2040-01-01", "amount": "0", "priority": "want"}]},
         "other": {"mode": "stream", "flows": [
             {"date": "2031-09-01", "amount": "120000", "priority": "want"},
             {"date": "2046-12-01", "amount": "110000", "priority": "need"}]},
         "bequest": {"mode": "scalar", "amount": "100", "years": 40,
                     "priority": "wish"}}


def _goals():
    return _copy(HOUSEHOLD, lines={**HOUSEHOLD["lines"], **GOALS},
                 settings={**HOUSEHOLD["settings"],
                           "expected_inflation": "2.2%"})


def test_priorities_and_the_basis_reach_beans(books, tmp_path):
    plan = tmp_path / "plan.md"
    plan.write_text(build_config.render(build_config.validate(_goals())))
    schedule = econ_io.run_json(["economic", "schedule", "--file", str(plan)],
                                ledger=books)
    assert (schedule["basis"], schedule["expected_inflation_pct"]) == (
        "real", "2.2")
    assert {(r["line"], r["priority"]) for r in schedule["rows"]
            if r["column"] in ("spending", "obligations")} == {
        ("consumption", "need"), ("consumption", "want"),
        ("other", "need"), ("other", "want"), ("bequest", "wish")}
    assert schedule["periods"][0]["spending"] == {
        "need": "84000.00", "want": "18000.00", "wish": "0.00",
        "unmarked": "0.00"}
    # A basis nobody stated is not written down as one.
    settings = {k: v for k, v in HOUSEHOLD["settings"].items()
                if k != "basis"}
    assert "| basis |" not in build_config.render(build_config.validate(
        _copy(HOUSEHOLD, settings=settings)))


def test_priorities_survive_every_scenario_and_a_roll_forward(books,
                                                              tmp_path):
    code, result = _run(_goals(), tmp_path, books)
    assert code == 0
    row = _by_name(result)["higher-spending"]
    raised = econ_io.run_plan(str(tmp_path / row["document"]), ledger=books)
    base = econ_io.run_plan(str(tmp_path / "ebs-base.md"), ledger=books)
    for name in ("need", "want"):
        assert abs(Decimal(raised["by_priority"]["consumption"][name])
                   - Decimal(base["by_priority"]["consumption"][name])
                   * Decimal("1.1")) < 1
    out = tmp_path / "rolled.md"
    assert roll_forward.main(["roll", str(tmp_path / "ebs-base.md"), "--to",
                              "2027-11-30", "-o", str(out), "-f", books]) == 0
    rolled = econ_io.run_plan(str(out), ledger=books)
    assert {kind: set(split) for kind, split in
            rolled["by_priority"].items()} == {
        "consumption": {"need", "want"}, "other": {"need", "want"},
        "bequest": {"wish"}}


def test_moving_retirement_leaves_a_want_that_ends_on_its_own_date(tmp_path):
    """Only the schedule that changes with work moves. A want that stops in
    2040 still does when work stops in 2036."""
    text = build_config.render(build_config.validate(_goals()))
    moved = plan_doc.Plan(plan_doc.Plan(text).work_stops_moved(
        -10, date(2026, 11, 30)))
    line = moved.lines["consumption"]
    assert {name: [row[0] for _, row in rows]
            for name, rows in line.schedules().items()} == {
        "need": ["2026-12-01", "2036-12-01"],
        "want": ["2026-12-01", "2040-01-01"]}


@pytest.mark.parametrize("kind,line,why", [
    ("consumption", {"mode": "auto", "priority": "nice"}, "not a priority"),
    ("income", {"mode": "auto", "priority": "need"}, "only spending"),
    ("consumption", {"mode": "stream", "segments": [
        {"from": "2026-12-01", "amount": "1", "priority": "need"},
        {"from": "2030-12-01", "amount": "1"}]}, "every row a priority"),
    ("other", {"mode": "stream", "priority": "want", "flows": [
        {"date": "2030-12-01", "amount": "1", "priority": "need"}]},
     "not both"),
])
def test_priorities_that_cannot_be_meant_are_refused(kind, line, why):
    with pytest.raises(build_config.InvalidAnswers, match=why):
        build_config.validate({"as_of": "2026-11-30",
                               "settings": {"discount_rate": "3%"},
                               "lines": {kind: line}})


# -- rolling forward ---------------------------------------------------------

@pytest.fixture
def last_year(books, tmp_path):
    source, plan = tmp_path / "last.json", tmp_path / "last.md"
    source.write_text(json.dumps(HOUSEHOLD))
    assert build_config.main([str(source), "-o", str(plan), "-f",
                              books]) == 0
    return plan


def test_rolling_forward_keeps_the_end_date_and_nothing_else_moves(
        books, last_year, tmp_path, capsys):
    before = last_year.read_text()
    rolled = tmp_path / "rolled.md"
    argv = ["roll", str(last_year), "--to", "2027-11-30", "-o", str(rolled),
            "-f", books]
    assert roll_forward.main(argv) == 0
    said = json.loads(capsys.readouterr().out)
    assert said["to"]["live_until"] == "2078-11-30"
    assert last_year.read_text() == before
    plan = plan_doc.Plan(rolled.read_text())
    assert plan.differs_from(plan_doc.Plan(before)) == [
        "settings.as_of", "settings.live_until", "settings.live_years",
        "settings.work_until", "settings.work_years"]
    # Leaving 52 years in place adds a year of spending: $9,938 here.
    right = econ_io.run_plan(str(rolled), ledger=books)
    wrong = econ_io.run_plan(str(last_year), "--as-of", "2027-11-30",
                             ledger=books)
    assert Decimal(right["economic_net_worth"]) \
        - Decimal(wrong["economic_net_worth"]) == Decimal("9937.77")
    # The comments and notes are kept, and an existing file is not touched.
    assert "The household's budget." in rolled.read_text()
    assert "EXCLUDED LINES" in rolled.read_text()
    rolled.write_text("someone's plan")
    assert roll_forward.main(argv) == 2
    assert rolled.read_text() == "someone's plan"


@pytest.mark.parametrize("settings", [
    "as_of: 2026-12-31\ndiscount_rate: 2.5%\nincome_growth: 1%\n",
    "| as_of | 2026-12-31 |\n| discount_rate | 2.5% |\n| live_years | 30 |\n",
])
def test_amounts_and_estimates_roll_forward_as_the_schedule_they_were(
        books, tmp_path, settings):
    """A growing amount starts from the old date, not the new one. The script
    values the copy at the old date and refuses one that differs."""
    old, rolled = tmp_path / "old.md", tmp_path / "rolled.md"
    old.write_text(
        f"# Plan\n\n## Settings\n\n{settings}\n## Human capital\n\n"
        "Mode: auto\n\n## Spending\n\nMode: scalar\nDiscount premium: 1%\n\n"
        "| Amount | Growth | Years |\n|---|---|---|\n| 5000 | 2% | 10 |\n\n"
        "## Other obligations\n\nMode: stream\n\n| Date | Amount |\n|---|---|"
        "\n| 2027-03-01 | 9000 |\n")
    text, said = roll_forward.roll(str(old), date(2027, 11, 30),
                                   beans="beans", ledger=books)
    rolled.write_text(text)
    row = "| 2026-12-31 | 5000 | 2% |\n| 2037-01-01 | 0 | 0% |"
    assert row in text and "| Years |" not in text
    assert said["gone_by"] == [{"line": "other", "date": "2027-03-01",
                                "amount": "9000"}]
    data = econ_io.run_plan(str(rolled), ledger=books)
    # Eleven months on: 109 payments left, from an amount that has grown.
    from beans.economic import pv_annuity
    grown = Decimal(500000) * (1 + Decimal("0.02") / 12) ** 10
    assert abs(Decimal(data["future_consumption"]) * 100 - pv_annuity(
        int(grown), Decimal("0.035"), 109, Decimal("0.02"))) < 100


def test_the_change_is_split_into_parts_that_add_up(books, last_year,
                                                    tmp_path):
    from beans.ledger import Ledger
    led = Ledger(books)
    post(led, date(2027, 6, 1), "Saved", ("Assets:Checking", 124_000_00),
         ("Equity:Opening Balances", -124_000_00))
    led.close()
    rolled, new = tmp_path / "rolled.md", tmp_path / "new.md"
    assert roll_forward.main(["roll", str(last_year), "--to", "2027-11-30",
                              "-o", str(rolled), "-f", books]) == 0
    new.write_text(rolled.read_text().replace(
        "| discount_rate | 2.5% |", "| discount_rate | 2.25% |").replace(
            "| 8500.00 |", "| 8700.00 |"))
    out = tmp_path / "change.json"
    argv = ["explain", "--last", str(last_year), "--rolled", str(rolled),
            "--new", str(new), "-f", books, "-o", str(out)]
    assert roll_forward.main(argv) == 0
    data = json.loads(out.read_text())
    assert data["adds_up"] is True
    assert data["differs_in"] == ["settings.discount_rate",
                                  "lines.consumption"]
    changes = [Decimal(part["change"]) for part in data["parts"]]
    assert sum(changes) == Decimal(data["change"])
    effects = [{r["field"]: r.get("effect") for r in part["rows"]}
               for part in data["parts"]]
    assert effects[0]["financial_capital"] == "+124000.00"
    assert effects[1]["financial_capital"] == "+0.00"
    assert {f for f, e in effects[2].items() if e and Decimal(e)} == {
        "future_consumption"}
    # A hand-edited copy is not last year's plan at a later date.
    rolled.write_text(rolled.read_text().replace("| 7500.00 |",
                                                 "| 7600.00 |", 1))
    out.unlink()
    assert roll_forward.main(argv) == 2
    assert not out.exists()


# -- the check against portable ----------------------------------------------

def _holdings(*rows, as_of="2026-11-30", unvalued=(), by="instrument"):
    """What `pt holdings --format json` writes (holdings-2.0)."""
    return {"schema_version": "1.0", "portable_version": "0.36.0",
            "command": "holdings", "as_of": as_of, "portfolio": "Client",
            "data": {"grouped_by": by, "is_complete": not unvalued,
                     "unvalued": list(unvalued), "rows": [
                         {"account": account, "symbol": symbol,
                          "market_value": value}
                         for account, symbol, value in rows]}}


def _check(tmp_path, books, holdings, mapping, as_of="2026-11-30"):
    source, table = tmp_path / "h.json", tmp_path / "map.json"
    source.write_text(json.dumps(holdings))
    table.write_text(json.dumps(mapping))
    out = tmp_path / "check.json"
    if out.exists():
        out.unlink()
    code = check_holdings.main([str(source), "--map", str(table), "--as-of",
                                as_of, "-f", books, "-o", str(out)])
    return code, json.loads(out.read_text()) if out.exists() else None


IRA = {"Rollover IRA": "Assets:Investments:IRA"}


@pytest.mark.parametrize("cash,code", [
    ("20000.00", 0), ("20001.00", 0), ("20001.01", 3), ("19998.99", 3)])
def test_a_dollar_of_difference_passes_and_more_does_not(books, tmp_path,
                                                         cash, code):
    found = _check(tmp_path, books, _holdings(
        ("Rollover IRA", "VTI", "600000.00"),
        ("Rollover IRA", "CASH", cash)), IRA)
    assert found[0] == code
    assert len(found[1]["agree" if code == 0 else "differ"]) == 1


def test_a_difference_is_shown_with_an_entry_and_nothing_is_posted(
        books, tmp_path):
    from beans.cli import main
    before = econ_io.sha256(books)
    code, data = _check(tmp_path, books, _holdings(
        ("Rollover IRA", "VTI", "612500.25")), IRA)
    assert code == 3 and econ_io.sha256(books) == before
    entry = data["differ"][0]["proposed_entry"]
    assert entry["posted"] is False
    assert data["differ"][0]["difference"] == "-7499.75"
    assert {a["account"] for a in data["assets_not_checked"]} == {
        "Assets:Checking", "Assets:Home"}
    # Posted by hand, exactly as shown, it closes the difference.
    import shlex
    for command in (entry["first"], entry["command"]):
        assert main(["-f", books, *shlex.split(command)[1:]]) == 0
    assert _check(tmp_path, books, _holdings(
        ("Rollover IRA", "VTI", "612500.25")), IRA)[0] == 0


def test_accounts_on_one_side_only_are_listed(books, tmp_path):
    code, data = _check(tmp_path, books, _holdings(
        ("Rollover IRA", "VTI", "620000.00"),
        ("Taxable", "VTI", "100.00"), ("Trust", "VTI", "5.00")),
        {**IRA, "Trust": "Assets:Trust", "Roth": "Assets:Checking"})
    assert code == 3 and data["differ"] == []
    assert {row["portable"]: row["missing_from"]
            for row in data["missing"]} == {
        "Trust": "beans", "Roth": "portable", "Taxable": "the map"}


def test_two_dates_are_reported_and_never_agree(books, tmp_path, capsys):
    code, data = _check(tmp_path, books, _holdings(
        ("Rollover IRA", "VTI", "1.00"), as_of="2026-11-27"), IRA)
    assert code == 3 and data["dates_agree"] is False
    assert "2026-11-27" in capsys.readouterr().err
    assert "proposed_entry" not in data["differ"][0]


def test_an_account_portable_cannot_value_is_not_compared(books, tmp_path):
    code, data = _check(tmp_path, books, _holdings(
        ("Rollover IRA", "CASH", "620000.00"),
        ("Rollover IRA", "ACME", None), unvalued=[
            {"account": "Rollover IRA", "symbol": "ACME",
             "code": "PT-E-PRICE-STALE"}]), IRA)
    assert code == 3
    assert data["differ"][0]["portable_value"] is None
    assert "ACME (PT-E-PRICE-STALE)" in data["differ"][0]["why"]


def test_a_margin_loan_counts_against_the_account_it_finances(books,
                                                              tmp_path):
    rows = _holdings((None, "Margin account", "325000.00"), by="account")
    code, data = _check(tmp_path, books, rows, {
        "Margin account": ["Assets:Investments", "Liabilities:Mortgage"]})
    assert code == 0
    assert data["agree"][0]["beans_balance"] == "325000.00"


@pytest.mark.parametrize("holdings,mapping,why", [
    ({"command": "tax"}, IRA, "not the result"),
    (_holdings(by="sector"), IRA, "loses the accounts"),
    (_holdings(), {**IRA, "B": "Assets:Investments"}, "overlap"),
    (_holdings(), {"A": "Income:Salary"}, "not an asset or a debt"),
])
def test_input_the_check_cannot_trust_is_refused(books, tmp_path, capsys,
                                                 holdings, mapping, why):
    assert _check(tmp_path, books, holdings, mapping) == (2, None)
    assert why in capsys.readouterr().err


# -- the report --------------------------------------------------------------

NOTES = {
    "household": "Example", "not_for_sale": ["Assets:Home"],
    "estimated_balances": {"Assets:Home": "the owners' own estimate"},
    "questions": {"financial_plan": [
        "What replaces Alex's 7,500 a month?", "Is the 401(k) enough?"]},
    "prepared_by": "Op", "prepared_on": "2026-12-23", "sop_version": "1.1"}


@pytest.fixture
def filed(books, tmp_path):
    assert _run(_copy(HOUSEHOLD, scenarios=FACTS), tmp_path, books)[0] == 0
    assert sensitivity.main([
        "--file", str(tmp_path / "ebs-base.md"), "-f", books, "--sweep",
        "income_level,spending_level", "-o",
        str(tmp_path / "ebs-sens.json")]) == 0

    def write(notes=NOTES, *flags, out="report.md"):
        (tmp_path / "notes.json").write_text(json.dumps(notes))
        return ebs_report.main([
            str(tmp_path / "ebs-base.md"), "--scenarios",
            str(tmp_path / "ebs-scenarios.json"), "--sensitivity",
            str(tmp_path / "ebs-sens.json"), "--notes",
            str(tmp_path / "notes.json"), "-f", books, "-o",
            str(tmp_path / out), *flags])
    return write


def test_the_report_follows_the_procedure(filed, tmp_path):
    from beans import __version__
    assert filed() == 0
    text = (tmp_path / "report.md").read_text()
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert headings == [
        "## 1. The balance sheet", "## 2. Assumptions",
        "## 3. What could change it", "## 4. What was left out",
        "## 5. What changed since the last one", "## 6. What this raises",
        "## 7. Dates, review and sources"]
    assert "| Assets not meant to be sold | 650,000.00 |" in text
    assert "| 650,000.00 | Estimate: the owners' own estimate |" in text
    assert "| 340,000.00 | Records |" in text
    assert "2.5%, 20-year TIPS yield, 2026-11-30." in text
    assert "2078-11-30. The younger adult to age 95." in text
    assert "Alex: 7,500.00 a month from 2026-12-01, growing 1% a year; " \
        "nothing from 2046-12-01" in text
    assert "**Expected inheritance:** counted as zero. Left out by policy." \
        in text
    assert "**Draft: not yet reviewed.**" in text
    assert f"beans {__version__}; beans-economic skill " in text
    assert "`ebs-loss-of-sam.md`" in text
    assert "--compare" not in text and "scenarios.py" not in text
    assert text.rstrip().endswith("Not licensed financial advice.")
    # Every result in the scenario file is in the report, as written there.
    result = json.loads((tmp_path / "ebs-scenarios.json").read_text())
    for row in result["scenarios"]:
        assert f"{Decimal(row['economic_net_worth']):,}" in text
    # Run again it proves itself; with other contents it is refused.
    assert filed() == 0
    assert filed({**NOTES, "household": "Other"}) == 2
    assert (tmp_path / "report.md").read_text() == text


def test_a_typed_figure_is_refused(filed, tmp_path, capsys):
    notes = {**NOTES, "questions": {"financial_plan": ["Is 9,999 enough?"]}}
    assert filed(notes) == 2
    assert "9999" in capsys.readouterr().err
    assert not (tmp_path / "report.md").exists()


CAR = {"what": "Replacing the car", "amount": 38000, "every": "once",
       "source": "The household, in the interview"}


def test_what_is_left_out_can_have_a_size(filed, tmp_path):
    notes = {**NOTES, "left_out": ["Furniture: no estimate.", CAR],
             "questions": {"financial_plan": ["Who pays the 38,000?"]}}
    assert filed(notes) == 0
    text = (tmp_path / "report.md").read_text()
    assert "- **Replacing the car:** 38,000 once, not counted above. " \
        "Source: The household, in the interview." in text
    assert "- Furniture: no estimate." in text


@pytest.mark.parametrize("change,why", [
    ({"source": ""}, "`source`"), ({"every": "decade"}, "`every` must be"),
    ({"amount": "about 38,000"}, "not an amount"),
    ({"amount": -1}, "not an amount"), ({"when": "2031"}, "unknown key"),
    ({"what": "Car of 39,000"}, "39000")])
def test_a_size_without_its_source_is_refused(filed, tmp_path, capsys, change,
                                              why):
    assert filed({**NOTES, "left_out": [{**CAR, **change}]}) == 2
    assert why in capsys.readouterr().err
    assert not (tmp_path / "report.md").exists()


def test_money_with_conditions_is_not_shown_as_money_to_use(filed, tmp_path,
                                                            capsys):
    notes = {**NOTES, "conditional": {
        "Assets:Investments:IRA": "Before 59½, usually a tax of 10% on top."}}
    assert filed(notes) == 0
    text = (tmp_path / "report.md").read_text()
    assert "| Assets that could be used | 340,000.00 |" in text
    assert "| Assets that can be used only under conditions | 620,000.00 |" \
        in text
    assert "| 620,000.00 | Records. Before 59½, usually a tax of 10% on " \
        "top |" in text
    twice = {**notes, "conditional": {"Assets:Home": "Sold first."}}
    assert filed(twice, out="twice.md") == 2
    assert "named twice" in capsys.readouterr().err


def test_the_report_refuses_results_from_other_books(filed, books, tmp_path,
                                                     capsys):
    from beans.ledger import Ledger
    led = Ledger(books)
    post(led, date(2026, 11, 30), "Late", ("Assets:Checking", 1_00),
         ("Equity:Opening Balances", -1_00))
    led.close()
    assert filed() == 2
    assert "make it again" in capsys.readouterr().err


def test_the_report_refuses_a_scenario_edited_after_it_was_valued(
        filed, tmp_path, capsys):
    path = tmp_path / "ebs-lower-income.md"
    path.write_text(path.read_text().replace("6000.00", "7000.00"))
    assert filed() == 2
    assert "has changed since" in capsys.readouterr().err


def test_the_report_says_how_it_was_reviewed(filed, tmp_path, capsys):
    def reviewed(by, on):
        return {**NOTES, "reviewed_by": by, "reviewed_on": on}
    assert filed(reviewed("Op", "2026-12-23")) == 2
    assert "same day" in capsys.readouterr().err
    assert filed(reviewed("Op", "2026-12-28"), out="own.md") == 0
    assert "no second person" in (tmp_path / "own.md").read_text()
    assert filed(reviewed("Kim", "2026-12-23"), out="kim.md") == 0
    assert "Reviewed by Kim, who did not prepare it" in \
        (tmp_path / "kim.md").read_text()


def test_an_update_explains_the_change(filed, books, last_year, tmp_path):
    """The base case here is the same plan a year before, rolled forward."""
    old = tmp_path / "older.json"
    answers = _copy(HOUSEHOLD, as_of="2026-10-31")
    answers["settings"].update(discount_rate="2.25%")
    old.write_text(json.dumps(answers))
    assert build_config.main([str(old), "-o", str(tmp_path / "older.md"),
                              "-f", books]) == 0
    assert roll_forward.main([
        "roll", str(tmp_path / "older.md"), "--to", "2026-11-30", "-o",
        str(tmp_path / "rolled.md"), "-f", books]) == 0
    change = tmp_path / "change.json"
    assert roll_forward.main([
        "explain", "--last", str(tmp_path / "older.md"), "--rolled",
        str(tmp_path / "rolled.md"), "--new", str(tmp_path / "ebs-base.md"),
        "-f", books, "-o", str(change)]) == 0
    assert filed(NOTES, "--change", str(change)) == 0
    text = (tmp_path / "report.md").read_text()
    for part in json.loads(change.read_text())["parts"]:
        assert f"{Decimal(part['change']):+,}" in text
    assert "from 2.25% to 2.5%" in text
    assert "Last base case, rolled forward" in text


# -- the guides --------------------------------------------------------------

def _example(name):
    """The first JSON block in a guide."""
    text = (ECONOMIC_SCRIPTS.parent / "references" / name).read_text()
    return text.split("```json\n", 1)[1].split("\n```", 1)[0]


def test_the_scenarios_example_in_the_guide_works(books, tmp_path):
    asked = json.loads("{" + _example("scenarios.md") + "}")
    answers = _copy(HOUSEHOLD, **asked)
    answers["lines"]["pension"] = {"mode": "stream", "people": {
        "Social Security": [{"from": "2048-12-01", "amount": "4500"}]}}
    code, result = _run(answers, tmp_path, books)
    assert code == 0
    assert [row["label"] for row in result["not_run"]] == [
        "Loss of an earner: Sam"]
    assert Decimal(_by_name(result)["sell-the-house"]["effect"]) > 0


def test_the_notes_example_in_the_guide_works(filed, tmp_path):
    assert filed(json.loads(_example("report.md"))) == 0
    assert "November 2026" in (tmp_path / "report.md").read_text()
