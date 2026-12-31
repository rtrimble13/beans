"""Tests for the economic balance sheet: the present-value core, the compute
that ties it back to the accounting balance sheet, and the markdown config
document. The PV math is pinned against closed-form values (and cross-checked
against the loan amortization core), mirroring tests/test_loans.py."""

from datetime import date
from decimal import Decimal

import pytest

from beans import economic, loans
from beans.economic import Component, EconomicInputs, Segment
from beans.loans import payment_for, periodic_rate
from beans.models import AccountType
from beans.utils import BeansError, add_months
from tests.conftest import post


# -- present-value core ------------------------------------------------------


def test_pv_annuity_zero_rate_is_the_sum():
    assert economic.pv_annuity(100000, Decimal("0"), 12) == 1200000


def test_pv_lump_sum_discounts_one_amount():
    expected = round(Decimal(1000000) / Decimal("1.01") ** 12)
    assert economic.pv_lump_sum(1000000, Decimal("0.12"), 12) == expected


def test_pv_annuity_reciprocates_loan_payment():
    # The PV of the level payment that amortizes $30,000 must return ~$30,000;
    # they differ only by the payment's rounding to whole cents.
    pay = payment_for(3000000, periodic_rate(Decimal("0.0625")), 60)
    pv = economic.pv_annuity(pay, Decimal("0.0625"), 60)
    assert abs(pv - 3000000) <= 50


def test_pv_annuity_r_equals_g_singularity():
    # The growing-annuity closed form divides by (r - g); at r == g it must use
    # the dedicated branch instead of blowing up.
    n = 24
    r = periodic_rate(Decimal("0.06"))
    assert economic.pv_annuity(100000, Decimal("0.06"), n, Decimal("0.06")) == \
        round(Decimal(100000) * n / (Decimal(1) + r))


def test_pv_annuity_growing_matches_closed_form():
    n, C = 24, 100000
    r, g = periodic_rate(Decimal("0.05")), periodic_rate(Decimal("0.02"))
    expected = round(Decimal(C) / (r - g) * (1 - ((1 + g) / (1 + r)) ** n))
    assert economic.pv_annuity(C, Decimal("0.05"), n, Decimal("0.02")) == expected


def test_pv_flows_single_flow_equals_lump_sum():
    as_of = date(2026, 1, 1)
    when = add_months(as_of, 1)
    assert economic.pv_flows([(when, 500000)], as_of, Decimal("0.06")) == \
        economic.pv_lump_sum(500000, Decimal("0.06"), 1)


def test_pv_stream_single_segment_equals_annuity():
    as_of = date(2026, 1, 1)
    rate = Decimal("0.04")
    segs = [Segment(as_of, 500000, Decimal("0.02"))]
    horizon = add_months(as_of, 120)
    assert economic.pv_stream(segs, as_of, rate, horizon) == \
        economic.pv_annuity(500000, rate, 120, Decimal("0.02"))


def test_pv_stream_stops_at_retirement():
    # Income for 20 years then zero: the PV is exactly the 240-month annuity.
    as_of = date(2026, 1, 1)
    rate = Decimal("0.03")
    segs = [Segment(date(2026, 1, 1), 800000, Decimal(0)),
            Segment(date(2046, 1, 1), 0, Decimal(0))]
    horizon = add_months(as_of, 480)
    assert economic.pv_stream(segs, as_of, rate, horizon) == \
        economic.pv_annuity(800000, rate, 240, Decimal(0))


# -- the economic balance sheet ----------------------------------------------


def _scalar_inputs(**over):
    base = dict(
        as_of=date(2026, 6, 1), discount_rate=Decimal("0.03"),
        work_years=2, live_years=3,
        components={"income": Component("income", "scalar", amount=300000),
                    "consumption": Component("consumption", "scalar",
                                             amount=150000)})
    base.update(over)
    return EconomicInputs(**base)


