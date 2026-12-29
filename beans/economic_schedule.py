"""The amounts behind the economic balance sheet, by year or by month.

`economic.py` gives each line one present value. This module lists the payments
that value stands for, so that a financial plan can see when money comes in and
goes out, apart by how much each goal matters. It adds no assumption of its
own: every row discounts to the statement's figure for it, and the report
refuses to print if one does not.

What it leaves out is what the ledger already holds as an asset. A plan adds
its own investments to the schedule, so they must not be in it as well.

A month here is a whole month counted from the as-of date, as the statement
counts them, and a year is twelve of those. A one-off is put in the year its
date falls in.

Debts are on the statement at the balance owed. A loan with terms attached
(`beans loan add`) is listed as the payments that clear that balance, which
discount to it at the loan's own rate. Its payments are fixed in dollars, so in
a plan in today's dollars they shrink by `expected_inflation`. A debt without
terms has no dates, so it is listed apart and is in no year.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from beans import economic, loans
from beans.economic import EconomicInputs
from beans.ledger import Ledger
from beans.loans import _round_minor, periodic_rate
from beans.models import AccountType
from beans.render import Table, bold, money
from beans.utils import BeansError, add_months_clamped

GRAINS = {"year": 12, "month": 1}

# Each line's column, in the order printed, and whether it is money in.
_GROUPS = {"income": ("pay", True), "pension": ("benefits", True),
           "inheritance": ("inheritance", True),
           "consumption": ("spending", False),
           "bequest": ("obligations", False), "other": ("obligations", False),
           "debt": ("debts", False)}
_PRIORITIZED = ("spending", "obligations")


@dataclass
class _Payment:
    month: int            # the month it falls in, counted from 1
    discounted: int       # the months the statement discounts it for
    amount: Decimal       # minor units, unrounded


@dataclass
class _Row:
    """One schedule: a person's, a priority's, a one-off or a loan."""

    line: str
    rate: Decimal         # annual; discounts these amounts to `value`
    value: int            # the statement's figure for the row
    payments: list[_Payment] = field(default_factory=list)
    name: str = ""
    priority: str = ""
    when: date | None = None  # a one-off's date

    def discounted(self) -> list[tuple[int, Decimal]]:
        """(month, present value) of each payment, unrounded."""
        r = periodic_rate(self.rate)
        return [(p.month, p.amount * economic.discount_factor(r, p.discounted))
                for p in self.payments]


def _month_of(as_of: date, when: date) -> int:
    """The month `when` falls in: 1 runs up to the first monthly date."""
    months = max(economic._months_between(as_of, when), 0)
    if add_months_clamped(as_of, months) < when:
        months += 1
    return max(months, 1)


def _annuity(start: int, base: Decimal, growth: Decimal,
             n: int) -> list[_Payment]:
    out, amount = [], base
    for month in range(start + 1, start + n + 1):
        out.append(_Payment(month, month, amount))
        amount *= 1 + growth
    return out


def _line_rows(inputs: EconomicInputs, comp: economic.Component,
               run_rates: dict[str, int], counted: tuple[str, ...]
               ) -> list[_Row]:
    """The payments behind one line of the statement."""
    if comp.mode == "none":
        return []
    months, horizon_end = economic._line_horizon(inputs, comp)
    rate = economic._line_rate(inputs, comp)
    rows = []

    def add(name: str, priority: str, value: int, payments: list[_Payment],
            when: date | None = None) -> None:
        payments = [p for p in payments if p.amount]
        if payments and priority in counted:
            rows.append(_Row(comp.kind, rate, value, payments, name, priority,
                             when))

    if comp.mode in ("auto", "scalar"):
        monthly = (run_rates[comp.kind] if comp.mode == "auto"
                   else comp.amount or 0)
        growth = economic.line_growth(inputs, comp)
        add("", comp.priority,
            economic.pv_annuity(monthly, rate, months, growth),
            _annuity(0, Decimal(monthly), periodic_rate(growth), months))
    else:
        for (name, priority), segments in economic.schedules(comp).items():
            payments: list[_Payment] = []
            for segment in economic.segment_payments(segments, inputs.as_of,
                                                     horizon_end):
                payments += _annuity(*segment)
            add(name, priority, economic.pv_stream(
                segments, inputs.as_of, rate, horizon_end), payments)
    if comp.mode in ("scalar", "stream"):
        for priority, flows in economic.flows_by_priority(comp).items():
            # The statement rounds the one-offs of a priority together, so
            # each takes the step it adds to that rounded sum.
            seen: list[tuple[date, int]] = []
            before = 0
            for when, amount in sorted(flows, key=lambda flow: flow[0]):
                if when < inputs.as_of:
                    continue
                seen.append((when, amount))
                after = economic.pv_flows(seen, inputs.as_of, rate)
                add("", priority, after - before, [_Payment(
                    _month_of(inputs.as_of, when),
                    economic._months_between(inputs.as_of, when),
                    Decimal(amount))], when)
                before = after
    return rows


def _loan_payments(loan, balance: int, as_of: date) -> list[_Payment]:
    """The payments that clear `balance` on the loan's remaining dates, in the
    dollars of each date. As in `loans.schedule`, the last one takes whatever
    is left. Interest is not rounded, so they discount to the balance."""
    dates = [when for when in (add_months_clamped(loan.start_date, i)
                               for i in range(loan.term_months))
             if when > as_of]
    if not dates:
        return []
    r = periodic_rate(loan.annual_rate)
    first = _month_of(as_of, dates[0])
    owed, out = Decimal(balance) * (1 + r) ** (first - 1), []
    for index in range(len(dates)):
        owed *= 1 + r
        paid = (owed if index == len(dates) - 1
                else min(Decimal(loan.payment), owed))
        out.append(_Payment(first + index, first + index, paid))
        owed -= paid
        if owed <= 0:
            break
    return out


def _debts(led: Ledger, inputs: EconomicInputs
           ) -> tuple[list[_Row], list[dict]]:
    """Each loan's payments, and the debts that have no dates."""
    raw = led.balances(as_of=inputs.as_of)
    terms = {loan.account_id: loan for loan in led.loans()}
    rows, undated = [], []
    for account in led.accounts(type_=AccountType.LIABILITY,
                                include_closed=True):
        balance = raw.get(account.id, 0) * account.type.natural_sign
        if not balance:
            continue
        loan = terms.get(account.id)
        payments = (_loan_payments(loan, balance, inputs.as_of)
                    if loan is not None and balance > 0 else [])
        if not payments:
            undated.append({
                "account": account.name, "balance": balance,
                "why": ("no loan terms" if loan is None else
                        "overpaid" if balance < 0 else
                        "past the loan's last payment date")})
            continue
        rate = loan.annual_rate
        if inputs.basis == "real":
            if inputs.expected_inflation is None:
                raise BeansError(
                    f"{account.name} has payments fixed in dollars, and this "
                    "plan is in today's dollars: say how fast prices are "
                    "expected to rise, with --expected-inflation or the "
                    "document's expected_inflation setting")
            i = periodic_rate(inputs.expected_inflation)
            for payment in payments:
                payment.amount /= (1 + i) ** payment.month
            # The rate that discounts the converted payments to the balance.
            rate = 12 * ((1 + periodic_rate(rate)) / (1 + i) - 1)
        rows.append(_Row("debt", rate, balance, payments, account.name))
    return rows, undated


