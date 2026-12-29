"""The `beans` command-line interface."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from beans import __version__
from beans import (
    analysis,
    archive,
    budget,
    charts,
    classify,
    completions,
    economic,
    economic_schedule,
    export,
    forecast,
    fx,
    goals,
    invest,
    loans,
    matching,
    reconcile,
    recurring,
    reports,
    restore,
    status,
)
from beans.importer import import_csv, import_report, render_import
from beans.ledger import Ledger, ledger_path
from beans.models import RECURRENCE_FREQUENCIES, AccountType, Posting
from beans.render import Table, bold, money, red
from beans.utils import (
    BeansError,
    currency_decimals,
    currency_symbol,
    format_amount,
    month_bounds,
    parse_amount,
    parse_date,
    parse_fx_rate,
    parse_percent,
    parse_period,
    signed_foreign,
)

PROG = "beans"


# -- helpers -----------------------------------------------------------------


def _open(args, create: bool = False) -> Ledger:
    """Open (or reuse) the ledger for this invocation; main() closes it."""
    led = getattr(args, "_ledger", None)
    if led is None:
        led = Ledger(ledger_path(args.file), create=create)
        args._ledger = led
    return led


def _symbol(led: Ledger) -> str:
    return currency_symbol(led.currency)


def _fmt(led: Ledger, minor: int) -> str:
    return format_amount(minor, led.decimals, _symbol(led))


def _period(args, default: str = "ytd"):
    return parse_period(
        getattr(args, "period", None),
        getattr(args, "from_date", None),
        getattr(args, "to_date", None),
        default=default,
    )


def _print_json(led: Ledger, data) -> None:
    """Serialize a plain data structure through the shared jsonify pipeline:
    integer minor-unit amounts become major-unit decimal strings, foreign
    amounts wrapped in reports.Money render at their own precision."""
    print(json.dumps(reports.jsonify(data, led.decimals), indent=2))


def _emit(args, led: Ledger, data: dict, renderer) -> None:
    if getattr(args, "json", False):
        _print_json(led, data)
    else:
        print(renderer(data, led.decimals, _symbol(led)))


def _write_chart(args, spec_for) -> None:
    """Write the chart --chart asked for. `spec_for(kind)` builds the spec;
    the report itself has already been printed, unchanged."""
    path = getattr(args, "chart", None)
    if not path:
        return
    kind = getattr(args, "chart_kind", None)
    spec = spec_for(kind) if kind else spec_for(None)
    charts.write(path, spec)
    print(f"Chart written to {path}", file=sys.stderr)


def _print_transaction(led: Ledger, txn) -> None:
    flag = " (VOID)" if txn.void else ""
    header = f"#{txn.id}  {txn.date.isoformat()}  {txn.description}{flag}"
    if txn.payee:
        header += f"  [{txn.payee}]"
    if txn.tags:
        header += "  #" + " #".join(txn.tags)
    print(bold(header))
    table = Table(align="lr")
    for p in txn.postings:
        table.add(p.account_name, money(p.amount, led.decimals))
    print(table.render(indent="    "))


def _txn_to_dict(led: Ledger, txn) -> dict:
    return {
        "id": txn.id,
        "date": txn.date.isoformat(),
        "description": txn.description,
        "payee": txn.payee,
        "tags": txn.tags,
        "void": txn.void,
        "postings": [
            {"account": p.account_name,
             "amount": reports.to_major(p.amount, led.decimals)}
            for p in txn.postings
        ],
    }


# -- commands ----------------------------------------------------------------


def cmd_init(args) -> int:
    path = ledger_path(args.file)
    led = _open(args, create=True)
    led.initialize(currency=args.currency, with_chart=not args.bare)
    # A new ledger books mark-to-market in equity, not income. Set here,
    # not in initialize(), so restoring an older export keeps its behavior.
    led.set_meta(invest.UNREALIZED_CONFIG_KEY, invest.UNREALIZED_ACCOUNT_NEW)
    print(f"Initialized ledger at {path} (currency: {led.currency})")
    if not args.bare:
        count = len(led.accounts())
        print(f"Created a starter chart of {count} accounts — "
              "see `beans account list`.")
        print("Record opening balances against Equity:Opening Balances, "
              "e.g.:")
        print("  beans tx add --desc 'Opening balance' "
              "--post Assets:Checking 2500 --post 'Equity:Opening Balances'")
    return 0


def cmd_account_add(args) -> int:
    led = _open(args)
    type_ = AccountType(args.type)
    account = led.add_account(
        args.name, type_, is_cash=args.cash,
        cf_category=args.cashflow, description=args.desc,
        currency=args.currency, liquidity=args.liquidity,
    )
    notes = []
    if account.is_cash:
        notes.append("cash")
    if account.currency:
        notes.append(f"denominated in {account.currency}")
    if type_ in (AccountType.ASSET, AccountType.LIABILITY):
        notes.append(account.liquidity)
    notes.append(f"cash-flow: {account.cashflow}")
    print(f"Added {account.type.value} account "
          f"{account.name} ({', '.join(notes)})")
    return 0


def cmd_account_list(args) -> int:
    led = _open(args)
    type_ = AccountType(args.type) if args.type else None
    accounts = led.accounts(type_=type_, include_closed=args.all)
    if args.names:
        for a in accounts:
            print(a.name)
        return 0
    raw = led.balances()
    foreign = led.foreign_balances()
    if args.json:
        _print_json(led, [
            {
                "name": a.name, "type": a.type.value, "is_cash": a.is_cash,
                "cashflow": a.cashflow, "closed": a.closed,
                "liquidity": a.liquidity,
                "balance": raw.get(a.id, 0) * a.type.natural_sign,
                "currency": a.currency,
                "foreign_balance": (
                    reports.Money(foreign.get(a.id, 0) * a.type.natural_sign,
                                  currency_decimals(a.currency))
                    if a.currency else None),
                "description": a.description,
            }
            for a in accounts
        ])
        return 0
    has_foreign = any(a.currency for a in accounts)
    headers = ["Account", "Type", "Flags", "Balance"]
    if has_foreign:
        headers.append("Foreign")
    table = Table(headers=headers, align="lllrr")
    for a in accounts:
        noncurrent = (a.liquidity == "noncurrent"
                      and a.type in (AccountType.ASSET, AccountType.LIABILITY))
        flags = ",".join(
            f for f in ("cash" if a.is_cash else "",
                        "noncurrent" if noncurrent else "",
                        "closed" if a.closed else "",
                        a.cf_category or "") if f
        )
        cells = [a.name, a.type.value, flags,
                 money(raw.get(a.id, 0) * a.type.natural_sign, led.decimals)]
        if has_foreign:
            cells.append(
                format_amount(foreign.get(a.id, 0) * a.type.natural_sign,
                              currency_decimals(a.currency),
                              currency_symbol(a.currency))
                if a.currency else "")
        table.add(*cells)
    print(table.render())
    return 0


def cmd_account_close(args) -> int:
    led = _open(args)
    account = led.find_account(args.name)
    led.close_account(account)
    print(f"Closed account {account.name}")
    return 0


def cmd_account_modify(args) -> int:
    led = _open(args)
    account = led.find_account(args.name)
    fields = {}
    if args.rename:
        fields["name"] = args.rename
    if args.cash is not None:
        if args.cash and account.type is not AccountType.ASSET:
            raise BeansError("only asset accounts can be marked as cash")
        fields["is_cash"] = args.cash
    if args.cashflow:
        fields["cf_category"] = args.cashflow
    if args.liquidity is not None:
        if (args.liquidity == "noncurrent"
                and account.type not in (AccountType.ASSET,
                                         AccountType.LIABILITY)):
            raise BeansError(
                "only asset and liability accounts can be marked non-current"
            )
        fields["liquidity"] = args.liquidity
    if args.desc is not None:
        fields["description"] = args.desc
    if not fields:
        raise BeansError("nothing to modify (see `beans account modify -h`)")
    led.update_account(account, **fields)
    print(f"Updated account {fields.get('name', account.name)}")
    return 0


def _parse_postings(led: Ledger, specs: list[list[str]]) -> list[Posting]:
    """Turn --post [ACCOUNT, AMOUNT?, FOREIGN?] specs into balanced
    postings; one spec may omit its amount to become the balancing leg.
    The third element gives the foreign amount for postings on
    foreign-denominated accounts (otherwise derived from the rate)."""
    postings: list[Posting] = []
    balancing: Posting | None = None
    total = 0
    for spec in specs:
        if len(spec) > 3:
            raise BeansError(
                f"--post takes an account, an optional amount, and an "
                f"optional foreign amount, got: {' '.join(spec)} "
                "(quote account names with spaces)"
            )
        account = led.find_account(spec[0])
        if len(spec) == 1:
            if balancing is not None:
                raise BeansError(
                    "only one posting may omit its amount (the balancing leg)"
                )
            balancing = Posting(account_id=account.id, amount=0,
                                account_name=account.name)
            postings.append(balancing)
            continue
        amount = parse_amount(spec[1], led.decimals)
        foreign = None
        if len(spec) == 3:
            if not account.currency:
                raise BeansError(
                    f"{account.name} is a base-currency account — a "
                    "foreign amount does not apply"
                )
            foreign = signed_foreign(spec[2], amount, account.currency)
        total += amount
        postings.append(Posting(account_id=account.id, amount=amount,
                                account_name=account.name,
                                foreign_amount=foreign))
    if balancing is not None:
        balancing.amount = -total
    return postings


def cmd_tx_add(args) -> int:
    led = _open(args)
    when = parse_date(args.date, default=date.today())
    if args.like is not None:
        template = led.get_transaction(args.like)
        postings = [Posting(account_id=p.account_id, amount=p.amount,
                            account_name=p.account_name)
                    for p in template.postings]
        if args.post:
            raise BeansError("--like and --post are mutually exclusive")
        desc = args.desc or template.description
        payee = args.payee or template.payee
        tags = args.tag or template.tags
    else:
        if not args.post:
            raise BeansError("either --post or --like is required")
        if not args.desc:
            raise BeansError("--desc is required (unless using --like)")
        postings = _parse_postings(led, args.post)
        desc, payee, tags = args.desc, args.payee, args.tag
    txn = led.add_transaction(when, desc, postings, payee=payee, tags=tags)
    txn = led.get_transaction(txn.id)
    print(f"Recorded transaction #{txn.id}")
    _print_transaction(led, txn)
    return 0


def _simple_transaction(args, debit_q: str, credit_q: str,
                        desc: str) -> tuple:
    """Record a two-leg transaction; returns (debit account, date) for
    callers that follow up (e.g. budget feedback)."""
    led = _open(args)
    when = parse_date(args.date, default=date.today())
    amount = parse_amount(args.amount, led.decimals)
    if amount <= 0:
        raise BeansError("amount must be positive")
    debit = led.find_account(debit_q)
    credit = led.find_account(credit_q)
    postings = [Posting(account_id=debit.id, amount=amount),
                Posting(account_id=credit.id, amount=-amount)]
    foreign_text = getattr(args, "foreign", None)
    if foreign_text:
        targets = [(p, a) for p, a in zip(postings, (debit, credit))
                   if a.currency]
        if len(targets) != 1:
            raise BeansError(
                "--foreign needs exactly one leg on a foreign-currency "
                "account" if not targets else
                "--foreign is ambiguous: both accounts are "
                "foreign-denominated (use `beans tx add` with explicit "
                "foreign amounts)"
            )
        posting, account = targets[0]
        posting.foreign_amount = signed_foreign(
            foreign_text, posting.amount, account.currency)
    txn = led.add_transaction(
        when, desc, postings,
        payee=getattr(args, "payee", "") or "",
    )
    print(f"Recorded transaction #{txn.id}: {when.isoformat()}  {desc}  "
          f"{_fmt(led, amount)}")
    print(f"    {debit.name}  <-  {credit.name}")
    return debit, when


def _default_cash_account(args) -> str:
    led = _open(args)
    return led.get_meta("default_account", "Checking")


def _budget_feedback(led: Ledger, account, when: date) -> None:
    """After recording an expense, show where the month's budget stands."""
    monthly = budget.budget_accounts(led).get(account.id)
    if not monthly:
        return
    start, _end = month_bounds(when.year, when.month)
    actual = (led.flows(start, when).get(account.id, 0)
              * account.type.natural_sign)
    pct = 100 * actual / monthly
    text = (f"{account.leaf}: {pct:.0f}% of {when:%B} budget used "
            f"({_fmt(led, actual)} of {_fmt(led, monthly)}/month)")
    print(red(text) if pct > 100 else text)


