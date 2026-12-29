#!/usr/bin/env python3
"""Read a `beans economic` config document, and vary one thing in a copy.

`beans economic npv` has flags for the global settings only. Once a line is an
explicit schedule those settings no longer feed it, so testing it means
running a changed document. This module makes the change: scale a line's
amounts, add points to its growth, or move the date work stops. It also carries
a whole plan forward to a later date, and says where two plans differ.

It works on the text and never writes a file, so the plan on disk is never
touched.

Standalone like `econ_io`: the skill must work without importing beans. The
heading keywords below mirror beans' own, and a test holds them together.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import Decimal

import econ_io as eio

# First match wins, as in beans.economic._HEADING_KINDS.
HEADING_KINDS = (
    ("human capital", "income"), ("income", "income"),
    ("consumption", "consumption"), ("spending", "consumption"),
    ("inheritance", "inheritance"), ("pension", "pension"),
    ("benefit", "pension"), ("bequest", "bequest"),
    ("obligation", "other"), ("other", "other"),
)
KINDS = ("income", "consumption", "pension", "inheritance", "bequest",
         "other")

BASIS = re.compile(r"^\s*Basis:\s*(real|nominal)\b", re.I | re.M)
PRIORITY = re.compile(r"^\s*priority\s*:\s*(.*?)\s*$", re.I)
PREMIUM = re.compile(r"^\s*discount premium\s*:\s*(.*?)\s*$", re.I)


class CannotVary(Exception):
    """This change makes no sense for this plan. The message says why."""


def _cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip("|").split("|")]


def _is_separator(cells: list[str]) -> bool:
    return all(c and set(c) <= set("-: ") for c in cells)


def _parse_date(text: str) -> date:
    return datetime.strptime(text.strip(), "%Y-%m-%d").date()


def add_years(when: date, years: int) -> date:
    try:
        return when.replace(year=when.year + years)
    except ValueError:                       # 29 February
        return when.replace(year=when.year + years, day=28)


def first_day_without(end: date) -> date:
    """The date for a row of zero that follows a last payment on `end`. Month
    ends differ in length, so after one of them the row starts on the 1st."""
    after = end + timedelta(days=1)
    return after if after.day == 1 else end


class Line:
    """One of the six lines: its mode, and where its table sits in the text."""

    def __init__(self, mode: str = "none"):
        self.mode = mode
        self.header: list[str] = []
        self.rows: list[tuple[int, list[str]]] = []   # (text line, cells)
        self.premium: str | None = None
        self.priority: str | None = None              # the whole line's
        self.notes: list[str] = []                    # the prose, in order
        self.heading_at = self.mode_at = 0            # text lines

    def col(self, keyword: str) -> int | None:
        for index, cell in enumerate(self.header):
            if keyword in cell.lower():
                return index
        return None

    @property
    def is_schedule(self) -> bool:
        """A monthly schedule, as opposed to dated lump sums."""
        return self.mode == "stream" and (
            self.col("from") is not None or self.col("growth") is not None)

    @property
    def is_lump_sums(self) -> bool:
        return self.mode == "stream" and not self.is_schedule

    @property
    def start_col(self) -> int | None:
        found = self.col("from")
        return found if found is not None else self.col("date")

    def cell(self, row: list[str], index: int | None) -> str:
        return row[index] if index is not None and index < len(row) else ""

    def amount(self, row: list[str]) -> Decimal:
        return eio.dec(self.cell(row, self.col("amount")))

    def person(self, row: list[str]) -> str:
        return self.cell(row, self.col("person"))

    def priority_of(self, row: list[str]) -> str:
        return self.cell(row, self.col("priority")).lower()

    def schedules(self) -> dict[str, list[tuple[int, list[str]]]]:
        """The rows of each schedule that runs beside the others, by its
        person, its priority or both. One unnamed schedule is under ''."""
        out: dict[str, list[tuple[int, list[str]]]] = {}
        for number, row in self.rows:
            name = ", ".join(filter(None, (self.person(row),
                                           self.priority_of(row))))
            out.setdefault(name, []).append((number, row))
        return out

    def content(self) -> tuple:
        """Everything about the line that beans reads."""
        cells = [[cell.lower() for cell in self.header]] \
            + [row for _, row in self.rows] if self.mode in (
                "scalar", "stream") else []
        return self.mode, self.premium, self.priority, cells

    @property
    def has_own_growth(self) -> bool:
        """beans reads growth from the row, so the global setting is dead."""
        if self.is_schedule:
            return True
        return self.mode == "scalar" and any(
            self.cell(row, self.col("growth")) for _, row in self.rows[:1])


class Plan:
    def __init__(self, text: str):
        self.source = text
        found = BASIS.search(text)
        self.basis = found.group(1).lower() if found else None
        # Blank the comments but keep the line numbers, as beans ignores them.
        self.text = re.sub(r"<!--.*?-->",
                           lambda m: "\n" * m.group(0).count("\n"),
                           text, flags=re.DOTALL)
        self.settings: dict[str, str] = {}
        self.setting_at: dict[str, int] = {}          # text lines
        self.lines = {kind: Line() for kind in KINDS}
        self._parse()

    def _parse(self) -> None:
        current: Line | None = None
        in_settings = table_done = False
        for number, raw in enumerate(self.text.splitlines()):
            heading = re.match(r"^##\s+(.*\S)\s*$", raw)
            if heading:
                name = heading.group(1).lower()
                in_settings, table_done, current = "setting" in name, False, None
                if not in_settings:
                    kind = next((k for word, k in HEADING_KINDS
                                 if word in name), None)
                    if kind:
                        current = self.lines[kind] = Line()
                        current.heading_at = number
                continue
            if in_settings:
                cells = _cells(raw) if raw.strip().startswith("|") else []
                if len(cells) < 2:
                    pair = re.match(r"^[-*\s]*([\w ]+?)\s*:\s*(.+?)\s*$", raw)
                    cells = list(pair.groups()) if pair else []
                if len(cells) >= 2 and not _is_separator(cells):
                    key = cells[0].strip("* ").lower().replace(" ", "_")
                    if cells[1] and key not in ("field", "setting", "key"):
                        self.settings[key] = cells[1]
                        self.setting_at[key] = number
                continue
            if current is None:
                continue
            mode = re.match(r"^\s*mode\s*:\s*(\w+)\s*$", raw, re.I)
            premium, priority = PREMIUM.match(raw), PRIORITY.match(raw)
            if mode:
                current.mode = mode.group(1).lower()
                current.mode_at = number
            elif premium:
                current.premium = premium.group(1)
            elif priority:
                current.priority = priority.group(1).lower()
            elif raw.strip().startswith("|") and not table_done:
                cells = _cells(raw)
                if _is_separator(cells):
                    continue
                if not current.header:
                    current.header = cells
                else:
                    current.rows.append((number, cells))
            else:
                if current.header:
                    table_done = True         # beans reads the first table only
                if raw.strip() and not raw.strip().startswith("|"):
                    current.notes.append(raw.strip())

    def stated(self, name: str) -> str | None:
        """What follows `Name:` in the lines above the first section."""
        above = re.split(r"^##\s", self.text, maxsplit=1, flags=re.M)[0]
        found = re.search(rf"^{name}:\s*(.+?)\s*$", above, re.I | re.M)
        return found.group(1) if found else None

    def differs_from(self, other: "Plan") -> list[str]:
        """The settings and lines beans would read differently in the two."""
        out = [f"settings.{key}"
               for key in sorted({*self.settings, *other.settings})
               if self.settings.get(key) != other.settings.get(key)]
        return out + [f"lines.{kind}" for kind in KINDS
                      if self.lines[kind].content()
                      != other.lines[kind].content()]

    # -- variants ------------------------------------------------------------

    def _rewrite(self, changes: dict[int, list[list[str]]]) -> str:
        """The text with each numbered line replaced by zero or more rows."""
        out = []
        for number, raw in enumerate(self.text.splitlines()):
            if number in changes:
                out += ["| " + " | ".join(row) + " |"
                        for row in changes[number]]
            else:
                out.append(raw)
        return "\n".join(out) + "\n"

    def scaled(self, kind: str, change: Decimal) -> str:
        """Every amount on the line changed by a fraction: -0.2 is 20% less."""
        line = self.lines[kind]
        if line.mode not in ("scalar", "stream"):
            raise CannotVary(f"{kind} has no amounts in the document")
        column = line.col("amount")
        changes = {}
        for number, row in line.rows:
            row = list(row)
            row[column] = eio.money_str(line.amount(row) * (1 + change))
            changes[number] = [row]
        return self._rewrite(changes)

    def growth_shifted(self, kind: str, points: Decimal) -> str:
        """Growth on every row raised by `points` (0.01 is one point)."""
        line = self.lines[kind]
        if not line.has_own_growth:
            raise CannotVary(f"{kind} has no growth of its own")
        column = line.col("growth")
        if column is None:
            raise CannotVary(f"{kind} has no growth column")
        changes = {}
        for number, row in line.rows:
            row = list(row)
            rate = eio.parse_rate(row[column] or "0%", field="growth",
                                  allow_negative=True)
            row[column] = eio.rate_str(rate + points, places=4)
            changes[number] = [row]
        return self._rewrite(changes)

    def stops(self) -> dict[str, date]:
        """The date each person's income falls to zero for good, for those
        whose schedule says so. One unnamed schedule is under ''."""
        line, out = self.lines["income"], {}
        if not line.is_schedule:
            return out
        for person, rows in line.schedules().items():
            stop = None
            for _, row in rows:
                if line.amount(row) == 0:
                    stop = stop or _parse_date(line.cell(row, line.start_col))
                else:
                    stop = None
            # A schedule that is zero from its first row never had any income.
            first = _parse_date(line.cell(rows[0][1], line.start_col))
            if stop and stop != first:
                out[person] = stop
        return out

    def work_stops(self) -> date | None:
        """The date the last income stops, if the schedule says so."""
        return max(self.stops().values(), default=None)

    def _spending_steps_on(self, when: date) -> list[str]:
        """The spending schedules that change on that date."""
        line = self.lines["consumption"]
        if not line.is_schedule:
            return []
        return [name for name, rows in line.schedules().items()
                if any(_parse_date(line.cell(row, line.start_col)) == when
                       for _, row in rows)]

    def spending_steps_with_work(self) -> bool:
        """Does spending change on a date when somebody's work stops?"""
        return any(self._spending_steps_on(stop)
                   for stop in self.stops().values())

    def _move(self, kind: str, old: date, new: date,
              name: str) -> dict:
        """Move the row dated `old`. Going earlier, rows it overtakes go."""
        line, changes = self.lines[kind], {}
        rows = line.schedules()[name]
        column = line.start_col
        first = _parse_date(rows[0][1][column])
        if new <= first < old:
            raise CannotVary(f"{new} is before the {kind} schedule starts")
        for number, row in rows:
            when = _parse_date(row[column])
            if when == old:
                moved = list(row)
                moved[column] = new.isoformat()
                changes[number] = [moved]
            elif new <= when < old:
                changes[number] = []
            elif old < when <= new and line.amount(row) == 0 \
                    and kind == "income":
                changes[number] = []         # the same stop said twice
            elif old < when <= new:
                raise CannotVary(
                    f"{kind} already changes on {when}, before {new}")
        return changes

    def work_stops_moved(self, years: int, as_of: date) -> str:
        """Everybody's work stops `years` later (negative: earlier). A change
        in spending dated the same day moves with it. Benefits do not."""
        stops = self.stops()
        if not stops:
            raise CannotVary("the income schedule has no date it stops")
        plan = self
        # Nearest first when moving earlier, and last first when moving later,
        # so that one person's change in spending never overtakes another's.
        for person, stop in sorted(stops.items(), key=lambda item: item[1],
                                   reverse=years > 0):
            new = add_years(stop, years)
            if new <= as_of:
                raise CannotVary(f"{new} is not after the as-of date {as_of}")
            if new == stop:
                continue
            changes = plan._move("income", stop, new, person)
            for name in plan._spending_steps_on(stop):
                changes.update(plan._move("consumption", stop, new, name))
            plan = Plan(plan._rewrite(changes))
        return plan.text

    # -- a later date --------------------------------------------------------

    def horizon_end(self, name: str, as_of: date) -> date:
        """The date the `work` or `live` horizon ends."""
        until = self.settings.get(f"{name}_until")
        if until:
            return _parse_date(until)
        default = {"work": 25, "live": 40}[name]     # as beans reads it
        return add_years(as_of,
                         int(self.settings.get(f"{name}_years", default)))

    def rolled(self, to: date, estimates: dict[str, str],
               note: str) -> tuple[str, list[str]]:
        """The plan with every assumption as it was, valued as of `to`.

        A number of years counts from the as-of date, so each becomes the date
        it ends. An amount that grows starts from the old as-of date, so a
        `scalar` or `auto` line becomes the schedule it stood for; `estimates`
        has the monthly amounts beans gave the `auto` lines at that date.
        Everything else in the text is kept, comments included. Returns the
        text and what was rewritten."""
        as_of = _parse_date(self.settings["as_of"])
        ends = {name: self.horizon_end(name, as_of)
                for name in ("work", "live")}
        out = self.source.splitlines()
        said: list[str] = []
        if ends["live"] <= to:
            raise CannotVary(f"the horizon ends on {ends['live']}, which is "
                             f"not after {to}")

        def setting(number: int, key: str, value: str) -> None:
            table = out[number].strip().startswith("|")
            out[number] = f"| {key} | {value} |" if table \
                else f"{key}: {value}"

        setting(self.setting_at["as_of"], "as_of", to.isoformat())
        added = []
        for name, end in ends.items():
            years, until = f"{name}_years", f"{name}_until"
            if until in self.settings:
                continue
            if years in self.settings:
                setting(self.setting_at[years], until, end.isoformat())
                said.append(f"{years} {self.settings[years]} is written as "
                            f"{until} {end}")
            else:
                added.append(f"| {until} | {end.isoformat()} |"
                             if out[self.setting_at["as_of"]].strip()
                             .startswith("|") else f"{until}: {end}")
                said.append(f"{until} {end} is written out: the document "
                            "left it to the default")
        out[self.setting_at["as_of"]] = "\n".join(
            [out[self.setting_at["as_of"]], *added])

        growth_default = {"income": self.settings.get("income_growth", "0%"),
                          "consumption": self.settings.get("inflation", "0%"),
                          "pension": self.settings.get("inflation", "0%")}
        for kind, line in self.lines.items():
            if line.mode not in ("auto", "scalar"):
                continue
            end = ends["work" if kind == "income" else "live"]
            ends_early = kind == "income"    # or the horizon ends it anyway
            if line.mode == "auto":
                amount, growth = estimates[kind], ""
            else:
                row = line.rows[0][1]
                amount = line.cell(row, line.col("amount"))
                growth = line.cell(row, line.col("growth"))
                years = line.cell(row, line.col("year"))
                if years:
                    end, ends_early = add_years(as_of, int(years)), True
            growth = eio.rate_str(eio.parse_rate(
                growth or growth_default.get(kind, "0%"), field="growth",
                allow_negative=True), places=4)
            table = ["| From (date) | Amount (monthly) | Growth |",
                     "|---|---|---|",
                     f"| {as_of} | {amount} | {growth} |"]
            if ends_early:
                table.append(f"| {first_day_without(end)} | 0 | 0% |")
            out[line.mode_at] = "\n".join(["Mode: stream", "", *table, ""])
            for number, _ in line.rows:
                out[number] = None
            if line.rows:                    # the header and its underline
                for number in range(line.heading_at + 1, line.rows[0][0]):
                    if out[number] and out[number].strip().startswith("|"):
                        out[number] = None
            said.append(f"{kind} is written as the schedule its `{line.mode}` "
                        f"line stood for: {amount} a month from {as_of} to "
                        f"{end}")
        title = next((n for n, raw in enumerate(out)
                      if raw is not None and raw.startswith("# ")), None)
        if title is None:
            out.insert(0, note + "\n")
        else:
            out[title] += "\n\n" + note + "\n"
        text = "\n".join(raw for raw in out if raw is not None)
        return re.sub(r"\n{3,}", "\n\n", text).rstrip() + "\n", said

    def gone_by(self, to: date) -> list[dict]:
        """Lump sums dated before `to` that the plan still counted: by then
        they are in the books, or they did not happen."""
        as_of = _parse_date(self.settings["as_of"])
        return [{"line": kind, "date": line.cell(row, line.start_col),
                 "amount": line.cell(row, line.col("amount"))}
                for kind, line in self.lines.items() if line.is_lump_sums
                for _, row in line.rows
                if as_of <= _parse_date(line.cell(row, line.start_col)) < to]