def test_reconciles_with_accounting_balance_sheet(led):
    post(led, date(2026, 1, 1), "open",
         ("Assets:Checking", 1000000),
         ("Liabilities:Credit Card", -200000),
         ("Equity:Opening Balances", -800000))
    data = economic.economic_balance_sheet(led, _scalar_inputs())

    assert data["financial_capital"] == 1000000
    assert data["financial_liabilities"] == 200000
    assert data["accounting_net_worth"] == 800000
    assert data["human_capital"] == economic.pv_annuity(300000, Decimal("0.03"),
                                                        24)
    assert data["future_consumption"] == economic.pv_annuity(
        150000, Decimal("0.03"), 36)
    # The economic net worth is the accounting net worth plus/minus the forward
    # PVs — a structural guard against a component landing in the wrong bucket.
    assert data["economic_net_worth"] == (
        data["accounting_net_worth"] + data["human_capital"]
        + data["other_benefits"] - data["future_consumption"]
        - data["other_obligations"])


def test_zero_rate_human_capital_is_flat_sum(led):
    data = economic.economic_balance_sheet(
        led, _scalar_inputs(discount_rate=Decimal("0")))
    assert data["human_capital"] == 300000 * 24       # 2 years, no discount
    assert data["future_consumption"] == 150000 * 36  # 3 years, no discount


def test_empty_ledger_collapses_to_accounting(led):
    inputs = EconomicInputs(
        as_of=date.today(), discount_rate=Decimal("0.03"),
        components={"income": Component("income", "auto"),
                    "consumption": Component("consumption", "auto")})
    data = economic.economic_balance_sheet(led, inputs)
    assert data["human_capital"] == 0
    assert data["future_consumption"] == 0
    assert data["economic_net_worth"] == data["accounting_net_worth"] == 0


def test_auto_uses_the_forecast_run_rate(led):
    # `auto` must value from the forecast run-rate; assert the wiring, not a
    # date-sensitive magnitude.
    prev_month = add_months(date.today(), -1)
    post(led, prev_month, "salary",
         ("Assets:Checking", 600000), ("Income:Salary", -600000))
    inputs = EconomicInputs(
        as_of=date.today(), discount_rate=Decimal("0.02"),
        income_growth=Decimal("0.01"),
        components={"income": Component("income", "auto")})
    data = economic.economic_balance_sheet(led, inputs)
    rates = economic._run_rates(led, inputs, False, False)
    assert data["human_capital"] == economic.pv_annuity(
        rates["income"], Decimal("0.02"), inputs.work_years * 12,
        Decimal("0.01"))


def _monthly(led, months, salary, spend):
    for when in months:
        post(led, when, "salary",
             ("Assets:Checking", salary), ("Income:Salary", -salary))
        post(led, when, "rent",
             ("Expenses:Housing:Rent", spend), ("Assets:Checking", -spend))


def _auto_inputs(as_of, lookback=12):
    return EconomicInputs(
        as_of=as_of, discount_rate=Decimal("0.03"), lookback=lookback,
        components={"income": Component("income", "auto"),
                    "consumption": Component("consumption", "auto")})


def test_back_dated_run_rate_ignores_later_history(led):
    # A balance sheet as of April 1 may only be valued on what was known by
    # April 1. Spending that happens afterwards must not move its run-rate,
    # however long after the fact the report is produced.
    _monthly(led, [date(2026, m, 15) for m in (1, 2, 3)], 600000, 200000)
    inputs = _auto_inputs(date(2026, 4, 1))
    before = economic._run_rates(led, inputs, False, False)
    assert before == {"income": 600000, "consumption": 200000}

    _monthly(led, [date(2026, m, 15) for m in (4, 5, 6)], 900000, 500000)
    after = economic._run_rates(led, inputs, False, False)
    assert after == before

    data = economic.economic_balance_sheet(led, inputs)
    assert data["monthly_income_basis"] == 600000
    assert data["monthly_expense_basis"] == 200000
    # The position is as of April 1 too: three months of net saving.
    assert data["accounting_net_worth"] == 3 * (600000 - 200000)


def test_run_rate_lookback_ends_before_as_of(led):
    # The lookback window is anchored to as_of: moving as_of forward brings
    # the later months into the basis.
    _monthly(led, [date(2026, m, 15) for m in (1, 2, 3)], 600000, 200000)
    _monthly(led, [date(2026, m, 15) for m in (4, 5, 6)], 600000, 500000)
    early = economic._run_rates(led, _auto_inputs(date(2026, 4, 1), 3),
                                False, False)
    late = economic._run_rates(led, _auto_inputs(date(2026, 7, 1), 3),
                               False, False)
    assert early["consumption"] == 200000
    assert late["consumption"] == 500000


