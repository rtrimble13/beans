"""SVG charts for reports, on the standard library alone.

Two layers:

* A **chart spec**: a plain, JSON-serializable dict that says what to draw
  (`bars`, `line`, `hbars`, `waterfall`, `bullet` or `multiples`), with
  values in major units. `beans chart render SPEC.json` takes one directly,
  so a caller with data beans does not have (the beans-report skill's trend
  classifications, say) draws with the same renderer and the same style.
* **Builders** that turn a report's data (the dict behind `--json`) into a
  spec: `net_worth_chart`, `trend_chart`, `income_chart`, `cashflow_chart`,
  `budget_chart`.

`render(spec)` returns the SVG document as a string.

The charts are meant to sit in a markdown report beside the table they
summarise, so the rules here are about not misleading a reader:

* Bars start at zero. Lines may start elsewhere, and their axis says where.
* One y-axis per chart. Never two scales on one plot.
* A period still in progress is hatched and labelled, never drawn as if it
  were comparable to the whole ones.
* A missing value (`None`) is a gap, never a zero.
* Output is deterministic: no timestamps, no random ids, fixed number
  formatting. The same spec always gives byte-identical SVG, so a chart
  diffs cleanly across runs and can be covered by a digest.

Light and dark colours are both chosen here: the SVG carries a
`prefers-color-scheme` block, so a viewer in dark mode (GitHub's dark theme,
for instance) gets the dark steps rather than a white card.
"""

from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal, InvalidOperation
from xml.sax.saxutils import escape

from beans.utils import BeansError

KINDS = ("bars", "line", "hbars", "waterfall", "bullet", "multiples")

FONT = ("-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, "
        "Helvetica, Arial, sans-serif")
WIDTH = 760

# Role -> (light, dark). Categorical slots s1..s3 follow a validated
# colourblind-safe order (blue, orange, aqua) and are assigned in that fixed
# order, never cycled. Status colours (good, bad) are reserved for state —
# a loss, an over-budget line — and always appear with a text label.
THEME: dict[str, tuple[str, str]] = {
    "bg":      ("#ffffff", "#161b22"),
    "panel":   ("#f6f7f9", "#1f252d"),
    "ink":     ("#191919", "#e6e6e6"),
    "ink2":    ("#666666", "#9ca3ab"),
    "grid":    ("#ebebeb", "#2a3038"),
    "axis":    ("#c4c4c4", "#4a525c"),
    "s1":      ("#257de0", "#338ced"),
    "s2":      ("#f47230", "#e76624"),
    "s3":      ("#00b894", "#00a888"),
    "muted":   ("#b9c7d8", "#4a5a70"),
    "good":    ("#1a7f37", "#3fb950"),
    "bad":     ("#cf222e", "#f85149"),
    "badge":   ("#e7eef9", "#1f3352"),
    "badgeink": ("#1b5fae", "#9cc3f5"),
}
SERIES = ("s1", "s2", "s3")

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


# -- numbers -----------------------------------------------------------------


