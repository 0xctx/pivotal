"""Draws the README's picture, data/charts.svg, from the first four series with two readings or more, and data/chart.svg
from the first one alone."""

import html
import unicodedata
from datetime import datetime

from lib import DATA, history, load

W, H, GAP = 560, 170, 12
LEFT, RIGHT, TOP = 14, W - 14, 60


def short(v: float) -> str:
    """Three digits and a unit: 350B, 161k, 42."""
    three = float(f"{v:.3g}")  # rounded first, so 999,600 is 1M and not 1,000k
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e4, "k")):
        if abs(v) >= size or abs(three) >= size > 1e4:
            return f"{three / (1e3 if unit == 'k' else size):g}{unit}"
    return f"{v:,.4g}" if abs(v) < 1000 else f"{v:,.0f}"


def cut(text: str, most: int) -> str:
    """The text in at most `most` columns: a Chinese or Japanese character or an emoji takes two."""
    out, used = "", 0
    for c in text:
        used += 2 if unicodedata.east_asian_width(c) in "WF" else 1
        if used > most:
            break
        out += c
    return out


def thin(pts: list, most: int = 300) -> list:
    """At most about `most` points, with the lowest and highest of each stretch: the picture has 532 pixels across."""
    if len(pts) <= most:
        return pts
    size, out = len(pts) / (most // 2), [pts[0]]
    for i in range(most // 2):
        part = pts[int(i * size):int((i + 1) * size)]
        out += sorted({min(part, key=lambda p: p[1]), max(part, key=lambda p: p[1])})
    return [*out, pts[-1]]


def panel(s: dict, high: int = H) -> str:
    bottom = high - 28
    pts = [(datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").timestamp(), v) for t, v in s["points"]]
    (t0, _), (t1, last) = pts[0], pts[-1]
    lo, hi = min(v for _, v in pts), max(v for _, v in pts)
    x = lambda t: LEFT + (RIGHT - LEFT) * (t - t0) / ((t1 - t0) or 1)  # noqa: E731
    y = lambda v: bottom - (bottom - TOP) * ((v - lo) / (hi - lo) if hi > lo else .5)  # noqa: E731
    line = " ".join(f"{'L' if i else 'M'}{x(t):.1f} {y(v):.1f}" for i, (t, v) in enumerate(thin(pts)))
    unit = f" {s['unit']}" if s["unit"] else ""
    exact = lambda v: f"{v:,.0f}" if 1000 <= abs(v) < 1e7 else short(v)  # noqa: E731  (161k to 161k says nothing)
    span = f"low {exact(lo)} · high {exact(hi)}" if hi > lo else ""  # the line fills the panel: this is its scale
    return (f'<rect width="{W}" height="{high}" rx="8" fill="#0c1018" stroke="#1f2736"/>'
            f'<text x="14" y="24" fill="#a3acbd" font-size="13">{html.escape(cut(s["title"], 60))}</text>'
            f'<text x="14" y="48" fill="#e8ecf4" font-size="20" font-weight="700">{html.escape(short(last) + unit)}</text>'
            f'<path d="M{LEFT} {bottom + .5}H{RIGHT}" stroke="#1f2736"/>'
            f'<path class="line" d="{line}" fill="none" stroke="#3ef4ff" stroke-width="2" stroke-linejoin="round"/>'
            f'<text x="{RIGHT}" y="46" fill="#a3acbd" font-size="13" text-anchor="end">{span}</text>'
            f'<circle cx="{x(t1):.1f}" cy="{y(last):.1f}" r="3.5" fill="#3ef4ff"/>'
            f'<text x="14" y="{high - 9}" fill="#a3acbd" font-size="11">{s["points"][0][0][:10]}</text>'
            f'<text x="{RIGHT}" y="{high - 9}" fill="#a3acbd" font-size="11" text-anchor="end">'
            f'{s["points"][-1][0][:10]}, {len(pts)} readings</text>')


def draw(series: list[dict], most: int = 4) -> str:
    ready = [s for s in series if s["points"]]
    show = ([s for s in ready if len(s["points"]) > 1] or ready)[:most]
    rows = max(1, (len(show) + 1) // 2)
    wide, high = 2 * W + GAP + 2, rows * (H + GAP) - GAP + 2
    if len(show) == 1:  # one chart fills a 16:9 picture
        wide, high = W + 2, W * 9 // 16 + 2
    each = high - 2 if len(show) == 1 else H
    cells = "".join(f'<g transform="translate({1 + i % 2 * (W + GAP)} {1 + i // 2 * (H + GAP)})">{panel(s, each)}</g>'
                    for i, s in enumerate(show))
    label = html.escape("; ".join(f"{cut(s['title'], 60)}: {short(s['points'][-1][1])}" for s in show) or "No readings yet")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {wide} {high}" role="img" aria-label="{label}" '
            f'font-family="ui-monospace,Menlo,Consolas,monospace">{cells}</svg>\n')


def current(most: int = 4) -> str:
    return draw([{"title": s["title"], "unit": s.get("unit", ""), "points": history(s["id"])} for s in load()], most)


def save() -> None:
    (DATA / "charts.svg").write_text(current())
    (DATA / "chart.svg").write_text(current(1))


if __name__ == "__main__":
    save()