def cmd_spend(args) -> int:
    source = args.source or _default_cash_account(args)
    desc = args.desc or f"Spending: {args.category}"
    debit, when = _simple_transaction(args, args.category, source, desc)
    _budget_feedback(_open(args), debit, when)
    return 0


def cmd_earn(args) -> int:
    target = args.target or _default_cash_account(args)
    desc = args.desc or f"Income: {args.source}"
    _simple_transaction(args, target, args.source, desc)
    return 0


def cmd_transfer(args) -> int:
    desc = args.desc or f"Transfer: {args.source} -> {args.target}"
    _simple_transaction(args, args.target, args.source, desc)
    return 0


def cmd_tx_list(args) -> int:
    led = _open(args)
    start, end, _label = _period(args, default="all")
    account = led.find_account(args.account) if args.account else None
    txns = led.transactions(start=start, end=end, account=account,
                            limit=args.limit, include_void=args.all)
    if args.json:
        print(json.dumps([_txn_to_dict(led, t) for t in txns], indent=2))
        return 0
    if not txns:
        print("(no transactions)")
        return 0
    for txn in txns:
        _print_transaction(led, txn)
    return 0


def cmd_tx_show(args) -> int:
    led = _open(args)
    txn = led.get_transaction(args.id)
    if args.json:
        print(json.dumps(_txn_to_dict(led, txn), indent=2))
    else:
        _print_transaction(led, txn)
    return 0


def cmd_tx_void(args) -> int:
    led = _open(args)
    txn = led.void_transaction(args.id)
    print(f"Voided transaction #{txn.id} ({txn.date.isoformat()} "
          f"{txn.description})")
    return 0


