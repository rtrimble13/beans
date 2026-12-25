#!/usr/bin/env python3
"""Do the books agree with the portable book of record?

For an account the firm manages, the client's `.port` file is the record and
beans holds a copy of its value. This compares the two on one date, account by
account, from the file portable writes:

    pt --port client.port --as-of 2026-11-30 holdings --format json \\
        > holdings.json
    ./check_holdings.py holdings.json --map accounts.json \\
        --as-of 2026-11-30 -f ledger.db

The map names the beans account, or accounts, that hold each portable account:

    {"Rollover IRA": "Assets:Investments:IRA",
     "Taxable Brokerage": ["Assets:Investments:Brokerage",
                           "Liabilities:Margin Loan"]}

An account and everything under it count, and a liability counts against it.

It lists what agrees, what does not, and what is on one side only. Exit status
0 means everything agrees, and 3 means something does not. It never runs `pt`,
which owns the book of record, and it posts nothing: where an entry would close
a difference it is shown, to be posted by hand once the cause is known.
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import econ_io as eio

TOLERANCE = "1"
OFFSET = "Equity:Balance Updates"
ENTRY_CAUTION = ("find the cause first. An entry posted only to make the two "
                "agree hides the error it covers")


class BadInput(Exception):
    """The holdings file or the map cannot be used. The message says why."""


def read_holdings(text: str) -> dict:
    """The value of each account in `pt holdings --format json`.

    A line that portable could not value leaves its account without a value:
    the sum of the rest is not the account's. Operating cash is outside
    portable's total and inside the account, so the lines are added here."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BadInput(f"the holdings file is not JSON ({exc}). Write it with "
                       "`pt holdings --format json`")
    if not isinstance(data, dict) or data.get("command") != "holdings" \
            or "error" in data:
        raise BadInput("this is not the result of `pt holdings --format json`")
    body = data.get("data") or {}
    if "is_complete" not in body or not data.get("as_of"):
        raise BadInput("this holdings file is in an older format: write it "
                       "again with a current portable (holdings-2.0)")
    by = body.get("grouped_by")
    if by not in ("instrument", "account"):
        raise BadInput(f"the holdings are grouped by {by}, which loses the "
                       "accounts: leave out --by, or use --by account")
    values: dict[str, Decimal | None] = {}
    for row in body["rows"]:
        name = row["symbol"] if by == "account" else row["account"]
        value = row["market_value"]
        if value is None or values.get(name, Decimal(0)) is None:
            values[name] = None
        else:
            values[name] = values.get(name, Decimal(0)) + Decimal(value)
    unvalued: dict[str, list[str]] = {}
    for gap in body.get("unvalued", []):
        values[gap["account"]] = None
        unvalued.setdefault(gap["account"], []).append(
            f"{gap['symbol']} ({gap['code']})")
    return {"as_of": data["as_of"], "portfolio": data.get("portfolio"),
            "portable_version": data.get("portable_version"),
            "values": values, "unvalued": unvalued}


def read_map(text: str) -> dict[str, list[str]]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BadInput(f"the map is not JSON ({exc})")
    if not isinstance(data, dict) or not data:
        raise BadInput("the map must name the beans account for each portable "
                       "account")
    out = {}
    for name, accounts in data.items():
        accounts = [accounts] if isinstance(accounts, str) else accounts
        if not isinstance(accounts, list) or not accounts \
                or not all(isinstance(a, str) and a.strip() for a in accounts):
            raise BadInput(f"the map for {name!r} must be a beans account or "
                           "a list of them")
        out[name] = [a.strip().rstrip(":") for a in accounts]
    owners: list[tuple[str, str]] = [
        (account, name) for name, accounts in out.items()
        for account in accounts]
    for index, (account, name) in enumerate(owners):
        for other, whose in owners[index + 1:]:
            if _covers(account, other) or _covers(other, account):
                raise BadInput(
                    f"{account} ({name}) and {other} ({whose}) overlap: each "
                    "account is checked on its own, so give each its own "
                    "beans account")
    return out


def _covers(parent: str, account: str) -> bool:
    return (account.lower() + ":").startswith(parent.lower() + ":")


