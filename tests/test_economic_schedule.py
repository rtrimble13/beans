"""The schedule behind the economic balance sheet, and the priorities in it.

The promise is that the amounts by period, discounted by hand, are the
statement's own figures. So the checks here discount the printed JSON, and do
not call the module's own arithmetic."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from beans import cli, economic, economic_schedule
from beans.models import AccountType
from beans.utils import BeansError
from tests.conftest import post

PLAN = """## Settings
| Field | Value |
|---|---|
| as_of | 2026-11-30 |
| basis | real |
| expected_inflation | 2.2% |
| discount_rate | 2.5% |
| work_until | 2031-11-30 |
| live_until | 2036-11-30 |

## Human capital
Mode: stream
Discount premium: 2%

| Person | From | Amount | Growth |
|---|---|---|---|
| Alex | 2026-06-01 | 7500 | 1% |
| Alex | 2030-12-01 | 0 | 0% |
| Sam | 2026-12-01 | 5000 | 1% |
| Sam | 2031-06-01 | 0 | 0% |

## Pension
Mode: stream

| Person | From | Amount | Growth |
|---|---|---|---|
| Social Security | 2031-12-01 | 3000 | 0% |
| Company pension | 2030-12-01 | 900 | -2.2% |

## Spending
Mode: stream

| Priority | From | Amount | Growth |
|---|---|---|---|
| need | 2026-12-01 | 5000 | 0% |
| need | 2030-12-01 | 4500 | 0% |
| want | 2026-12-01 | 2000 | 0.5% |

## Other obligations
Mode: stream

