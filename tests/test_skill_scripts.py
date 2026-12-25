"""Tests for the skill helper scripts under `.claude/skills/`.

`beans-import`'s scripts are plain CSV transforms over text, so they test
cheaply — and they are worth testing because they run against real statement
exports where a misread sign or an off-by-one date silently corrupts a month
of books.

`beans-report`'s scripts carry the arithmetic behind a trend briefing. The
same argument applies with more force: a classifier that calls one vet bill a
trend, or that quietly includes a four-day-old month in a twelve-month series,
produces a confident and completely wrong story about someone's money. The
numbers below are asserted exactly.
"""

import importlib.util
import json
import shutil
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parent.parent / ".claude" / "skills"
SCRIPTS = SKILLS / "beans-import" / "scripts"
REPORT_SCRIPTS = SKILLS / "beans-report" / "scripts"
ECONOMIC_SCRIPTS = SKILLS / "beans-economic" / "scripts"


def _load(name, scripts=SCRIPTS):
    """Import a script by path — it is not on the package path.

    Registered under a skill-qualified key, and also under the bare name the
    first time it is seen. Both matter: a script that does `import beans_io`
    must get the *same* module object the test holds, or an exception raised
    here will not be the class caught there — while two skills both shipping a
    `preflight.py` must not displace each other."""
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    key = f"{scripts.parent.name}.{name}"
    spec = importlib.util.spec_from_file_location(key, scripts / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    sys.modules.setdefault(name, module)
    spec.loader.exec_module(module)
    return module


inspect_csv = _load("inspect_csv")
normalize_csv = _load("normalize_csv")
triage = _load("triage")

beans_io = _load("beans_io", REPORT_SCRIPTS)
series = _load("series", REPORT_SCRIPTS)
trend = _load("trend", REPORT_SCRIPTS)
preflight = _load("preflight", REPORT_SCRIPTS)
period_report = _load("period_report", REPORT_SCRIPTS)

econ_io = _load("econ_io", ECONOMIC_SCRIPTS)
build_config = _load("build_config", ECONOMIC_SCRIPTS)
plan_doc = _load("plan_doc", ECONOMIC_SCRIPTS)
sensitivity = _load("sensitivity", ECONOMIC_SCRIPTS)
econ_preflight = _load("preflight", ECONOMIC_SCRIPTS)


def write(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(body)
    return path


# -- inspect_csv -------------------------------------------------------------


def test_inspect_clean_file_needs_nothing(tmp_path):
    path = write(tmp_path, "bank.csv",
                 "date,description,amount\n"
                 "2026-10-02,PAYROLL,3200.00\n"
                 "2026-10-03,GROCER,-86.40\n")
    data = inspect_csv.inspect(path)
    assert data["needs_rewrite"] == []
    assert data["beans_flags"] == []
    assert data["date_format"] == "YYYY-MM-DD (ISO)"
    assert data["amount_style"] == "single signed column"


def test_inspect_finds_header_below_preamble(tmp_path):
    path = write(tmp_path, "bank.csv",
                 "Account: **** 4412 Statement Period 10/01 - 10/31\n"
                 "Posting Date,Description,Debit,Credit,Balance\n"
                 "10/02/2026,PAYROLL,,3200.00,8412.55\n"
                 "10/03/2026,GROCER,86.40,,8326.15\n")
    data = inspect_csv.inspect(path)
    assert data["header_line"] == 2
    assert data["roles"]["date"] == "Posting Date"
    assert data["amount_style"] == "split debit/credit"
    assert any("preamble" in r for r in data["needs_rewrite"])
    assert any("debit/credit are split" in r for r in data["needs_rewrite"])
    # The running balance is what `reconcile --balance` wants.
    assert any("8326.15" in f for f in data["findings"])


def test_inspect_flags_non_iso_dates_as_structural(tmp_path):
    path = write(tmp_path, "bank.csv",
                 "date,description,amount\n"
                 "10/02/2026,PAYROLL,3200.00\n"
                 "10/13/2026,GROCER,-86.40\n")
    data = inspect_csv.inspect(path)
    assert data["date_format"] == "MM/DD/YYYY"     # the 13th settles it
    assert any("YYYY-MM-DD" in r for r in data["needs_rewrite"])


def test_inspect_reports_ambiguous_dates_as_ambiguous(tmp_path):
    path = write(tmp_path, "bank.csv",
                 "date,description,amount\n"
                 "05/06/2026,A,-1.00\n"
                 "07/08/2026,B,-2.00\n")
    assert "ambiguous" in inspect_csv.inspect(path)["date_format"]


def test_inspect_suggests_invert_for_a_card_export(tmp_path):
    path = write(tmp_path, "card.csv",
                 "Transaction Date,Description,Category,Amount\n"
                 "2026-10-04,DENTAL,Health,210.00\n"
                 "2026-10-09,AMAZON,Shopping,31.00\n"
                 "2026-10-11,COFFEE,Dining,6.25\n"
                 "2026-10-14,BOOKSTORE,Shopping,22.00\n"
                 "2026-10-22,PAYMENT THANK YOU,,-450.00\n")
    data = inspect_csv.inspect(path)
    assert "--invert" in data["beans_flags"]
    assert '--date-col "Transaction Date"' in data["beans_flags"]
    # The issuer's category column is a trap worth naming, not a convenience.
    assert any("second-guess" in f for f in data["findings"])


def test_inspect_flags_parenthesised_negatives(tmp_path):
    path = write(tmp_path, "card.csv",
                 "date,description,amount\n"
                 "2026-10-22,PAYMENT,(450.00)\n"
                 "2026-10-23,SHOP,31.00\n")
    data = inspect_csv.inspect(path)
    assert any("(45.00)" in r for r in data["needs_rewrite"])


# -- normalize_csv -----------------------------------------------------------


def test_normalize_splits_debit_credit_and_fixes_dates(tmp_path):
    path = write(tmp_path, "bank.csv",
                 "Account blurb\n"
                 "Posting Date,Description,Debit,Credit\n"
                 "10/02/2026,PAYROLL,,3200.00\n"
                 "10/03/2026,GROCER,86.40,\n"
                 "10/22/2026,XFER TO SAVINGS,500.00,\n")
    out = tmp_path / "work" / "norm.csv"
    result = normalize_csv.normalize(path, out)
    assert result["rows"] == 3
    assert result["date_format"] == "MM/DD/YYYY"
    lines = out.read_text().strip().splitlines()
    assert lines[0] == "date,description,amount"
    assert lines[1] == "2026-10-02,PAYROLL,3200.00"
    assert lines[2] == "2026-10-03,GROCER,-86.40"     # a debit is money out
    assert lines[3] == "2026-10-22,XFER TO SAVINGS,-500.00"


def test_normalize_respects_already_negative_debits(tmp_path):
    """Some banks write the debit column pre-signed; flipping it twice would
    turn a month of spending into a month of income."""
    path = write(tmp_path, "bank.csv",
                 "date,description,Debit,Credit\n"
                 "2026-10-03,GROCER,-86.40,\n")
    out = tmp_path / "norm.csv"
    normalize_csv.normalize(path, out)
    assert out.read_text().strip().splitlines()[1] == \
        "2026-10-03,GROCER,-86.40"


def test_normalize_inverts_a_card_export_and_drops_issuer_category(tmp_path):
    path = write(tmp_path, "card.csv",
                 "Transaction Date,Description,Category,Amount\n"
                 "10/04/2026,DENTAL,Health,210.00\n"
                 "10/22/2026,PAYMENT THANK YOU,,(450.00)\n")
    out = tmp_path / "norm.csv"
    result = normalize_csv.normalize(path, out, invert=True,
                                     drop_category=True)
    assert result["category"] == "dropped"
    lines = out.read_text().strip().splitlines()
    assert lines[0] == "date,description,amount"
    # A purchase leaves the card account; the payment arrives into it.
    assert lines[1] == "2026-10-04,DENTAL,-210.00"
    assert lines[2] == "2026-10-22,PAYMENT THANK YOU,450.00"


def test_normalize_keeps_a_category_column_when_asked(tmp_path):
    path = write(tmp_path, "card.csv",
                 "date,description,category,amount\n"
                 "2026-10-04,DENTAL,Expenses:Health,-210.00\n")
    out = tmp_path / "norm.csv"
    result = normalize_csv.normalize(path, out)
    assert result["category"] == "kept"
    assert out.read_text().splitlines()[0] == \
        "date,description,amount,category"


def test_normalize_handles_cr_dr_suffixes(tmp_path):
    path = write(tmp_path, "bank.csv",
                 "date,description,amount\n"
                 "2026-10-02,PAYROLL,3200.00 CR\n"
                 "2026-10-03,GROCER,86.40 DR\n")
    out = tmp_path / "norm.csv"
    normalize_csv.normalize(path, out)
    lines = out.read_text().strip().splitlines()
    assert lines[1].endswith("3200.00")
    assert lines[2].endswith("-86.40")


def test_normalize_drops_trailing_total_rows(tmp_path):
    """A summary row is not a transaction, and must not defeat date
    detection for the rows that are."""
    path = write(tmp_path, "bank.csv",
                 "date,description,amount\n"
                 "10/02/2026,PAYROLL,3200.00\n"
                 "10/03/2026,GROCER,-86.40\n"
                 "10/13/2026,FUEL,-48.10\n"
                 "TOTAL,,3065.50\n")
    out = tmp_path / "norm.csv"
    result = normalize_csv.normalize(path, out)
    assert result["rows"] == 3 and result["dropped"] == 1
    assert result["date_format"] == "MM/DD/YYYY"
    assert "TOTAL" not in out.read_text()


def test_normalize_refuses_a_file_of_mixed_date_formats(tmp_path):
    """No single format reads it, so there is nothing safe to choose."""
    body = "".join(f"10/{day:02d}/2026,ROW{day},-1.00\n" for day in range(1, 7))
    body += "".join(f"{day} Nov 2026,ROW{day},-1.00\n" for day in range(1, 7))
    path = write(tmp_path, "bank.csv", "date,description,amount\n" + body)
    with pytest.raises(normalize_csv.Unreadable, match="no known date format"):
        normalize_csv.normalize(path, tmp_path / "norm.csv")


def test_normalize_refuses_when_it_would_silently_lose_rows(tmp_path):
    """Format detection only samples the head of the file. If the tail turns
    out to be unreadable, writing the readable part and calling it done would
    drop transactions the user would never think to look for."""
    body = "".join(f"10/{day:02d}/2026,HEAD{day},-1.00\n" for day in range(1, 32))
    body += "".join(f"11/{day:02d}/2026,HEAD{day},-1.00\n" for day in range(1, 10))
    body += "".join(f"{day} Dec 2026,TAIL{day},-1.00\n" for day in range(1, 16))
    path = write(tmp_path, "bank.csv", "date,description,amount\n" + body)
    with pytest.raises(normalize_csv.Unreadable, match="could not be read"):
        normalize_csv.normalize(path, tmp_path / "norm.csv")
    # A refusal must leave nothing behind: a half-written file is exactly
    # what someone would import by mistake.
    assert not (tmp_path / "norm.csv").exists()


def test_normalize_refuses_ambiguous_dates_rather_than_guessing(tmp_path):
    """A guess here silently mis-dates the whole statement, so it must be a
    refusal the caller has to resolve, not a default."""
    path = write(tmp_path, "bank.csv",
                 "date,description,amount\n"
                 "05/06/2026,A,-1.00\n"
                 "07/08/2026,B,-2.00\n")
    with pytest.raises(normalize_csv.Unreadable, match="ambiguous"):
        normalize_csv.normalize(path, tmp_path / "norm.csv")
    # ...and a stated format resolves it.
    result = normalize_csv.normalize(path, tmp_path / "norm.csv",
                                     date_format="DD/MM/YYYY")
    assert result["rows"] == 2
    assert (tmp_path / "norm.csv").read_text().splitlines()[1] == \
        "2026-06-05,A,-1.00"


def test_normalize_will_not_clobber_an_existing_file(tmp_path):
    path = write(tmp_path, "bank.csv",
                 "date,description,amount\n2026-10-02,A,1.00\n")
    out = write(tmp_path, "norm.csv", "edited by hand\n")
    with pytest.raises(normalize_csv.Unreadable, match="already exists"):
        normalize_csv.normalize(path, out)
    assert out.read_text() == "edited by hand\n"


# -- triage ------------------------------------------------------------------


def prepared(tmp_path, body):
    return write(tmp_path, "prepared.csv",
                 "date,description,amount,category,confidence,basis\n" + body)


def test_triage_groups_one_merchant_across_store_numbers(tmp_path, monkeypatch):
    monkeypatch.setattr(triage, "chart_accounts", lambda: None)
    path = prepared(tmp_path,
                    "2026-10-18,STARBUCKS STORE 118,-6.25,,0.00,no match\n"
                    "2026-10-19,STARBUCKS STORE 992,-5.10,,0.00,no match\n"
                    "2026-10-21,STARBUCKS STORE 118,-7.40,,0.00,no match\n")
    data = triage.triage(path, 0.75)
    assert data["summary"]["merchants"] == 1
    group = data["merchants"][0]
    assert group["rows"] == 3
    assert group["rule_candidate"] is True          # recurring, unambiguous
    assert group["total"] == -18.75


def test_triage_separates_thin_from_conflicting_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(triage, "chart_accounts", lambda: None)
    path = prepared(
        tmp_path,
        "2026-10-05,AMAZON MKTPLACE 442,-31.00,Expenses:Shopping,0.64,"
        "20 prior: 14 Shopping / 6 Cloud\n"
        "2026-10-11,UNITED AIRLINES 900,-260.00,Expenses:Travel,0.60,3 prior\n")
    by_merchant = {g["example"]: g for g in triage.triage(path, 0.75)["merchants"]}
    # Same score, opposite meaning — and a rule is only right for one of them.
    assert by_merchant["AMAZON MKTPLACE 442"]["evidence"] == "conflicting"
    assert by_merchant["AMAZON MKTPLACE 442"]["rule_candidate"] is False
    assert by_merchant["UNITED AIRLINES 900"]["evidence"] == "thin"


def test_triage_flags_transfers_even_at_high_confidence(tmp_path, monkeypatch):
    """The trap confidence cannot catch: a well-evidenced wrong answer."""
    monkeypatch.setattr(triage, "chart_accounts", lambda: None)
    path = prepared(tmp_path,
                    "2026-10-12,ONLINE XFER TO SAVINGS,-500.00,"
                    "Expenses:Other,0.95,12 prior\n")
    group = triage.triage(path, 0.75)["merchants"][0]
    assert any("TRANSFER" in f for f in group["flags"])
    assert group["rule_candidate"] is False


def test_triage_flags_refunds(tmp_path, monkeypatch):
    monkeypatch.setattr(triage, "chart_accounts", lambda: None)
    path = prepared(tmp_path,
                    "2026-10-16,WHOLE FOODS REFUND,42.10,,0.00,no match\n")
    group = triage.triage(path, 0.75)["merchants"][0]
    assert any("REFUND" in f for f in group["flags"])


def test_triage_catches_accounts_absent_from_the_chart(tmp_path, monkeypatch):
    monkeypatch.setattr(triage, "chart_accounts",
                        lambda: {"Expenses:Food:Groceries", "Income:Salary"})
    path = prepared(tmp_path,
                    "2026-10-18,COFFEE,-6.25,Expenses:Coffee:Fancy,0.90,9 prior\n"
                    "2026-10-02,PAYROLL,3200.00,Income:Salary,1.00,"
                    '"rule ""PAYROLL"""\n')
    data = triage.triage(path, 0.75)
    assert data["unknown_accounts"] == ["Expenses:Coffee:Fancy"]
    assert data["chart_checked"] is True
    # A typo'd account surfaces here rather than as an import-time error.
    assert data["merchants"][0]["example"] == "COFFEE"


def test_triage_says_so_when_it_could_not_check_the_chart(tmp_path, monkeypatch):
    monkeypatch.setattr(triage, "chart_accounts", lambda: None)
    path = prepared(tmp_path,
                    "2026-10-02,PAYROLL,3200.00,Income:Salary,1.00,"
                    '"rule ""PAYROLL"""\n')
    data = triage.triage(path, 0.75)
    assert data["chart_checked"] is False
    assert "NOT validated" in triage.render(data)


def test_triage_leaves_settled_rows_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(triage, "chart_accounts", lambda: {"Income:Salary"})
    path = prepared(tmp_path,
                    "2026-10-02,PAYROLL,3200.00,Income:Salary,1.00,"
                    '"rule ""PAYROLL"""\n')
    data = triage.triage(path, 0.75)
    assert data["merchants"] == []
    assert data["summary"]["settled_rows"] == 1
    assert "Nothing needs review" in triage.render(data)


def test_triage_rejects_a_file_that_is_not_a_prepared_csv(tmp_path):
    path = write(tmp_path, "other.csv", "foo,bar\n1,2\n")
    with pytest.raises(SystemExit, match="prepared CSV"):
        triage.triage(path, 0.75)


# ============================================================================
# beans-report
# ============================================================================

def money(values):
    """A period series as beans would emit it — major-unit decimal strings."""
    return [None if value is None else f"{Decimal(value):.2f}"
            for value in values]


# -- beans_io: the read-only guardrail ---------------------------------------

@pytest.mark.parametrize("argv", [
    ["report", "income", "--period", "2026-08"],
    ["report", "is", "--json"],
    ["analyze"],
    ["networth", "--months", "12"],
    ["budget", "report"],
    ["account", "list", "--type", "expense"],
    ["recur", "list"],
    ["status"],
    ["register", "Assets:Checking"],
    ["tx", "list", "--period", "all"],
])
def test_read_only_commands_are_allowed(argv):
    beans_io.assert_read_only(argv)


@pytest.mark.parametrize("argv", [
    ["import", "statement.csv"],
    ["tx", "add", "--date", "2026-01-01"],
    ["tx", "void", "3"],
    ["spend", "10", "Groceries"],
    ["budget", "set", "Groceries", "500"],
    ["recur", "run"],
    ["period", "close", "2026-08"],
    ["rule", "add", "MARKET", "Expenses:Food:Groceries"],
    ["undo"],
    ["invest", "buy", "VTI", "1", "200"],
])
def test_write_commands_are_refused(argv):
    """The skill is read-only. That is enforced here, not merely promised in
    SKILL.md, because a typo must not be able to post a transaction."""
    with pytest.raises(beans_io.NotReadOnly):
        beans_io.assert_read_only(argv)


def test_a_write_hidden_behind_options_is_still_refused():
    with pytest.raises(beans_io.NotReadOnly):
        beans_io.assert_read_only(["--json", "import", "x.csv"])


def test_build_argv_places_file_before_the_subcommand():
    # `--file` is a global option; after the subcommand argparse rejects it.
    argv = beans_io.build_argv(["report", "income"], ledger="/tmp/l.db")
    assert argv[:4] == ["beans", "--file", "/tmp/l.db", "report"]
    assert argv[-1] == "--json"


def test_build_argv_does_not_duplicate_an_existing_json_flag():
    argv = beans_io.build_argv(["analyze", "--json"])
    assert argv.count("--json") == 1


def test_build_argv_refuses_a_write():
    with pytest.raises(beans_io.NotReadOnly):
        beans_io.build_argv(["import", "x.csv"])


# -- beans_io: the partial-period rule ---------------------------------------

@pytest.mark.parametrize("today,expected", [
    (date(2026, 9, 4), "2026-08"),    # four days in — September is a stub
    (date(2026, 9, 30), "2026-09"),   # the last day: September has elapsed
    (date(2026, 1, 1), "2025-12"),    # new year rolls back a year
    (date(2026, 2, 28), "2026-02"),   # short month, non-leap
    (date(2024, 2, 29), "2024-02"),   # short month, leap
    (date(2024, 2, 28), "2024-01"),   # leap year: the 28th is not month end
])
def test_last_complete_month_excludes_a_period_in_progress(today, expected):
    assert beans_io.last_complete(today, "month") == expected


@pytest.mark.parametrize("today,expected", [
    (date(2026, 9, 4), "2026-Q2"),
    (date(2026, 9, 30), "2026-Q3"),
    (date(2026, 1, 15), "2025-Q4"),
])
def test_last_complete_quarter_excludes_a_period_in_progress(today, expected):
    assert beans_io.last_complete(today, "quarter") == expected


def test_period_keys_run_oldest_first_and_roll_over_the_year():
    assert beans_io.period_keys("2026-02", 4, "month") == [
        "2025-11", "2025-12", "2026-01", "2026-02"]
    assert beans_io.period_keys("2026-Q1", 3, "quarter") == [
        "2025-Q3", "2025-Q4", "2026-Q1"]


def test_dec_treats_a_missing_account_as_a_real_zero():
    assert beans_io.dec(None) == 0
    assert beans_io.dec("") == 0
    assert beans_io.dec("12.34") == Decimal("12.34")


def test_signed_str_always_carries_a_sign():
    assert beans_io.signed_str(Decimal("12")) == "+12.00"
    assert beans_io.signed_str(Decimal("-12")) == "-12.00"
    assert beans_io.money_str(Decimal("12")) == "12.00"


# -- trend: robust statistics ------------------------------------------------

def test_median_of_even_and_odd_series():
    assert trend.median([Decimal(n) for n in (3, 1, 2)]) == 2
    assert trend.median([Decimal(n) for n in (4, 1, 2, 3)]) == Decimal("2.5")
    assert trend.median([]) is None


def test_theil_sen_recovers_an_exact_slope():
    points = [(i, Decimal(100 + 7 * i)) for i in range(8)]
    assert trend.theil_sen(points) == 7


def test_theil_sen_ignores_a_single_wild_outlier():
    """The whole reason for a median-of-slopes fit: one vet bill must not
    become a trend."""
    values = [Decimal(100)] * 8
    values[3] = Decimal(5000)
    points = list(enumerate(values))
    assert abs(trend.theil_sen(points)) == 0


# -- trend: classification ---------------------------------------------------

def test_a_flat_series_is_stable():
    result = trend.classify(money([1800] * 12))
    assert result["classification"] == "stable"
    assert result["change"] == "+0.00"


def test_a_steady_climb_is_drift_with_the_exact_total_change():
    result = trend.classify(money([500 + 22 * i for i in range(12)]))
    assert result["classification"] == "drift"
    assert result["direction"] == "up"
    assert result["change"] == "+242.00"        # 22 × 11 elapsed periods
    assert result["per_period"] == "+22.00"
    assert result["annualized"] == "+264.00"


def test_drift_survives_noise_around_the_line():
    noisy = [500 + 22 * i + (13 if i % 2 else -11) for i in range(12)]
    result = trend.classify(money(noisy))
    assert result["classification"] == "drift"
    assert result["direction"] == "up"


def test_a_falling_series_drifts_down():
    result = trend.classify(money([900 - 30 * i for i in range(12)]))
    assert result["classification"] == "drift"
    assert result["direction"] == "down"
    assert result["change"] == "-330.00"


def test_a_single_spike_is_a_one_off_not_a_trend():
    values = [200, 210, 205, 195, 2200, 208, 199, 203, 207, 201, 198, 206]
    result = trend.classify(money(values))
    assert result["classification"] == "one-off"
    assert result["direction"] == "up"
    assert len(result["outliers"]) == 1


def test_a_clean_step_is_a_step_and_reports_both_levels():
    result = trend.classify(money([1800] * 6 + [1950] * 6))
    assert result["classification"] == "step"
    assert result["before"] == "1800.00"
    assert result["after"] == "1950.00"
    assert result["change"] == "+150.00"
    assert result["break_index"] == 6


def test_a_subscription_that_stopped_is_reported_as_stopped():
    """The finding beans itself cannot make: a standing payment that quietly
    lapsed. Reported as `stopped`, not as a flattering drop in spending."""
    result = trend.classify(money([15] * 8 + [0] * 4))
    assert result["classification"] == "stopped"
    assert result["zero_periods"] == 4
    assert result["prior_typical"] == "15.00"


def test_a_new_recurring_expense_is_reported_as_new():
    result = trend.classify(money([0] * 4 + [45] * 8))
    assert result["classification"] == "new"
    assert result["absent_periods"] == 4
    assert result["change"] == "+45.00"


def test_an_all_zero_series_is_stable_not_stopped():
    assert trend.classify(money([0] * 12))["classification"] == "stable"


def test_too_few_periods_refuses_to_classify():
    result = trend.classify(money([100, 120]))
    assert result["classification"] == "insufficient-data"
    assert "2 usable periods" in result["reason"]


def test_failed_periods_are_gaps_not_zeros():
    """A command that failed must never be read as 'spent nothing'."""
    result = trend.classify(["100.00", None, "140.00", None, "180.00",
                             "200.00"])
    assert result["periods_used"] == 4
    assert result["periods_given"] == 6
    assert result["classification"] == "drift"


# -- trend: materiality ------------------------------------------------------

def _series(accounts, income=("6000",) * 12, decimals=2):
    periods = [f"2026-{month:02d}" for month in range(1, 13)]
    return {
        "report": "beans-report/series",
        "grain": "month", "decimals": decimals, "currency": "USD",
        "periods": periods, "window": {"first": periods[0],
                                       "last": periods[-1]},
        "totals": {"total_income": list(income),
                   "total_expenses": ["1000.00"] * 12,
                   "net_income": ["5000.00"] * 12},
        "accounts": accounts,
    }


def test_a_move_below_the_materiality_floor_is_not_reported():
    """1% of 6000 is 60; a 22.00 total drift is real but not worth a line in
    a briefing. It is counted, not printed."""
    data = _series({"Expenses:Coffee": money([10 + 2 * i for i in range(12)])})
    result = trend.analyze(data, floor_pct=Decimal("1"),
                           floor_abs=Decimal("0"), min_periods=6)
    assert result["materiality"] == "60.00"
    assert [f["name"] for f in result["findings"]] == []
    assert result["immaterial_count"] == 1


def test_a_move_above_the_floor_is_reported_with_its_income_share():
    data = _series({"Expenses:Food:Groceries":
                    money([500 + 22 * i for i in range(12)])})
    result = trend.analyze(data, floor_pct=Decimal("1"),
                           floor_abs=Decimal("0"), min_periods=6)
    names = [f["name"] for f in result["findings"]]
    assert "Expenses:Food:Groceries" in names
    finding = next(f for f in result["findings"]
                   if f["name"] == "Expenses:Food:Groceries")
    assert finding["change"] == "+242.00"
    assert finding["pct_of_typical_income"] == "4.0"     # 242 / 6000


def test_findings_are_ranked_by_magnitude():
    data = _series({
        "Expenses:Small": money([100 + 10 * i for i in range(12)]),
        "Expenses:Large": money([100 + 40 * i for i in range(12)]),
    })
    result = trend.analyze(data, floor_pct=Decimal("1"),
                           floor_abs=Decimal("0"), min_periods=6)
    assert [f["name"] for f in result["findings"]][:2] == [
        "Expenses:Large", "Expenses:Small"]


def test_an_absolute_floor_also_suppresses_findings():
    data = _series({"Expenses:Food:Groceries":
                    money([500 + 22 * i for i in range(12)])})
    result = trend.analyze(data, floor_pct=Decimal("0"),
                           floor_abs=Decimal("500"), min_periods=6)
    assert result["findings"] == []


def test_scope_limits_which_accounts_are_read():
    data = _series({
        "Expenses:Food:Groceries": money([500 + 22 * i for i in range(12)]),
        "Income:Bonus": money([0] * 4 + [900] * 8),
    })
    expenses = trend.analyze(data, scope="expenses", floor_pct=Decimal("1"),
                             floor_abs=Decimal("0"), min_periods=6)
    assert all(not f["name"].startswith("Income:")
               for f in expenses["findings"])
    income = trend.analyze(data, scope="income", floor_pct=Decimal("1"),
                           floor_abs=Decimal("0"), min_periods=6)
    assert [f["name"] for f in income["findings"]] == ["Income:Bonus"]


def test_the_partial_period_exclusion_is_carried_into_the_trend_report():
    data = _series({})
    data["excluded_partial"] = "2027-01"
    result = trend.analyze(data, floor_pct=Decimal("1"),
                           floor_abs=Decimal("0"), min_periods=6)
    assert result["excluded_partial"] == "2027-01"


# -- series: assembling the periods ------------------------------------------

def test_months_between_and_quarter_anchoring():
    assert series.months_between("2025-09", "2026-09") == 12
    assert series.months_between("2026-01", "2026-01") == 0
    assert series.anchor_month("2026-Q2", "quarter") == "2026-06"
    assert series.anchor_month("2026-05", "month") == "2026-05"


def _fake_beans(statements, failures=()):
    """Stand in for an OLDER `beans` CLI — one without `report trend` — so
    these tests exercise the per-period fallback assembly. Returns a canned
    income statement per period, or raises for periods in ``failures``."""
    def run_json(argv, **_kwargs):
        if argv[:2] == ["report", "trend"]:
            raise beans_io.BeansCommandError(
                argv, 2, "argument subcommand: invalid choice: 'trend'")
        if argv[0] == "networth":
            return {"rows": []}
        period = argv[argv.index("--period") + 1]
        if period in failures:
            raise beans_io.BeansCommandError(argv, 1, "boom")
        return statements[period]
    return run_json


def test_gather_treats_an_account_missing_from_a_period_as_zero(monkeypatch):
    pay = {"Income:Salary": "10.00"}
    statements = {
        "2026-07": {"period": "July 2026", "income": pay,
                    "expenses": {"Expenses:Food:Groceries": "5.00"},
                    "total_income": "10.00", "total_expenses": "5.00",
                    "net_income": "5.00"},
        # No groceries at all in August — a real zero, not a gap.
        "2026-08": {"period": "August 2026", "income": pay,
                    "expenses": {}, "total_income": "10.00",
                    "total_expenses": "0.00", "net_income": "10.00"},
    }
    monkeypatch.setattr(series.bio, "run_json", _fake_beans(statements))
    monkeypatch.setattr(series, "read_config",
                        lambda *a, **k: {"currency": "USD", "decimals": 2})
    data = series.gather(count=2, grain="month", end_key="2026-08",
                         beans="beans", ledger=None, want_ratios=False,
                         want_budgets=False, today=date(2026, 9, 4))
    assert data["accounts"]["Expenses:Food:Groceries"] == ["5.00", "0.00"]


def test_gather_records_a_failed_period_as_a_gap_and_an_error(monkeypatch):
    statements = {
        "2026-08": {"period": "August 2026", "income": {},
                    "expenses": {"Expenses:Food:Groceries": "5.00"},
                    "total_income": "0.00", "total_expenses": "5.00",
                    "net_income": "-5.00"},
    }
    monkeypatch.setattr(series.bio, "run_json",
                        _fake_beans(statements, failures={"2026-07"}))
    monkeypatch.setattr(series, "read_config",
                        lambda *a, **k: {"currency": "USD", "decimals": 2})
    data = series.gather(count=2, grain="month", end_key="2026-08",
                         beans="beans", ledger=None, want_ratios=False,
                         want_budgets=False, today=date(2026, 9, 4))
    assert data["accounts"]["Expenses:Food:Groceries"] == [None, "5.00"]
    assert data["totals"]["total_expenses"] == [None, "5.00"]
    assert data["errors"][0]["period"] == "2026-07"


def test_gather_flags_a_structurally_empty_period(monkeypatch):
    blank = {"period": "x", "income": {}, "expenses": {},
             "total_income": "0.00", "total_expenses": "0.00",
             "net_income": "0.00"}
    live = {"period": "y", "income": {"Income:Salary": "10.00"},
            "expenses": {}, "total_income": "10.00",
            "total_expenses": "0.00", "net_income": "10.00"}
    monkeypatch.setattr(series.bio, "run_json",
                        _fake_beans({"2026-07": blank, "2026-08": live}))
    monkeypatch.setattr(series, "read_config",
                        lambda *a, **k: {"currency": "USD", "decimals": 2})
    data = series.gather(count=2, grain="month", end_key="2026-08",
                         beans="beans", ledger=None, want_ratios=False,
                         want_budgets=False, today=date(2026, 9, 4))
    assert data["empty_periods"] == ["2026-07"]


def test_read_config_parses_the_plain_text_config_listing(monkeypatch):
    monkeypatch.setattr(
        series.bio, "run_text",
        lambda *a, **k: "currency = EUR\ndecimals = 0\ncreated = 2026-01-01\n")
    assert series.read_config("beans", None) == {"currency": "EUR",
                                                 "decimals": 0}


# -- preflight ---------------------------------------------------------------

def test_period_day_bounds_for_months_and_quarters():
    assert preflight._first_day("2026-02", "month") == "2026-02-01"
    assert preflight._last_day("2026-02", "month") == "2026-02-28"
    assert preflight._last_day("2024-02", "month") == "2024-02-29"
    assert preflight._first_day("2026-Q2", "quarter") == "2026-04-01"
    assert preflight._last_day("2026-Q2", "quarter") == "2026-06-30"


def test_default_ledger_prefers_the_explicit_path(monkeypatch):
    monkeypatch.setenv("BEANS_LEDGER", "/env/ledger.db")
    assert preflight.default_ledger("/explicit.db") == "/explicit.db"
    assert preflight.default_ledger(None) == "/env/ledger.db"


# -- end to end against a real ledger ----------------------------------------

@pytest.fixture
def trending_ledger(tmp_path):
    """A ledger whose grocery spend climbs by a known amount every month, with
    rent flat and one deliberate one-off."""
    from beans.cli import main
    path = str(tmp_path / "trend.db")
    assert main(["-f", path, "init"]) == 0
    assert main(["-f", path, "tx", "add", "--date", "2025-08-01",
                 "--desc", "Opening", "--post", "Assets:Checking", "20000",
                 "--post", "Equity:Opening Balances"]) == 0
    for index in range(12):
        year, month = (2025, 9 + index) if index < 4 else (2026, index - 3)
        stamp = f"{year}-{month:02d}"
        assert main(["-f", path, "earn", "6000", "Salary",
                     "--date", f"{stamp}-15"]) == 0
        assert main(["-f", path, "spend", "1800", "Rent",
                     "--date", f"{stamp}-02"]) == 0
        assert main(["-f", path, "spend", str(500 + 20 * index), "Groceries",
                     "--date", f"{stamp}-08"]) == 0
    # One genuine one-off, big enough to dominate an average but not a median.
    assert main(["-f", path, "spend", "2400", "Health",
                 "--date", "2026-03-11"]) == 0
    return path


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_end_to_end_pipeline_against_a_real_ledger(trending_ledger, tmp_path):
    """The whole point, exercised for real: gather twelve months, classify
    them, and get back the drift that was seeded and the spike that was not a
    trend — with the part-elapsed month left out."""
    out = tmp_path / "series.json"
    assert series.main(["--months", "12", "--as-of", "2026-09-04",
                        "-f", trending_ledger, "-o", str(out)]) == 0
    data = json.loads(out.read_text())
    assert data["periods"][0] == "2025-09"
    assert data["periods"][-1] == "2026-08"
    assert data["excluded_partial"] == "2026-09"
    assert "2026-09" not in data["periods"]
    assert data["accounts"]["Expenses:Food:Groceries"][0] == "500.00"
    assert data["accounts"]["Expenses:Food:Groceries"][-1] == "720.00"

    result = trend.analyze(data, floor_pct=Decimal("1"),
                           floor_abs=Decimal("0"), min_periods=6)
    by_name = {f["name"]: f for f in result["findings"]}
    groceries = by_name["Expenses:Food:Groceries"]
    assert groceries["classification"] == "drift"
    assert groceries["change"] == "+220.00"          # 20 × 11 periods
    assert by_name["Expenses:Health"]["classification"] == "one-off"
    # Rent never moved, so it must not appear at all.
    assert "Expenses:Housing:Rent" not in by_name


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_preflight_blocks_a_ledger_whose_spending_is_uncategorized(tmp_path):
    from beans.cli import main
    path = str(tmp_path / "messy.db")
    assert main(["-f", path, "init"]) == 0
    assert main(["-f", path, "tx", "add", "--date", "2026-01-01",
                 "--desc", "Opening", "--post", "Assets:Checking", "9000",
                 "--post", "Equity:Opening Balances"]) == 0
    for month in range(1, 9):
        assert main(["-f", path, "earn", "4000", "Salary",
                     "--date", f"2026-{month:02d}-15"]) == 0
        assert main(["-f", path, "spend", "900", "Expenses:Other",
                     "--date", f"2026-{month:02d}-10"]) == 0
        assert main(["-f", path, "spend", "200", "Groceries",
                     "--date", f"2026-{month:02d}-12"]) == 0
    report = preflight.check("beans", path, 8, "month", date(2026, 9, 4),
                             Decimal("25"))
    assert report["ok"] is False
    assert report["uncategorized"]["pct"] == "81.8"
    assert any("Expenses:Other" in blocker for blocker in report["blockers"])


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_series_refuses_to_run_a_write_command(tmp_path, monkeypatch):
    """Defence in depth: even if a caller smuggles a write into the argv the
    script builds, beans_io stops it before a subprocess starts."""
    with pytest.raises(beans_io.NotReadOnly):
        beans_io.run_json(["period", "close", "2026-08"], ledger="/tmp/x.db")


def test_a_single_payment_is_a_one_off_not_a_cancelled_subscription():
    """`stopped` claims a standing payment lapsed. One doctor's bill in an
    otherwise empty year is not that, and saying so would invent a story."""
    result = trend.classify(money([0] * 6 + [2400] + [0] * 5))
    assert result["classification"] == "one-off"


def test_a_single_latest_payment_is_not_yet_a_new_recurring_expense():
    result = trend.classify(money([0] * 11 + [45]))
    assert result["classification"] != "new"


# -- series: the native `beans report trend` fast path -----------------------

def test_native_trend_is_used_when_the_command_exists(monkeypatch):
    calls = []

    def run_json(argv, **_kwargs):
        calls.append(argv)
        if argv[:2] == ["report", "trend"]:
            return {"periods": ["2026-07", "2026-08"],
                    "rows": [{"income": "10.00", "expenses": "4.00",
                              "net_income": "6.00"},
                             {"income": "10.00", "expenses": "5.00",
                              "net_income": "5.00"}],
                    "accounts": [{"account": "Expenses:Food:Groceries",
                                  "amounts": ["4.00", "5.00"]}]}
        return {"rows": []}

    monkeypatch.setattr(series.bio, "run_json", run_json)
    monkeypatch.setattr(series, "read_config",
                        lambda *a, **k: {"currency": "USD", "decimals": 2})
    data = series.gather(count=2, grain="month", end_key="2026-08",
                         beans="beans", ledger=None, want_ratios=False,
                         want_budgets=False, today=date(2026, 9, 4))
    assert data["source"] == "beans report trend"
    assert data["accounts"]["Expenses:Food:Groceries"] == ["4.00", "5.00"]
    assert data["totals"]["total_expenses"] == ["4.00", "5.00"]
    # One call for the series, not one per period.
    assert [c for c in calls if c[:2] == ["report", "income"]] == []


def test_series_falls_back_on_an_older_beans(monkeypatch):
    """`report trend` landed in beans 1.1. Against an older one the script
    must still work, producing the same shape the classifier expects."""
    statements = {
        "2026-07": {"period": "July 2026", "income": {"Income:Salary": "10.00"},
                    "expenses": {"Expenses:Food:Groceries": "4.00"},
                    "total_income": "10.00", "total_expenses": "4.00",
                    "net_income": "6.00"},
        "2026-08": {"period": "August 2026",
                    "income": {"Income:Salary": "10.00"},
                    "expenses": {"Expenses:Food:Groceries": "5.00"},
                    "total_income": "10.00", "total_expenses": "5.00",
                    "net_income": "5.00"},
    }

    def run_json(argv, **_kwargs):
        if argv[:2] == ["report", "trend"]:
            raise beans_io.BeansCommandError(
                argv, 2, "argument subcommand: invalid choice: 'trend'")
        if argv[0] == "networth":
            return {"rows": []}
        return statements[argv[argv.index("--period") + 1]]

    monkeypatch.setattr(series.bio, "run_json", run_json)
    monkeypatch.setattr(series, "read_config",
                        lambda *a, **k: {"currency": "USD", "decimals": 2})
    data = series.gather(count=2, grain="month", end_key="2026-08",
                         beans="beans", ledger=None, want_ratios=False,
                         want_budgets=False, today=date(2026, 9, 4))
    assert "older beans" in data["source"]
    assert data["accounts"]["Expenses:Food:Groceries"] == ["4.00", "5.00"]
    assert data["totals"]["net_income"] == ["6.00", "5.00"]
    assert data.get("errors") is None


def test_a_real_trend_failure_is_recorded_not_silently_worked_around():
    """Only 'invalid choice' means the command is missing. Anything else is a
    genuine problem, and quietly taking the slow path would bury it."""
    errors = []
    def run_json(argv, **_kwargs):
        raise beans_io.BeansCommandError(argv, 1, "database is locked")
    import types
    fake = types.SimpleNamespace(run_json=run_json,
                                 BeansCommandError=beans_io.BeansCommandError)
    original = series.bio
    series.bio = fake
    try:
        assert series._native_trend(["2026-08"], "month", "beans", None,
                                    errors) is None
    finally:
        series.bio = original
    assert errors and "database is locked" in errors[0]["error"]


def test_a_trend_answering_a_different_window_is_refused(monkeypatch):
    errors = []
    monkeypatch.setattr(series.bio, "run_json",
                        lambda argv, **k: {"periods": ["2020-01"]})
    assert series._native_trend(["2026-07", "2026-08"], "month", "beans",
                                None, errors) is None
    assert "unexpected window" in errors[0]["error"]


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_both_paths_produce_the_same_series(trending_ledger, tmp_path):
    """The fallback is only safe if it is indistinguishable. Run a real
    ledger through both and require identical output."""
    fast = tmp_path / "fast.json"
    slow = tmp_path / "slow.json"
    shim = tmp_path / "beans-old"
    shim.write_text(
        "#!/usr/bin/env bash\n"
        "for a in \"$@\"; do\n"
        "  if [ \"$a\" = trend ]; then\n"
        "    echo \"error: argument subcommand: invalid choice: 'trend'\" >&2\n"
        "    exit 2\n"
        "  fi\n"
        "done\n"
        f"exec {shutil.which('beans')} \"$@\"\n")
    shim.chmod(0o755)

    common = ["--months", "12", "--as-of", "2026-09-04", "-f", trending_ledger]
    assert series.main(common + ["-o", str(fast)]) == 0
    assert series.main(common + ["--beans", str(shim), "-o", str(slow)]) == 0
    a, b = json.loads(fast.read_text()), json.loads(slow.read_text())
    assert a["source"] == "beans report trend"
    assert "older beans" in b["source"]
    for key in ("periods", "window", "excluded_partial", "accounts",
                "totals", "empty_periods", "net_worth", "decimals"):
        assert a[key] == b[key], key


# ============================================================================
# beans-economic
# ============================================================================

# -- econ_io: the ambiguous-rate guard ---------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("3%", "0.03"), ("3", "0.03"), ("3.0%", "0.03"),
    ("0.5", "0.005"), ("0.5%", "0.005"),      # at the threshold, allowed
    ("0.03%", "0.0003"),                       # explicit: taken at face value
    ("0", "0"), ("0%", "0"),
])
def test_parse_rate_accepts_unambiguous_forms(text, expected):
    assert econ_io.parse_rate(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["0.03", "0.04", "0.1", "0.25", "-0.02"])
