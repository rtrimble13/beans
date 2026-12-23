#!/usr/bin/env python3
"""Read a `beans economic` config document, and vary one thing in a copy.

`beans economic npv` has flags for the global settings only. Once a line is an
explicit schedule those settings no longer feed it, so testing it means
running a changed document. This module makes the change: scale a line's
amounts, add points to its growth, or move the date work stops.

It works on the text and never writes a file. The caller runs the variant from
a temporary file, so the plan on disk is never touched.

Standalone like `econ_io`: the skill must work without importing beans. The
heading keywords below mirror beans' own, and a test holds them together.
"""

from __future__ import annotations

import re
from datetime import date, datetime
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


class Line:
    """One of the six lines: its mode, and where its table sits in the text."""

    def __init__(self, mode: str = "none"):
        self.mode = mode
        self.header: list[str] = []
        self.rows: list[tuple[int, list[str]]] = []   # (text line, cells)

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

    @property
    def has_own_growth(self) -> bool:
        """beans reads growth from the row, so the global setting is dead."""
        if self.is_schedule:
            return True
        return self.mode == "scalar" and any(
            self.cell(row, self.col("growth")) for _, row in self.rows[:1])


class Plan:
    def __init__(self, text: str):
        found = BASIS.search(text)
        self.basis = found.group(1).lower() if found else None
        # Blank the comments but keep the line numbers, as beans ignores them.
        self.text = re.sub(r"<!--.*?-->",
                           lambda m: "\n" * m.group(0).count("\n"),
                           text, flags=re.DOTALL)
        self.settings: dict[str, str] = {}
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
                continue
            if in_settings:
                cells = _cells(raw) if raw.strip().startswith("|") else []
                if len(cells) >= 2 and not _is_separator(cells):
                    key = cells[0].strip("* ").lower().replace(" ", "_")
                    self.settings[key] = cells[1]
                continue
            if current is None:
                continue
            mode = re.match(r"^\s*mode\s*:\s*(\w+)\s*$", raw, re.I)
            if mode:
                current.mode = mode.group(1).lower()
            elif raw.strip().startswith("|") and not table_done:
                cells = _cells(raw)
                if _is_separator(cells):
                    continue
                if not current.header:
                    current.header = cells
                else:
                    current.rows.append((number, cells))
            elif current.header:
                table_done = True             # beans reads the first table only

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

    def work_stops(self) -> date | None:
        """The date income falls to zero for good, if the schedule says so."""
        line = self.lines["income"]
        if not line.is_schedule:
            return None
        stop = None
        for _, row in line.rows:
            if line.amount(row) == 0:
                stop = stop or _parse_date(line.cell(row, line.start_col))
            else:
                stop = None
        # A schedule that is zero from its first row never had any income.
        first = _parse_date(line.cell(line.rows[0][1], line.start_col)) \
            if line.rows else None
        return stop if stop != first else None

    def spending_steps_with_work(self) -> bool:
        """Does spending change on the very date work stops?"""
        stop, line = self.work_stops(), self.lines["consumption"]
        return bool(stop and line.is_schedule and any(
            _parse_date(line.cell(row, line.start_col)) == stop
            for _, row in line.rows))

    def _move(self, kind: str, old: date, new: date) -> dict:
        """Move the row dated `old`. Going earlier, rows it overtakes go."""
        line, changes = self.lines[kind], {}
        column = line.start_col
        first = _parse_date(line.rows[0][1][column])
        if new <= first < old:
            raise CannotVary(f"{new} is before the {kind} schedule starts")
        for number, row in line.rows:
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
        """Work stops `years` later (negative: earlier). A change in spending
        dated the same day moves with it. Benefits do not."""
        stop = self.work_stops()
        if stop is None:
            raise CannotVary("the income schedule has no date it stops")
        new = add_years(stop, years)
        if new <= as_of:
            raise CannotVary(f"{new} is not after the as-of date {as_of}")
        if new == stop:
            return self.text
        changes = self._move("income", stop, new)
        if self.spending_steps_with_work():
            changes.update(self._move("consumption", stop, new))
        return self._rewrite(changes)