def _num(value) -> Decimal | None:
    """A spec value as a Decimal; None stays None (a gap, not a zero)."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise BeansError(f"not a number: {value!r}")
    try:
        result = Decimal(str(value).replace(",", ""))
    except InvalidOperation:
        raise BeansError(f"not a number: {value!r}") from None
    if not result.is_finite():
        raise BeansError(f"not a number: {value!r}")
    return result


def fmt(value: Decimal, decimals: int) -> str:
    """A value as the reports print it: thousands separators, fixed places."""
    quantum = Decimal(1).scaleb(-decimals)
    return f"{value.quantize(quantum):,.{decimals}f}"


def fmt_signed(value: Decimal, decimals: int) -> str:
    text = fmt(value, decimals)
    return text if value < 0 else "+" + text


def compact(value: float) -> str:
    """Axis tick text: 0, 500, 1.5k, 2M."""
    magnitude = abs(value)
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if magnitude >= limit:
            text = f"{value / limit:.1f}".rstrip("0").rstrip(".")
            return text + suffix
    if magnitude and magnitude < 10 and value != int(value):
        return f"{value:.1f}".rstrip("0").rstrip(".")
    return f"{value:.0f}"


def nice_ticks(low: float, high: float, count: int = 4) -> list[float]:
    """Round tick values covering [low, high], always including zero when the
    range spans it."""
    if high == low:
        high = low + (abs(low) or 1)
    raw = (high - low) / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    start = math.floor(low / step + 1e-9) * step
    ticks = []
    value = start
    while value < high - 1e-9 * step:
        ticks.append(round(value, 10))
        value += step
    ticks.append(round(value, 10))
    return ticks


# -- canvas ------------------------------------------------------------------


class Canvas:
    """An SVG document under construction, styled by role classes."""

    def __init__(self, height: float, title: str, subtitle: str = "",
                 description: str = ""):
        self.height = height
        self.title = title
        self.subtitle = subtitle
        self.description = description
        self.body: list[str] = []
        self.defs: list[str] = []
        self.uid = hashlib.sha256(
            (title + subtitle).encode("utf-8")).hexdigest()[:8]

    def add(self, element: str) -> None:
        self.body.append(element)

    def text(self, x, y, content, size=11, role="ink2", anchor="start",
             weight=None) -> None:
        bold = f' font-weight="{weight}"' if weight else ""
        self.add(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" '
                 f'class="f-{role}" text-anchor="{anchor}"{bold}>'
                 f'{escape(str(content))}</text>')

    def line(self, x1, y1, x2, y2, role="grid", width=1, dash=None) -> None:
        extra = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" '
                 f'y2="{y2:.1f}" class="k-{role}" stroke-width="{width}"'
                 f'{extra}/>')

    def rect(self, x, y, w, h, role, rx=0, tip=None, extra="") -> None:
        title = f"<title>{escape(tip)}</title>" if tip else ""
        self.add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(w, 0):.1f}" '
                 f'height="{max(h, 0):.1f}" rx="{rx}" class="f-{role}"'
                 f'{extra}>{title}</rect>')

    def hatch(self) -> str:
        """The id of the diagonal hatch used for partial periods."""
        pattern_id = f"hatch-{self.uid}"
        if not any(pattern_id in d for d in self.defs):
            self.defs.append(
                f'<pattern id="{pattern_id}" width="6" height="6" '
                f'patternUnits="userSpaceOnUse" '
                f'patternTransform="rotate(45)">'
                f'<rect width="6" height="6" class="f-bg"/>'
                f'<line x1="0" y1="0" x2="0" y2="6" class="k-ink2" '
                f'stroke-width="2.5"/></pattern>')
        return pattern_id

    def legend(self, x, y, items: list[tuple[str, str, str]]) -> None:
        """items: (label, role, mark) with mark 'box', 'line' or 'tick'."""
        for label, role, mark in items:
            if mark == "box":
                self.rect(x, y - 9, 10, 10, role, rx=2)
            elif mark == "line":
                self.add(f'<line x1="{x - 1}" y1="{y - 4}" x2="{x + 11}" '
                         f'y2="{y - 4}" class="k-{role}" stroke-width="2.5" '
                         f'stroke-linecap="round"/>')
            else:
                self.line(x + 5, y - 11, x + 5, y + 2, role, 2)
            self.text(x + 16, y, label, 12, "ink")
            x += 16 + text_width(label, 12) + 18

    def render(self) -> str:
        def css(mode: int) -> str:
            return "".join(f".f-{r}{{fill:{c[mode]}}}"
                           f".k-{r}{{stroke:{c[mode]}}}"
                           f".c-{r}{{stop-color:{c[mode]}}}"
                           for r, c in THEME.items())
        light, dark = css(0), css(1)
        head = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" '
            f'height="{self.height:.0f}" viewBox="0 0 {WIDTH} '
            f'{self.height:.0f}" font-family="{escape(FONT)}" role="img" '
            f'aria-labelledby="t-{self.uid} d-{self.uid}">',
            f'<title id="t-{self.uid}">{escape(self.title)}</title>',
            f'<desc id="d-{self.uid}">'
            f'{escape(self.description or self.subtitle)}</desc>',
            f"<style>{light}"
            f"@media (prefers-color-scheme: dark){{{dark}}}</style>",
        ]
        if self.defs:
            head.append("<defs>" + "".join(self.defs) + "</defs>")
        head.append(f'<rect width="{WIDTH}" height="{self.height:.0f}" '
                    f'rx="8" class="f-bg"/>')
        head.append(f'<text x="24" y="32" font-size="15" font-weight="600" '
                    f'class="f-ink">{escape(self.title)}</text>')
        if self.subtitle:
            head.append(f'<text x="24" y="52" font-size="12" '
                        f'class="f-ink2">{escape(self.subtitle)}</text>')
        return "\n".join(head + self.body + ["</svg>"]) + "\n"


def text_width(text: str, size: float) -> float:
    """A conservative estimate of rendered text width, for layout."""
    return 0.58 * size * len(str(text))


def _bar_path(x, y0, w, value_y, r=3) -> str:
    """A bar from baseline y0 to value_y with its data end rounded."""
    h = abs(value_y - y0)
    r = min(r, w / 2, h)
    if value_y <= y0:   # grows up
        top = value_y
        return (f"M{x:.1f},{y0:.1f} V{top + r:.1f} "
                f"Q{x:.1f},{top:.1f} {x + r:.1f},{top:.1f} "
                f"H{x + w - r:.1f} Q{x + w:.1f},{top:.1f} "
                f"{x + w:.1f},{top + r:.1f} V{y0:.1f} Z")
    bottom = value_y   # grows down (a negative value)
    return (f"M{x:.1f},{y0:.1f} V{bottom - r:.1f} "
            f"Q{x:.1f},{bottom:.1f} {x + r:.1f},{bottom:.1f} "
            f"H{x + w - r:.1f} Q{x + w:.1f},{bottom:.1f} "
            f"{x + w:.1f},{bottom - r:.1f} V{y0:.1f} Z")


# -- spec validation ---------------------------------------------------------


def validate(spec: dict) -> dict:
    """Check a spec's shape and return it with values parsed to Decimal."""
    if not isinstance(spec, dict):
        raise BeansError("a chart spec must be a JSON object")
    kind = spec.get("chart")
    if kind not in KINDS:
        raise BeansError(f"unknown chart {kind!r} (use one of: "
                         f"{', '.join(KINDS)})")
    if not spec.get("title"):
        raise BeansError("a chart needs a title")
    out = dict(spec)
    out["decimals"] = int(spec.get("decimals", 2))
    if kind in ("bars", "line", "hbars"):
        categories = spec.get("categories") or []
        series = spec.get("series") or []
        if not categories:
            raise BeansError(f"a {kind} chart needs categories")
        if not 1 <= len(series) <= len(SERIES):
            raise BeansError(f"a {kind} chart takes 1 to {len(SERIES)} "
                             "series")
        parsed = []
        for s in series:
            values = [_num(v) for v in s.get("values", [])]
            if len(values) != len(categories):
                raise BeansError(
                    f"series {s.get('name')!r} has {len(values)} values for "
                    f"{len(categories)} categories")
            parsed.append({**s, "values": values})
        out["series"] = parsed
        partial = spec.get("partial") or [False] * len(categories)
        if len(partial) != len(categories):
            raise BeansError("partial needs one flag per category")
        out["partial"] = [bool(p) for p in partial]
    elif kind == "waterfall":
        steps = spec.get("steps") or []
        if len(steps) < 2:
            raise BeansError("a waterfall needs at least two steps")
        out["steps"] = [{**s, "value": _num(s.get("value"))} for s in steps]
        for s in out["steps"]:
            if s["value"] is None:
                raise BeansError("every waterfall step needs a value")
            if s.get("kind", "delta") not in ("total", "delta"):
                raise BeansError("a waterfall step is a total or a delta")
    elif kind == "bullet":
        rows = spec.get("rows") or []
        if not rows:
            raise BeansError("a bullet chart needs rows")
        out["rows"] = [{**r, "actual": _num(r.get("actual")),
                        "target": _num(r.get("target"))} for r in rows]
    elif kind == "multiples":
        panels = spec.get("panels") or []
        if not 1 <= len(panels) <= 8:
            raise BeansError("a multiples chart takes 1 to 8 panels")
        parsed = []
        for p in panels:
            values = [_num(v) for v in p.get("values", [])]
            if len(values) < 2:
                raise BeansError("each panel needs at least two values")
            fit = p.get("fit")
            if fit is not None:
                fit = [_num(fit[0]), _num(fit[1])]
            parsed.append({**p, "values": values, "fit": fit})
        out["panels"] = parsed
    return out