| Date | Amount | Priority |
|---|---|---|
| 2020-01-01 | 99999 | need |
| 2026-12-10 | 5000 | need |
| 2027-12-01 | 30000 | want |
| 2028-12-01 | 30000 | want |
| 2033-06-15 | 250000 | wish |
| 2037-02-01 | 11000 | need |
"""


@pytest.fixture
def books(led):
    for name in ("Liabilities:Mortgage", "Liabilities:Card"):
        led.add_account(name, AccountType.LIABILITY)
    post(led, date(2026, 11, 30), "Opening",
         ("Assets:Checking", 960_000_00), ("Liabilities:Mortgage", -95_000_00),
         ("Liabilities:Card", -1_200_00),
         ("Equity:Opening Balances", -863_800_00))
    led.add_loan(led.find_account("Liabilities:Mortgage"),
                 principal=300_000_00, annual_rate=Decimal("0.045"),
                 term_months=180, payment=2294_98,
                 start_date=date(2016, 5, 15))
    return led


def _json(led, text, capsys, *flags, command="schedule"):
    """What the command prints, read as another tool would read it."""
    path = Path(led.path).with_name("plan.md")
    path.write_text(text)
    assert cli.main(["--file", str(led.path), "economic", command, "--file",
                     str(path), "--json", *flags]) == 0
    return json.loads(capsys.readouterr().out)


def _by_hand(row, periods):
    rate = 1 + Decimal(row["discount_rate_pct"]) / 1200
    return sum(Decimal(amount) / rate ** (
        row["months"] if row["date"] else period["number"])
        for amount, period in zip(row["amounts"], periods, strict=True))


def _sum(rows, *lines, key="present_value", **match):
    return sum((Decimal(row[key]) for row in rows if row["line"] in lines
                and all(row[k] == v for k, v in match.items())), Decimal(0))


def test_discounting_by_hand_gives_the_statement(books, capsys):
    monthly = _json(books, PLAN, capsys, "--by", "month")
    bs = _json(books, PLAN, capsys, command="bs")
    assert len(monthly["periods"]) == 123          # to the last one-off
    for row in monthly["rows"]:
        # Each amount is rounded to a cent, and there are up to 120 of them.
        assert abs(_by_hand(row, monthly["periods"])
                   - Decimal(row["present_value"])) < Decimal("0.60")
    for data in (monthly, _json(books, PLAN, capsys)):
        rows = data["rows"]
        assert _sum(rows, "income") == Decimal(bs["human_capital"])
        assert _sum(rows, "pension") == Decimal(bs["other_benefits"])
        assert _sum(rows, "consumption") == Decimal(bs["future_consumption"])
        assert _sum(rows, "bequest", "other") == \
            Decimal(bs["other_obligations"])
        for name, part in bs["by_person"]["income"].items():
            assert _sum(rows, "income", name=name) == Decimal(part)
        for kind in ("consumption", "other"):
            for priority, part in bs["by_priority"][kind].items():
                assert _sum(rows, kind, priority=priority) == Decimal(part)
        undated = sum(Decimal(d["balance"])
                      for d in data["debts_without_dates"])
        assert _sum(rows, "debt") + undated == \
            Decimal(bs["financial_liabilities"]) == \
            Decimal(data["financial_liabilities"])
        for row in rows:                 # the periods add up to the row
            assert sum(map(Decimal, row["present_values"])) == \
                Decimal(row["present_value"])


def test_years_are_twelve_months_and_every_column_adds_up(books, capsys):
    yearly = _json(books, PLAN, capsys)
    monthly = _json(books, PLAN, capsys, "--by", "month")
    assert [p["to"] for p in yearly["periods"]][:2] == ["2027-11-30",
                                                        "2028-11-30"]
    assert yearly["periods"][1]["after"] == "2027-11-30"
    assert len(yearly["periods"]) == 11
    for n, period in enumerate(yearly["periods"]):
        assert Decimal(period["spending"]["need"]) == sum(
            Decimal(p["spending"]["need"])
            for p in monthly["periods"][12 * n:12 * n + 12])

        def of(column, **match):
            return sum(Decimal(r["amounts"][n]) for r in yearly["rows"]
                       if r["column"] == column
                       and all(r[k] == v for k, v in match.items()))
        assert Decimal(period["pay"]) == of("pay")
        assert Decimal(period["obligations"]["want"]) == of(
            "obligations", priority="want")
        assert Decimal(period["net"]) == (
            of("pay") + of("benefits") + of("inheritance") - of("spending")
            - of("obligations") - of("debts"))
    first = yearly["periods"][0]
    assert first["spending"]["need"] == "60000.00"
    # Alex's pay had been growing for five months, and grows monthly.
    alex = next(r for r in yearly["rows"] if r["name"] == "Alex")
    g = 1 + Decimal("0.01") / 12
    assert Decimal(alex["amounts"][0]) == round(
        sum(7500 * g ** k for k in range(5, 17)), 2)


def test_a_one_off_is_in_the_year_its_date_falls_in(books, capsys):
    """The statement counts whole months, so 1 December 2027 is discounted for
    twelve. The year it is paid in is still the second one."""
    data = _json(books, PLAN, capsys)
    found = {row["date"]: (row["months"], row["amounts"].index(
        next(a for a in row["amounts"] if a != "0.00")) + 1)
        for row in data["rows"] if row["date"]}
    assert found == {"2026-12-10": (0, 1), "2027-12-01": (12, 2),
                     "2028-12-01": (24, 3), "2033-06-15": (78, 7),
                     "2037-02-01": (122, 11)}      # and none from 2020


def test_guaranteed_income_and_todays_dollars_for_the_floor(books, capsys):
    """What portable reads: text and never floats, the basis, the inflation
    used, the date, and each source of income as a row of its own."""
    data = _json(books, PLAN, capsys)
    assert (data["basis"], data["expected_inflation_pct"], data["as_of"],
            data["discount_rate_pct"]) == ("real", "2.2", "2026-11-30", "2.5")
    assert [r["name"] for r in data["rows"] if r["line"] == "pension"] == [
        "Social Security", "Company pension"]

    def floats(value):
        if isinstance(value, dict):
            return any(map(floats, value.values()))
        if isinstance(value, list):
            return any(map(floats, value))
        return isinstance(value, float)
    assert not floats(data)
    # The investments are portable's to count, so they are nowhere in it.
    assert "960000.00" not in json.dumps(data)


def test_one_document_gives_the_needs_the_wants_and_everything(books, capsys):
    bs = _json(books, PLAN, capsys, command="bs")
    assert bs["levels"]["wish"]["economic_net_worth"] == \
        bs["economic_net_worth"]
    alone = {}
    for level, gone in (("need", ("want", "wish")), ("want", ("wish",)),
                        ("wish", ())):
        # The same plan written without the rows that level leaves out.
        text = "\n".join(line for line in PLAN.splitlines() if not any(
            f"| {word} |" in line for word in gone))
        alone[level] = _json(books, text, capsys, command="npv")
        run = _json(books, PLAN, capsys, "--up-to", level, command="npv")
        assert run["up_to"] == level
        for key in ("future_consumption", "other_obligations",
                    "economic_net_worth"):
            assert alone[level][key] == run[key] == bs["levels"][level][key]
        schedule = _json(books, PLAN, capsys, "--up-to", level)
        assert _sum(schedule["rows"], "consumption", "other") == Decimal(
            run["future_consumption"]) + Decimal(run["other_obligations"])
        assert not any(r["priority"] in gone for r in schedule["rows"])
    # Debts are owed whatever the level.
    assert alone["need"]["financial_liabilities"] == "96200.00"


def test_priorities_only_split_what_was_there(books, capsys):
    """The same plan without the priorities has the same totals."""
    plain = PLAN.replace("| Priority | From | Amount | Growth |",
                         "| From | Amount | Growth |").replace(
        "| need | 2026-12-01 | 5000 | 0% |\n", "| 2026-12-01 | 7000 | 0% |\n")
    plain = plain.replace("| need | 2030-12-01 | 4500 | 0% |\n",
                          "| 2030-12-01 | 6500 | 0% |\n").replace(
        "| want | 2026-12-01 | 2000 | 0.5% |\n", "").replace(
        "| Date | Amount | Priority |", "| Date | Amount |")
    split = PLAN.replace("| want | 2026-12-01 | 2000 | 0.5% |",
                         "| want | 2026-12-01 | 2000 | 0% |")
    before = _json(books, plain, capsys, command="bs")
    after = _json(books, split, capsys, command="bs")
    assert before["by_priority"] == before["levels"] == {}
    for key in ("future_consumption", "other_obligations"):
        assert abs(Decimal(before[key]) - Decimal(after[key])) <= \
            Decimal("0.02")                       # each part is rounded once
    assert "By priority" not in economic.render_economic_balance_sheet(
        _value(books, plain), 2, "$")


def _value(led, text, **kwargs):
    return economic.economic_balance_sheet(
        led, economic.parse_config(text, led), **kwargs)


def _schedule(led, text, **over):
    inputs = economic.parse_config(text, led)
    return economic_schedule.economic_schedule(led, inputs, **over)


def test_a_line_priority_covers_an_estimate_and_an_amount(led, capsys):
    for month in range(1, 13):
        post(led, date(2025, month, 5), "Food", ("Expenses:Other", 1000_00),
             ("Assets:Checking", -1000_00))
    text = """## Settings