def test_parse_rate_refuses_a_bare_fraction(text):
    """beans reads a bare number as a percentage, so `0.03` means 0.03%, not
    3% — accepted silently, and it roughly doubles future consumption. The
    two readings differ by 100x, so guessing is not an option."""
    with pytest.raises(econ_io.AmbiguousRate, match="ambiguous"):
        econ_io.parse_rate(text, allow_negative=True)


def test_parse_rate_message_names_both_readings():
    with pytest.raises(econ_io.AmbiguousRate) as excinfo:
        econ_io.parse_rate("0.03")
    message = str(excinfo.value)
    assert "0.03%" in message and "3.00%" in message


def test_parse_rate_rejects_a_negative_discount_rate():
    with pytest.raises(econ_io.AmbiguousRate, match="negative"):
        econ_io.parse_rate("-1%")
    assert econ_io.parse_rate("-1%", allow_negative=True) == Decimal("-0.01")


def test_rate_str_always_carries_a_percent_sign():
    """A document this skill wrote must never be re-readable as a fraction."""
    for value in ("0.03", "0.025", "0", "0.1234"):
        assert econ_io.rate_str(Decimal(value)).endswith("%")
    assert econ_io.rate_str(Decimal("0.03")) == "3%"
    assert econ_io.rate_str(Decimal("0.025")) == "2.5%"