def render(spec: dict) -> str:
    """The SVG document for a chart spec."""
    spec = validate(spec)
    return _RENDERERS[spec["chart"]](spec)


def render_json(text: str) -> str:
    try:
        spec = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BeansError(f"chart spec is not valid JSON: {exc}") from None
    return render(spec)


# -- renderers ---------------------------------------------------------------


def _describe(spec: dict) -> str:
    """A text summary for screen readers: every figure the chart draws."""
    d = spec["decimals"]
    parts = []
    if spec["chart"] in ("bars", "line", "hbars"):
        for i, cat in enumerate(spec["categories"]):
            cells = []
            for s in spec["series"]:
                v = s["values"][i]
                cells.append(f"{s.get('name', '')} "
                             f"{'n/a' if v is None else fmt(v, d)}".strip())
            flag = " (partial)" if spec["partial"][i] else ""
            parts.append(f"{cat}{flag}: {', '.join(cells)}")
    elif spec["chart"] == "waterfall":
        parts = [f"{s['label']}: {fmt(s['value'], d)}"
                 for s in spec["steps"]]
    elif spec["chart"] == "bullet":
        parts = [f"{r['label']}: {fmt(r['actual'], d)} of "
                 f"{fmt(r['target'], d)}" for r in spec["rows"]]
    elif spec["chart"] == "multiples":
        parts = [f"{p.get('title', '')}: {p.get('badge', '')} "
                 f"{p.get('note', '')}".strip() for p in spec["panels"]]
    return "; ".join(parts)


def _y_scale(values: list[Decimal], top: float, height: float,
             zero: bool, percent: bool = False):
    present = [float(v) for v in values if v is not None] or [0.0]
    low, high = min(present), max(present)
    if zero:
        low, high = min(low, 0.0), max(high, 0.0)
    else:
        pad = (high - low) * 0.1 or abs(high) * 0.05 or 1
        low, high = low - pad, high + pad
    ticks = nice_ticks(low, high)
    lo, hi = ticks[0], ticks[-1]

    def y(value: float) -> float:
        return top + height - height * (value - lo) / (hi - lo)
    return y, ticks


def _tick_label(value: float, percent: bool) -> str:
    return (f"{value:g}%" if percent else compact(value))


def _x_label(category: str, index: int, categories: list[str]) -> str:
    """'2026-03' reads as 'Mar', with the year on the first and on January;
    anything else (quarters, years, free text) is shown as given."""
    if len(category) == 7 and category[4] == "-" and category[5:].isdigit():
        month = int(category[5:])
        if 1 <= month <= 12:
            text = MONTHS[month - 1]
            if index == 0 or month == 1:
                text += f" ’{category[2:4]}"
            return text
    return category