# -- what `auto` counts ------------------------------------------------------


@pytest.fixture
def household(led):
    """$6,000 of pay and $1,000 of dividends a month, with a loan paid
    through `beans loan pay`, from January to June 2026."""
    led.add_account("Liabilities:Car Loan", AccountType.LIABILITY)
    loan_account = led.find_account("Liabilities:Car Loan")
    post(led, date(2025, 12, 31), "Opening",
         ("Assets:Checking", 1000000), ("Liabilities:Car Loan", -2000000),
         ("Equity:Opening Balances", 1000000))
    led.add_loan(loan_account, 2000000, Decimal("0.06"), 60,
                 payment_for(2000000, periodic_rate(Decimal("0.06")), 60),
                 date(2025, 12, 31))
    for month in range(1, 7):
        when = date(2026, month, 15)
        post(led, when, "pay",
             ("Assets:Checking", 600000), ("Income:Salary", -600000))
        post(led, when, "dividends",
             ("Assets:Checking", 100000), ("Income:Dividends", -100000))
        post(led, when, "rent",
             ("Expenses:Housing:Rent", 200000), ("Assets:Checking", -200000))
        loans.pay(led, loan_account, led.find_account("Assets:Checking"),
                  when)
    return led


def test_auto_values_pay_and_living_costs_only(household):
    # The investments and the loan are on the balance sheet already, so what
    # they pay and what they cost must not be valued a second time.
    inputs = _auto_inputs(date(2026, 7, 1), 6)
    data = economic.economic_balance_sheet(household, inputs)
    assert data["monthly_income_basis"] == 600000
    assert data["monthly_expense_basis"] == 200000
    assert data["human_capital"] == economic.pv_annuity(
        600000, Decimal("0.03"), 300)
    assert data["future_consumption"] == economic.pv_annuity(
        200000, Decimal("0.03"), 480)

    split = data["run_rate_accounts"]
    assert split["income"]["counted"] == [
        {"account": "Income:Salary", "monthly": 600000}]
    assert split["income"]["left_out"] == [
        {"account": "Income:Dividends", "monthly": 100000,
         "why": "investment income"}]
    assert [row["account"] for row in split["consumption"]["counted"]] == [
        "Expenses:Housing:Rent"]
    (interest,) = split["consumption"]["left_out"]
    assert interest["account"] == "Expenses:Interest"
    assert interest["why"] == "interest on debt"
    assert interest["monthly"] > 0


def test_both_statements_print_what_auto_left_out(household):
    data = economic.economic_balance_sheet(
        household, _auto_inputs(date(2026, 7, 1), 6))
    full = economic.render_economic_balance_sheet(data, 2, "$")
    short = economic.render_economic_npv(data, 2, "$")
    for text in (full, short):
        left_out = text.split("Left out")[1]
        assert "Income:Dividends" in left_out
        assert "Expenses:Interest" in left_out
    assert "Income:Salary" in full
    assert "Income:Salary" not in short


def test_a_line_with_its_own_amount_has_no_estimate_to_explain(household):
    data = economic.economic_balance_sheet(
        household, _scalar_inputs(as_of=date(2026, 7, 1)))
    assert data["run_rate_accounts"] == {}
    assert "Estimated" not in economic.render_economic_npv(data, 2, "$")


@pytest.mark.parametrize("name, kind, why", [
    ("Income:Salary", "income", None),
    ("Income:Again Consulting", "income", None),
    ("Income:Interest", "income", "investment income"),
    ("Income:Brokerage:Qualified Dividends", "income", "investment income"),
    ("Income:Investments:Funds", "income", "investment income"),
    ("Income:Realized Gains", "income", "investment income"),
    ("Income:Unrealized Gains", "income", "investment income"),
    ("Income:FX Gains", "income", "investment income"),
    ("Income:Market Moves", "income", "investment income"),   # configured
    ("Expenses:Interest", "consumption", "interest on debt"),
    ("Expenses:Housing:Mortgage Interest", "consumption", "interest on debt"),
    ("Expenses:Interests and Hobbies", "consumption", None),
    ("Expenses:Investment Advice", "consumption", None),
])
def test_accounts_left_out_by_default(name, kind, why):
    assert economic._why_left_out(name, kind, {}, "Income:Market Moves") == why