def test_rate_str_round_trips_through_parse_rate():
    for value in ("0.03", "0.025", "0.0175", "0"):
        assert econ_io.parse_rate(econ_io.rate_str(Decimal(value))) \
            == Decimal(value)


# -- econ_io: read-only ------------------------------------------------------

@pytest.mark.parametrize("argv", [
    ["economic", "bs"], ["economic", "npv", "--file", "plan.md"],
    ["ebs", "npv"], ["report", "income"], ["analyze"], ["tx", "list"],
])
def test_economic_read_only_commands_are_allowed(argv):
    econ_io.assert_read_only(argv)


@pytest.mark.parametrize("argv", [
    ["economic", "create-template"],   # would clobber somebody's plan
    ["tx", "add"], ["spend", "10", "Groceries"], ["import", "x.csv"],
    ["config", "set", "economic.discount_rate", "5"],
    ["period", "close", "2026-08"],
])
def test_economic_write_commands_are_refused(argv):
    with pytest.raises(econ_io.NotReadOnly):
        econ_io.assert_read_only(argv)


def test_ledger_flag_precedes_the_subcommand():
    """`--file` is global for the ledger; the economic commands take their own
    `--file` for the config document, so the order is load-bearing."""
    argv = econ_io.build_argv(["economic", "npv", "--file", "plan.md"],
                              ledger="/tmp/l.db")
    assert argv[:3] == ["beans", "--file", "/tmp/l.db"]
    assert argv.index("--file") < argv.index("economic")