def cmd_register(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    start, end, _label = _period(args, default="all")
    data = reports.register(led, account, start, end)
    _emit(args, led, data, reports.render_register)
    return 0


def cmd_balances(args) -> int:
    led = _open(args)
    as_of = parse_date(args.date, default=date.today())
    data = reports.balances_report(led, as_of)
    _emit(args, led, data, reports.render_balances)
    return 0


def cmd_report_income(args) -> int:
    led = _open(args)
    start, end, label = _period(args)
    data = reports.income_statement(led, start, end, label,
                                    compare=args.compare, level=args.level)
    _emit(args, led, data, reports.render_income_statement)
    _write_chart(args, lambda _kind: charts.income_chart(data, led.decimals))
    return 0


def cmd_report_balance(args) -> int:
    led = _open(args)
    as_of = parse_date(args.date, default=date.today())
    data = reports.balance_sheet(led, as_of, classified=not args.flat)
    _emit(args, led, data, reports.render_balance_sheet)
    return 0


def cmd_report_cashflow(args) -> int:
    led = _open(args)
    start, end, label = _period(args)
    data = reports.cash_flow_statement(led, start, end, label)
    _emit(args, led, data, reports.render_cash_flow_statement)
    _write_chart(args,
                 lambda _kind: charts.cashflow_chart(data, led.decimals))
    return 0


def cmd_report_trend(args) -> int:
    led = _open(args)
    data = reports.trend(led, count=args.periods, grain=args.grain,
                         end_key=args.end,
                         include_partial=args.include_partial)
    _emit(args, led, data, reports.render_trend)
    _write_chart(args, lambda kind: charts.trend_chart(
        data, led.decimals, kind or "income-expenses"))
    return 0


def cmd_chart_render(args) -> int:
    if args.spec == "-":
        text = sys.stdin.read()
    else:
        try:
            with open(args.spec, encoding="utf-8") as handle:
                text = handle.read()
        except OSError as exc:
            raise BeansError(f"cannot read {args.spec}: {exc.strerror}") \
                from None
    svg = charts.render_json(text)
    if args.output:
        with open(args.output, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(svg)
        print(f"Chart written to {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(svg)
    return 0


def cmd_report_trial(args) -> int:
    led = _open(args)
    as_of = parse_date(args.date, default=date.today())
    data = reports.trial_balance(led, as_of)
    _emit(args, led, data, reports.render_trial_balance)
    return 0


def cmd_recur_add(args) -> int:
    led = _open(args)
    start = parse_date(args.start, default=date.today())
    end = parse_date(args.end) if args.end else None
    postings = _parse_postings(led, args.post)
    rec = led.add_recurring(
        args.name, args.freq, start, postings, end=end,
        description=args.desc or "", payee=args.payee, tags=args.tag,
    )
    due = recurring.next_due(rec)
    print(f"Added recurring rule {rec.name!r} ({rec.frequency}, "
          f"first due {due.isoformat()})")
    print("Post due instances with `beans recur run`.")
    return 0


def cmd_recur_list(args) -> int:
    led = _open(args)
    data = recurring.list_rules(led, date.today())
    _emit(args, led, data, recurring.render_list)
    return 0


def cmd_recur_show(args) -> int:
    led = _open(args)
    rec = led.find_recurring(args.name)
    print(recurring.render_rule(rec, led.decimals))
    return 0


def cmd_recur_run(args) -> int:
    led = _open(args)
    as_of = parse_date(args.to_date, default=date.today())
    data = recurring.run_due(led, as_of, dry_run=args.dry_run)
    _emit(args, led, data, recurring.render_run)
    return 0


def cmd_recur_pause(args) -> int:
    led = _open(args)
    rec = led.find_recurring(args.name)
    led.set_recurring_active(rec, False)
    print(f"Paused recurring rule {rec.name!r}")
    return 0


def cmd_recur_resume(args) -> int:
    led = _open(args)
    rec = led.find_recurring(args.name)
    led.set_recurring_active(rec, True)
    print(f"Resumed recurring rule {rec.name!r}")
    return 0


def cmd_recur_remove(args) -> int:
    led = _open(args)
    rec = led.find_recurring(args.name)
    led.remove_recurring(rec)
    print(f"Removed recurring rule {rec.name!r} "
          f"(already-posted transactions are kept)")
    return 0


def cmd_networth(args) -> int:
    led = _open(args)
    if args.months < 1:
        raise BeansError("--months must be at least 1")
    data = reports.net_worth_trend(led, args.months)
    _emit(args, led, data, reports.render_net_worth_trend)
    _write_chart(args, lambda kind: charts.net_worth_chart(
        data, led.decimals, kind or "net-worth"))
    return 0


def cmd_budget_set(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    amount = parse_amount(args.amount, led.decimals)
    led.set_budget(account, amount, args.period)
    print(f"Budget set: {account.name} = {_fmt(led, amount)} {args.period}")
    return 0


def cmd_budget_list(args) -> int:
    led = _open(args)
    budgets = led.budgets()
    if args.json:
        _print_json(led, [
            {"account": a.name, "amount": amt, "period": period}
            for a, amt, period in budgets
        ])
        return 0
    if not budgets:
        print("No budgets set. Add one with: "
              "beans budget set <account> <amount> --period monthly")
        return 0
    table = Table(headers=["Account", "Amount", "Period"], align="lrl")
    for account, amount, period in budgets:
        table.add(account.name, money(amount, led.decimals), period)
    print(table.render())
    return 0


def cmd_budget_remove(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    led.remove_budget(account)
    print(f"Removed budget for {account.name}")
    return 0


def cmd_budget_report(args) -> int:
    led = _open(args)
    start, end, label = _period(args, default="this-month")
    if start is None:
        raise BeansError("budget reports need a bounded period (not 'all')")
    data = budget.budget_report(led, start, end, label)
    _emit(args, led, data, budget.render_budget_report)
    _write_chart(args, lambda _kind: charts.budget_chart(data, led.decimals))
    return 0


def cmd_forecast(args) -> int:
    led = _open(args)
    if args.months < 1:
        raise BeansError("--months must be at least 1")
    if args.lookback < 1:
        raise BeansError("--lookback must be at least 1")
    kwargs = dict(months=args.months, method=args.method,
                  lookback=args.lookback, use_budget=args.use_budget,
                  use_recurring=args.use_recurring)
    if args.report == "summary":
        data = forecast.forecast(led, level=args.level, **kwargs)
        renderer = forecast.render_forecast
    elif args.report == "all":
        data = forecast.forecast_statements(led, classified=not args.flat,
                                            level=args.level, **kwargs)
        renderer = forecast.render_forecast_statements
    else:
        data = forecast.forecast_statement(led, args.report,
                                           classified=not args.flat,
                                           level=args.level, **kwargs)
        renderer = forecast.render_forecast_statement
    _emit(args, led, data, renderer)
    return 0


def cmd_analyze(args) -> int:
    led = _open(args)
    start, end, label = _period(args)
    data = analysis.analyze(led, start, end, label)
    _emit(args, led, data, analysis.render_analysis)
    return 0


def _economic_inputs(args, led: Ledger) -> economic.EconomicInputs:
    """Resolve economic inputs from a config document and/or flags. Precedence:
    explicit flag > config-document field > default (or `auto` estimate)."""
    file_doc = getattr(args, "file_doc", None)
    if file_doc:
        try:
            text = Path(file_doc).read_text()
        except (OSError, UnicodeDecodeError) as exc:
            raise BeansError(f"cannot read config file {file_doc!r}: {exc}")
        inputs = economic.parse_config(text, led)
    else:
        rate_meta = led.get_meta("economic.discount_rate")
        inputs = economic.EconomicInputs(
            as_of=date.today(),
            discount_rate=(parse_percent(rate_meta) if rate_meta
                           else Decimal("0.03")),
            components={
                "income": economic.Component("income", "auto"),
                "consumption": economic.Component("consumption", "auto"),
            },
        )
    if args.as_of is not None:
        inputs.as_of = parse_date(args.as_of)
    if args.rate is not None:
        inputs.discount_rate = parse_percent(args.rate)
    for name in ("work", "live"):
        years = getattr(args, f"{name}_years")
        until = getattr(args, f"{name}_until")
        if years is not None and until is not None:
            raise BeansError(f"--{name}-years and --{name}-until say the same "
                             "thing two ways: give one")
        if years is not None:
            setattr(inputs, f"{name}_years", years)
            setattr(inputs, f"{name}_until", None)
        if until is not None:
            setattr(inputs, f"{name}_until", parse_date(until))
    if args.growth is not None:
        inputs.income_growth = parse_percent(args.growth, allow_negative=True)
    if args.inflation is not None:
        inputs.inflation = parse_percent(args.inflation, allow_negative=True)
    if args.lookback is not None:
        inputs.lookback = args.lookback
    for kind, amount in (("income", args.income),
                         ("consumption", args.expense)):
        if amount is None:
            continue
        line = inputs.components.get(kind, economic.Component(kind))
        # A new amount leaves the line's own rate as it was.
        inputs.components[kind] = economic.Component(
            kind, "scalar", amount=parse_amount(amount, led.decimals),
            premium=line.premium, priority=line.priority)
    if args.income_premium is not None:
        inputs.components.setdefault(
            "income", economic.Component("income")).premium = parse_percent(
                args.income_premium, allow_negative=True)
    economic.choose_accounts(led, inputs, args.include, args.exclude)
    for name, value in (("--work-years", inputs.work_years),
                        ("--live-years", inputs.live_years),
                        ("--lookback", inputs.lookback)):
        if value < 1:
            raise BeansError(f"{name} must be at least 1")
    return inputs


def cmd_economic_bs(args) -> int:
    led = _open(args)
    inputs = _economic_inputs(args, led)
    data = economic.economic_balance_sheet(
        led, inputs, use_budget=args.use_budget,
        use_recurring=args.use_recurring, up_to=args.up_to)
    _emit(args, led, data, economic.render_economic_balance_sheet)
    return 0


def cmd_economic_npv(args) -> int:
    led = _open(args)
    inputs = _economic_inputs(args, led)
    data = economic.economic_balance_sheet(
        led, inputs, use_budget=args.use_budget,
        use_recurring=args.use_recurring, up_to=args.up_to)
    _emit(args, led, data, economic.render_economic_npv)
    return 0


def cmd_economic_schedule(args) -> int:
    led = _open(args)
    inputs = _economic_inputs(args, led)
    if args.basis is not None:
        inputs.basis = economic.parse_basis(args.basis)
    if args.expected_inflation is not None:
        inputs.expected_inflation = parse_percent(args.expected_inflation,
                                                  allow_negative=True)
    data = economic_schedule.economic_schedule(
        led, inputs, use_budget=args.use_budget,
        use_recurring=args.use_recurring, up_to=args.up_to, by=args.by)
    _emit(args, led, data, economic_schedule.render_economic_schedule)
    return 0


def cmd_economic_create_template(args) -> int:
    led = _open(args)
    out = Path(args.output)
    if out.exists() and not args.force:
        raise BeansError(f"{out} already exists — pass --force to overwrite")
    out.write_text(economic.write_template(led))
    print(f"Wrote economic balance sheet template to {out}")
    print(f"Edit it, then run: beans economic bs --file {out}")
    return 0


def cmd_import(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    default_category = (led.find_account(args.category)
                        if args.category else None)
    result = import_csv(
        led, args.csvfile, account,
        default_category=default_category,
        date_col=args.date_col, desc_col=args.desc_col,
        amount_col=args.amount_col, category_col=args.category_col,
        dry_run=args.dry_run, dedupe=not args.no_dedupe,
        learn=args.learn,
    )
    data = import_report(account, args.csvfile, result,
                         dry_run=args.dry_run)
    _emit(args, led, data, render_import)
    return 0


def cmd_categorize(args) -> int:
    """Suggest a counter-account for every row of a bank export and say
    how sure it is. Read-only: the ledger is never touched, and the only
    thing written is the optional -o file."""
    led = _open(args)
    account = led.find_account(args.account)
    rows = matching.read_statement(
        args.csvfile, led.decimals, date_col=args.date_col,
        desc_col=args.desc_col, amount_col=args.amount_col,
        category_col=args.category_col, invert=args.invert,
    )
    since = parse_date(args.since) if args.since else None
    classifier = classify.Classifier(led, account, since=since)
    if args.output:
        classify.write_prepared_csv(led, classifier, rows, args.output,
                                    force=args.force)
    data = classify.categorize_report(led, account, classifier, rows,
                                      args.csvfile, out_path=args.output)
    _emit(args, led, data, classify.render_categorize)
    return 0


def cmd_config(args) -> int:
    led = _open(args)
    if args.action == "list":
        for key in ("currency", "decimals", "default_account",
                    invest.UNREALIZED_CONFIG_KEY, "created"):
            value = led.get_meta(key)
            if value is not None:
                print(f"{key} = {value}")
        return 0
    if args.action == "get":
        if not args.key:
            raise BeansError("usage: beans config get <key>")
        value = led.get_meta(args.key)
        if value is None:
            raise BeansError(f"no config key {args.key!r}")
        print(value)
        return 0
    # set
    if not args.key or args.value is None:
        raise BeansError("usage: beans config set <key> <value>")
    if args.key in ("currency", "decimals", "created"):
        raise BeansError(f"{args.key} is fixed at `beans init` time")
    if args.key == invest.UNREALIZED_CONFIG_KEY:
        args.value = invest.validate_unrealized_account(args.value)
    led.set_meta(args.key, args.value)
    print(f"{args.key} = {args.value}")
    return 0


def cmd_status(args) -> int:
    led = _open(args)
    data = status.status_report(led)
    _emit(args, led, data, status.render_status)
    return 0


def cmd_undo(args) -> int:
    led = _open(args)
    txn = led.last_transaction()
    led.void_transaction(txn.id)
    print(f"Voided transaction #{txn.id}:")
    txn.void = True
    _print_transaction(led, txn)
    return 0


def cmd_search(args) -> int:
    led = _open(args)
    txns = led.search_transactions(args.query, limit=args.limit)
    if args.json:
        print(json.dumps([_txn_to_dict(led, t) for t in txns], indent=2))
        return 0
    if not txns:
        print(f"(no transactions match {args.query!r})")
        return 0
    for txn in txns:
        _print_transaction(led, txn)
    return 0


def cmd_clear(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    through = parse_date(args.through) if args.through else None
    count = led.set_cleared(account, txn_ids=args.ids or None,
                            through=through, cleared=not args.undo)
    verb = "Uncleared" if args.undo else "Cleared"
    print(f"{verb} {count} posting(s) on {account.name}")
    return 0


def cmd_reconcile(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    balance = (parse_amount(args.balance, led.decimals)
               if args.balance else None)
    if args.statement:
        return _reconcile_statement(args, led, account, balance)
    for flag, value in (("--invert", args.invert),
                        ("--unmatched-out", args.unmatched_out),
                        ("--force", args.force)):
        if value:
            raise BeansError(f"{flag} only applies with --statement")
    if balance is None:
        raise BeansError(
            "reconcile needs --balance (the statement's ending balance), "
            "--statement (the statement export), or both"
        )
    as_of = parse_date(args.date, default=date.today())
    data = reconcile.reconcile_report(led, account, balance, as_of)
    _emit(args, led, data, reconcile.render_reconcile)
    return 0


def _reconcile_statement(args, led, account, balance) -> int:
    """Line-level reconciliation against a statement export. Read-only:
    the only thing it may write is the optional --unmatched-out CSV, and
    that is a draft for `beans import`, not a ledger change."""
    rows = matching.read_statement(
        args.statement, led.decimals, date_col=args.date_col,
        desc_col=args.desc_col, amount_col=args.amount_col,
        invert=args.invert,
    )
    result = matching.match_statement(led, account, rows, window=args.window)
    # Default the tie-out date to the statement's own last row, which is
    # what the ending balance belongs to.
    as_of = parse_date(args.date, default=result.end)
    if args.unmatched_out:
        matching.write_unmatched_csv(led, result, args.unmatched_out,
                                     force=args.force)
    data = reconcile.statement_report(
        led, account, result, args.statement, balance, as_of,
        unmatched_file=args.unmatched_out,
    )
    _emit(args, led, data, reconcile.render_statement_reconcile)
    return 0


def cmd_period_close(args) -> int:
    led = _open(args)
    through = parse_date(args.date)
    led.close_books(through)
    print(f"Books closed through {through.isoformat()} — transactions on "
          "or before this date can no longer be added or voided.")
    return 0


def cmd_period_status(args) -> int:
    led = _open(args)
    closed = led.closed_through
    if closed:
        print(f"Books closed through {closed.isoformat()}")
    else:
        print("The books are open (no period close set).")
    detail = led.detail_begins
    if detail:
        print(f"Line-item detail begins {detail.isoformat()} — earlier "
              "months are archived monthly summaries.")
    return 0


def cmd_period_reopen(args) -> int:
    led = _open(args)
    led.reopen_books()
    print("Books reopened — all periods are editable again.")
    return 0


def cmd_rule_add(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    led.add_import_rule(args.pattern, account)
    print(f"Import rule added: descriptions containing {args.pattern!r} "
          f"-> {account.name}")
    return 0


def cmd_rule_list(args) -> int:
    led = _open(args)
    rules = led.import_rules()
    if args.json:
        _print_json(led, [
            {"id": rid, "pattern": pattern, "account": account.name}
            for rid, pattern, account in rules
        ])
        return 0
    if not rules:
        print("No import rules. Add one with: "
              "beans rule add PATTERN ACCOUNT")
        return 0
    table = Table(headers=["Pattern", "Account"], align="ll")
    for _rid, pattern, account in rules:
        table.add(pattern, account.name)
    print(table.render())
    return 0


def cmd_rule_remove(args) -> int:
    led = _open(args)
    led.remove_import_rule(args.pattern)
    print(f"Removed import rule {args.pattern!r}")
    return 0


def cmd_goal_add(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    target = parse_amount(args.target, led.decimals) if args.target else 0
    if target == 0 and account.type is not AccountType.LIABILITY:
        raise BeansError(
            "savings goals need --target AMOUNT (omit it only for "
            "liability payoff goals)"
        )
    by = parse_date(args.by)
    led.add_goal(args.name, account, target, by)
    kind = "payoff" if account.type is AccountType.LIABILITY else "savings"
    print(f"Goal {args.name!r} added ({kind}, {account.name} "
          f"by {by.isoformat()})")
    return 0


def cmd_goal_list(args) -> int:
    led = _open(args)
    data = goals.goals_report(led)
    _emit(args, led, data, goals.render_goals)
    return 0


def cmd_goal_remove(args) -> int:
    led = _open(args)
    led.remove_goal(args.name)
    print(f"Removed goal {args.name!r}")
    return 0


def cmd_invest_buy(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    cash = led.find_account(args.source or _default_cash_account(args))
    when = parse_date(args.date, default=date.today())
    qty = invest.parse_quantity(args.quantity)
    price = parse_amount(args.price, led.decimals)
    result = invest.buy(led, args.symbol, qty, price, account, cash, when)
    print(f"Recorded transaction #{result['txn_id']}: bought "
          f"{args.quantity} {args.symbol.upper()} for "
          f"{_fmt(led, result['cost'])} ({account.name} <- {cash.name})")
    return 0


def cmd_invest_sell(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    cash = led.find_account(args.target or _default_cash_account(args))
    when = parse_date(args.date, default=date.today())
    qty = invest.parse_quantity(args.quantity)
    price = parse_amount(args.price, led.decimals)
    result = invest.sell(led, args.symbol, qty, price, account, cash, when)
    gain = result["gain"]
    gain_text = (f"realized gain {_fmt(led, gain)}" if gain >= 0
                 else f"realized loss {_fmt(led, -gain)}")
    print(f"Recorded transaction #{result['txn_id']}: sold "
          f"{args.quantity} {args.symbol.upper()} for "
          f"{_fmt(led, result['proceeds'])} ({gain_text})")
    return 0


def cmd_invest_list(args) -> int:
    led = _open(args)
    data = invest.portfolio(led)
    _emit(args, led, data, invest.render_portfolio)
    return 0


def cmd_invest_mark(args) -> int:
    led = _open(args)
    when = parse_date(args.date, default=date.today())
    data = invest.mark_to_market(led, when, dry_run=args.dry_run)
    _emit(args, led, data, invest.render_mark)
    return 0


def _parse_rate(text: str) -> Decimal:
    """Parse an annual interest rate given as a percent (e.g. '6.25') into a
    Decimal fraction (0.0625)."""
    try:
        pct = Decimal(str(text).strip().rstrip("%"))
    except InvalidOperation:
        raise BeansError(f"invalid interest rate: {text!r}")
    if pct < 0:
        raise BeansError("interest rate cannot be negative")
    return pct / Decimal(100)


def cmd_loan_add(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    if account.type is not AccountType.LIABILITY:
        raise BeansError("loans can only be attached to liability accounts")
    principal = parse_amount(args.principal, led.decimals)
    rate = _parse_rate(args.rate)
    start = parse_date(args.start, default=date.today())
    payment = parse_amount(args.payment, led.decimals) if args.payment else None
    term = args.term
    periodic = loans.periodic_rate(rate)
    if term is None and payment is None:
        raise BeansError("give a term (--term) or a payment (--payment)")
    if term is None:
        term = loans.term_for(principal, periodic, payment)
    if payment is None:
        payment = loans.payment_for(principal, periodic, term)
    # A payment that doesn't clear the first month's interest never amortizes
    # (the balance grows). term_for enforces this when it derives the term;
    # apply it here too so a hand-supplied --term + --payment can't slip a
    # non-amortizing loan through. (Balloon loans, where the payment covers
    # interest but not the full principal within the term, remain valid.)
    if rate > 0 and Decimal(payment) <= Decimal(principal) * periodic:
        raise BeansError(
            f"payment {_fmt(led, payment)} does not cover the first month's "
            f"interest on {_fmt(led, principal)} at "
            f"{args.rate.rstrip('%')}% — the loan would never amortize"
        )
    loan = led.add_loan(account, principal, rate, term, payment, start)
    # A loan spanning more than a year is long-term: mark the account
    # non-current (the tag the balance sheet falls back to when the loan
    # isn't consulted) and say so. A loan due within a year is short-term, so
    # leave the account's classification untouched.
    long_term = loan.term_months > 12
    marked = long_term and account.liquidity != "noncurrent"
    if marked:
        led.update_account(account, liquidity="noncurrent")
    note = " (marked non-current)" if marked else ""
    print(f"Attached loan to {account.name}: "
          f"{_fmt(led, loan.principal)} at {args.rate.rstrip('%')}% over "
          f"{loan.term_months} months, payment {_fmt(led, loan.payment)}{note}")
    return 0


def cmd_loan_list(args) -> int:
    led = _open(args)
    as_of = parse_date(args.date, default=date.today())
    data = loans.loans_report(led, as_of)
    _emit(args, led, data, loans.render_loans)
    return 0


def cmd_loan_show(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    loan = led.loan_for(account)
    if loan is None:
        raise BeansError(f"no loan attached to {account.name}")
    data = loans.schedule_report(loan)
    _emit(args, led, data, loans.render_schedule)
    return 0


def cmd_loan_remove(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    led.remove_loan(account)
    print(f"Removed loan from {account.name}")
    return 0


def cmd_loan_pay(args) -> int:
    led = _open(args)
    account = led.find_account(args.account)
    cash = led.find_account(args.source or _default_cash_account(args))
    when = parse_date(args.date, default=date.today())
    amount = parse_amount(args.amount, led.decimals) if args.amount else None
    result = loans.pay(led, account, cash, when, amount=amount)
    print(f"Recorded transaction #{result['txn_id']}: paid "
          f"{_fmt(led, result['payment'])} on {account.name} "
          f"({_fmt(led, result['principal'])} principal + "
          f"{_fmt(led, result['interest'])} interest); "
          f"balance {_fmt(led, result['balance_after'])}")
    return 0


def cmd_price_set(args) -> int:
    led = _open(args)
    when = parse_date(args.date, default=date.today())
    price = parse_amount(args.price, led.decimals)
    led.set_price(args.symbol, when, price)
    print(f"{args.symbol.upper()} = {_fmt(led, price)} "
          f"as of {when.isoformat()}")
    return 0


def cmd_price_list(args) -> int:
    led = _open(args)
    rows = led.prices(symbol=args.symbol)
    if args.json:
        _print_json(led, [
            {"symbol": r["symbol"], "date": r["date"], "price": r["price"]}
            for r in rows
        ])
        return 0
    if not rows:
        print("No prices recorded. Add one with: "
              "beans price set SYMBOL PRICE")
        return 0
    table = Table(headers=["Symbol", "Date", "Price"], align="llr")
    for r in rows:
        table.add(r["symbol"], r["date"], money(r["price"], led.decimals))
    print(table.render())
    return 0


def cmd_currency_set(args) -> int:
    led = _open(args)
    rate = parse_fx_rate(args.rate)
    when = parse_date(args.date, default=date.today())
    led.set_fx_rate(args.code, when, rate)
    print(f"1 {args.code.upper()} = {rate} {led.currency} "
          f"as of {when.isoformat()}")
    return 0


def cmd_currency_list(args) -> int:
    led = _open(args)
    data = fx.currencies_report(led)
    if args.json:
        # foreign_balance is in the *foreign* currency's minor units, so it
        # is wrapped in reports.Money to render at that currency's precision
        # (e.g. 0-decimal JPY); jsonify handles the rest.
        _print_json(led, {
            "report": data["report"],
            "as_of": data["as_of"],
            "base_currency": data["base_currency"],
            "rows": [
                {
                    "account": row["account"],
                    "currency": row["currency"],
                    "foreign_balance": reports.Money(
                        row["foreign_balance"],
                        currency_decimals(row["currency"])),
                    "book": row["book"],
                    "rate": row["rate"],
                    "rate_date": row["rate_date"],
                    "market": row["market"],
                    "unrealized": row["unrealized"],
                }
                for row in data["rows"]
            ],
        })
        return 0
    print(fx.render_currencies(data, led.decimals, _symbol(led)))
    return 0


def cmd_currency_rates(args) -> int:
    led = _open(args)
    rows = led.fx_rates(code=args.code)
    if args.json:
        _print_json(led, [
            {"currency": r["currency"], "date": r["date"], "rate": r["rate"]}
            for r in rows
        ])
        return 0
    if not rows:
        print("No exchange rates recorded. Add one with: "
              "beans currency set EUR 1.0832")
        return 0
    table = Table(headers=["Currency", "Date",
                           f"Rate ({led.currency} per unit)"], align="llr")
    for r in rows:
        table.add(r["currency"], r["date"], r["rate"])
    print(table.render())
    return 0


def cmd_currency_revalue(args) -> int:
    led = _open(args)
    when = parse_date(args.date, default=date.today())
    data = fx.revalue(led, when, dry_run=args.dry_run)
    _emit(args, led, data, fx.render_revalue)
    return 0


def cmd_export(args) -> int:
    led = _open(args)
    if args.format == "json":
        content = json.dumps(export.export_json(led), indent=2) + "\n"
    else:
        content = export.export_csv(led)
    if args.output:
        path = Path(args.output).expanduser()
        path.write_text(content)
        print(f"Exported {args.format.upper()} to {path}")
    else:
        print(content, end="")
    return 0


def cmd_archive(args) -> int:
    """Roll the ledger forward into a smaller file. Read-only against the
    source: the original keeps the full detail and is the archive of
    record, and the compacted ledger is written somewhere new."""
    led = _open(args)
    through = parse_date(args.through)
    if args.dry_run:
        data = archive.plan(led, through, drop_detail=args.drop_detail)
    else:
        out = args.out or led.path.with_name(
            f"{led.path.stem}-from-{through.isoformat()}"
            f"{led.path.suffix or '.db'}"
        )
        data = archive.archive(led, through, out,
                               drop_detail=args.drop_detail,
                               force=args.force)
    _emit(args, led, data, archive.render_plan)
    return 0


def cmd_backup(args) -> int:
    led = _open(args)
    path = export.backup(led, args.dest)
    print(f"Backed up ledger to {path}")
    print(f"Restore by pointing beans at it: beans -f {path} status")
    return 0


def cmd_restore(args) -> int:
    path = ledger_path(args.file)
    file = Path(args.jsonfile).expanduser()
    if not file.exists():
        raise BeansError(f"file not found: {args.jsonfile}")
    try:
        data = json.loads(file.read_text())
    except json.JSONDecodeError as exc:
        raise BeansError(f"{args.jsonfile}: invalid JSON ({exc})")
    preexisting = path.exists()
    led = _open(args, create=True)
    try:
        summary = restore.restore_ledger(led, data)
    except BeansError:
        # A failed restore into a freshly-created ledger leaves a partial
        # file; remove it so the operation is a no-op rather than a stub.
        # Never touch a ledger that was already there.
        if not preexisting:
            led.close()
            path.unlink(missing_ok=True)
        raise
    print(f"Restored ledger at {path} ({led.currency}):")
    for key in restore.SUMMARY_KEYS:
        if summary.get(key):
            print(f"  {summary[key]} {key.replace('_', ' ')}")
    return 0


def cmd_completions(args) -> int:
    parser = build_parser()
    command_map = {}
    for action in parser._subparsers._group_actions:
        for name, sub in action.choices.items():
            subs = []
            if sub._subparsers:
                for sub_action in sub._subparsers._group_actions:
                    subs = sorted(sub_action.choices.keys())
            command_map[name] = subs
    print(completions.generate(args.shell, command_map))
    return 0


# -- ai (optional AI assistant) ----------------------------------------------
#
# The `ai` group is the only part of the command tree that reaches the network
# or pulls in the optional extra. Everything here imports `beans.ai` lazily so
# the base tool never pays for it, and every verb passes through one gate that
# degrades gracefully when no provider is configured.


def _ai_config(args):
    """Resolve the AI config for this invocation (lazy import)."""
    from beans.ai import config as ai_config
    led = _open(args)
    return led, ai_config.resolve(args, led)


def _ai_ack_privacy(led, cfg) -> None:
    """Show the one-time privacy notice before data first leaves the machine,
    then remember that it was shown."""
    if cfg.privacy_ack or cfg.dry_run:
        return
    from beans import ai
    print(ai.privacy_notice(cfg))
    led.set_meta("ai.privacy_ack", "true")


def _ai_unavailable(cfg) -> int:
    """Print the graceful-degradation notice and exit cleanly."""
    print(cfg.missing_reason())
    return 0


def cmd_ai(args) -> int:
    """Bare `beans ai`: status + privacy notice when configured, or the
    graceful-degradation notice when not."""
    from beans import ai
    led, cfg = _ai_config(args)
    if not cfg.configured:
        return _ai_unavailable(cfg)
    print("beans ai — optional AI assistant")
    print(f"  provider : {cfg.provider}")
    print(f"  model    : {cfg.model}")
    if cfg.is_local:
        print(f"  endpoint : {cfg.base_url} (local)")
    if cfg.key_source:
        print(f"  key      : from ${cfg.key_source}")
    print(f"  redaction: {'on' if cfg.redact else 'off'}")
    print()
    print("  " + ai.data_flow_line(cfg))
    print()
    print("Subcommands:")
    print("  beans ai ask [question]   ask in plain English (read-only)")
    print("  beans ai review           a financial-analyst narrative")
    print("  beans ai config           provider / model / privacy settings")
    print("\nAdd --dry-run to any command to see what would be sent without "
          "sending it.")
    return 0


def cmd_ai_config(args) -> int:
    from beans.ai import config as ai_config
    led = _open(args)
    if args.action == "list":
        any_set = False
        for key in ai_config.CONFIG_KEYS:
            value = led.get_meta(key)
            if value is not None:
                print(f"{key} = {value}")
                any_set = True
        if not any_set:
            print("No ai.* settings stored. Set one with: "
                  "beans ai config set ai.provider anthropic")
        return 0
    if args.action == "get":
        if not args.key:
            raise BeansError("usage: beans ai config get <key>")
        value = led.get_meta(args.key)
        if value is None:
            raise BeansError(f"no config key {args.key!r}")
        print(value)
        return 0
    # set
    if not args.key or args.value is None:
        raise BeansError("usage: beans ai config set <key> <value>")
    if args.key not in ai_config.CONFIG_KEYS:
        allowed = ", ".join(ai_config.CONFIG_KEYS)
        raise BeansError(f"unknown ai config key {args.key!r} "
                         f"(allowed: {allowed})")
    if args.key == "ai.provider" and args.value not in ai_config.PROVIDERS:
        raise BeansError(
            f"provider must be one of: {', '.join(ai_config.PROVIDERS)}")
    led.set_meta(args.key, args.value)
    print(f"{args.key} = {args.value}")
    return 0


def cmd_ai_ask(args) -> int:
    from beans.ai import ask as ai_ask
    from beans.ai.client import build_client
    led, cfg = _ai_config(args)
    if cfg.dry_run:
        if not args.question:
            raise BeansError("--dry-run needs a question to preview")
        return ai_ask.dry_run(" ".join(args.question), cfg, args.allow_writes)
    if not cfg.configured:
        return _ai_unavailable(cfg)
    _ai_ack_privacy(led, cfg)
    client = build_client(cfg)
    if not args.question:
        return ai_ask.run_repl(led, client=client, cfg=cfg,
                               allow_writes=args.allow_writes,
                               explain=args.explain)
    return ai_ask.run_ask(led, " ".join(args.question), client=client,
                          cfg=cfg, allow_writes=args.allow_writes,
                          explain=args.explain)


def cmd_ai_review(args) -> int:
    from beans.ai import review as ai_review
    from beans.ai.client import build_client
    led, cfg = _ai_config(args)
    if cfg.dry_run:
        return ai_review.dry_run(led, cfg, period=args.period,
                                 compare=args.compare, focus=args.focus)
    if not cfg.configured:
        return _ai_unavailable(cfg)
    _ai_ack_privacy(led, cfg)
    client = build_client(cfg)
    return ai_review.run_review(led, client=client, cfg=cfg,
                                period=args.period, compare=args.compare,
                                focus=args.focus, brief=args.brief,
                                structured=args.json)


# -- mcp (optional MCP server) -----------------------------------------------
#
# `beans mcp` exposes the ledger to MCP hosts (Claude Desktop / Claude Code).
# Like `ai`, everything is imported lazily so the base tool never pays for it.
# The server itself is normally launched via the `beans-mcp` console script
# (a stable path for the wsl.exe invocation); `beans mcp run` is the same
# server for convenience, and `beans mcp doctor` diagnoses the WSL setup.


def cmd_mcp_run(args) -> int:
    from beans.mcp.__main__ import run_server
    return run_server(file=getattr(args, "file", None),
                      allow_writes=args.allow_writes,
                      log_level=args.log_level)


def cmd_mcp_doctor(args) -> int:
    from beans.mcp.doctor import run_doctor
    return run_doctor(file=getattr(args, "file", None))


# -- argument parsing --------------------------------------------------------


def _add_period_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--period", "-p", metavar="SPEC",
        help="ytd (default varies), all, this-month, last-month, "
             "this-quarter, last-quarter, this-year, last-year, "
             "YYYY, YYYY-MM, or YYYY-QN",
    )
    parser.add_argument("--from", dest="from_date", metavar="DATE",
                        help="period start (YYYY-MM-DD); overrides --period")
    parser.add_argument("--to", dest="to_date", metavar="DATE",
                        help="period end (YYYY-MM-DD); defaults to today")


def _add_csv_column_args(parser: argparse.ArgumentParser) -> None:
    """Header remapping, shared by `import` and `reconcile --statement`
    so one bank's column names work the same in both."""
    parser.add_argument("--date-col", default="date")
    parser.add_argument("--desc-col", default="description")
    parser.add_argument("--amount-col", default="amount",
                        help="signed amount column; positive = money in")


def _add_level_arg(parser: argparse.ArgumentParser, scope: str) -> None:
    parser.add_argument(
        "--level", type=int, metavar="N",
        help=f"roll {scope} up to N levels of account name: 1 = totals "
             "only (income, expenses, net income), 2 = Expenses:Food, "
             "3 = Expenses:Food:Groceries (default: every account in full)")


def _add_chart_args(parser: argparse.ArgumentParser,
                    kinds: tuple[str, ...] = ()) -> None:
    parser.add_argument(
        "--chart", metavar="FILE",
        help="also write a chart of this report: FILE.svg for the chart, "
             "FILE.json for its spec (see `beans chart render`)")
    if kinds:
        parser.add_argument(
            "--chart-kind", choices=kinds, metavar="KIND",
            help=f"which chart: {', '.join(kinds)} (default {kinds[0]})")


def _add_json_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true",
                        help="output machine-readable JSON")


def _add_economic_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--file", dest="file_doc", metavar="PATH",
                        help="markdown config document of assumptions/streams "
                             "(from `economic create-template`)")
    parser.add_argument("--as-of", metavar="YYYY-MM-DD",
                        help="value everything as of this date (default: the "
                             "document's as_of, else today)")
    parser.add_argument("--rate", "-r", metavar="PERCENT",
                        help="annual discount rate percent (default: 3)")
    parser.add_argument("--work-years", type=int, metavar="N",
                        help="human-capital horizon in years (default: 25)")
    parser.add_argument("--live-years", type=int, metavar="N",
                        help="consumption horizon in years (default: 40)")
    parser.add_argument("--work-until", metavar="YYYY-MM-DD",
                        help="end the human-capital horizon on a date, in "
                             "place of --work-years")
    parser.add_argument("--live-until", metavar="YYYY-MM-DD",
                        help="end the consumption horizon on a date, in "
                             "place of --live-years")
    parser.add_argument("--income-premium", metavar="PERCENT",
                        help="points added to the discount rate for income "
                             "alone (default: 0)")
    parser.add_argument("--growth", metavar="PERCENT",
                        help="annual income growth percent (default: 0)")
    parser.add_argument("--inflation", metavar="PERCENT",
                        help="annual consumption growth percent (default: 0)")
    parser.add_argument("--lookback", type=int, metavar="N",
                        help="months of history for the run-rate (default: 12)")
    parser.add_argument("--income", metavar="AMOUNT",
                        help="override the monthly income run-rate")
    parser.add_argument("--expense", metavar="AMOUNT",
                        help="override the monthly consumption run-rate")
    parser.add_argument("--exclude", action="append", default=[],
                        metavar="ACCOUNT",
                        help="leave an account, and any under it, out of the "
                             "run-rate (repeatable). Investment income and "
                             "interest on debt are left out by default")
    parser.add_argument("--include", action="append", default=[],
                        metavar="ACCOUNT",
                        help="count an account the run-rate leaves out by "
                             "default (repeatable)")
    parser.add_argument("--use-budget", action="store_true",
                        help="use budgeted amounts in the run-rate")
    parser.add_argument("--use-recurring", action="store_true",
                        help="use scheduled recurring transactions in the "
                             "run-rate")
    parser.add_argument("--up-to", choices=economic.PRIORITIES,
                        help="count only what matters at least this much: "
                             "need is the needs alone, want is the needs and "
                             "wants. A row without a priority always counts "
                             "(default: everything)")
    _add_json_arg(parser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="beans — double-entry accounting for personal finance",
        epilog="Run `beans <command> -h` for details on each command.",
    )
    parser.add_argument("--version", action="version",
                        version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--file", "-f", metavar="PATH",
        help="ledger file (default: $BEANS_LEDGER or ~/.beans/ledger.db)",
    )
    sub = parser.add_subparsers(dest="command", metavar="command")

    p = sub.add_parser("init", help="create a new ledger")
    p.add_argument("--currency", default="USD",
                   help="ISO currency code (default: USD)")
    p.add_argument("--bare", action="store_true",
                   help="skip the starter chart of accounts")
    p.set_defaults(func=cmd_init)

    # account
    p_account = sub.add_parser("account", help="manage the chart of accounts")
    account_sub = p_account.add_subparsers(dest="subcommand",
                                           metavar="subcommand")
    p = account_sub.add_parser("add", help="add an account")
    p.add_argument("name", help="hierarchical name, e.g. Expenses:Pets")
    p.add_argument("--type", "-t", required=True,
                   choices=[t.value for t in AccountType])
    p.add_argument("--cash", action="store_true",
                   help="treat as cash/cash-equivalent (assets only)")
    p.add_argument("--cashflow", choices=["operating", "investing",
                                          "financing"],
                   help="override the cash-flow statement activity")
    p.add_argument("--currency", metavar="CODE",
                   help="denominate in a foreign currency (assets and "
                        "liabilities only), e.g. EUR")
    p.add_argument("--noncurrent", dest="liquidity", action="store_const",
                   const="noncurrent", default="current",
                   help="classify as non-current on the balance sheet "
                        "(assets and liabilities only)")
    p.add_argument("--desc", default="", help="description")
    p.set_defaults(func=cmd_account_add)
    p = account_sub.add_parser("list", help="list accounts with balances")
    p.add_argument("--type", "-t",
                   choices=[t.value for t in AccountType])
    p.add_argument("--all", action="store_true", help="include closed")
    p.add_argument("--names", action="store_true",
                   help="print bare account names (for shell completion)")
    _add_json_arg(p)
    p.set_defaults(func=cmd_account_list)
    p = account_sub.add_parser("close", help="close a zero-balance account")
    p.add_argument("name")
    p.set_defaults(func=cmd_account_close)
    p = account_sub.add_parser("modify", help="rename or re-flag an account")
    p.add_argument("name")
    p.add_argument("--rename", metavar="NEW_NAME")
    cash_group = p.add_mutually_exclusive_group()
    cash_group.add_argument("--cash", dest="cash", action="store_true",
                            default=None)
    cash_group.add_argument("--no-cash", dest="cash", action="store_false")
    liq_group = p.add_mutually_exclusive_group()
    liq_group.add_argument("--current", dest="liquidity",
                           action="store_const", const="current", default=None,
                           help="classify as current on the balance sheet")
    liq_group.add_argument("--noncurrent", dest="liquidity",
                           action="store_const", const="noncurrent",
                           help="classify as non-current on the balance sheet")
    p.add_argument("--cashflow", choices=["operating", "investing",
                                          "financing"])
    p.add_argument("--desc", default=None)
    p.set_defaults(func=cmd_account_modify)

    # tx
    p_tx = sub.add_parser("tx", help="record and inspect transactions")
    tx_sub = p_tx.add_subparsers(dest="subcommand", metavar="subcommand")
    p = tx_sub.add_parser(
        "add", help="record a transaction (any number of postings)",
        epilog="Example: beans tx add --desc Paycheck "
               "--post Assets:Checking 4000 --post Assets:Retirement 500 "
               "--post Income:Salary",
    )
    p.add_argument("--date", "-d", help="YYYY-MM-DD (default: today)")
    p.add_argument("--desc", "-m", help="description")
    p.add_argument("--payee", default="")
    p.add_argument("--tag", action="append", default=[],
                   help="tag (repeatable)")
    p.add_argument("--post", nargs="+", action="append",
                   metavar=("ACCOUNT [AMOUNT] [FOREIGN]", ""),
                   help="posting: account and amount; positive = debit, "
                        "negative = credit; omit the amount on one posting "
                        "to auto-balance; a third value gives the foreign "
                        "amount for foreign-currency accounts (repeatable)")
    p.add_argument("--like", type=int, metavar="ID",
                   help="clone postings/description from transaction ID "
                        "(override with --date/--desc/--payee)")
    p.set_defaults(func=cmd_tx_add)
    p = tx_sub.add_parser("list", help="list transactions")
    _add_period_args(p)
    p.add_argument("--account", "-a", help="only involving this account")
    p.add_argument("--limit", "-n", type=int, help="last N transactions")
    p.add_argument("--all", action="store_true", help="include voided")
    _add_json_arg(p)
    p.set_defaults(func=cmd_tx_list)
    p = tx_sub.add_parser("show", help="show one transaction")
    p.add_argument("id", type=int)
    _add_json_arg(p)
    p.set_defaults(func=cmd_tx_show)
    p = tx_sub.add_parser("void", help="void a transaction (keeps history)")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_tx_void)

    # shortcuts
    p = sub.add_parser("spend", help="record an expense")
    p.add_argument("amount")
    p.add_argument("category", help="expense account (fuzzy match)")
    p.add_argument("--from", dest="source", metavar="ACCOUNT",
                   help="paying account (default: config default_account "
                        "or Checking)")
    p.add_argument("--desc", "-m", help="description")
    p.add_argument("--payee")
    p.add_argument("--date", "-d")
    p.add_argument("--foreign", metavar="AMOUNT",
                   help="exact foreign amount when one leg is on a "
                        "foreign-currency account")
    p.set_defaults(func=cmd_spend)
    p = sub.add_parser("earn", help="record income")
    p.add_argument("amount")
    p.add_argument("source", help="income account (fuzzy match)")
    p.add_argument("--to", dest="target", metavar="ACCOUNT",
                   help="receiving account (default: config default_account "
                        "or Checking)")
    p.add_argument("--desc", "-m")
    p.add_argument("--date", "-d")
    p.add_argument("--foreign", metavar="AMOUNT",
                   help="exact foreign amount when one leg is on a "
                        "foreign-currency account")
    p.set_defaults(func=cmd_earn)
    p = sub.add_parser("transfer", help="move money between accounts")
    p.add_argument("amount")
    p.add_argument("source", metavar="from")
    p.add_argument("target", metavar="to")
    p.add_argument("--desc", "-m")
    p.add_argument("--date", "-d")
    p.add_argument("--foreign", metavar="AMOUNT",
                   help="exact foreign amount when one leg is on a "
                        "foreign-currency account (e.g. EUR received)")
    p.set_defaults(func=cmd_transfer)

    p = sub.add_parser("register",
                       help="account history with running balance")
    p.add_argument("account")
    _add_period_args(p)
    _add_json_arg(p)
    p.set_defaults(func=cmd_register)

    p = sub.add_parser("balances", help="all account balances by type")
    p.add_argument("--date", "-d", help="as-of date (default: today)")
    _add_json_arg(p)
    p.set_defaults(func=cmd_balances)

    # report
    p_report = sub.add_parser("report", help="financial statements")
    report_sub = p_report.add_subparsers(dest="subcommand",
                                         metavar="subcommand")
    p = report_sub.add_parser("income", aliases=["is"],
                              help="income statement")
    _add_period_args(p)
    p.add_argument("--compare", action="store_true",
                   help="compare against the prior period")
    _add_level_arg(p, "the statement's lines")
    _add_json_arg(p)
    _add_chart_args(p)
    p.set_defaults(func=cmd_report_income)
    p = report_sub.add_parser("balance", aliases=["bs"],
                              help="balance sheet")
    p.add_argument("--date", "-d", help="as-of date (default: today)")
    p.add_argument("--flat", action="store_true",
                   help="list assets/liabilities by type only, without the "
                        "current vs non-current split")
    _add_json_arg(p)
    p.set_defaults(func=cmd_report_balance)
    p = report_sub.add_parser("cashflow", aliases=["cf"],
                              help="statement of cash flows")
    _add_period_args(p)
    _add_json_arg(p)
    _add_chart_args(p)
    p.set_defaults(func=cmd_report_cashflow)
    p = report_sub.add_parser(
        "trend",
        help="income, expenses and per-account flows across N periods")
    p.add_argument("--periods", "--months", dest="periods", type=int,
                   default=12, metavar="N",
                   help="how many periods to cover (default 12)")
    p.add_argument("--grain", choices=["month", "quarter"], default="month",
                   help="period size (default month)")
    p.add_argument("--end", metavar="PERIOD",
                   help="last period to include, e.g. 2026-08 or 2026-Q2 "
                        "(default: the last complete period)")
    p.add_argument("--include-partial", action="store_true",
                   help="include the period in progress. Off by default: a "
                        "part-elapsed period is not comparable to whole ones")
    p.add_argument("--json", action="store_true", help="JSON output")
    _add_chart_args(p, charts.TREND_KINDS)
    p.set_defaults(func=cmd_report_trend)

    p = report_sub.add_parser("trial", aliases=["tb"], help="trial balance")
    p.add_argument("--date", "-d", help="as-of date (default: today)")
    _add_json_arg(p)
    p.set_defaults(func=cmd_report_trial)

    # recur
    p_recur = sub.add_parser("recur",
                             help="recurring/scheduled transactions")
    recur_sub = p_recur.add_subparsers(dest="subcommand",
                                       metavar="subcommand")
    p = recur_sub.add_parser(
        "add", help="define a recurring rule",
        epilog="Example: beans recur add rent --freq monthly "
               "--start 2026-07-01 --post Expenses:Housing:Rent 1800 "
               "--post Assets:Checking",
    )
    p.add_argument("name", help="unique rule name, e.g. rent")
    p.add_argument("--freq", "-F", required=True,
                   choices=list(RECURRENCE_FREQUENCIES),
                   help="how often the transaction repeats")
    p.add_argument("--start", help="first occurrence (default: today)")
    p.add_argument("--end", help="last possible occurrence (optional)")
    p.add_argument("--desc", "-m", help="description (default: rule name)")
    p.add_argument("--payee", default="")
    p.add_argument("--tag", action="append", default=[],
                   help="tag (repeatable; instances also get 'recurring')")
    p.add_argument("--post", nargs="+", action="append", required=True,
                   metavar=("ACCOUNT [AMOUNT]", ""),
                   help="posting template, same syntax as `beans tx add`")
    p.set_defaults(func=cmd_recur_add)
    p = recur_sub.add_parser("list", help="list rules with due status")
    _add_json_arg(p)
    p.set_defaults(func=cmd_recur_list)
    p = recur_sub.add_parser("show", help="show one rule in detail")
    p.add_argument("name")
    p.set_defaults(func=cmd_recur_show)
    p = recur_sub.add_parser("run",
                             help="post all occurrences due through a date")
    p.add_argument("--to", dest="to_date", metavar="DATE",
                   help="post everything due through DATE (default: today)")
    p.add_argument("--dry-run", action="store_true",
                   help="preview without writing")
    _add_json_arg(p)
    p.set_defaults(func=cmd_recur_run)
    p = recur_sub.add_parser("pause", help="suspend a rule")
    p.add_argument("name")
    p.set_defaults(func=cmd_recur_pause)
    p = recur_sub.add_parser("resume", help="reactivate a paused rule")
    p.add_argument("name")
    p.set_defaults(func=cmd_recur_resume)
    p = recur_sub.add_parser("remove", help="delete a rule (keeps history)")
    p.add_argument("name")
    p.set_defaults(func=cmd_recur_remove)

    p = sub.add_parser("networth", help="month-end net worth trend")
    p.add_argument("--months", "-n", type=int, default=12,
                   help="months of history (default: 12)")
    _add_json_arg(p)
    _add_chart_args(p, charts.NET_WORTH_KINDS)
    p.set_defaults(func=cmd_networth)

    p_chart = sub.add_parser("chart", help="render charts")
    chart_sub = p_chart.add_subparsers(dest="subcommand",
                                       metavar="subcommand")
    p = chart_sub.add_parser(
        "render", help="render a chart spec (JSON) to SVG")
    p.add_argument("spec", help="chart spec file, or - for stdin")
    p.add_argument("-o", "--output", metavar="FILE",
                   help="write the SVG here (default: stdout)")
    p.set_defaults(func=cmd_chart_render)

    # budget
    p_budget = sub.add_parser("budget", help="budgets and variance reports")
    budget_sub = p_budget.add_subparsers(dest="subcommand",
                                         metavar="subcommand")
    p = budget_sub.add_parser("set", help="set or update a budget")
    p.add_argument("account")
    p.add_argument("amount")
    p.add_argument("--period", default="monthly",
                   choices=["weekly", "monthly", "quarterly", "yearly"])
    p.set_defaults(func=cmd_budget_set)
    p = budget_sub.add_parser("list", help="list budgets")
    _add_json_arg(p)
    p.set_defaults(func=cmd_budget_list)
    p = budget_sub.add_parser("remove", help="remove a budget")
    p.add_argument("account")
    p.set_defaults(func=cmd_budget_remove)
    p = budget_sub.add_parser("report",
                              help="budget vs actual (default: this month)")
    _add_period_args(p)
    _add_json_arg(p)
    _add_chart_args(p)
    p.set_defaults(func=cmd_budget_report)

    p = sub.add_parser("forecast", help="project finances forward")
    p.add_argument("--months", "-n", type=int, default=6,
                   help="months to project (default: 6)")
    p.add_argument("--method", choices=["average", "trend"],
                   default="average")
    p.add_argument("--lookback", type=int, default=6,
                   help="months of history to learn from (default: 6)")
    p.add_argument("--use-budget", action="store_true",
                   help="use budgeted amounts where budgets exist")
    p.add_argument("--use-recurring", action="store_true",
                   help="project scheduled transactions at their exact "
                        "amounts and dates (takes priority over budgets "
                        "and history for those accounts)")
    p.add_argument("--report", choices=forecast.REPORT_CHOICES,
                   default="summary", metavar="WHICH",
                   help="what to project: summary (default), or a full "
                        "financial statement in `beans report` format — "
                        "income/is, balance/bs, cashflow/cf, or all")
    p.add_argument("--flat", action="store_true",
                   help="with --report bs, list assets/liabilities by type "
                        "only, without the current vs non-current split")
    _add_level_arg(p, "the summary's drivers and the projected income "
                      "statement")
    _add_json_arg(p)
    p.set_defaults(func=cmd_forecast)

    p = sub.add_parser("analyze",
                       help="financial ratios and expense breakdown")
    _add_period_args(p)
    _add_json_arg(p)
    p.set_defaults(func=cmd_analyze)

    p_econ = sub.add_parser(
        "economic", aliases=["ebs"],
        help="economic balance sheet (NPV of human capital & consumption)")
    econ_sub = p_econ.add_subparsers(dest="subcommand", metavar="subcommand")
    p = econ_sub.add_parser("bs", help="full economic balance sheet")
    _add_economic_args(p)
    p.set_defaults(func=cmd_economic_bs)
    p = econ_sub.add_parser("npv", help="just the economic net present value")
    _add_economic_args(p)
    p.set_defaults(func=cmd_economic_npv)
    p = econ_sub.add_parser(
        "schedule",
        help="the amounts behind the statement, year by year")
    _add_economic_args(p)
    p.add_argument("--by", choices=economic_schedule.GRAINS, default="year",
                   help="a row for each year from the as-of date, or for each "
                        "month (default: year)")
    p.add_argument("--basis", choices=economic.BASES,
                   help="what the amounts are in: real is today's dollars "
                        "(default: the document's basis setting)")
    p.add_argument("--expected-inflation", metavar="PERCENT",
                   help="annual rise in prices, used only to put loan "
                        "payments into today's dollars (default: the "
                        "document's expected_inflation setting)")
    p.set_defaults(func=cmd_economic_schedule)
    p = econ_sub.add_parser(
        "create-template",
        help="write a config template pre-filled from your ledger")
    p.add_argument("--output", "-o", default="economic.md",
                   help="output path (default: economic.md)")
    p.add_argument("--force", action="store_true",
                   help="overwrite an existing file")
    p.set_defaults(func=cmd_economic_create_template)

    p = sub.add_parser("import", help="import transactions from CSV")
    p.add_argument("csvfile")
    p.add_argument("--account", "-a", required=True,
                   help="target account (e.g. the bank account exported)")
    p.add_argument("--category",
                   help="fallback counter-account for uncategorized rows")
    _add_csv_column_args(p)
    p.add_argument("--category-col", default="category")
    p.add_argument("--dry-run", action="store_true",
                   help="parse and report without writing")
    p.add_argument("--no-dedupe", action="store_true",
                   help="import rows even if a matching transaction "
                        "(same date, account, amount) already exists")
    p.add_argument("--learn", action="store_true",
                   help="fall back to how you categorized the same merchant "
                        "before, for rows no column or rule resolves; "
                        "prefer `beans categorize` to review first")
    _add_json_arg(p)
    p.set_defaults(func=cmd_import)

    p = sub.add_parser(
        "categorize",
        help="suggest a counter-account for each row of a bank export",
        epilog="Example: beans categorize bank.csv --account Checking "
               "-o prepared.csv",
    )
    p.add_argument("csvfile")
    p.add_argument("--account", "-a", required=True,
                   help="target account (e.g. the bank account exported)")
    p.add_argument("--output", "-o", metavar="PATH",
                   help="write the suggestions as an editable CSV ready "
                        "for `beans import` (default: preview only)")
    p.add_argument("--since", metavar="DATE",
                   help="only learn from transactions on or after DATE, "
                        "e.g. after reorganizing your chart of accounts")
    p.add_argument("--invert", action="store_true",
                   help="flip the sign of every amount, for card exports "
                        "that report a purchase as positive")
    p.add_argument("--force", action="store_true",
                   help="overwrite an existing -o file")
    _add_csv_column_args(p)
    p.add_argument("--category-col", default="category")
    _add_json_arg(p)
    p.set_defaults(func=cmd_categorize)

    p = sub.add_parser("config", help="get or set ledger configuration")
    p.add_argument("action", choices=["get", "set", "list"])
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="?")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("status",
                       help="one-screen dashboard (default command)")
    _add_json_arg(p)
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("undo", help="void the most recent transaction")
    p.set_defaults(func=cmd_undo)

    p = sub.add_parser("search",
                       help="full-text search of descriptions/payees/tags")
    p.add_argument("query")
    p.add_argument("--limit", "-n", type=int, help="last N matches")
    _add_json_arg(p)
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("clear",
                       help="mark postings cleared against a statement")
    p.add_argument("account")
    p.add_argument("ids", nargs="*", type=int, metavar="ID",
                   help="transaction ids to clear")
    p.add_argument("--through", metavar="DATE",
                   help="clear everything dated on or before DATE")
    p.add_argument("--undo", action="store_true",
                   help="un-clear instead of clear")
    p.set_defaults(func=cmd_clear)

    p = sub.add_parser(
        "reconcile",
        help="compare the ledger to a bank statement (balance or line "
             "by line)",
        epilog="Examples: beans reconcile Checking --balance 4512.33 | "
               "beans reconcile Checking --statement may.csv "
               "--unmatched-out new.csv",
    )
    p.add_argument("account")
    p.add_argument("--balance", "-b",
                   help="the statement's ending balance (required unless "
                        "--statement is given)")
    p.add_argument("--date", "-d",
                   help="statement date (default: today, or the statement's "
                        "last row with --statement)")
    p.add_argument("--statement", "-s", metavar="CSV",
                   help="statement export to reconcile line by line; "
                        "read-only, nothing is cleared or posted")
    p.add_argument("--window", type=int, default=matching.DEFAULT_WINDOW,
                   metavar="DAYS",
                   help="days either side of a ledger entry in which a "
                        "same-amount statement line still counts as the "
                        f"same transaction (default: "
                        f"{matching.DEFAULT_WINDOW})")
    p.add_argument("--invert", action="store_true",
                   help="flip the sign of every statement amount, for card "
                        "exports that report a purchase as positive")
    p.add_argument("--unmatched-out", metavar="PATH",
                   help="write the in-bank-not-in-ledger rows to an "
                        "editable CSV ready for `beans import`")
    p.add_argument("--force", action="store_true",
                   help="overwrite an existing --unmatched-out file")
    _add_csv_column_args(p)
    _add_json_arg(p)
    p.set_defaults(func=cmd_reconcile)

    # period
    p_period = sub.add_parser("period",
                              help="close or reopen accounting periods")
    period_sub = p_period.add_subparsers(dest="subcommand",
                                         metavar="subcommand")
    p = period_sub.add_parser(
        "close", help="lock all transactions through a date")
    p.add_argument("date", help="close the books through this date")
    p.set_defaults(func=cmd_period_close)
    p = period_sub.add_parser("status", help="show the period-close state")
    p.set_defaults(func=cmd_period_status)
    p = period_sub.add_parser("reopen", help="remove the period lock")
    p.set_defaults(func=cmd_period_reopen)

    # rule
    p_rule = sub.add_parser("rule",
                            help="auto-categorization rules for import")
    rule_sub = p_rule.add_subparsers(dest="subcommand", metavar="subcommand")
    p = rule_sub.add_parser(
        "add", help="route imported rows to an account by description",
        epilog="Example: beans rule add 'WHOLE FOODS' Groceries",
    )
    p.add_argument("pattern",
                   help="case-insensitive text to match in descriptions")
    p.add_argument("account")
    p.set_defaults(func=cmd_rule_add)
    p = rule_sub.add_parser("list", help="list import rules")
    _add_json_arg(p)
    p.set_defaults(func=cmd_rule_list)
    p = rule_sub.add_parser("remove", help="remove an import rule")
    p.add_argument("pattern")
    p.set_defaults(func=cmd_rule_remove)

    # goal
    p_goal = sub.add_parser("goal",
                            help="savings goals and debt-payoff targets")
    goal_sub = p_goal.add_subparsers(dest="subcommand", metavar="subcommand")
    p = goal_sub.add_parser(
        "add", help="add a goal",
        epilog="Examples: beans goal add house --account Savings "
               "--target 20000 --by 2028-01-01 | beans goal add car-free "
               "--account Liabilities:Loans --by 2027-06-01",
    )
    p.add_argument("name")
    p.add_argument("--account", "-a", required=True,
                   help="asset to grow or liability to pay down")
    p.add_argument("--target",
                   help="target balance (omit for liability payoff = 0)")
    p.add_argument("--by", required=True, metavar="DATE",
                   help="target date (YYYY-MM-DD)")
    p.set_defaults(func=cmd_goal_add)
    p = goal_sub.add_parser("list", help="show goal progress")
    _add_json_arg(p)
    p.set_defaults(func=cmd_goal_list)
    p = goal_sub.add_parser("remove", help="remove a goal")
    p.add_argument("name")
    p.set_defaults(func=cmd_goal_remove)

    # invest
    p_invest = sub.add_parser("invest",
                              help="investment lots, valuation, and "
                                   "mark-to-market")
    invest_sub = p_invest.add_subparsers(dest="subcommand",
                                         metavar="subcommand")
    p = invest_sub.add_parser("buy", help="buy a security into an account")
    p.add_argument("symbol")
    p.add_argument("quantity")
    p.add_argument("--price", "-p", required=True,
                   help="price paid per share/unit")
    p.add_argument("--account", "-a", required=True,
                   help="investment (asset) account holding the lot")
    p.add_argument("--from", dest="source", metavar="ACCOUNT",
                   help="paying cash account (default: config "
                        "default_account or Checking)")
    p.add_argument("--date", "-d")
    p.set_defaults(func=cmd_invest_buy)
    p = invest_sub.add_parser("sell",
                              help="sell FIFO, booking realized gain/loss")
    p.add_argument("symbol")
    p.add_argument("quantity")
    p.add_argument("--price", "-p", required=True)
    p.add_argument("--account", "-a", required=True)
    p.add_argument("--to", dest="target", metavar="ACCOUNT",
                   help="receiving cash account (default: config "
                        "default_account or Checking)")
    p.add_argument("--date", "-d")
    p.set_defaults(func=cmd_invest_sell)
    p = invest_sub.add_parser("list", help="holdings with market values")
    _add_json_arg(p)
    p.set_defaults(func=cmd_invest_list)
    p = invest_sub.add_parser(
        "mark", help="post adjustments so book value equals market value")
    p.add_argument("--date", "-d")
    p.add_argument("--dry-run", action="store_true")
    _add_json_arg(p)
    p.set_defaults(func=cmd_invest_mark)

    # loan
    p_loan = sub.add_parser("loan", help="amortizing loans on liabilities")
    loan_sub = p_loan.add_subparsers(dest="subcommand", metavar="subcommand")
    p = loan_sub.add_parser("add", help="attach a loan to a liability account")
    p.add_argument("--account", "-a", required=True,
                   help="liability account the loan is drawn against")
    p.add_argument("--principal", "-p", required=True,
                   help="original loan amount")
    p.add_argument("--rate", "-r", required=True,
                   help="nominal annual interest rate as a percent, e.g. 6.25")
    p.add_argument("--term", "-n", type=int,
                   help="number of monthly payments (derive from --payment "
                        "if omitted)")
    p.add_argument("--payment",
                   help="monthly payment (derive from --term if omitted)")
    p.add_argument("--start", "-s",
                   help="date of the first payment (default: today)")
    p.set_defaults(func=cmd_loan_add)
    p = loan_sub.add_parser("list",
                            help="loans with current/non-current split")
    p.add_argument("--date", "-d", help="as-of date (default: today)")
    _add_json_arg(p)
    p.set_defaults(func=cmd_loan_list)
    p = loan_sub.add_parser("show", help="amortization schedule for a loan")
    p.add_argument("account", help="liability account with a loan")
    _add_json_arg(p)
    p.set_defaults(func=cmd_loan_show)
    p = loan_sub.add_parser("remove", help="detach a loan from an account")
    p.add_argument("account")
    p.set_defaults(func=cmd_loan_remove)
    p = loan_sub.add_parser("pay",
                            help="post a payment split into principal/interest")
    p.add_argument("account", help="liability account with a loan")
    p.add_argument("--amount", help="payment amount (default: scheduled "
                                    "payment)")
    p.add_argument("--from", dest="source", metavar="ACCOUNT",
                   help="paying cash account (default: config "
                        "default_account or Checking)")
    p.add_argument("--date", "-d")
    p.set_defaults(func=cmd_loan_pay)

    # price
    p_price = sub.add_parser("price", help="security price history")
    price_sub = p_price.add_subparsers(dest="subcommand",
                                       metavar="subcommand")
    p = price_sub.add_parser("set", help="record a price")
    p.add_argument("symbol")
    p.add_argument("price")
    p.add_argument("--date", "-d", help="default: today")
    p.set_defaults(func=cmd_price_set)
    p = price_sub.add_parser("list", help="list recorded prices")
    p.add_argument("symbol", nargs="?")
    _add_json_arg(p)
    p.set_defaults(func=cmd_price_list)

    # currency
    p_currency = sub.add_parser(
        "currency", help="exchange rates and FX revaluation")
    currency_sub = p_currency.add_subparsers(dest="subcommand",
                                             metavar="subcommand")
    p = currency_sub.add_parser(
        "set", help="record an exchange rate",
        epilog="Example: beans currency set EUR 1.0832 "
               "(base units per 1 EUR)",
    )
    p.add_argument("code", help="ISO currency code, e.g. EUR")
    p.add_argument("rate", help="base-currency units per one foreign unit")
    p.add_argument("--date", "-d", help="default: today")
    p.set_defaults(func=cmd_currency_set)
    p = currency_sub.add_parser(
        "list", help="foreign accounts with balances and unrealized FX")
    _add_json_arg(p)
    p.set_defaults(func=cmd_currency_list)
    p = currency_sub.add_parser("rates", help="recorded exchange rates")
    p.add_argument("code", nargs="?")
    _add_json_arg(p)
    p.set_defaults(func=cmd_currency_rates)
    p = currency_sub.add_parser(
        "revalue",
        help="post FX adjustments so book value matches the current rate")
    p.add_argument("--date", "-d")
    p.add_argument("--dry-run", action="store_true")
    _add_json_arg(p)
    p.set_defaults(func=cmd_currency_revalue)

    p = sub.add_parser("export", help="export the full ledger")
    p.add_argument("format", choices=["json", "csv"],
                   help="json: everything; csv: one row per posting")
    p.add_argument("--output", "-o", metavar="FILE",
                   help="write to a file instead of stdout")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser(
        "archive",
        help="roll the ledger forward into a smaller file",
        description="Write a new, much smaller ledger in which every "
                    "transaction on or before --through is replaced by one "
                    "summary transaction per month. Period-aligned reports "
                    "— balance sheet, income statement, cash flows, trend, "
                    "net worth, forecast, ratios — are unchanged; what is "
                    "lost is line-item detail for those months. The source "
                    "ledger is never modified and keeps the full detail.")
    p.add_argument("--through", required=True, metavar="DATE",
                   help="archive everything dated on or before DATE")
    p.add_argument("--out", "-o", metavar="FILE",
                   help="destination ledger (default: alongside the source, "
                        "named for the cutover)")
    p.add_argument("--drop-detail", action="store_true",
                   help="keep only balances, discarding the monthly flows "
                        "too. Blinds every rate, trend and forecast for the "
                        "archived span — prefer the default")
    p.add_argument("--dry-run", action="store_true",
                   help="report what would be archived and write nothing")
    p.add_argument("--force", action="store_true",
                   help="overwrite the destination if it exists")
    _add_json_arg(p)
    p.set_defaults(func=cmd_archive)

    p = sub.add_parser("backup",
                       help="consistent point-in-time copy of the ledger")
    p.add_argument("dest", nargs="?",
                   help="file or directory (default: alongside the ledger, "
                        "timestamped)")
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("restore",
                       help="rebuild a ledger from a `beans export json` file")
    p.add_argument("jsonfile", metavar="FILE",
                   help="a JSON document produced by `beans export json`")
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("completions",
                       help="print a shell completion script")
    p.add_argument("shell", choices=["bash", "zsh"])
    p.set_defaults(func=cmd_completions)

    _add_ai_parser(sub)
    _add_mcp_parser(sub)

    return parser


def _add_mcp_parser(sub) -> None:
    p_mcp = sub.add_parser(
        "mcp", help="MCP server for Claude Desktop / Claude Code (read-only)")
    mcp_sub = p_mcp.add_subparsers(dest="subcommand", metavar="subcommand")

    p = mcp_sub.add_parser(
        "run", help="run the stdio MCP server (same as the beans-mcp script)",
        epilog="Prefer the `beans-mcp` console script in host configs — it "
               "gives a stable absolute path for the wsl.exe invocation.")
    p.add_argument("--allow-writes", action="store_true",
                   help="enable mutating tools (default: off); the host still "
                        "approves each call")
    p.add_argument("--log-level", default="warning",
                   choices=["debug", "info", "warning", "error"],
                   help="stderr log verbosity (default: warning)")
    p.set_defaults(func=cmd_mcp_run)

    p = mcp_sub.add_parser(
        "doctor",
        help="diagnose the MCP/WSL setup (entry point, ledger, stdout)")
    p.set_defaults(func=cmd_mcp_doctor)


def _add_ai_group_flags(parser: argparse.ArgumentParser) -> None:
    """Flags shared by every `ai` verb, added to each subcommand via a common
    parent parser so `beans ai <verb> --provider x` works uniformly. (They
    live on the verbs rather than the bare group because argparse subparsers
    overwrite a value set before the subcommand with their own default.)"""
    parser.add_argument("--provider", choices=["anthropic", "openai"],
                        help="LLM provider (default: anthropic)")
    parser.add_argument("--model", help="model name (provider-specific)")
    parser.add_argument("--base-url", dest="base_url", metavar="URL",
                        help="API base URL; point at a local model "
                             "(e.g. Ollama) to keep data on-box")
    parser.add_argument("--dry-run", action="store_true",
                        help="show what would be sent without sending "
                             "anything to a provider")


def _add_ai_parser(sub) -> None:
    common = argparse.ArgumentParser(add_help=False)
    _add_ai_group_flags(common)

    p_ai = sub.add_parser(
        "ai",
        help="optional AI assistant (opt-in; the only networked feature)")
    p_ai.set_defaults(func=cmd_ai)
    ai_sub = p_ai.add_subparsers(dest="subcommand", metavar="subcommand")

    p = ai_sub.add_parser(
        "ask", parents=[common],
        help="ask in plain English; the agent runs read-only beans commands",
        epilog="Example: beans ai ask \"am I over budget anywhere this "
               "month?\"  (no question → interactive REPL)")
    p.add_argument("question", nargs="*",
                   help="the question (omit for an interactive session)")
    p.add_argument("--allow-writes", action="store_true",
                   help="let the agent propose writes; each is confirmed "
                        "against its exact command before running")
    p.add_argument("--explain", action="store_true",
                   help="also print the commands that ran and their JSON")
    p.set_defaults(func=cmd_ai_ask)

    p = ai_sub.add_parser(
        "review", parents=[common],
        help="a financial-analyst narrative over your statements and ratios")
    _add_period_args(p)
    p.add_argument("--compare", metavar="PERIOD",
                   help="also gather this period's income statement for "
                        "an explicit comparison")
    p.add_argument("--focus", choices=["economic", "trend"],
                   help="narrate a specific area: the economic balance "
                        "sheet, or a 12-period trend series")
    p.add_argument("--brief", action="store_true",
                   help="a 3-bullet TL;DR instead of a full briefing")
    _add_json_arg(p)
    p.set_defaults(func=cmd_ai_review)

    p = ai_sub.add_parser(
        "config", parents=[common],
        help="get/set AI provider, model, endpoint, and privacy settings")
    p.add_argument("action", choices=["get", "set", "list"])
    p.add_argument("key", nargs="?")
    p.add_argument("value", nargs="?")
    p.set_defaults(func=cmd_ai_config)


# Commands after which a "recurring rules due" reminder would be noise.
NO_REMINDER_COMMANDS = {"init", "recur", "status", "completions", None}


def _due_reminder(args) -> None:
    """One-line nudge when recurring rules are due, after any command.

    Written to stderr so piped output stays clean; never allowed to
    break the command that just succeeded.
    """
    if getattr(args, "json", False):
        return
    if getattr(args, "command", None) in NO_REMINDER_COMMANDS:
        return
    led = getattr(args, "_ledger", None)
    if led is None:
        return
    try:
        due = recurring.due_names(led, date.today())
        if due:
            print(f"({len(due)} recurring rule(s) due — "
                  "run `beans recur run`)", file=sys.stderr)
    except Exception:
        pass


def main(argv: list[str] | None = None, *, led=None, capture=None) -> int:
    """Run one beans command.

    `led`: an already-open Ledger to reuse instead of opening one from
    `--file`. When supplied, `main` leaves it open for the caller to close
    (the in-process AI tool runner passes the same ledger across many calls,
    avoiding a re-open per call).

    `capture`: an optional file-like object; when set, the command prints
    into it instead of the real stdout. Together these let a caller invoke a
    `beans` subcommand and read its JSON without spawning a subprocess. The
    plain `sys.exit(main())` entry point is unaffected.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    if led is not None:
        args._ledger = led
    if not getattr(args, "func", None):
        name = getattr(args, "command", None)
        if name is None:
            # Bare `beans`: show the dashboard when a ledger exists,
            # otherwise the help text.
            if ledger_path(args.file).exists():
                args.json = False
                args.func = cmd_status
                args.command = "status"
            else:
                parser.print_help()
                return 0
        else:
            # A group command (e.g. `beans tx`) without a subcommand.
            for action in parser._subparsers._group_actions:
                if name in action.choices:
                    action.choices[name].print_help()
                    return 2
            parser.print_help()
            return 2
    try:
        with (contextlib.redirect_stdout(capture) if capture is not None
              else contextlib.nullcontext()):
            code = args.func(args)
        if code == 0:
            _due_reminder(args)
        return code
    except BeansError as exc:
        print(f"{PROG}: error: {exc}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0
    finally:
        opened = getattr(args, "_ledger", None)
        # Only close a ledger we opened; a caller-supplied `led` is theirs.
        if opened is not None and led is None:
            opened.close()


if __name__ == "__main__":
    sys.exit(main())