def test_choices_override_the_defaults(household):
    inputs = _auto_inputs(date(2026, 7, 1), 6)
    # A parent that is no account itself stands for everything under it, and
    # the longer name wins over the shorter.
    economic.choose_accounts(household, inputs, ["dividends"],
                             ["expenses:housing"])
    rates = economic._run_rates(household, inputs, False, False)
    assert rates == {"income": 700000, "consumption": 0}
    economic.choose_accounts(household, inputs, ["Expenses:Housing:Rent"], [])
    rates = economic._run_rates(household, inputs, False, False)
    assert rates == {"income": 700000, "consumption": 200000}


def test_choices_must_be_flow_accounts_and_consistent(household):
    inputs = _auto_inputs(date(2026, 7, 1), 6)
    with pytest.raises(BeansError, match="asset account"):
        economic.choose_accounts(household, inputs, [], ["Assets:Checking"])
    with pytest.raises(BeansError, match="no account matches"):
        economic.choose_accounts(household, inputs, [], ["Income:Lottery"])
    with pytest.raises(BeansError, match="both included and excluded"):
        economic.choose_accounts(household, inputs, ["Income:Salary"],
                                 ["salary"])


def test_config_chooses_accounts(household):
    text = ("## Settings\n| discount_rate | 3% |\n| as_of | 2026-07-01 |\n"
            "| lookback_months | 6 |\n"
            "| include | Income:Dividends, Expenses:Interest |\n"
            "| exclude | `Income:Salary` |\n\n"
            "## Human capital — income\nMode: auto\n")
    inputs = economic.parse_config(text, household)
    assert inputs.account_choices == {
        "Income:Dividends": True, "Expenses:Interest": True,
        "Income:Salary": False}
    data = economic.economic_balance_sheet(household, inputs)
    assert data["monthly_income_basis"] == 100000
    assert data["run_rate_accounts"]["income"]["left_out"][0]["why"] == \
        "excluded by you"


# -- markdown config document ------------------------------------------------


def test_template_round_trips(led):
    text = economic.write_template(led, as_of=date(2026, 7, 1),
                                   discount_rate=Decimal("0.03"))
    inputs = economic.parse_config(text, led)
    assert inputs.as_of == date(2026, 7, 1)
    assert inputs.discount_rate == Decimal("0.03")
    assert inputs.work_years == 25
    assert inputs.live_years == 40
    assert inputs.income_growth == Decimal("0.01")
    assert inputs.inflation == Decimal("0.02")
    assert inputs.components["income"].mode == "auto"
    assert inputs.components["consumption"].mode == "auto"
    # `none` lines parse but contribute nothing.
    assert inputs.components["pension"].mode == "none"


def test_config_scalar_component(led):
    text = (
        "## Settings\n| discount_rate | 0% |\n| as_of | 2026-01-01 |\n\n"
        "## Human capital — income\nMode: scalar\n"
        "| Amount (monthly) | Growth | Years |\n|---|---|---|\n"
        "| 5,000 | 0% | 10 |\n")
    inputs = economic.parse_config(text, led)
    comp = inputs.components["income"]
    assert comp.mode == "scalar"
    assert comp.amount == 500000   # $5,000 in cents
    assert comp.years == 10
    data = economic.economic_balance_sheet(led, inputs)
    assert data["human_capital"] == 500000 * 120  # 10y, zero discount


def test_config_stream_and_one_off_flow(led):
    text = (
        "## Settings\n| discount_rate | 3% |\n| as_of | 2026-01-01 |\n\n"
        "## Pension / benefits\nMode: stream\n"
        "| From (date) | Amount (monthly) | Growth |\n|---|---|---|\n"
        "| 2046-01-01 | 2,000 | 0% |\n\n"
        "## Expected inheritance / other benefits\nMode: stream\n"
        "| Date | Amount |\n|---|---|\n"
        "| 2036-01-01 | 100,000 |\n")
    inputs = economic.parse_config(text, led)
    assert len(inputs.components["pension"].segments) == 1
    assert inputs.components["inheritance"].flows == [(date(2036, 1, 1),
                                                       10000000)]
    data = economic.economic_balance_sheet(led, inputs)
    # Both are asset-side benefits, so economic assets exceed the ledger.
    assert data["other_benefits"] > 0
    assert data["total_economic_assets"] > data["financial_capital"]