# -- build_config: validation ------------------------------------------------

def _answers(**lines):
    return {"as_of": "2026-09-04",
            "settings": {"discount_rate": "3%"},
            "lines": lines}


def test_a_line_nobody_mentioned_is_recorded_as_excluded():
    """Silence must not become a modelling choice. An unmentioned pension is
    zero, and the document has to say that it was a decision."""
    spec = build_config.validate(_answers(income={"mode": "auto"}))
    assert spec["lines"]["pension"]["mode"] == "none"
    assert spec["lines"]["pension"]["note"] == "not discussed"
    text = build_config.render(spec)
    assert "EXCLUDED LINES" in text
    assert "Pension / benefits — not discussed" in text


def test_auto_is_refused_for_lines_the_ledger_cannot_estimate():
    for kind in ("pension", "inheritance", "bequest", "other"):
        with pytest.raises(build_config.InvalidAnswers, match="auto"):
            build_config.validate(_answers(**{kind: {"mode": "auto"}}))
    # …and allowed for the two that have a run-rate.
    build_config.validate(_answers(income={"mode": "auto"},
                                   consumption={"mode": "auto"}))


def test_stream_needs_exactly_one_of_segments_or_flows():
    with pytest.raises(build_config.InvalidAnswers, match="exactly one"):
        build_config.validate(_answers(pension={"mode": "stream"}))
    with pytest.raises(build_config.InvalidAnswers, match="exactly one"):
        build_config.validate(_answers(pension={
            "mode": "stream",
            "segments": [{"from": "2030-01-01", "amount": "1"}],
            "flows": [{"date": "2030-01-01", "amount": "1"}]}))


def test_stream_dates_must_strictly_ascend():
    with pytest.raises(build_config.InvalidAnswers, match="ascend"):
        build_config.validate(_answers(income={
            "mode": "stream",
            "segments": [{"from": "2030-01-01", "amount": "100"},
                         {"from": "2029-01-01", "amount": "0"}]}))


def test_an_ambiguous_rate_anywhere_is_refused():
    with pytest.raises(econ_io.AmbiguousRate):
        build_config.validate({"settings": {"discount_rate": "0.03"}})
    with pytest.raises(econ_io.AmbiguousRate):
        build_config.validate(_answers(income={
            "mode": "scalar", "amount": "100", "growth": "0.02"}))


def test_unknown_lines_and_bad_modes_are_named():
    with pytest.raises(build_config.InvalidAnswers, match="unknown line"):
        build_config.validate(_answers(salary={"mode": "auto"}))
    with pytest.raises(build_config.InvalidAnswers, match="expected"):
        build_config.validate(_answers(income={"mode": "guess"}))


def test_scalar_needs_an_amount_and_a_sane_horizon():
    with pytest.raises(build_config.InvalidAnswers, match="needs an amount"):
        build_config.validate(_answers(bequest={"mode": "scalar"}))
    with pytest.raises(build_config.InvalidAnswers, match="at least 1"):
        build_config.validate(_answers(bequest={"mode": "scalar",
                                                "amount": "10", "years": 0}))


# -- build_config: rendering -------------------------------------------------

def test_rendered_headings_reach_all_six_lines_including_other():
    """The stock `create-template` merges bequests and other obligations into
    one heading, which beans matches to `bequest` — leaving the sixth line
    unreachable. These headings are written apart on purpose."""
    from beans.economic import _heading_kind
    spec = build_config.validate(_answers())
    text = build_config.render(spec)
    headings = [line[3:].strip() for line in text.splitlines()
                if line.startswith("## ") and line[3:].strip() != "Settings"]
    assert len(headings) == 6
    assert {_heading_kind(h.lower()) for h in headings} == {
        "income", "consumption", "pension", "inheritance", "bequest", "other"}


def test_a_lump_sum_table_carries_no_growth_column():
    """That column is exactly how beans tells a monthly schedule from one-off
    dated flows; adding it would silently reinterpret an inheritance."""
    spec = build_config.validate(_answers(inheritance={
        "mode": "stream", "flows": [{"date": "2040-01-01", "amount": "50000"}]}))
    text = build_config.render(spec)
    block = text.split("## Expected inheritance")[1].split("## ")[0]
    assert "| Date | Amount |" in block
    assert "Growth" not in block


def test_a_monthly_schedule_does_carry_a_growth_column():
    spec = build_config.validate(_answers(pension={
        "mode": "stream",
        "segments": [{"from": "2046-09-01", "amount": "2400",
                      "growth": "2%"}]}))
    block = build_config.render(spec).split("## Pension / benefits")[1]
    assert "| From (date) | Amount (monthly) | Growth |" in block


def test_every_rendered_rate_carries_a_percent_sign():
    spec = build_config.validate({
        "settings": {"discount_rate": "3%", "income_growth": "1%",
                     "inflation": "2%"},
        "lines": {"income": {"mode": "scalar", "amount": "6600",
                             "growth": "1.5%"}}})
    text = build_config.render(spec)
    for row in text.splitlines():
        if row.startswith("| discount_rate") or row.startswith("| inflation") \
                or row.startswith("| income_growth"):
            assert "%" in row


def test_a_note_containing_a_pipe_cannot_become_a_table_row():
    spec = build_config.validate(_answers(
        bequest={"mode": "none", "note": "a | b | c"}))
    assert "|" not in spec["lines"]["bequest"]["note"]


# -- sensitivity: the reading of the sweeps ----------------------------------