def _axis_grid(c: Canvas, ticks, y, left, right, percent) -> None:
    for t in ticks:
        role = "axis" if t == 0 else "grid"
        c.line(left, y(t), right, y(t), role)
        c.text(left - 8, y(t) + 4, _tick_label(t, percent), 11, "ink2", "end")


def _legend_items(spec, mark):
    named = [s for s in spec["series"] if s.get("name")]
    if len(named) < 2:
        return []
    return [(s["name"], SERIES[i], mark)
            for i, s in enumerate(spec["series"]) if s.get("name")]


def _bars(spec: dict) -> str:
    cats, series, d = spec["categories"], spec["series"], spec["decimals"]
    percent = bool(spec.get("percent"))
    legend = _legend_items(spec, "box")
    top = 92 if legend else 72
    left, right, bottom = 64, 24, 48
    plot_h = 240
    height = top + plot_h + bottom + (18 if any(spec["partial"]) else 0)
    c = Canvas(height, spec["title"], spec.get("subtitle", ""),
               _describe(spec))
    if legend:
        c.legend(24, 78, legend)
    values = [v for s in series for v in s["values"]]
    y, ticks = _y_scale(values, top, plot_h, zero=True)
    _axis_grid(c, ticks, y, left, WIDTH - right, percent)
    slot = (WIDTH - left - right) / len(cats)
    group = min(slot * 0.7, 18 * len(series) + 2 * (len(series) - 1))
    bar_w = (group - 2 * (len(series) - 1)) / len(series)
    base = y(0)
    signed = bool(spec.get("signed"))
    for i, cat in enumerate(cats):
        cx = left + slot * (i + 0.5)
        x = cx - group / 2
        for j, s in enumerate(series):
            v = s["values"][i]
            if v is not None:
                role = SERIES[j]
                if signed and v < 0:
                    role = "bad"
                tip = f"{cat} {s.get('name', '')}: {fmt(v, d)}".replace(
                    "  ", " ")
                fill = (f'fill="url(#{c.hatch()})"' if spec["partial"][i]
                        else f'class="f-{role}"')
                c.add(f'<path d="{_bar_path(x, base, bar_w, y(float(v)))}" '
                      f'{fill}><title>{escape(tip)}</title></path>')
            x += bar_w + 2
        label = _x_label(cat, i, cats) + (" *" if spec["partial"][i] else "")
        c.text(cx, top + plot_h + 20, label, 11, "ink2", "middle")
    if any(spec["partial"]):
        c.text(left, height - 14, "* still in progress, not comparable to "
               "the others (hatched)", 11, "ink2")
    return c.render()