def check(holdings: dict, mapping: dict[str, list[str]], as_of: date, *,
          beans: str, ledger: str | None,
          tolerance: Decimal = Decimal(TOLERANCE),
          offset: str = OFFSET) -> dict:
    decimals = eio.read_config_meta(beans, ledger)["decimals"]
    dates_agree = holdings["as_of"] == as_of.isoformat()
    sheet = eio.run_json(["report", "balance", "--date", as_of.isoformat()],
                         beans=beans, ledger=ledger)
    known = {row["name"]: row["type"] for row in eio.run_json(
        ["account", "list", "--all"], beans=beans, ledger=ledger)}
    # Natural signs, so a liability counts against the account it finances.
    balances = {**{n: eio.dec(v) for n, v in sheet["assets"].items()},
                **{n: -eio.dec(v) for n, v in sheet["liabilities"].items()}}

    def money(value: Decimal) -> str:
        return eio.money_str(value, decimals)

    agree, differ, missing = [], [], []
    for name, accounts in mapping.items():
        absent = [a for a in accounts
                  if not any(_covers(a, each) for each in known)]
        wrong = [a for a in accounts for each, kind in known.items()
                 if _covers(a, each) and kind not in ("asset", "liability")]
        if wrong:
            raise BadInput(f"{wrong[0]} is not an asset or a debt in beans")
        if absent:
            missing.append({"portable": name, "beans": accounts,
                            "missing_from": "beans",
                            "why": f"no account {', '.join(absent)}"})
            continue
        books = sum((value for each, value in balances.items()
                     if any(_covers(a, each) for a in accounts)), Decimal(0))
        row = {"portable": name, "beans": accounts,
               "beans_balance": money(books)}
        if name not in holdings["values"]:
            missing.append({**row, "missing_from": "portable",
                            "why": "not in the holdings file. portable leaves "
                                   "out an account that holds nothing, and "
                                   "`--account` leaves out all but one"})
            continue
        value = holdings["values"][name]
        if value is None:
            differ.append({**row, "portable_value": None, "why":
                           "portable has no value for it: "
                           + ", ".join(holdings["unvalued"].get(
                               name, ["a holding could not be valued"]))})
            continue
        gap = value - books
        row.update(portable_value=money(value),
                   difference=eio.signed_str(gap, decimals))
        if abs(gap) <= tolerance:
            agree.append(row)
            continue
        differ.append(row)
        # Values from two dates say nothing about the books, and an entry
        # needs one real account to go to.
        if dates_agree and len(accounts) == 1 and accounts[0] in known:
            row["proposed_entry"] = _entry(name, accounts[0], gap, as_of,
                                           offset, offset in known, money)
    for name, value in holdings["values"].items():
        if name not in mapping:
            missing.append({"portable": name, "missing_from": "the map",
                            "portable_value": None if value is None
                            else money(value),
                            "why": "add it to the map, or say why the books "
                                   "leave it out"})
    mapped = [a for accounts in mapping.values() for a in accounts]
    out = {
        "report": "beans-economic/holdings-check",
        "as_of": as_of.isoformat(),
        "portable": {key: holdings[key] for key in
                     ("as_of", "portfolio", "portable_version")},
        "dates_agree": dates_agree,
        "tolerance": money(tolerance),
        "agree": agree, "differ": differ, "missing": missing,
        # Not a fault: most assets are not in a `.port`. Listed so that a
        # managed account left out of the map is seen.
        "assets_not_checked": [
            {"account": name, "balance": money(value)}
            for name, value in balances.items()
            if known.get(name) == "asset"
            and not any(_covers(a, name) for a in mapped)],
        "ok": dates_agree and not differ and not missing,
    }
    if not dates_agree:
        out["date_note"] = (
            f"portable's values are as of {holdings['as_of']} and the books "
            f"were read as of {as_of}. Write the holdings file again with "
            f"`pt --as-of {as_of}`: until then no account here is agreed.")
    if any("proposed_entry" in row for row in differ):
        out["entries_note"] = ENTRY_CAUTION
    return out


def _entry(name: str, account: str, gap: Decimal, as_of: date, offset: str,
           offset_exists: bool, money) -> dict:
    """The entry that would close the difference. Shown, never posted."""
    command = ["beans", "tx", "add", "--date", as_of.isoformat(), "--desc",
               f"Value of {name} per portable", "--post", account, money(gap),
               "--post", offset]
    out = {"date": as_of.isoformat(), "postings": [
        {"account": account, "amount": money(gap)},
        {"account": offset, "amount": money(-gap)}],
        "command": shlex.join(command), "posted": False}
    if not offset_exists:
        out["first"] = shlex.join(
            ["beans", "account", "add", offset, "--type", "equity"])
    return out


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compare beans balances with portable's holdings. Posts "
                    "nothing.")
    parser.add_argument("holdings", metavar="HOLDINGS.json",
                        help="the output of `pt holdings --format json`")
    parser.add_argument("--map", required=True, metavar="PATH",
                        help="JSON: portable account -> beans account(s)")
    parser.add_argument("--as-of", required=True, metavar="YYYY-MM-DD",
                        type=date.fromisoformat,
                        help="the date both should be read on")
    parser.add_argument("--tolerance", default=TOLERANCE, metavar="AMOUNT",
                        help="largest difference that passes (default: 1)")
    parser.add_argument("--offset", default=OFFSET, metavar="ACCOUNT",
                        help="equity account for the proposed entries "
                             f"(default: {OFFSET})")
    parser.add_argument("-f", "--ledger", metavar="PATH", help="ledger file")
    parser.add_argument("--beans", default="beans", help="beans executable")
    parser.add_argument("-o", "--out", metavar="PATH",
                        help="write the result here; an existing file is "
                             "never overwritten")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        result = check(
            read_holdings(Path(args.holdings).read_text(encoding="utf-8")),
            read_map(Path(args.map).read_text(encoding="utf-8")), args.as_of,
            beans=args.beans, ledger=args.ledger,
            tolerance=eio.dec(args.tolerance), offset=args.offset)
        text = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
        if args.out:
            eio.write_new({args.out: text})
        else:
            print(text, end="")
    except (BadInput, eio.WouldOverwrite, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except eio.BeansCommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{len(result['agree'])} agree, {len(result['differ'])} differ, "
          f"{len(result['missing'])} on one side only", file=sys.stderr)
    if not result["dates_agree"]:
        print(f"warning: {result['date_note']}", file=sys.stderr)
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