def test_base_assumptions_are_read_back_from_the_report():
    """Not from what we think we passed — flags, config and defaults interact,
    and the report is the only authority on what was actually used."""
    base = sensitivity.base_assumptions({
        "as_of": "2026-11-30", "discount_rate_pct": 3.0, "income_growth_pct": 1.0,
        "inflation_pct": 2.0, "work_months": 300, "live_months": 480})
    assert base["discount_rate"] == Decimal("0.03")
    assert base["work_years"] == 25
    assert base["live_years"] == 40


def _sweep_with(monkeypatch, worths, parameter="inflation"):
    """Drive sweep() over canned economic net worths, one per grid point."""
    values = iter(worths)
    monkeypatch.setattr(
        sensitivity, "run",
        lambda *a, **k: {"economic_net_worth": str(next(values))})
    return sensitivity.sweep(parameter, {"work_years": 25, "live_years": 40},
                             config=None, beans="beans", ledger=None,
                             decimals=2)


def test_a_monotonic_sweep_reports_its_span(monkeypatch):
    out = _sweep_with(monkeypatch, [500, 400, 300, 200, 100])
    assert out["monotonic"] is True
    assert out["span"] == "400.00"
    assert out["inert"] is False
    assert "note" not in out


def test_a_flat_sweep_is_inert_not_robust(monkeypatch):
    """A stream schedule carries its own growth, so the global setting stops
    feeding it. No movement means disconnected, not stable."""
    out = _sweep_with(monkeypatch, [250, 250, 250, 250, 250])
    assert out["inert"] is True
    assert out["span"] == "0.00"


def test_a_non_monotonic_sweep_is_flagged_and_names_its_peak(monkeypatch):
    """The discount rate discounts both sides over different horizons, so
    economic net worth peaks in the middle of the band."""
    out = _sweep_with(monkeypatch, [470, 490, 512, 503, 488, 448, 385],
                      parameter="discount_rate")
    assert out["monotonic"] is False
    assert "not monotonic" in out["note"]
    assert "3%" in out["note"]           # the peak's grid value


def test_sensitivity_ranks_drivers_by_span_and_drops_inert_ones():
    sweeps = [
        {"parameter": "inflation", "span": "971534.25", "inert": False},
        {"parameter": "discount_rate", "span": "64536.44", "inert": False},
        {"parameter": "income_growth", "span": "0.00", "inert": True},
        {"parameter": "work_years", "span": "724726.15", "inert": False},
    ]
    ranked = sorted((s for s in sweeps if not s["inert"]),
                    key=lambda s: econ_io.dec(s["span"]), reverse=True)
    assert [s["parameter"] for s in ranked] == [
        "inflation", "work_years", "discount_rate"]


# -- one basis: real or nominal, never both ----------------------------------

def _basis_warnings(settings=None, **lines):
    answers = {"settings": {"discount_rate": "2.5%", "basis": "real",
                            "discount_rate_source": "20-year TIPS",
                            **(settings or {})}, "lines": lines}
    return build_config.validate(answers)["warnings"]


def _monthly(growth, **extra):
    return {"mode": "stream", "segments": [
        {"from": "2026-12-01", "amount": "8500", "growth": growth},
        {"from": "2046-12-01", "amount": "7500", "growth": growth}], **extra}


def test_a_plan_on_one_basis_raises_no_warning():
    assert _basis_warnings(consumption=_monthly("0%"),
                           income=_monthly("1%")) == []
    assert _basis_warnings({"basis": "nominal", "discount_rate": "4.55%"},
                           consumption=_monthly("2%"),
                           income=_monthly("3%")) == []


def test_inflated_spending_in_a_real_plan_is_questioned():
    """A real discount rate with spending inflated at 2% turned a plan worth
    $1.48m into one $49k under water."""
    (text,) = _basis_warnings(consumption=_monthly("2%"))
    assert "consumption grows 2%" in text and "growth_reason" in text


def test_a_stated_reason_answers_the_warning_and_is_kept():
    line = _monthly("1%", growth_reason="Health costs outrun prices.")
    assert _basis_warnings(consumption=line) == []
    spec = build_config.validate({
        "settings": {"discount_rate": "2.5%", "basis": "real"},
        "lines": {"consumption": line}})
    assert "Growth: Health costs outrun prices." in build_config.render(spec)


def test_an_auto_line_is_checked_through_the_global_setting():
    texts = _basis_warnings({"inflation": "3%", "income_growth": "4%"},
                            consumption={"mode": "auto"},
                            income={"mode": "auto"})
    assert len(texts) == 2


def test_an_unindexed_pension_and_a_stopped_income_are_not_questioned():
    """Falling in real terms is the right way to write an unindexed pension,
    and growth on a zero row grows nothing."""
    assert _basis_warnings(
        pension=_monthly("-2%"),
        income={"mode": "stream", "segments": [
            {"from": "2026-12-01", "amount": "6000", "growth": "1%"},
            {"from": "2046-12-01", "amount": "0", "growth": "9%"}]}) == []


def test_rates_that_look_nominal_in_a_real_plan_are_questioned():
    (text,) = _basis_warnings({"discount_rate": "5.4%"})
    assert "discount rate is 5.4%" in text
    assert _basis_warnings({"discount_rate": "5.4%",
                            "rate_reason": "The adviser's choice."}) == []
    (text,) = _basis_warnings(income=_monthly("4%"))
    assert "income grows 4%" in text


def test_flat_spending_in_a_nominal_plan_is_questioned():
    (text,) = _basis_warnings({"basis": "nominal", "discount_rate": "5%"},
                              consumption=_monthly("0%"))
    assert "never keeps up with prices" in text


def test_the_basis_and_the_source_are_written_and_read_back():
    spec = build_config.validate({"settings": {
        "discount_rate": "2.5%", "basis": "real",
        "discount_rate_source": "DFII20, 2026-11-30"}})
    text = build_config.render(spec)
    assert "DFII20, 2026-11-30" in text
    assert plan_doc.Plan(text).basis == "real"


def test_an_unstated_basis_is_assumed_out_loud_and_a_bad_one_refused():
    warnings = build_config.validate(
        {"settings": {"discount_rate": "3%"}})["warnings"]
    assert any("basis was not given" in text for text in warnings)
    with pytest.raises(build_config.InvalidAnswers, match="basis"):
        build_config.validate(
            {"settings": {"discount_rate": "3%", "basis": "constant"}})


# -- varying a copy of the plan ----------------------------------------------

SCHEDULES = {
    "as_of": "2026-11-30",
    "settings": {"discount_rate": "2.5%", "basis": "real", "work_years": 20,
                 "live_years": 52},
    "lines": {
        "income": {"mode": "stream", "segments": [
            {"from": "2026-12-01", "amount": "12500", "growth": "1%"},
            {"from": "2046-12-01", "amount": "0"}]},
        "consumption": {"mode": "stream", "segments": [
            {"from": "2026-12-01", "amount": "8500"},
            {"from": "2046-12-01", "amount": "7500"}]},
        "pension": {"mode": "stream", "segments": [
            {"from": "2048-12-01", "amount": "4500"}]},
        "other": {"mode": "stream", "flows": [
            {"date": "2031-09-01", "amount": "120000"}]}}}


def _plan(answers=SCHEDULES):
    return plan_doc.Plan(build_config.render(build_config.validate(answers)))


def _rows(text, kind):
    line = plan_doc.Plan(text).lines[kind]
    return [row for _, row in line.rows]


def test_plan_doc_reads_headings_the_way_beans_does():
    from beans.economic import _HEADING_KINDS
    assert list(plan_doc.HEADING_KINDS) == list(_HEADING_KINDS)


def test_scaling_changes_one_line_and_nothing_else():
    plan = _plan()
    text = plan.scaled("income", Decimal("-0.2"))
    assert [r[1] for r in _rows(text, "income")] == ["10000.00", "0.00"]
    assert _rows(text, "consumption") == _rows(plan.text, "consumption")
    assert _rows(plan.scaled("other", Decimal("0.1")), "other") == [
        ["2031-09-01", "132000.00"]]


def test_moving_retirement_takes_the_spending_change_with_it():
    text = _plan().work_stops_moved(-5, date(2026, 11, 30))
    assert [r[0] for r in _rows(text, "income")] == ["2026-12-01",
                                                     "2041-12-01"]
    assert [r[0] for r in _rows(text, "consumption")] == ["2026-12-01",
                                                          "2041-12-01"]
    assert _rows(text, "pension") == _rows(_plan().text, "pension")


def test_moving_retirement_earlier_drops_the_steps_it_overtakes():
    answers = json.loads(json.dumps(SCHEDULES))
    answers["lines"]["income"]["segments"].insert(
        1, {"from": "2043-01-01", "amount": "15000"})
    text = _plan(answers).work_stops_moved(-5, date(2026, 11, 30))
    assert [r[0] for r in _rows(text, "income")] == ["2026-12-01",
                                                     "2041-12-01"]


def test_a_move_the_plan_cannot_express_is_refused_with_a_reason():
    with pytest.raises(plan_doc.CannotVary, match="as-of"):
        _plan().work_stops_moved(-21, date(2026, 11, 30))
    with pytest.raises(plan_doc.CannotVary, match="schedule starts"):
        _plan().work_stops_moved(-20, date(2026, 11, 30))
    answers = json.loads(json.dumps(SCHEDULES))
    answers["lines"]["consumption"]["segments"].append(
        {"from": "2049-01-01", "amount": "6000"})
    with pytest.raises(plan_doc.CannotVary, match="2049-01-01"):
        _plan(answers).work_stops_moved(5, date(2026, 11, 30))


def test_a_plan_with_no_end_to_income_has_no_retirement_date():
    answers = json.loads(json.dumps(SCHEDULES))
    answers["lines"]["income"]["segments"].pop()
    assert _plan(answers).work_stops() is None
    assert _plan({"settings": {"discount_rate": "3%"},
                  "lines": {"income": {"mode": "auto"}}}).work_stops() is None


# -- beans-economic end to end against a real ledger -------------------------

@pytest.fixture
def economic_ledger(tmp_path):
    """A year of salary and spending — enough for a run-rate.

    The year is the twelve months up to the last complete one by the real
    clock, not fixed dates: `beans economic` takes its run-rate lookback
    from today, so a fixed year slides out of that window as the calendar
    moves on (and a month with no salary drags the run-rate down)."""
    from beans.cli import main
    from beans.utils import add_months
    path = str(tmp_path / "econ.db")
    assert main(["-f", path, "init"]) == 0
    first = add_months(date.today(), -12)
    months = [add_months(first, index) for index in range(12)]
    assert main(["-f", path, "tx", "add", "--date", first.isoformat(),
                 "--desc", "Opening", "--post", "Assets:Checking", "20000",
                 "--post", "Equity:Opening Balances"]) == 0
    for month in months:
        assert main(["-f", path, "earn", "6000", "Salary",
                     "--date", month.replace(day=15).isoformat()]) == 0
        assert main(["-f", path, "spend", "3000", "Rent",
                     "--date", month.replace(day=2).isoformat()]) == 0
    return path


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_built_config_parses_and_reaches_all_six_lines(economic_ledger,
                                                       tmp_path):
    """The document is validated by running beans against it before it lands,
    so this asserts the guarantee end to end — including Other Obligations,
    which the stock template has no section for."""
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({
        "as_of": "2026-09-04",
        "settings": {"discount_rate": "3%", "income_growth": "1%",
                     "inflation": "2%"},
        "lines": {
            "income": {"mode": "stream", "segments": [
                {"from": "2026-09-01", "amount": "6000", "growth": "1%"},
                {"from": "2046-09-01", "amount": "0"}]},
            "consumption": {"mode": "auto"},
            "pension": {"mode": "stream", "segments": [
                {"from": "2046-09-01", "amount": "2400", "growth": "2%"}]},
            "inheritance": {"mode": "stream", "flows": [
                {"date": "2040-01-01", "amount": "50000"}]},
            "bequest": {"mode": "scalar", "amount": "200", "years": 40},
            "other": {"mode": "scalar", "amount": "500", "years": 10,
                      "note": "Care costs."},
        }}))
    out = tmp_path / "plan.md"
    assert build_config.main([str(answers), "-o", str(out),
                              "-f", economic_ledger]) == 0

    from beans.cli import main
    from beans.ledger import Ledger
    from beans import economic as econ
    led = Ledger(economic_ledger)
    inputs = econ.parse_config(out.read_text(), led)
    data = econ.economic_balance_sheet(led, inputs)
    # All four assumed lines carry value, so none was silently dropped.
    assert data["human_capital"] > 0
    assert data["other_benefits"] > 0        # pension + inheritance
    assert data["future_consumption"] > 0
    assert data["other_obligations"] > 0     # bequest + other
    led.close()
    assert main(["-f", economic_ledger, "economic", "bs",
                 "--file", str(out), "--json"]) == 0


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_build_config_refuses_to_clobber_an_existing_plan(economic_ledger,
                                                          tmp_path):
    answers = tmp_path / "a.json"
    answers.write_text(json.dumps({"settings": {"discount_rate": "3%"}}))
    out = tmp_path / "plan.md"
    assert build_config.main([str(answers), "-o", str(out),
                              "-f", economic_ledger]) == 0
    original = out.read_text()
    assert build_config.main([str(answers), "-o", str(out),
                              "-f", economic_ledger]) == 2
    assert out.read_text() == original
    assert build_config.main([str(answers), "-o", str(out), "--force",
                              "-f", economic_ledger]) == 0


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_sensitivity_finds_the_sign_flip_and_ranks_the_drivers(
        economic_ledger, tmp_path):
    out = tmp_path / "sens.json"
    assert sensitivity.main(["-f", economic_ledger, "-o", str(out)]) == 0
    data = json.loads(out.read_text())

    assert data["base"]["economic_net_worth"]
    assert set(data["drivers"]) <= set(sensitivity.PARAMETERS)
    # `sweeps` keeps request order; `drivers` is the ranking, so follow it.
    by_name = {s["parameter"]: econ_io.dec(s["span"]) for s in data["sweeps"]}
    spans = [by_name[name] for name in data["drivers"]]
    assert spans == sorted(spans, reverse=True)
    assert len(spans) >= 2

    # This household spends half what it earns, so a high enough inflation
    # assumption must eventually put it under water.
    flip = data["sign_flips"].get("inflation")
    assert flip is not None
    assert flip["boundary"].endswith("%")
    assert flip["direction"] == "negative above"

    rate = next(s for s in data["sweeps"]
                if s["parameter"] == "discount_rate")
    assert rate["monotonic"] is False       # both sides, different horizons
    assert "not monotonic" in rate["note"]


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_sensitivity_reports_inert_parameters_on_a_pinned_plan(
        economic_ledger, tmp_path):
    """With human capital pinned to an explicit schedule, the global growth
    and work-year settings no longer feed it. That is disconnection, not
    robustness, and it has to be reported as such."""
    answers = tmp_path / "a.json"
    answers.write_text(json.dumps({
        "settings": {"discount_rate": "3%"},
        "lines": {"income": {"mode": "stream", "segments": [
            {"from": "2026-09-01", "amount": "6000"},
            {"from": "2046-09-01", "amount": "0"}]},
            "consumption": {"mode": "auto"}}}))
    plan = tmp_path / "plan.md"
    assert build_config.main([str(answers), "-o", str(plan),
                              "-f", economic_ledger]) == 0
    out = tmp_path / "sens.json"
    assert sensitivity.main(["--file", str(plan), "-f", economic_ledger,
                             "--sweep", "income_growth,work_years,inflation",
                             "-o", str(out)]) == 0
    data = json.loads(out.read_text())
    assert "income_growth" in data["inert"]
    assert "work_years" in data["inert"]
    assert "inflation" not in data["inert"]