def _line(spec: dict) -> str:
    cats, series, d = spec["categories"], spec["series"], spec["decimals"]
    percent = bool(spec.get("percent"))
    legend = _legend_items(spec, "line")
    top = 92 if legend else 72
    left, right, bottom = 64, 100, 48
    plot_h = 200
    height = top + plot_h + bottom + (18 if any(spec["partial"]) else 0)
    c = Canvas(height, spec["title"], spec.get("subtitle", ""),
               _describe(spec))
    if legend:
        c.legend(24, 78, legend)
    values = [v for s in series for v in s["values"]]
    y, ticks = _y_scale(values, top, plot_h, zero=bool(spec.get("zero")))
    _axis_grid(c, ticks, y, left, WIDTH - right, percent)
    n = len(cats)
    step = (WIDTH - left - right) / max(n - 1, 1)

    def x(i):
        return left + (i * step if n > 1 else (WIDTH - left - right) / 2)

    for j, s in enumerate(series):
        role = SERIES[j]
        runs, run = [], []
        for i, v in enumerate(s["values"]):
            if v is None:
                if run:
                    runs.append(run)
                run = []
            else:
                run.append((x(i), y(float(v)), i))
        if run:
            runs.append(run)
        if len(series) == 1 and spec.get("area", True):
            grad = f"area-{c.uid}"
            c.defs.append(
                f'<linearGradient id="{grad}" x1="0" x2="0" y1="0" y2="1">'
                f'<stop offset="0" class="c-{role}" stop-opacity=".16"/>'
                f'<stop offset="1" class="c-{role}" stop-opacity="0"/>'
                f'</linearGradient>')
            base = top + plot_h
            for r in runs:
                if len(r) > 1:
                    pts = " L".join(f"{px:.1f},{py:.1f}" for px, py, _ in r)
                    c.add(f'<path d="M{pts} L{r[-1][0]:.1f},{base:.1f} '
                          f'L{r[0][0]:.1f},{base:.1f} Z" '
                          f'fill="url(#{grad})"/>')
        for r in runs:
            solid = [p for p in r if not spec["partial"][p[2]]]
            if len(solid) > 1:
                pts = " L".join(f"{px:.1f},{py:.1f}" for px, py, _ in solid)
                c.add(f'<path d="M{pts}" fill="none" class="k-{role}" '
                      f'stroke-width="2.5" stroke-linejoin="round" '
                      f'stroke-linecap="round"/>')
            # A partial period joins the line dashed.
            for a, b in zip(r, r[1:]):
                if spec["partial"][b[2]]:
                    c.add(f'<path d="M{a[0]:.1f},{a[1]:.1f} L{b[0]:.1f},'
                          f'{b[1]:.1f}" fill="none" class="k-{role}" '
                          f'stroke-width="2" stroke-dasharray="4 3"/>')
            for px, py, i in r:
                v = s["values"][i]
                shown = (f"{v:.1f}%" if percent else fmt(v, d))
                tip = f"{cats[i]} {s.get('name', '')}: {shown}".replace(
                    "  ", " ")
                c.add(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3" '
                      f'class="f-bg k-{role}" stroke-width="2">'
                      f'<title>{escape(tip)}</title></circle>')
    # Direct labels on each series' latest value, nudged apart so two
    # series ending close together do not print over each other.
    ends = []
    for j, s in enumerate(series):
        last = next((i for i in range(n - 1, -1, -1)
                     if s["values"][i] is not None), None)
        if last is not None:
            ends.append([y(float(s["values"][last])), j, last])
    ends.sort()
    for k in range(1, len(ends)):
        ends[k][0] = max(ends[k][0], ends[k - 1][0] + 16)
    for k in range(len(ends) - 1, -1, -1):
        limit = top + plot_h - 4 if k == len(ends) - 1 else ends[k + 1][0] - 16
        ends[k][0] = min(ends[k][0], limit)
    for label_y, j, last in ends:
        v = series[j]["values"][last]
        px, py = x(last), y(float(v))
        c.add(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" '
              f'class="f-{SERIES[j]} k-bg" stroke-width="2"/>')
        shown = f"{v:.1f}%" if percent else fmt(v, d)
        c.text(px + 10, label_y + 4, shown, 12, "ink", "start", 600)
    for i, cat in enumerate(cats):
        if n <= 13 or i % math.ceil(n / 13) == 0 or i == n - 1:
            label = _x_label(cat, i, cats) + (
                " *" if spec["partial"][i] else "")
            c.text(x(i), top + plot_h + 20, label, 11, "ink2", "middle")
    if any(spec["partial"]):
        c.text(left, height - 14, "* still in progress (dashed), not "
               "comparable to the others", 11, "ink2")
    return c.render()


def _hbars(spec: dict) -> str:
    cats, series, d = spec["categories"], spec["series"], spec["decimals"]
    legend = [(s.get("name", ""), ("s1", "muted", "ink")[j],
               ("box", "box", "tick")[j]) for j, s in enumerate(series)]
    legend = [item for item in legend if item[0]] if len(series) > 1 else []
    top = 92 if legend else 72
    left = 24 + max(text_width(cat, 12) for cat in cats) + 14
    left = min(left, 300)
    right = 90
    row_h = 34
    height = top + row_h * len(cats) + 28
    c = Canvas(height, spec["title"], spec.get("subtitle", ""),
               _describe(spec))
    if legend:
        c.legend(24, 78, legend)
    values = [float(v) for s in series for v in s["values"] if v is not None]
    ticks = nice_ticks(min(0.0, *values), max(0.0, *values))
    lo, hi = ticks[0], ticks[-1]
    plot_w = WIDTH - left - right

    def x(value: float) -> float:
        return left + plot_w * (value - lo) / (hi - lo)

    for t in ticks:
        c.line(x(t), top - 6, x(t), height - 26, "axis" if t == 0 else "grid")
        c.text(x(t), height - 10, compact(t), 11, "ink2", "middle")
    for i, cat in enumerate(cats):
        row_top = top + i * row_h
        c.text(left - 10, row_top + 17, cat, 12, "ink", "end")
        primary = series[0]["values"][i]
        ends = []
        if len(series) > 1 and series[1]["values"][i] is not None:
            v = float(series[1]["values"][i])
            c.rect(min(x(0), x(v)), row_top + 2, abs(x(v) - x(0)), 8,
                   "muted", rx=2,
                   tip=f"{cat} {series[1].get('name', '')}: "
                       f"{fmt(series[1]['values'][i], d)}")
            ends.append(max(x(0), x(v)))
        if primary is not None:
            v = float(primary)
            c.rect(min(x(0), x(v)), row_top + 12, abs(x(v) - x(0)), 12, "s1",
                   rx=2, tip=f"{cat} {series[0].get('name', '')}: "
                             f"{fmt(primary, d)}")
            ends.append(max(x(0), x(v)))
        if len(series) > 2 and series[2]["values"][i] is not None:
            v = float(series[2]["values"][i])
            c.line(x(v), row_top, x(v), row_top + 26, "ink", 2)
            ends.append(x(v))
        if primary is not None:
            c.text(max(ends) + 8, row_top + 22, fmt(primary, d), 11, "ink",
                   "start", 600)
    return c.render()