def test_config_missing_discount_rate_errors(led):
    text = "## Settings\n| as_of | 2026-01-01 |\n"
    with pytest.raises(BeansError, match="discount_rate"):
        economic.parse_config(text, led)


def test_config_unknown_setting_errors(led):
    text = "## Settings\n| discount_rate | 3% |\n| bogus | 5 |\n"
    with pytest.raises(BeansError, match="bogus"):
        economic.parse_config(text, led)


def test_config_bad_mode_errors(led):
    text = ("## Settings\n| discount_rate | 3% |\n\n"
            "## Human capital — income\nMode: sideways\n")
    with pytest.raises(BeansError, match="mode"):
        economic.parse_config(text, led)


def test_config_non_ascending_stream_dates_error(led):
    text = ("## Settings\n| discount_rate | 3% |\n\n"
            "## Human capital — income\nMode: stream\n"
            "| From | Amount | Growth |\n|---|---|---|\n"
            "| 2030-01-01 | 5,000 | 0% |\n| 2028-01-01 | 4,000 | 0% |\n")
    with pytest.raises(BeansError, match="ascending"):
        economic.parse_config(text, led)


def test_config_negative_horizon_errors(led):
    text = "## Settings\n| discount_rate | 3% |\n| work_years | 0 |\n"
    with pytest.raises(BeansError, match="work_years"):
        economic.parse_config(text, led)


# -- regression tests for review findings ------------------------------------


def test_pv_stream_grows_a_segment_started_before_as_of():
    # A raise that began before today must be valued from today's grown level,
    # not the stale original amount.
    as_of = date(2026, 1, 1)
    rate, growth = Decimal("0.04"), Decimal("0.03")
    seg = [Segment(date(2020, 1, 1), 500000, growth)]  # started 72 months ago
    horizon = add_months(as_of, 240)
    got = economic.pv_stream(seg, as_of, rate, horizon)
    # Base grown from 2020 to as_of (72 months), then a 240-month annuity — the
    # same Decimal path the implementation takes (round once at the end).
    r_m, g_m = periodic_rate(rate), periodic_rate(growth)
    grown_base = Decimal(500000) * (1 + g_m) ** 72
    expected = economic._round_minor(economic._annuity_pv(grown_base, r_m, g_m,
                                                          240))
    assert got == expected
    # And it is far above the buggy figure that ignored the pre-as_of growth.
    assert got > economic.pv_annuity(500000, rate, 240, growth)


def test_stream_and_scalar_agree_when_as_of_not_first_of_month():
    # The horizon must be exactly `work_years` payments long regardless of the
    # day-of-month of as_of, so scalar and an equivalent single-segment stream
    # match. This exercises the compute path (via _component_pv), not pv_stream
    # directly, so the add_months_clamped horizon is under test.
    as_of = date(2026, 7, 9)
    rate = Decimal("0.03")
    scalar = EconomicInputs(
        as_of=as_of, discount_rate=rate, work_years=25,
        components={"income": Component("income", "scalar", amount=900000,
                                        growth=Decimal("0.01"))})
    stream = EconomicInputs(
        as_of=as_of, discount_rate=rate, work_years=25,
        components={"income": Component(
            "income", "stream",
            segments=[Segment(as_of, 900000, Decimal("0.01"))])})

    class _EmptyLed:
        def position(self, as_of=None):
            return {"assets": 0, "liabilities": 0, "cash": 0, "net_worth": 0}

    led = _EmptyLed()
    a = economic.economic_balance_sheet(led, scalar)["human_capital"]
    b = economic.economic_balance_sheet(led, stream)["human_capital"]
    assert a == b


def test_pv_flows_excludes_past_dated_flows():
    as_of = date(2026, 1, 1)
    # A flow before as_of is already realized and must not inflate the PV.
    assert economic.pv_flows([(date(2020, 1, 1), 100000)], as_of,
                             Decimal("0.03")) == 0
    # A flow on as_of counts at full value; one in the future is discounted.
    assert economic.pv_flows([(as_of, 100000)], as_of, Decimal("0.03")) == 100000