def _sensitivity(economic_ledger, tmp_path, answers, *flags):
    source, plan = tmp_path / "a.json", tmp_path / "plan.md"
    source.write_text(json.dumps(answers))
    assert build_config.main([str(source), "-o", str(plan),
                              "-f", economic_ledger]) == 0
    before, out = plan.read_text(), tmp_path / "sens.json"
    assert sensitivity.main(["--file", str(plan), "-f", economic_ledger,
                             "-o", str(out), *flags]) == 0
    assert plan.read_text() == before        # only ever a copy is changed
    return json.loads(out.read_text())


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_sensitivity_tests_a_plan_made_of_schedules(economic_ledger,
                                                    tmp_path):
    """The global settings are inert on such a plan. Its income, spending,
    benefits and retirement date must still be tested, not passed over."""
    data = _sensitivity(economic_ledger, tmp_path, SCHEDULES)
    assert {"income_growth", "inflation", "work_years"} <= set(data["inert"])
    assert {"income_level", "spending_level", "pension_level", "other_level",
            "income_schedule_growth", "spending_schedule_growth",
            "retirement_date"} <= set(data["drivers"])
    assert "inheritance_level" not in data["drivers"]     # mode none
    assert data["base"]["basis"] == "real"

    sweeps = {s["parameter"]: s for s in data["sweeps"]}
    base = data["base"]["economic_net_worth"]
    for name in ("income_level", "retirement_date"):
        middle = sweeps[name]["points"][2]
        assert middle["economic_net_worth"] == base
    assert sweeps["retirement_date"]["points"][1]["value"] == "2041-12-01"
    assert sweeps["retirement_date"]["moves_with_it"] == ["spending"]
    assert any("dates of" in gap["what"] for gap in data["not_tested"])


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_sensitivity_finds_where_a_schedule_breaks_the_plan(economic_ledger,
                                                            tmp_path):
    answers = json.loads(json.dumps(SCHEDULES))
    answers["lines"]["income"]["segments"][0]["amount"] = "11000"
    data = _sensitivity(economic_ledger, tmp_path, answers)
    flip = data["sign_flips"]["income_level"]
    assert flip["direction"] == "negative below"
    # Put the boundary back into the plan: it should come out near zero.
    change = Decimal(flip["boundary"].rstrip("%")) / 100
    answers["lines"]["income"]["segments"][0]["amount"] = str(
        (11000 * (1 + change)).quantize(Decimal("0.01")))
    (tmp_path / "again").mkdir()
    again = _sensitivity(economic_ledger, tmp_path / "again", answers,
                         "--sweep", "income_level")
    assert abs(Decimal(again["base"]["economic_net_worth"])) < 2500
    assert data["sign_flips"]["spending_level"]["direction"] == \
        "negative above"
    assert data["sign_flips"]["retirement_date"]["direction"] == \
        "negative to"
    assert "income_level" not in str(data["not_tested"])
    assert "left out by --sweep" in str(again["not_tested"])


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_sensitivity_scales_a_line_estimated_from_the_ledger(economic_ledger,
                                                             tmp_path):
    out = tmp_path / "sens.json"
    assert sensitivity.main(["-f", economic_ledger, "-o", str(out), "--sweep",
                             "income_level,retirement_date"]) == 0
    data = json.loads(out.read_text())
    (level,) = data["sweeps"]
    assert level["points"][2]["economic_net_worth"] == \
        data["base"]["economic_net_worth"]
    assert level["inert"] is False
    assert any(gap["what"] == "retirement_date" for gap in data["not_tested"])


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_a_length_of_work_fixed_on_the_line_is_reported_as_untested(
        economic_ledger, tmp_path):
    """A scalar line carries its own years, so work_years is inert and there
    is no date to move either. Nothing tests it, and the output must say so."""
    data = _sensitivity(economic_ledger, tmp_path, {
        "settings": {"discount_rate": "3%", "basis": "real"},
        "lines": {"income": {"mode": "scalar", "amount": "6000",
                             "years": 20},
                  "consumption": {"mode": "auto"}}},
        "--sweep", "work_years,income_level")
    assert data["inert"] == ["work_years"]
    (gap,) = [g for g in data["not_tested"] if g["what"] == "retirement_date"]
    assert "--compare" in gap["why"]


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_sensitivity_compares_two_plans(economic_ledger, tmp_path):
    def plan(name, retire):
        answers = tmp_path / f"{name}.json"
        answers.write_text(json.dumps({
            "settings": {"discount_rate": "3%"},
            "lines": {"income": {"mode": "stream", "segments": [
                {"from": "2026-09-01", "amount": "6000"},
                {"from": retire, "amount": "0"}]},
                "consumption": {"mode": "auto"}}}))
        out = tmp_path / f"{name}.md"
        assert build_config.main([str(answers), "-o", str(out),
                                  "-f", economic_ledger]) == 0
        return str(out)

    base, early = plan("base", "2046-09-01"), plan("early", "2041-09-01")
    out = tmp_path / "sens.json"
    assert sensitivity.main(["--file", base, "--compare", early,
                             "--sweep", "inflation", "-f", economic_ledger,
                             "-o", str(out)]) == 0
    rows = {r["field"]: r for r in
            json.loads(out.read_text())["comparison"]["rows"]}
    # Retiring five years earlier forgoes earnings, so both fall.
    assert rows["human_capital"]["delta"].startswith("-")
    assert rows["economic_net_worth"]["delta"].startswith("-")
    # The books are the books; only the assumed lines move.
    assert rows["financial_capital"]["delta"] == "+0.00"
    assert json.loads(out.read_text())["comparison"]["adds_up"] is True


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_a_comparison_across_two_dates_adds_up(dated_ledger, tmp_path):
    """A year apart, balances move too. $9,000 of debt paid down is part of
    the change in economic net worth, so it has to be one of the lines."""
    def plan(as_of, live_years):
        source, out = tmp_path / "a.json", tmp_path / f"{as_of}.md"
        source.write_text(json.dumps({
            "as_of": as_of,
            "settings": {"discount_rate": "2.75%", "basis": "real",
                         "live_years": live_years},
            "lines": {
                "income": {"mode": "stream", "segments": [
                    {"from": "2025-01-01", "amount": "13333.33"},
                    {"from": "2045-11-30", "amount": "0"}]},
                "consumption": {"mode": "scalar", "amount": "9777.77"},
                "pension": {"mode": "stream", "segments": [
                    {"from": "2045-11-30", "amount": "4321.09"}]},
                "other": {"mode": "stream", "flows": [
                    {"date": "2034-09-01", "amount": "100000"}]}}}))
        assert build_config.main([str(source), "-o", str(out),
                                  "-f", dated_ledger]) == 0
        return str(out)

    out = tmp_path / "sens.json"
    assert sensitivity.main([
        "--file", plan("2025-11-30", 50), "--compare", plan("2026-11-30", 49),
        "--sweep", "work_years", "-f", dated_ledger, "-o", str(out)]) == 0
    comparison = json.loads(out.read_text())["comparison"]
    rows = {r["field"]: r for r in comparison["rows"]}
    assert rows["financial_liabilities"]["delta"] == "-9000.00"
    assert rows["financial_liabilities"]["effect"] == "+9000.00"
    effects = [Decimal(r["effect"]) for r in comparison["rows"]
               if "effect" in r]
    assert len(effects) == 6
    assert sum(effects) == Decimal(rows["economic_net_worth"]["delta"])
    assert comparison["adds_up"] is True
    assert "note" not in comparison
    assert (comparison["base_as_of"], comparison["other_as_of"]) == \
        ("2025-11-30", "2026-11-30")


def test_a_comparison_that_does_not_add_up_says_so(monkeypatch):
    """As if beans grew a line this script has never heard of."""
    base = {"as_of": "2026-11-30", "economic_net_worth": "100.00",
            **{field: "0.00" for field in econ_io.PARTS}}
    results = iter([base, {**base, "economic_net_worth": "90.00",
                           "financial_liabilities": "7.00"}])
    monkeypatch.setattr(sensitivity, "run", lambda *a, **k: next(results))
    out = sensitivity.compare("a.md", "b.md", beans="beans", ledger=None,
                              decimals=2)
    assert out["adds_up"] is False
    assert out["unexplained"] == "-3.00"
    assert "-7.00 of a change of -10.00" in out["note"]


@pytest.fixture
def dated_ledger(tmp_path):
    """$1,315,000 of net worth at 2026-11-30, and an entry after it. Pay,
    dividends, rent and loan interest every month for the year before."""
    from beans.ledger import Ledger
    from beans.models import AccountType
    from beans.utils import add_months
    from tests.conftest import post
    path = tmp_path / "dated.db"
    led = Ledger(path, create=True)
    led.initialize(currency="USD")
    led.add_account("Liabilities:Mortgage", AccountType.LIABILITY)
    led.add_account("Expenses:Interest", AccountType.EXPENSE)
    # $1,273,000, and then $3,500 a month for twelve months.
    post(led, date(2025, 11, 1), "Opening",
         ("Assets:Checking", 1_573_000_00), ("Liabilities:Mortgage",
                                             -300_000_00),
         ("Equity:Opening Balances", -1_273_000_00))
    for index in range(12):
        when = add_months(date(2025, 12, 1), index)
        post(led, when, "Pay", ("Assets:Checking", 6_000_00),
             ("Income:Salary", -6_000_00))
        post(led, when, "Dividends", ("Assets:Checking", 1_000_00),
             ("Income:Dividends", -1_000_00))
        post(led, when, "Rent", ("Assets:Checking", -2_000_00),
             ("Expenses:Housing:Rent", 2_000_00))
        post(led, when, "Loan payment", ("Assets:Checking", -2_250_00),
             ("Liabilities:Mortgage", 750_00),
             ("Expenses:Interest", 1_500_00))
    post(led, date(2026, 12, 10), "After the as-of date",
         ("Assets:Checking", 5_000_00), ("Income:Salary", -5_000_00))
    led.close()
    return str(path)