def _waterfall(spec: dict) -> str:
    steps, d = spec["steps"], spec["decimals"]
    top, left, right, bottom = 72, 64, 24, 64
    plot_h = 220
    height = top + plot_h + bottom
    c = Canvas(height, spec["title"], spec.get("subtitle", ""),
               _describe(spec))
    levels = []
    running = Decimal(0)
    for s in steps:
        if s.get("kind", "delta") == "total":
            start, end = Decimal(0), s["value"]
            running = s["value"]
        else:
            start, end = running, running + s["value"]
            running = end
        levels.append((start, end))
    y, ticks = _y_scale([v for pair in levels for v in pair], top, plot_h,
                        zero=True)
    _axis_grid(c, ticks, y, left, WIDTH - right, False)
    slot = (WIDTH - left - right) / len(steps)
    bar_w = min(56, slot * 0.6)
    prev_x = None
    for i, (s, (start, end)) in enumerate(zip(steps, levels)):
        cx = left + slot * (i + 0.5)
        total = s.get("kind", "delta") == "total"
        if total:
            role = "s1"
        elif s["value"] == 0:
            role = "axis"
        else:
            role = "good" if s["value"] > 0 else "bad"
        y0, y1 = y(float(start)), y(float(end))
        c.rect(cx - bar_w / 2, min(y0, y1), bar_w, max(abs(y1 - y0), 1),
               role, rx=2, tip=f"{s['label']}: {fmt(s['value'], d)}")
        if prev_x is not None:
            c.line(prev_x, y0 if not total else y1, cx - bar_w / 2,
                   y0 if not total else y1, "axis", 1, "3 3")
        prev_x = cx + bar_w / 2
        shown = fmt(s["value"], d) if total else fmt_signed(s["value"], d)
        c.text(cx, min(y0, y1) - 6, shown, 11, "ink", "middle", 600)
        for k, word in enumerate(_wrap(s["label"], 14)):
            c.text(cx, top + plot_h + 20 + 14 * k, word, 11, "ink2",
                   "middle")
    return c.render()


def _wrap(text: str, width: int) -> list[str]:
    lines, line = [], ""
    for word in str(text).split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return (lines + [line])[:3]


def _bullet(spec: dict) -> str:
    rows, d = spec["rows"], spec["decimals"]
    top = 92
    left = min(24 + max(text_width(r["label"], 12) for r in rows) + 14, 300)
    right = 150
    row_h = 30
    height = top + row_h * len(rows) + 28
    c = Canvas(height, spec["title"], spec.get("subtitle", ""),
               _describe(spec))
    c.legend(24, 78, [("Actual", "s1", "box"), ("Over budget", "bad", "box"),
                      ("Budget (100%)", "ink", "tick")])
    pcts = []
    for r in rows:
        if r["target"]:
            pcts.append(float(100 * r["actual"] / r["target"]))
        else:
            pcts.append(None)
    hi = max([150.0] + [p for p in pcts if p is not None])
    ticks = nice_ticks(0, hi)
    plot_w = WIDTH - left - right

    def x(p: float) -> float:
        return left + plot_w * p / ticks[-1]

    for t in ticks:
        c.line(x(t), top - 6, x(t), height - 26, "axis" if t == 0 else "grid")
        c.text(x(t), height - 10, f"{t:g}%", 11, "ink2", "middle")
    for i, (r, p) in enumerate(zip(rows, pcts)):
        row_top = top + i * row_h
        c.text(left - 10, row_top + 15, r["label"], 12, "ink", "end")
        if p is None:
            c.text(left + 4, row_top + 15, "no budget", 11, "ink2")
            continue
        over = p > 100
        c.rect(left, row_top + 5, x(min(p, 100)) - left, 14, "s1", rx=2,
               tip=f"{r['label']}: {fmt(r['actual'], d)} of "
                   f"{fmt(r['target'], d)}")
        if over:
            c.rect(x(100), row_top + 5, x(p) - x(100), 14, "bad", rx=2)
        c.line(x(100), row_top + 1, x(100), row_top + 23, "ink", 2)
        label = (f"{p:.1f}%  {fmt(r['actual'], d)} / {fmt(r['target'], d)}")
        c.text(max(x(p), x(100)) + 8, row_top + 16, label, 11,
               "bad" if over else "ink", "start", 600 if over else None)
    return c.render()