def _spread(row: _Row, size: int, count: int) -> tuple[list[int], list[int]]:
    """A row's amounts and present values by period, in minor units. The
    present values add up to the row's exactly, so each is the step in the
    rounded running total and not rounded alone."""
    amounts, values = [Decimal(0)] * count, [Decimal(0)] * count
    for payment, (month, value) in zip(row.payments, row.discounted()):
        amounts[(month - 1) // size] += payment.amount
        values[(month - 1) // size] += value
    if abs(sum(values) - row.value) > 1:
        raise BeansError(
            f"the schedule for {row.line} {row.name} discounts to "
            f"{_round_minor(sum(values))} and the statement says "
            f"{row.value} (minor units): this is a bug in beans")
    steps, running, before = [], Decimal(0), 0
    last = max((i for i, value in enumerate(values) if value), default=0)
    for index, value in enumerate(values):
        running += value
        after = row.value if index >= last else _round_minor(running)
        steps.append(after - before)
        before = after
    return [_round_minor(amount) for amount in amounts], steps


def _rate_text(rate: Decimal) -> str:
    """An annual rate as percent in decimal text: '2.5', never a float."""
    text = f"{(rate * 100).quantize(Decimal(1).scaleb(-12)):f}"
    text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _totals(rows: list[tuple[_Row, list[int]]], index: int) -> dict:
    """One period's amounts by column. Spending and obligations are apart by
    priority."""
    out: dict = {}
    for group, _ in _GROUPS.values():
        out[group] = (dict.fromkeys((*economic.PRIORITIES, economic.UNMARKED),
                                    0) if group in _PRIORITIZED else 0)
    net = 0
    for row, cells in rows:
        group, is_in = _GROUPS[row.line]
        net += cells[index] if is_in else -cells[index]
        if group in _PRIORITIZED:
            out[group][row.priority or economic.UNMARKED] += cells[index]
        else:
            out[group] += cells[index]
    return {**out, "net": net}


def economic_schedule(led: Ledger, inputs: EconomicInputs,
                      use_budget: bool = False, use_recurring: bool = False,
                      up_to: str | None = None, by: str = "year") -> dict:
    # The statement checks the inputs, and has the estimates `auto` rests on.
    statement = economic.economic_balance_sheet(
        led, inputs, use_budget=use_budget, use_recurring=use_recurring,
        up_to=up_to)
    run_rates = economic._totals(statement["run_rate_accounts"])
    counted = economic.priorities_counted(up_to)
    rows = [row for kind in _GROUPS if kind in inputs.components
            for row in _line_rows(inputs, inputs.components[kind], run_rates,
                                  counted)]
    debts, undated = _debts(led, inputs)
    rows += debts

    size = GRAINS[by]
    months = max([_month_of(inputs.as_of, statement["live_until"]),
                  *(row.payments[-1].month for row in rows)])
    count = -(-months // size)
    spread = [(row, *_spread(row, size, count)) for row in rows]
    amounts = [(row, cells) for row, cells, _ in spread]
    values = [(row, cells) for row, _, cells in spread]
    ends = [add_months_clamped(inputs.as_of, size * n)
            for n in range(count + 1)]

    return {
        "report": "economic_schedule",
        "as_of": inputs.as_of,
        "by": by,
        "basis": inputs.basis,
        "expected_inflation_pct": (
            None if inputs.expected_inflation is None
            else _rate_text(inputs.expected_inflation)),
        "discount_rate_pct": _rate_text(inputs.discount_rate),
        "up_to": up_to,
        "work_until": statement["work_until"],
        "live_until": statement["live_until"],
        # Every period, in order. `after` is the last day of the one before.
        "periods": [{"number": n + 1, "after": ends[n], "to": ends[n + 1],
                     **_totals(amounts, n)} for n in range(count)],
        "present_value": _totals([(row, [row.value]) for row in rows], 0),
        # One schedule each. `amounts` and `present_values` run beside
        # `periods`, and `discount_rate_pct` is the row's own rate.
        "rows": [{
            "line": row.line,
            "column": _GROUPS[row.line][0],
            "name": row.name or None,
            "priority": row.priority or None,
            "date": row.when,
            # A one-off's whole months from the as-of date, which it is
            # discounted for. A monthly payment's is the month it is in.
            "months": row.payments[0].discounted if row.when else None,
            "discount_rate_pct": _rate_text(row.rate),
            "present_value": row.value,
            "amounts": cells,
            "present_values": pvs,
        } for (row, cells), (_, pvs) in zip(amounts, values)],
        # On the statement at this balance, and in no period.
        "debts_without_dates": undated,
        "financial_liabilities": statement["financial_liabilities"],
    }


_HEADINGS = {"pay": "Pay", "benefits": "Benefits",
             "inheritance": "Inheritance", "spending": "Spending",
             "obligations": "Obligations", "debts": "Debts", "net": "Net"}


def render_economic_schedule(data: dict, decimals: int, symbol: str) -> str:
    basis = {"real": "today's dollars", "nominal": "the dollars of each year",
             None: "not stated (say with --basis or the document's basis "
                   "setting)"}[data["basis"]]
    lines = [bold(f"ECONOMIC SCHEDULE BY {data['by'].upper()}"),
             f"As of: {data['as_of'].isoformat()}",
             f"Amounts in: {basis} | Discount {data['discount_rate_pct']}%",
             *economic.level_note(data), ""]

    # A column for each kind of money the plan has, by priority where it has
    # priorities. A key is (column, priority), with '' for no priority.
    used = {(row["column"], (row["priority"] or economic.UNMARKED)
             if row["column"] in _PRIORITIZED else "")
            for row in data["rows"]}
    order = (*economic.PRIORITIES, economic.UNMARKED, "")
    columns = [(group, priority) for group in _HEADINGS for priority in order
               if (group, priority) in used] + [("net", "")]

    def heading(group: str, priority: str) -> str:
        alone = priority in ("", economic.UNMARKED)
        return _HEADINGS[group] + ("" if alone else f": {priority}")

    def cells(totals: dict) -> list[str]:
        return [money(totals[group][priority] if priority else totals[group],
                      decimals) for group, priority in columns]

    table = Table(headers=[f"{data['by'].capitalize()} to",
                           *(heading(*column) for column in columns)],
                  align="l" + "r" * len(columns))
    for period in data["periods"]:
        table.add(period["to"].isoformat(), *cells(period))
    table.rule()
    table.add("Present value", *cells(data["present_value"]))
    lines.append(table.render())

    notes = []
    if any(row["line"] == "debt" for row in data["rows"]):
        notes.append(
            "Debts are the payments that clear what is owed now, discounted "
            "at each loan's own rate"
            + (f", in today's dollars at {data['expected_inflation_pct']}% "
               "inflation." if data["basis"] == "real" else "."))
    for debt in data["debts_without_dates"]:
        notes.append(f"Not in any {data['by']}: {debt['account']}, "
                     f"{money(debt['balance'], decimals, symbol)} "
                     f"({debt['why']}).")
    notes.append("What you own today is not in this schedule.")
    return "\n".join([*lines, "", *notes])