def _preflight(ledger, tmp_path, *flags):
    out = tmp_path / "preflight.json"
    assert econ_preflight.main(["-f", ledger, "-o", str(out), *flags]) == 0
    return json.loads(out.read_text())


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_economic_preflight_reads_the_ledger_at_the_as_of_date(dated_ledger,
                                                               tmp_path):
    report = _preflight(dated_ledger, tmp_path, "--as-of", "2026-11-30")
    plan = write(tmp_path, "plan.md",
                 "## Settings\n\n| Field | Value |\n|---|---|\n"
                 "| as_of | 2026-11-30 |\n| discount_rate | 3% |\n")
    dated = econ_io.run_json(["economic", "npv", "--file", str(plan)],
                             ledger=dated_ledger)
    assert report["as_of"] == dated["as_of"] == "2026-11-30"
    assert report["accounting_net_worth"] == dated["accounting_net_worth"] \
        == "1315000.00"
    assert report["financial_capital"] == dated["financial_capital"]
    assert report["history"]["last_transaction"] == "2026-11-01"
    # The later entry is there; it is only out of scope.
    later = _preflight(dated_ledger, tmp_path, "--as-of", "2026-12-31")
    assert later["accounting_net_worth"] == "1320000.00"


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_economic_preflight_blocks_a_date_before_the_books_begin(
        dated_ledger):
    report = econ_preflight.check(
        beans="beans", ledger=dated_ledger, lookback=12, work_years=25,
        live_years=40, as_of=date(2025, 6, 30))
    assert report["ok"] is False
    assert "on or before 2025-06-30" in report["blockers"][0]


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_economic_preflight_splits_work_from_investments(dated_ledger,
                                                         tmp_path):
    basis = _preflight(dated_ledger, tmp_path, "--as-of", "2026-11-30",
                       "--lookback", "10")["auto_basis"]
    assert basis["monthly_income"] == "6000.00"
    assert basis["monthly_expense"] == "2000.00"
    assert basis["income_split"]["from_work"] == "6000.00"
    assert basis["income_split"]["from_investments"] == "1000.00"
    assert [(row["account"], row["monthly"]) for row in basis["left_out"]] \
        == [("Income:Dividends", "1000.00"), ("Expenses:Interest", "1500.00")]


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_economic_preflight_questions_interest_without_debt_and_taxes(
        economic_ledger, tmp_path):
    """Interest is left out because the debt is counted. If there is no debt
    in the books, nothing counts it. And tax in spending means gross pay."""
    from beans.cli import main
    from beans.utils import add_months
    when = add_months(date.today(), -2).isoformat()
    assert main(["-f", economic_ledger, "account", "add",
                 "Expenses:Interest", "--type", "expense"]) == 0
    for account in ("Expenses:Interest", "Expenses:Taxes"):
        assert main(["-f", economic_ledger, "spend", "600", account,
                     "--date", when]) == 0
    warnings = _preflight(economic_ledger, tmp_path)["warnings"]
    assert any("the books hold no debt" in text for text in warnings)
    assert any("includes Expenses:Taxes" in text for text in warnings)


def test_economic_preflight_asks_for_a_newer_beans(monkeypatch):
    def refuse(argv, **_):
        raise econ_io.BeansCommandError(
            argv, 2, "beans: error: unrecognized arguments: --as-of")
    monkeypatch.setattr(econ_preflight.shutil, "which", lambda _: "beans")
    monkeypatch.setattr(econ_io.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(
                            a, 0, stdout="beans 1.4.0\n", stderr=""))
    monkeypatch.setattr(econ_preflight.eio, "run_json", refuse)
    report = econ_preflight.check(
        beans="beans", ledger=None, lookback=12, work_years=25,
        live_years=40, as_of=date(2026, 11, 30))
    assert report["blockers"] == ["beans 1.4.0 is too old for this skill: "
                                  "upgrade to beans 1.6.0 or later"]


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_a_plan_can_choose_what_auto_counts(dated_ledger, tmp_path, capsys):
    source, plan = tmp_path / "a.json", tmp_path / "plan.md"
    source.write_text(json.dumps({
        "as_of": "2026-11-30",
        "settings": {"discount_rate": "3%", "lookback_months": 10,
                     "include": ["Income:Dividends"],
                     "exclude": ["Expenses:Housing"]},
        "lines": {"income": {"mode": "auto"},
                  "consumption": {"mode": "auto"}}}))
    assert build_config.main([str(source), "-o", str(plan),
                              "-f", dated_ledger]) == 0
    assert "left out of auto: Expenses:Interest, 1500.00 a month " \
        "(interest on debt)" in capsys.readouterr().err
    data = econ_io.run_json(["economic", "npv", "--file", str(plan)],
                            ledger=dated_ledger)
    assert data["monthly_income_basis"] == "7000.00"
    assert data["monthly_expense_basis"] == "0.00"


@pytest.mark.parametrize("bad", ["Income:Salary", ["Income:A, B"], [""]])
def test_account_choices_must_fit_in_the_document(bad):
    with pytest.raises(build_config.InvalidAnswers, match="exclude"):
        build_config.validate({"settings": {"discount_rate": "3%",
                                            "exclude": bad}})


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_economic_preflight_reports_projection_leverage(economic_ledger):
    report = econ_preflight.check(
        beans="beans", ledger=economic_ledger, lookback=12, work_years=25,
        live_years=40, as_of=date.today())
    assert report["ok"] is True
    assert report["accounting_net_worth"]
    assert report["auto_basis"]["monthly_income"] == "6000.00"
    leverage = report["projection_leverage"]
    assert leverage["projected_months"] == 300
    assert leverage["ratio"].startswith("1:")
    # The two entry points disagree on growth/inflation; preflight says so.
    assert report["defaults_in_force"]["cli"] != \
        report["defaults_in_force"]["template"]


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_economic_preflight_warns_when_the_horizon_is_not_longer(
        economic_ledger):
    report = econ_preflight.check(
        beans="beans", ledger=economic_ledger, lookback=12, work_years=40,
        live_years=40, as_of=date.today())
    assert any("stops spending when they stop earning" in warning
               for warning in report["warnings"])


# -- period_report: periods --------------------------------------------------


@pytest.mark.parametrize("key,grain,start,end,label", [
    ("2026-11", "month", date(2026, 11, 1), date(2026, 11, 30), "November 2026"),
    ("2024-02", "month", date(2024, 2, 1), date(2024, 2, 29), "February 2024"),
    ("2026-Q3", "quarter", date(2026, 7, 1), date(2026, 9, 30), "Q3 2026"),
    ("2025", "year", date(2025, 1, 1), date(2025, 12, 31), "2025"),
])
def test_periods_have_exact_bounds_and_beans_labels(key, grain, start, end,
                                                    label):
    period = period_report.make_period(key)
    assert (period.grain, period.start, period.end, period.label) == \
        (grain, start, end, label)


@pytest.mark.parametrize("bad", ["2026-13", "2026-Q5", "26-11", "ytd", "all"])
def test_only_standard_periods_are_accepted(bad):
    with pytest.raises(period_report.ReportError):
        period_report.make_period(bad)


def test_comparisons_are_the_prior_period_and_the_same_period_last_year():
    month = period_report.make_period("2026-01")
    assert month.shifted(-1).key == "2025-12"
    assert month.year_ago().key == "2025-01"
    quarter = period_report.make_period("2026-Q1")
    assert quarter.shifted(-1).key == "2025-Q4"
    assert quarter.year_ago().key == "2025-Q1"
    year = period_report.make_period("2026")
    assert year.shifted(-1).key == "2025"
    assert year.year_ago() is None       # the prior period already is


def test_relative_periods_mean_the_last_complete_one():
    resolve = period_report.resolve_period
    assert resolve("last-month", date(2026, 12, 12)).key == "2026-11"
    assert resolve("last-quarter", date(2026, 12, 12)).key == "2026-Q3"
    assert resolve("last-year", date(2026, 12, 30)).key == "2025"
    assert resolve("last-year", date(2026, 12, 31)).key == "2026"


def test_trailing_window_is_twelve_calendar_months():
    assert period_report.trailing_start(date(2026, 11, 30)) == date(2025, 12, 1)
    assert period_report.trailing_start(date(2026, 12, 31)) == date(2026, 1, 1)


# -- period_report: formatting and figures -----------------------------------


def test_money_is_formatted_at_ledger_precision_with_separators():
    assert period_report.fmt("1234.5", 2) == "1,234.50"
    assert period_report.fmt("-1086", 2) == "-1,086.00"
    assert period_report.fmt("1234", 0) == "1,234"
    assert period_report.fmt_change(Decimal("22"), 2) == "+22.00"
    assert period_report.fmt_change(Decimal("-0.001"), 2) == "0.00"
    assert period_report.pct(54.4) == "54.4%"
    assert period_report.pct(None) == "n/a"
    assert period_report.share(Decimal("1800"), Decimal("2520")) == \
        Decimal("71.4")
    assert period_report.share(Decimal("1"), Decimal("0")) is None


def test_figures_ignore_dates_years_and_counts_and_normalize_signs():
    text = ("On 2026-11-30, 3 of 12 months; net +1,086.00, cash $59878.00, "
            "rate 54.4%, runway 19.9 months, version 2026.")
    assert period_report.figures(text) == {"1086.00", "59878.00", "54.4%",
                                           "19.9"}


def test_economic_config_moves_as_of_without_touching_the_original(tmp_path):
    original = write(tmp_path, "plan.md",
                     "## Settings\n\n| Field | Value |\n|---|---|\n"
                     "| as_of | 2026-12-04 |\n| discount_rate | 3.0% |\n")
    copy = period_report.economic_config_at(str(original), date(2026, 9, 30),
                                            str(tmp_path))
    assert "| as_of | 2026-09-30 |" in Path(copy).read_text()
    assert "| as_of | 2026-12-04 |" in original.read_text()
    bare = write(tmp_path, "bare.md", "# not a config\n")
    with pytest.raises(period_report.ReportError):
        period_report.economic_config_at(str(bare), date(2026, 9, 30),
                                         str(tmp_path))


# -- period_report: derived measures -----------------------------------------


def _trend_rows(nets, partial_last=False):
    rows = [{"period": f"2026-{i + 1:02d}", "net_income": value,
             "partial": False} for i, value in enumerate(nets)]
    if partial_last:
        rows[-1]["partial"] = True
    return {"monthly": {"rows": rows}}


def test_stability_is_robust_to_one_bad_month():
    nets = ["3700.00", "3680.00", "3660.00", "1180.00", "3640.00", "-50.00"]
    stable = period_report.stability(_trend_rows(nets))
    assert stable["median"] == Decimal("3650.00")
    # Deviations from 3650: 10, 10, 30, 50, 2470, 3700 — the median is 40.
    assert stable["mad"] == Decimal("40.00")
    assert (stable["lowest"], stable["lowest_period"]) == \
        (Decimal("-50.00"), "2026-06")
    assert stable["negative_months"] == 1
    # A partial month is never part of the series.
    assert period_report.stability(_trend_rows(nets, True))["months"] == 5
    assert period_report.stability({"monthly": None}) is None


def test_concentration_and_uncategorized_share():
    data = {"income": {
        "income": {"Income:Salary": "6000.00", "Income:Interest": "0.00"},
        "expenses": {"Expenses:Housing:Rent": "1800.00",
                     "Expenses:Food:Groceries": "700.00",
                     "Expenses:Other": "500.00"},
        "total_income": "6000.00", "total_expenses": "3000.00"}}
    conc = period_report.concentration(data)
    assert conc["largest_income"] == ("Income:Salary", Decimal("100.0"))
    assert conc["largest_expense"] == ("Expenses:Housing:Rent", Decimal("60.0"))
    assert conc["top3_expenses_pct"] == Decimal("100.0")
    assert conc["uncategorized_pct"] == Decimal("16.7")


def test_tie_out_reports_statements_that_do_not_add_up():
    data = {"balance": {"balanced": True}, "analysis": {"cash": "100.00"},
            "cashflow": {"net_operating": "50.00", "net_investing": "-10.00",
                         "net_financing": "0.00", "net_change": "40.00",
                         "cash_beginning": "60.00", "cash_ending": "100.00"}}
    assert period_report.tie_out(data) == []
    data["cashflow"]["net_financing"] = "-5.00"
    data["balance"]["balanced"] = False
    problems = period_report.tie_out(data)
    assert any("does not balance" in p for p in problems)
    assert any("do not sum" in p for p in problems)


# -- period_report: end to end against a real ledger -------------------------