def _multiples(spec: dict) -> str:
    panels, d = spec["panels"], spec["decimals"]
    cols = 2 if len(panels) > 1 else 1
    gap = 24
    panel_w = (WIDTH - 48 - gap * (cols - 1)) / cols
    panel_h = 120
    rows = math.ceil(len(panels) / cols)
    top = 72
    height = top + rows * (panel_h + 16) + 8
    c = Canvas(height, spec["title"], spec.get("subtitle", ""),
               _describe(spec))
    for k, p in enumerate(panels):
        ox = 24 + (k % cols) * (panel_w + gap)
        oy = top + (k // cols) * (panel_h + 16)
        c.rect(ox, oy, panel_w, panel_h, "panel", rx=6)
        c.text(ox + 12, oy + 20, p.get("title", ""), 13, "ink", "start", 600)
        badge = str(p.get("badge", "")).upper()
        if badge:
            bw = text_width(badge, 10) + 20
            c.rect(ox + panel_w - bw - 12, oy + 8, bw, 18, "badge", rx=9)
            c.text(ox + panel_w - bw / 2 - 12, oy + 21, badge, 10,
                   "badgeink", "middle", 600)
        c.text(ox + 12, oy + 38, p.get("note", ""), 11, "ink2")
        values = p["values"]
        present = [float(v) for v in values if v is not None] or [0.0]
        fit = p.get("fit")
        span_vals = present[:]
        if fit:
            n = len(values)
            span_vals += [float(fit[0]), float(fit[0] + fit[1] * (n - 1))]
        if p.get("zero", True):
            lo, hi = min(0.0, *span_vals), max(0.0, *span_vals)
        else:
            lo, hi = min(span_vals), max(span_vals)
            pad = (hi - lo) * 0.15 or abs(hi) * 0.05 or 1
            lo, hi = lo - pad, hi + pad
        if hi == lo:
            hi = lo + 1
        gx, gy = ox + 12, oy + 50
        gw, gh = panel_w - 24 - 52, panel_h - 62
        n = len(values)

        def px(i):
            return gx + gw * i / (n - 1)

        def py(v):
            return gy + gh - gh * (v - lo) / (hi - lo)

        if lo <= 0 <= hi:
            c.line(gx, py(0), gx + gw, py(0), "axis")
        else:
            c.line(gx, gy + gh, gx + gw, gy + gh, "axis")
            c.text(gx + gw + 6, gy + gh + 4, compact(lo), 10, "ink2")
        c.text(gx + gw + 6, gy + 4, compact(hi), 10, "ink2")
        if fit:
            a, b = float(fit[0]), float(fit[1])
            c.add(f'<line x1="{gx:.1f}" y1="{py(a):.1f}" x2="{gx + gw:.1f}" '
                  f'y2="{py(a + b * (n - 1)):.1f}" class="k-s2" '
                  f'stroke-width="1.5" stroke-dasharray="4 3"/>')
        run = []
        for i, v in enumerate(values + [None]):
            if v is None:
                if len(run) > 1:
                    c.add('<path d="M' + " L".join(
                        f"{px(j):.1f},{py(float(w)):.1f}" for j, w in run)
                        + '" fill="none" class="k-s1" stroke-width="2" '
                        'stroke-linejoin="round"/>')
                run = []
            else:
                run.append((i, v))
        mark = p.get("mark")
        if mark is not None and 0 <= int(mark) < n and \
                values[int(mark)] is not None:
            m = int(mark)
            c.add(f'<circle cx="{px(m):.1f}" cy="{py(float(values[m])):.1f}" '
                  f'r="4" class="f-bg k-s2" stroke-width="2"/>')
        last = next((i for i in range(n - 1, -1, -1)
                     if values[i] is not None), None)
        if last is not None:
            c.add(f'<circle cx="{px(last):.1f}" '
                  f'cy="{py(float(values[last])):.1f}" r="3.5" '
                  f'class="f-s1"><title>{escape(fmt(values[last], d))}'
                  f'</title></circle>')
    return c.render()


_RENDERERS = {
    "bars": _bars,
    "line": _line,
    "hbars": _hbars,
    "waterfall": _waterfall,
    "bullet": _bullet,
    "multiples": _multiples,
}


# -- builders: report data -> spec -------------------------------------------


def _major(minor, decimals: int) -> Decimal | None:
    if minor is None:
        return None
    return Decimal(minor).scaleb(-decimals)


def _short(name: str) -> str:
    """'Expenses:Food:Groceries' -> 'Food · Groceries'."""
    parts = name.split(":")
    if len(parts) > 1 and parts[0] in ("Expenses", "Income", "Assets",
                                       "Liabilities", "Equity"):
        parts = parts[1:]
    return " · ".join(parts)


def _spec(chart: str, title: str, subtitle: str, decimals: int,
          **rest) -> dict:
    spec = {"chart": chart, "title": title, "subtitle": subtitle,
            "decimals": decimals}
    spec.update(rest)
    return spec


def _window(keys: list[str]) -> str:
    return keys[0] if len(keys) == 1 else f"{keys[0]} to {keys[-1]}"


NET_WORTH_KINDS = ("net-worth", "assets-liabilities")
TREND_KINDS = ("income-expenses", "net", "savings-rate", "accounts")


def net_worth_chart(data: dict, decimals: int,
                    kind: str = "net-worth") -> dict:
    rows = data["rows"]
    if not rows:
        raise BeansError("nothing to chart: no months in this window")
    months = [r["month"] for r in rows]
    if kind == "net-worth":
        series = [{"name": "Net worth",
                   "values": [_major(r["net_worth"], decimals)
                              for r in rows]}]
        title = "Net worth"
    elif kind == "assets-liabilities":
        series = [
            {"name": "Assets",
             "values": [_major(r["assets"], decimals) for r in rows]},
            {"name": "Liabilities",
             "values": [_major(r["liabilities"], decimals) for r in rows]},
        ]
        title = "Assets and liabilities"
    else:
        raise BeansError(f"unknown chart kind {kind!r} for net worth (use "
                         f"{', '.join(NET_WORTH_KINDS)})")
    return _spec("line", title, f"Month-end, {_window(months)}", decimals,
                 categories=months, series=series,
                 zero=kind == "assets-liabilities")


def trend_chart(data: dict, decimals: int, kind: str = "income-expenses",
                top: int = 6) -> dict:
    rows = data["rows"]
    keys = [r["period"] for r in rows]
    partial = [bool(r["partial"]) for r in rows]
    grain = "Monthly" if data["grain"] == "month" else "Quarterly"
    sub = f"{grain}, {_window(keys)}"
    if kind == "income-expenses":
        return _spec("bars", "Income and expenses", sub, decimals,
                     categories=keys, partial=partial, series=[
                         {"name": "Income", "values":
                          [_major(r["income"], decimals) for r in rows]},
                         {"name": "Expenses", "values":
                          [_major(r["expenses"], decimals) for r in rows]},
                     ])
    if kind == "net":
        return _spec("bars", "Net income", sub, decimals, categories=keys,
                     partial=partial, signed=True, series=[
                         {"name": "Net income", "values":
                          [_major(r["net_income"], decimals) for r in rows]},
                     ])
    if kind == "savings-rate":
        return _spec("line", "Savings rate", sub, 1, categories=keys,
                     partial=partial, percent=True, zero=True, area=False,
                     series=[{"name": "Savings rate", "values":
                              [r["savings_rate_pct"] for r in rows]}])
    if kind == "accounts":
        accounts = data["accounts"][:top]
        if not accounts:
            raise BeansError("nothing to chart: no account had any flow in "
                             "this window")
        panels = []
        for a in accounts:
            change = _major(a["change"], decimals)
            panels.append({
                "title": _short(a["account"]),
                "badge": a["type"],
                "note": (f"{fmt(_major(a['first'], decimals), decimals)} → "
                         f"{fmt(_major(a['last'], decimals), decimals)} "
                         f"({fmt_signed(change, decimals)})"),
                "values": [_major(v, decimals) for v in a["amounts"]],
            })
        return _spec("multiples", "Largest changes by account",
                     f"{sub} · first to last period · each panel on its "
                     "own scale", decimals, panels=panels)
    raise BeansError(f"unknown chart kind {kind!r} for a trend (use "
                     f"{', '.join(TREND_KINDS)})")


def income_chart(data: dict, decimals: int, top: int = 8) -> dict:
    """The largest expense lines for the period, against the prior period
    when the statement was run with --compare."""
    current = data["expenses"]
    prior = (data.get("compare") or {}).get("expenses")
    names = sorted(set(current) | set(prior or {}),
                   key=lambda n: (-max(current.get(n, 0),
                                       (prior or {}).get(n, 0)), n))[:top]
    if not names:
        raise BeansError("nothing to chart: no expenses in this period")
    series = [{"name": data["period"], "values":
               [_major(current.get(n, 0), decimals) for n in names]}]
    subtitle = f"Largest expense lines, {data['period']}"
    if prior is not None:
        series.append({"name": data["compare"]["period"], "values":
                       [_major(prior.get(n, 0), decimals) for n in names]})
        subtitle += f", against {data['compare']['period']}"
    return _spec("hbars", "Largest expenses", subtitle, decimals,
                 categories=[_short(n) for n in names], series=series)


def cashflow_chart(data: dict, decimals: int) -> dict:
    steps = [
        {"label": "Beginning cash", "kind": "total",
         "value": _major(data["cash_beginning"], decimals)},
        {"label": "Operating", "value": _major(data["net_operating"],
                                               decimals)},
        {"label": "Investing", "value": _major(data["net_investing"],
                                               decimals)},
        {"label": "Financing", "value": _major(data["net_financing"],
                                               decimals)},
        {"label": "Ending cash", "kind": "total",
         "value": _major(data["cash_ending"], decimals)},
    ]
    return _spec("waterfall", "Cash flow", f"Where cash went, "
                 f"{data['period']}", decimals, steps=steps)


def budget_chart(data: dict, decimals: int) -> dict:
    rows = [r for r in data["rows"] if r["type"] == "expense"]
    if not rows:
        raise BeansError("nothing to chart: no expense budgets are set")
    return _spec("bullet", "Budget used", f"Expense budgets, "
                 f"{data['period']}", decimals, rows=[
                     {"label": _short(r["account"]),
                      "actual": _major(r["actual"], decimals),
                      "target": _major(r["budget"], decimals)}
                     for r in rows])


def to_json(spec: dict) -> str:
    """A spec as JSON, Decimals written as strings so nothing is rounded."""
    def default(value):
        if isinstance(value, Decimal):
            return str(value)
        raise TypeError(f"not serializable: {value!r}")
    return json.dumps(spec, indent=2, default=default)


def write(path: str, spec: dict) -> None:
    """Render a spec and write it: `.svg` writes the chart, `.json` the spec
    itself (to edit, or to render later with `beans chart render`)."""
    if str(path).lower().endswith(".json"):
        validate(spec)
        content = to_json(spec) + "\n"
    else:
        content = render(spec)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