as_of: 2026-01-15
discount_rate: 3%
live_years: 2
inflation: 1%

## Spending
Mode: auto
Priority: Need

## Bequests
Mode: scalar

| Amount | Growth | Years |
|---|---|---|
| 100 | 0% | 1 |
"""
    data = _value(led, text)
    assert data["by_priority"] == {
        "consumption": {"need": data["future_consumption"]}}
    # A line without one is counted at every level, and the text says so.
    assert data["levels"]["need"] == data["levels"]["wish"]
    assert "counted at every level: bequests" in \
        economic.render_economic_npv(data, 2, "$")
    schedule = _schedule(led, text)
    assert [(r["line"], r["priority"]) for r in schedule["rows"]] == [
        ("consumption", "need"), ("bequest", None)]
    assert schedule["periods"][1]["obligations"]["unmarked"] == 0
    assert schedule["periods"][0]["obligations"]["unmarked"] == 1200_00
    assert schedule["present_value"]["spending"]["need"] == \
        data["future_consumption"]
    # A new amount for the line is still the same goal.
    assert _json(led, text, capsys, "--expense", "900", command="bs")[
        "by_priority"]["consumption"].keys() == {"need"}


@pytest.mark.parametrize("old,new,why", [
    ("| want | 2026-12-01 | 2000", "|  | 2026-12-01 | 2000",
     "invalid priority ''"),
    ("| want | 2026-12-01 | 2000", "| nice | 2026-12-01 | 2000",
     "invalid priority 'nice'"),
    ("| need | 2030-12-01", "| need | 2026-12-01",
     "strictly ascending for each need"),
    ("## Spending\nMode: stream\n", "## Spending\nMode: stream\n"
     "Priority: need\n", "both a 'Priority:' line and a Priority column"),
    ("## Pension\nMode: stream\n", "## Pension\nMode: stream\n"
     "Priority: need\n", "only spending, bequests and obligations"),
    ("## Spending\nMode: stream", "## Spending\nMode: scalar",
     "needs mode 'stream'"),
    ("| basis | real |", "| basis | today |", "invalid basis"),
])
def test_what_cannot_be_meant_is_refused(led, old, new, why):
    assert old in PLAN
    with pytest.raises(BeansError, match=why):
        economic.parse_config(PLAN.replace(old, new), led)


def test_a_level_needs_a_priority_to_count(books):
    text = PLAN.replace("| Priority | From", "| Note | From").replace(
        "| want | 2026-12-01 | 2000 | 0.5% |\n", "").replace(
        "| Date | Amount | Priority |", "| Date | Amount | Note |")
    with pytest.raises(BeansError, match="has a priority"):
        _value(books, text, up_to="need")


# -- debts -------------------------------------------------------------------

def test_loan_payments_are_the_schedule_in_the_plans_own_dollars(books):
    nominal = _schedule(books, PLAN.replace("| real |", "| nominal |"),
                        by="month")
    real = _schedule(books, PLAN, by="month")
    paid, shrunk = (next(r["amounts"] for r in data["rows"]
                         if r["line"] == "debt") for data in (nominal, real))
    left = sum(1 for amount in paid if amount)
    assert paid[:left - 1] == [2294_98] * (left - 1)
    assert 0 < paid[left - 1] <= 2294_98
    for month, (a, b) in enumerate(zip(paid, shrunk), 1):
        assert abs(b - a / (1 + Decimal("0.022") / 12) ** month) <= 1
    # Without a basis the payments are as the lender states them.
    unstated = _schedule(books, PLAN.replace("| basis | real |\n", ""),
                         by="month")
    assert unstated["basis"] is None
    assert next(r["amounts"] for r in unstated["rows"]
                if r["line"] == "debt") == paid
    assert "Amounts in: not stated" in \
        economic_schedule.render_economic_schedule(unstated, 2, "$")


def test_todays_dollars_need_an_inflation_only_for_a_loan(books, led, capsys):
    text = PLAN.replace("| expected_inflation | 2.2% |\n", "")
    with pytest.raises(BeansError, match="--expected-inflation"):
        _schedule(books, text)
    _value(books, text)                          # the statement needs none
    data = _json(books, text, capsys, "--expected-inflation", "3")
    assert data["expected_inflation_pct"] == "3"


def test_a_loan_whose_term_ends_or_has_ended(books):
    # Behind on payments: the last date takes what is left, as `loan show`.
    post(books, date(2026, 11, 30), "Fees", ("Expenses:Other", 60_000_00),
         ("Liabilities:Mortgage", -60_000_00))
    row = next(r for r in _schedule(books, PLAN, by="month")["rows"]
               if r["line"] == "debt")
    assert row["present_value"] == 155_000_00
    assert sum(1 for a in row["amounts"] if a) == 53    # to April 2031
    # Past the last date there is nothing to put a date on.
    late = _schedule(books, PLAN.replace("2026-11-30", "2031-05-01")
                     .replace("| work_until | 2031-11-30 |",
                              "| work_until | 2032-11-30 |"))
    assert {d["account"]: d["why"] for d in late["debts_without_dates"]} == {
        "Liabilities:Mortgage": "past the loan's last payment date",
        "Liabilities:Card": "no loan terms"}
    assert not any(r["line"] == "debt" for r in late["rows"])


def test_the_text_has_a_column_for_each_priority(books):
    text = economic_schedule.render_economic_schedule(
        _schedule(books, PLAN), 2, "$")
    head = next(line for line in text.splitlines() if "Year to" in line)
    for name in ("Pay", "Benefits", "Spending: need", "Spending: want",
                 "Obligations: wish", "Debts", "Net"):
        assert name in head
    assert "Inheritance" not in head and "Spending: wish" not in head
    assert "Not in any year: Liabilities:Card, $1,200.00 (no loan terms)" \
        in text
    needs = economic_schedule.render_economic_schedule(
        _schedule(books, PLAN, up_to="need"), 2, "$")
    assert "without the wants and wishes" in needs and ": want" not in needs


def test_an_empty_plan_still_has_its_years(led):
    data = _schedule(led, "## Settings\ndiscount_rate: 3%\n"
                          "as_of: 2026-01-31\nlive_years: 3\n")
    assert [p["to"] for p in data["periods"]] == [
        date(2027, 1, 31), date(2028, 1, 31), date(2029, 1, 31)]
    assert data["rows"] == [] and data["present_value"]["net"] == 0