def test_config_date_growth_header_is_a_stream_not_lump_sums(led):
    # A monthly schedule written with a `Date` header (plus Growth) must parse
    # as segments, not one-off flows.
    text = ("## Settings\n| discount_rate | 3% |\n| as_of | 2026-01-01 |\n\n"
            "## Pension / benefits\nMode: stream\n"
            "| Date | Amount (monthly) | Growth |\n|---|---|---|\n"
            "| 2027-01-01 | 1,000 | 0% |\n| 2030-01-01 | 2,000 | 0% |\n")
    comp = economic.parse_config(text, led).components["pension"]
    assert len(comp.segments) == 2
    assert comp.flows == []
    assert comp.segments[0].amount == 100000


def test_config_auto_rejected_for_non_runrate_kind(led):
    text = ("## Settings\n| discount_rate | 3% |\n\n"
            "## Pension / benefits\nMode: auto\n")
    with pytest.raises(BeansError, match="auto"):
        economic.parse_config(text, led)


# -- a rate, an end date and a schedule of one's own --------------------------

COUPLE = """## Settings
| as_of | 2026-11-30 |
| discount_rate | 2.5% |
| work_years | 20 |
| live_years | 52 |
## Human capital
Mode: stream
| Person | From (date) | Amount | Growth |
|---|---|---|---|
| Alex | 2026-12-01 | 7500 | 1% |
| Alex | 2046-12-01 | 0 | 0% |
| Sam | 2026-12-01 | 5000 | 1% |
| Sam | 2046-12-01 | 0 | 0% |
## Future consumption
Mode: scalar
| Amount | Growth |
|---|---|
| 8000 | 0% |
"""
ONE_SCHEDULE = COUPLE.replace(
    "| Sam | 2026-12-01 | 5000 | 1% |\n| Sam | 2046-12-01 | 0 | 0% |\n",
    "").replace("7500", "12500")


def _value(led, text):
    return economic.economic_balance_sheet(led,
                                           economic.parse_config(text, led))


def test_a_line_holds_a_schedule_for_each_person(led):
    both, one = _value(led, COUPLE), _value(led, ONE_SCHEDULE)
    parts = both["by_person"]["income"]
    assert list(parts) == ["Alex", "Sam"]
    assert sum(parts.values()) == both["human_capital"]
    # Two schedules, each rounded once, against the same pay in one.
    assert abs(both["human_capital"] - one["human_capital"]) <= 1
    text = economic.render_economic_balance_sheet(both, 2, "$")
    assert "    of which Sam" in text


def test_an_unnamed_schedule_reads_as_before(led):
    text = ONE_SCHEDULE.replace("| Person ", "").replace("| Alex ", "") \
        .replace("|---|---|---|---|", "|---|---|---|")
    assert "Person" not in text
    data = _value(led, text)
    assert data["human_capital"] == _value(led, ONE_SCHEDULE)["human_capital"]
    assert data["by_person"] == {}


def test_dates_ascend_for_each_person_and_every_row_is_named(led):
    with pytest.raises(BeansError, match="ascending for Sam"):
        economic.parse_config(COUPLE.replace(
            "| Sam | 2046-12-01", "| Sam | 2026-11-01"), led)
    with pytest.raises(BeansError, match="needs a name"):
        economic.parse_config(COUPLE.replace("| Sam | 2046", "|  | 2046"),
                              led)


def test_a_premium_changes_one_line_and_every_rate_is_printed(led):
    base = _value(led, COUPLE)
    text = COUPLE.replace("Mode: stream\n",
                          "Mode: stream\nDiscount premium: 2.5%\n", 1)
    data = _value(led, text)
    assert data["human_capital"] < base["human_capital"]
    assert data["future_consumption"] == base["future_consumption"]
    assert data["line_rates_pct"] == {"income": 5.0, "consumption": 2.5}
    assert "Discount 2.5% (income 5.0%)" in \
        economic.render_economic_npv(data, 2, "$")
    # The same as valuing that line alone at the higher rate.
    assert data["human_capital"] == _value(led, COUPLE.replace(
        "| discount_rate | 2.5% |", "| discount_rate | 5% |"))["human_capital"]
    # Without one, one rate is printed.
    assert "(" not in economic._basis_line(base)
    with pytest.raises(BeansError, match="negative"):
        _value(led, text.replace("premium: 2.5%", "premium: -3%"))
    # A premium that cannot be read is an error, and never no premium.
    for typo in ("2.5 percent", "", "two"):
        with pytest.raises(BeansError, match="invalid percentage"):
            _value(led, text.replace("premium: 2.5%", f"premium: {typo}"))