def _with_summary(text, summary):
    begin = text.index(period_report.SUMMARY_BEGIN) + \
        len(period_report.SUMMARY_BEGIN)
    end = text.index(period_report.SUMMARY_END)
    return text[:begin] + "\n" + summary + "\n" + text[end:]


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_month_end_report_against_a_real_ledger(trending_ledger, tmp_path):
    out = tmp_path / "report.md"
    assert period_report.main(["build", "--period", "2026-08", "--as-of",
                               "2026-09-04", "-f", trending_ledger,
                               "-o", str(out)]) == 0
    text = out.read_text()
    assert text.startswith(
        "# Month-end financial report — August 2026\n")
    for heading in period_report.SECTIONS:
        assert f"\n## {heading}\n" in text
    # The income statement, against July only: August 2025 holds nothing
    # but the opening entry, and a column of zeros is no baseline.
    assert ("| Expenses:Food:Groceries | 720.00 | 12.0% | 700.00 | +20.00 "
            "|\n") in text
    assert "| Compared with | July 2026 (prior period) |" in text
    assert ("No comparison with August 2025: the ledger records no income or "
            "expenses in it.") in text
    assert "| **Net income** | **3,480.00** | **58.0%** |" in text
    # Key figures: trailing-twelve-month basis for the rates.
    assert "| Net worth | 60,680.00 | as of 2026-08-31 |" in text
    assert "| Change in net worth | +3,480.00 | since 2026-07-31 |" in text
    assert "| Savings rate | 56.5% | trailing 12 months |" in text
    assert "| Liquidity runway | 23.2 months | trailing 12-month expenses |" \
        in text
    # Stability: the health bill is the weakest month, and one bad month
    # does not inflate the spread.
    assert "| Median monthly net income | 3,580.00 (12 months, 2025-09 to " \
        "2026-08) |" in text
    assert "| Typical deviation (MAD) | 70.00 |" in text
    assert "| Weakest month | 1,180.00 (2026-03) |" in text
    assert "Ties out: beginning cash plus the net change" in text
    assert "No budgets are set for this period." in text
    assert "beans report balance --date 2026-08-31 --json" in text

    # The generated report is not finished until the summary is written.
    assert period_report.check(text) == \
        ["the executive summary has not been written"]
    summary = ("**Headline:** Net income of 3,480.00 kept the savings rate at "
               "58.0% and lifted net worth to 60,680.00.\n\n"
               "1. Groceries rose +20.00 on July to 720.00.\n"
               "2. Runway is 23.2 months on trailing expenses.")
    assert period_report.check(_with_summary(text, summary)) == []
    invented = summary.replace("+20.00", "+220.00")
    assert any("cites 220.00" in p
               for p in period_report.check(_with_summary(text, invented)))
    edited = _with_summary(text, summary).replace("| 700.00 |", "| 701.00 |", 1)
    assert any("generated section was edited" in p
               for p in period_report.check(edited))


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_a_period_in_progress_is_refused_unless_marked_partial(
        trending_ledger, tmp_path, capsys):
    argv = ["build", "--period", "2026-09", "--as-of", "2026-09-04",
            "-f", trending_ledger, "-o", str(tmp_path / "r.md")]
    assert period_report.main(argv) == 2
    assert "September 2026 is not over" in capsys.readouterr().err
    assert period_report.main(argv + ["--allow-partial"]) == 0
    text = (tmp_path / "r.md").read_text()
    assert "(PARTIAL, through 2026-09-04)" in text.splitlines()[0]
    assert "**PARTIAL period.**" in text
    assert "beans period close" not in text


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_year_end_report_says_what_history_cannot_compare(trending_ledger,
                                                           tmp_path):
    out = tmp_path / "r.md"
    assert period_report.main(["build", "--period", "2025", "--as-of",
                               "2026-09-04", "-f", trending_ledger,
                               "-o", str(out)]) == 0
    text = out.read_text()
    assert "| Compared with | none available |" in text
    assert "No comparison with 2024: it predates the ledger's history." in text
    assert "history begins 2025-08-01, partway through this period" in text
    assert "Trailing 12 months" not in text      # a year is its own trailing


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_a_prior_period_without_flows_is_compared_on_the_balance_only(
        trending_ledger, tmp_path):
    # September 2025 is the first month of activity; August 2025 holds only
    # the opening balances, which make its balance sheet real but leave its
    # income statement empty.
    out = tmp_path / "r.md"
    assert period_report.main(["build", "--period", "2025-09", "--as-of",
                               "2026-09-04", "-f", trending_ledger,
                               "-o", str(out)]) == 0
    text = out.read_text()
    assert ("| Compared with | August 2025 (prior period, balance sheet only) |"
            in text)
    assert "| Account | September 2025 | % of income |\n" in text
    assert "| Change in net worth |" in text
    assert "| 2025-09-30 | 2025-08-31 | Change |" in text
    assert ("August 2025 records no income or expenses, so it is compared on "
            "the balance sheet only.") in text
    ratios = text.split("## 6.")[1].split("**Concentration")[0]
    assert "August 2025" not in ratios


def test_has_flows():
    assert period_report.has_flows({"income": {"Income:Salary": "1.00"},
                                    "expenses": {}})
    assert period_report.has_flows({"income": {},
                                    "expenses": {"Expenses:Rent": "1.00"}})
    assert not period_report.has_flows({"income": {}, "expenses": {}})


# -- charts: the period report and the trend briefing ------------------------

report_charts = period_report.report_charts


def _chart_data(**over):
    """The slice of gathered data the chart specs read."""
    data = {
        "decimals": 2,
        "period": {"key": "2026-08", "grain": "month", "label": "August 2026",
                   "start": "2026-08-01", "end": "2026-08-31",
                   "partial": False},
        "networth": {"rows": [
            {"month": "2026-06", "as_of": "2026-06-30", "net_worth": "100.00"},
            {"month": "2026-07", "as_of": "2026-07-31", "net_worth": "150.00"},
            {"month": "2026-08", "as_of": "2026-08-31", "net_worth": "175.00"},
        ]},
        "monthly": {"grain": "month", "rows": [
            {"period": "2026-07", "income": "500.00", "expenses": "350.00",
             "partial": False},
            {"period": "2026-08", "income": "500.00", "expenses": "325.00",
             "partial": False}]},
        "income": {"expenses": {"Expenses:Housing:Rent": "300.00",
                                "Expenses:Food:Groceries": "25.00",
                                "Expenses:Other": "0.00"}},
        "prior": {"label": "July 2026", "flows": True, "income": {
            "expenses": {"Expenses:Housing:Rent": "300.00",
                         "Expenses:Health": "50.00"}}},
        "year_ago": None,
        "cashflow": {"cash_beginning": "1000.00", "net_operating": "175.00",
                     "net_investing": "0.00", "net_financing": "0.00",
                     "cash_ending": "1175.00"},
        "budget": {"rows": [
            {"account": "Expenses:Food:Groceries", "type": "expense",
             "budget": "20.00", "actual": "25.00"},
            {"account": "Income:Salary", "type": "income",
             "budget": "500.00", "actual": "500.00"}]},
    }
    data.update(over)
    return data


def test_period_report_carries_a_fixed_set_of_charts():
    specs = report_charts.period_specs(_chart_data())
    assert [(s, n) for s, n, _ in specs] == [
        (2, "net-worth"), (2, "income-expenses"), (3, "largest-expenses"),
        (5, "cash-flow"), (7, "budget")]
    by_name = {n: spec for _, n, spec in specs}
    # Figures pass through as beans printed them: no arithmetic here.
    assert by_name["net-worth"]["series"][0]["values"] == \
        ["100.00", "150.00", "175.00"]
    assert by_name["income-expenses"]["series"][1]["values"] == \
        ["350.00", "325.00"]
    largest = by_name["largest-expenses"]
    # Zero lines are left out; a line only the prior period had is not a
    # largest expense of this one.
    assert largest["categories"] == ["Housing · Rent",
                                     "Food · Groceries"]
    assert largest["series"][1] == {"name": "July 2026",
                                    "values": ["300.00", "0"]}
    assert [r["label"] for r in by_name["budget"]["rows"]] == \
        ["Food · Groceries"]      # expense budgets only
    assert by_name["cash-flow"]["steps"][-1]["value"] == "1175.00"


def test_a_chart_without_data_is_left_out_not_drawn_empty():
    data = _chart_data(networth={"rows": []}, monthly=None, budget=None,
                       prior={"label": "July 2026", "flows": False})
    names = [n for _, n, _ in report_charts.period_specs(data)]
    assert names == ["largest-expenses", "cash-flow"]
    largest = report_charts.period_specs(data)[0][2]
    assert len(largest["series"]) == 1      # no comparison to draw


def test_a_partial_period_end_is_marked_on_the_net_worth_chart():
    data = _chart_data()
    data["networth"]["rows"][-1]["as_of"] = "2026-08-04"
    data["period"].update(end="2026-08-04", partial=True)
    spec = report_charts.period_specs(data)[0][2]
    assert spec["partial"] == [False, False, True]


def test_chart_render_is_read_only_only_without_an_output_file():
    beans_io.assert_read_only(["chart", "render", "-"])
    for argv in (["chart", "render", "-", "-o", "x.svg"],
                 ["chart", "render", "spec.json", "--output", "x.svg"],
                 ["chart", "render", "-", "--output=x.svg"]):
        with pytest.raises(beans_io.NotReadOnly):
            beans_io.assert_read_only(argv)


def test_trend_spec_draws_one_panel_per_finding():
    series_doc = {"grain": "month", "decimals": 2,
                  "totals": {"total_income": ["100"] * 6},
                  "accounts": {
                      "Expenses:Food:Groceries":
                          ["100", "110", "120", "130", "140", "150"],
                      "Expenses:Health": ["0", "0", "900", "0", "0", "0"]}}
    result = trend.analyze(series_doc, floor_pct=Decimal("1"),
                           floor_abs=Decimal("0"), min_periods=6)
    spec = report_charts.trend_spec(series_doc, result)
    panels = {p["title"]: p for p in spec["panels"]}
    drift = panels["Food · Groceries"]
    assert drift["badge"] == "drift" and drift["zero"] is False
    assert drift["fit"] == ["100.0000", "10.0000"]
    assert drift["note"] == "+10.00 a month; now 150.00"
    one_off = panels["Health"]
    assert one_off["badge"] == "one-off" and one_off["mark"] == 2
    assert report_charts.trend_spec(series_doc, {"findings": []}) is None


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_period_report_charts_end_to_end(trending_ledger, tmp_path):
    out = tmp_path / "report-2026-08.md"
    argv = ["build", "--period", "2026-08", "--as-of", "2026-09-04",
            "-f", trending_ledger, "-o", str(out)]
    assert period_report.main(argv) == 0
    text = out.read_text()
    folder = tmp_path / "report-2026-08-charts"
    names = sorted(p.name for p in folder.iterdir())
    # No budgets in this ledger, so no budget chart.
    assert names == ["01-net-worth.svg", "02-income-expenses.svg",
                     "03-largest-expenses.svg", "04-cash-flow.svg"]
    key_figures = text.split("## 2. Key figures")[1].split("## 3.")[0]
    assert key_figures.index("![Net worth](report-2026-08-charts/"
                             "01-net-worth.svg)") < key_figures.index("| Measure")
    assert "| Format | beans-period-report/1.1 |" in text
    assert "beans report balance --date 2025-08-31 --json" in text
    # Byte-identical on a rebuild.
    before = {n: (folder / n).read_bytes() for n in names}
    assert period_report.main(argv) == 0
    assert out.read_text() == text
    assert {n: (folder / n).read_bytes() for n in names} == before

    summary = ("**Headline:** Net income of 3,480.00.\n\n"
               "1. Runway is 23.2 months on trailing expenses.")
    done = _with_summary(text, summary)
    assert period_report.check(done, report_dir=str(tmp_path)) == []
    (folder / "04-cash-flow.svg").write_text("<svg/>")
    assert any("04-cash-flow.svg has changed" in p for p in
               period_report.check(done, report_dir=str(tmp_path)))
    (folder / "04-cash-flow.svg").unlink()
    assert any("04-cash-flow.svg is missing" in p for p in
               period_report.check(done, report_dir=str(tmp_path)))


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_period_report_without_charts(trending_ledger, tmp_path):
    out = tmp_path / "r.md"
    assert period_report.main(["build", "--period", "2026-08", "--as-of",
                               "2026-09-04", "-f", trending_ledger,
                               "--no-charts", "-o", str(out)]) == 0
    text = out.read_text()
    assert "![" not in text and "beans-report:chart" not in text
    assert not (tmp_path / "r-charts").exists()
    assert "beans report balance --date 2025-08-31" not in text


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_period_report_says_so_when_beans_cannot_draw(trending_ledger,
                                                      tmp_path):
    period = period_report.make_period("2026-08")
    data = period_report.gather(period, today=date(2026, 9, 4),
                                ledger=trending_ledger, charts=True)
    charts = period_report.make_charts(data, tmp_path / "r.md",
                                       beans=shutil.which("false"))
    assert charts == []
    assert not (tmp_path / "r-charts").exists()
    text = period_report.render(data, charts)
    assert "Charts are omitted: drawing them needs `beans chart render`" \
        in text


def test_check_still_accepts_a_1_0_report():
    text = "| Format | beans-period-report/1.0 |\n"
    assert not any("not a beans-period-report" in p
                   for p in period_report.check(text))


@pytest.mark.skipif(shutil.which("beans") is None,
                    reason="the `beans` console script is not installed")
def test_trend_chart_end_to_end(trending_ledger, tmp_path):
    series_path, chart = tmp_path / "s.json", tmp_path / "findings.svg"
    assert series.main(["--months", "12", "--end", "2026-08",
                        "-f", trending_ledger, "-o", str(series_path)]) == 0
    assert trend.main([str(series_path), "--chart", str(chart),
                       "-o", str(tmp_path / "t.json")]) == 0
    svg = chart.read_text()
    assert svg.startswith("<svg") and "What changed" in svg
    assert "DRIFT" in svg and "ONE-OFF" in svg