def test_a_quarter_point_rate_is_printed_in_full(led):
    data = _value(led, COUPLE.replace("2.5%", "2.25%"))
    assert "Discount 2.25% |" in economic._basis_line(data)


DATED = COUPLE.replace("| work_years | 20 |", "| work_until | 2046-11-30 |") \
    .replace("| live_years | 52 |", "| live_until | 2078-11-30 |")


FROM_THE_FIRST = """# Plan
## Settings
| Field | Value |
|---|---|
| as_of | 2026-11-30 |
| discount_rate | 0% |
| live_until | {end} |
## Future consumption
Mode: stream
| From (date) | Amount (monthly) | Growth |
|---|---|---|
| {start} | 100 | 0% |
"""


@pytest.mark.parametrize("start,end,months", [
    ("2026-12-01", "2027-11-30", 12),  # the 1st to a plan's end on the 30th
    ("2026-11-30", "2027-11-30", 12),  # and the same from the as-of date
    ("2026-11-01", "2027-11-30", 12),  # begun already
    ("2027-06-01", "2027-11-30", 6), ("2027-06-15", "2027-11-30", 5),
    ("2027-06-01", "2027-11-29", 5),   # the horizon itself has 11
    ("2027-12-01", "2027-11-30", 0)])
def test_a_schedule_has_its_last_month(led, start, end, months):
    data = _value(led, FROM_THE_FIRST.format(start=start, end=end))
    assert data["future_consumption"] == months * 100_00


def test_an_end_date_is_the_same_horizon_and_stays_put(led):
    years, dated = _value(led, COUPLE), _value(led, DATED)
    for key in ("human_capital", "future_consumption", "live_months",
                "live_until"):
        assert years[key] == dated[key]
    later = [economic.parse_config(text, led) for text in (COUPLE, DATED)]
    for inputs in later:
        inputs.as_of = date(2027, 11, 30)
    counted, fixed = (economic.economic_balance_sheet(led, i) for i in later)
    assert counted["live_months"] == 52 * 12
    assert fixed["live_months"] == 51 * 12
    assert fixed["live_until"] == date(2078, 11, 30)
    assert fixed["future_consumption"] == economic.pv_annuity(
        800000, Decimal("0.025"), 51 * 12)


@pytest.mark.parametrize("as_of,months", [
    (date(2026, 11, 30), 624), (date(2026, 12, 31), 623),
    (date(2027, 2, 28), 621), (date(2027, 1, 31), 622)])
def test_a_horizon_counts_month_ends_of_any_length(led, as_of, months):
    inputs = economic.parse_config(DATED, led)
    inputs.as_of = as_of
    data = economic.economic_balance_sheet(led, inputs)
    assert data["live_months"] == months
    # A schedule and an annuity over the same horizon agree.
    inputs.components["consumption"] = Component(
        "consumption", "stream", segments=[Segment(as_of, 800000)])
    assert economic.economic_balance_sheet(led, inputs)[
        "future_consumption"] == data["future_consumption"]


def test_an_end_date_conflicts_with_a_number_of_years_and_the_past(led):
    with pytest.raises(BeansError, match="both live_years and live_until"):
        economic.parse_config(DATED.replace(
            "| live_until", "| live_years | 52 |\n| live_until"), led)
    with pytest.raises(BeansError, match="not after the as-of date"):
        _value(led, DATED.replace("2078-11-30", "2026-11-30"))
    # Work may be over: that is a fact, not a mistake.
    text = DATED.replace("| Alex | 2046-12-01 | 0 | 0% |\n", "").replace(
        "| Sam | 2046-12-01 | 0 | 0% |\n", "")
    assert _value(led, text.replace("2046-11-30", "2025-01-01"))[
        "human_capital"] == 0
