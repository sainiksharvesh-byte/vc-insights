"""Small inline-SVG charts. No JavaScript libraries, nothing loaded from other sites.

Rules followed (from the data-viz method this project uses):
- one axis per chart, never two scales; different units go in separate charts
- thin marks, 4px rounded bar ends at the data end, 2px gaps, hairline grid
- one series = one colour (slot 1); several series take slots in a fixed order
- a legend for 2+ series plus a label at each line's end; values only selectively
- every mark has a tooltip (data-tip, shown by site.js) and every chart a table twin
"""
from __future__ import annotations

import html
import math

SERIES = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)"]


def _nice_ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    if hi == lo:
        hi = lo + 1
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    ticks, v = [], start
    while v <= hi + step * 0.001:
        ticks.append(round(v, 10))
        v += step
    if ticks[-1] < hi:
        ticks.append(ticks[-1] + step)
    return ticks


def _table(headers: list[str], rows: list[list[str]]) -> str:
    th = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return (f'<details class="tableview"><summary>Table view</summary>'
            f'<table class="data"><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></details>')


def bar_chart(points: list[tuple[str, float]], fmt, title: str, note: str = "") -> str:
    """Vertical bars for one series (e.g. revenue by year). Handles negative values."""
    if not points:
        return ""
    W, H, L, R, T, B = 560, 220, 64, 12, 16, 30
    vals = [v for _, v in points]
    ticks = _nice_ticks(min(0, min(vals)), max(0, max(vals)))
    lo, hi = ticks[0], ticks[-1]
    y = lambda v: T + (H - T - B) * (hi - v) / (hi - lo)
    pw = (W - L - R) / len(points)
    bw = min(56, pw - 2 - pw * 0.3)
    parts = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{html.escape(title)}">']
    for t in ticks:
        parts.append(f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                     f'<text class="tick" x="{L - 6}" y="{y(t) + 4:.1f}" text-anchor="end">{html.escape(fmt(t, short=True))}</text>')
    parts.append(f'<line class="axis" x1="{L}" x2="{W - R}" y1="{y(0):.1f}" y2="{y(0):.1f}"/>')
    for i, (label, v) in enumerate(points):
        x = L + i * pw + (pw - bw) / 2
        y0, y1 = y(0), y(v)
        top, h = min(y0, y1), max(abs(y1 - y0), 1)
        r = min(4, h / 2, bw / 2)
        # rounded only at the data end (away from the zero line)
        if v >= 0:
            d = (f"M{x},{y0} V{top + r} Q{x},{top} {x + r},{top} H{x + bw - r} "
                 f"Q{x + bw},{top} {x + bw},{top + r} V{y0} Z")
        else:
            bot = top + h
            d = (f"M{x},{y0} V{bot - r} Q{x},{bot} {x + r},{bot} H{x + bw - r} "
                 f"Q{x + bw},{bot} {x + bw},{bot - r} V{y0} Z")
        tip = html.escape(f"{label}: {fmt(v)}")
        parts.append(f'<path class="bar" d="{d}" fill="var(--series-1)" tabindex="0" data-tip="{tip}"/>')
        step = -(-len(points) // 10)               # at most ~10 labels; always label the last bar
        if i % step == 0 and (len(points) - 1 - i >= step or i == len(points) - 1) or i == len(points) - 1:
            parts.append(f'<text class="tick" x="{x + bw / 2:.1f}" y="{H - 10}" text-anchor="middle">{html.escape(label)}</text>')
    lx = L + (len(points) - 1) * pw + pw / 2
    lv = points[-1][1]
    ly = y(lv) - 6 if lv >= 0 else y(lv) + 14
    parts.append(f'<text class="val" x="{lx:.1f}" y="{ly:.1f}" text-anchor="middle">{html.escape(fmt(lv, short=True))}</text>')
    parts.append("</svg>")
    table = _table(["Period", "Value"], [[html.escape(l), html.escape(fmt(v))] for l, v in points])
    return (f'<figure class="chart"><figcaption>{html.escape(title)}'
            f'{f"<span>{html.escape(note)}</span>" if note else ""}</figcaption>{"".join(parts)}{table}</figure>')


def sparkline(values: list[float], w: int = 120, h: int = 32) -> str:
    """Tiny trend line for a stat tile (no axes); the full chart with hover is elsewhere on the page."""
    if len(values) < 3:
        return ""
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1
    pts = " ".join(f"{2 + (w - 4) * i / (len(values) - 1):.1f},{2 + (h - 4) * (hi - v) / span:.1f}" for i, v in enumerate(values))
    ex, ey = pts.split()[-1].split(",")
    return (f'<svg class="spark" viewBox="0 0 {w} {h}" width="{w}" height="{h}" aria-hidden="true">'
            f'<polyline points="{pts}" fill="none" stroke="var(--series-1)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
            f'<circle cx="{ex}" cy="{ey}" r="3" fill="var(--series-1)"/></svg>')


def line_chart(series: dict[str, list[tuple[str, float]]], fmt, title: str, note: str = "", xlabel=None) -> str:
    """Up to 4 series on one shared x (periods) and one y-axis (same unit).
    xlabel(p) -> text or "" picks which periods get an axis label (default: all)."""
    series = {k: v for k, v in list(series.items())[:4] if v}
    if not series:
        return ""
    xs = sorted({p for pts in series.values() for p, _ in pts})
    if len(xs) < 2:
        return ""
    W, H, L, R, T, B = 560, 230, 52, 110, 16, 30
    vals = [v for pts in series.values() for _, v in pts]
    ticks = _nice_ticks(min(0, min(vals)), max(vals))
    lo, hi = ticks[0], ticks[-1]
    y = lambda v: T + (H - T - B) * (hi - v) / (hi - lo)
    x = lambda p: L + (W - L - R) * xs.index(p) / (len(xs) - 1)
    parts = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{html.escape(title)}">']
    for t in ticks:
        parts.append(f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                     f'<text class="tick" x="{L - 6}" y="{y(t) + 4:.1f}" text-anchor="end">{html.escape(fmt(t, short=True))}</text>')
    for p in xs:
        lab = xlabel(p) if xlabel else p
        if lab:
            parts.append(f'<text class="tick" x="{x(p):.1f}" y="{H - 10}" text-anchor="middle">{html.escape(lab)}</text>')
    dot_r = 4 if len(xs) <= 24 else 0              # long series: no dots, hover still works
    legend = []
    for i, (name, pts) in enumerate(series.items()):
        col = SERIES[i]
        pts = sorted(pts, key=lambda t: xs.index(t[0]))
        d = " ".join(f"{'M' if j == 0 else 'L'}{x(p):.1f},{y(v):.1f}" for j, (p, v) in enumerate(pts))
        parts.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="2"/>')
        for p, v in pts:
            tip = html.escape(f"{name}, {p}: {fmt(v)}")
            hit_r = 12 if len(xs) <= 24 else max(4, (W - L - R) / (len(xs) - 1) / 2 + 1)
            parts.append((f'<circle class="dot" cx="{x(p):.1f}" cy="{y(v):.1f}" r="{dot_r}" fill="{col}"/>' if dot_r else "")
                         + f'<circle class="hit" cx="{x(p):.1f}" cy="{y(v):.1f}" r="{hit_r:.1f}" tabindex="0" data-tip="{tip}"/>')
        ep, ev = pts[-1]
        parts.append(f'<text class="end" x="{x(ep) + 8:.1f}" y="{y(ev) + 4:.1f}">{html.escape(name[:16])} {html.escape(fmt(ev, short=True))}</text>')
        legend.append(f'<span><i style="background:{col}"></i>{html.escape(name)}</span>')
    parts.append("</svg>")
    rows = [[html.escape(p)] + [html.escape(fmt(dict(pts).get(p))) if dict(pts).get(p) is not None else "–"
                                for pts in series.values()] for p in xs]
    table = _table(["Period", *series.keys()], rows)
    leg = f'<div class="legend">{"".join(legend)}</div>' if len(series) > 1 else ""
    return (f'<figure class="chart"><figcaption>{html.escape(title)}'
            f'{f"<span>{html.escape(note)}</span>" if note else ""}</figcaption>{leg}{"".join(parts)}{table}</figure>')


def hbar_chart(points: list[tuple[str, float, str]], fmt, title: str, note: str = "") -> str:
    """Ranked horizontal bars, one series. points: (label, value, tooltip extra)."""
    if not points:
        return ""
    longest = max(len(l) for l, _, _ in points)
    row, R = 26, 60
    L = min(330, 6.4 * min(longest, 52) + 14)       # label column as wide as the longest label needs
    W = L + 300
    H = row * len(points) + 10
    hi = max(max(v for _, v, _ in points), 0) or 1
    parts = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{html.escape(title)}">']
    for i, (label, v, extra) in enumerate(points):
        yy = 5 + i * row
        w = max(2, (W - L - R) * max(v, 0) / hi)
        r = min(4, w / 2)
        d = f"M{L},{yy + 3} H{L + w - r} Q{L + w},{yy + 3} {L + w},{yy + 3 + r} V{yy + row - 5 - r} Q{L + w},{yy + row - 5} {L + w - r},{yy + row - 5} H{L} Z"
        tip = html.escape(f"{label}: {fmt(v)}{' · ' + extra if extra else ''}")
        lab = label if len(label) <= 52 else label[:51] + "…"
        parts.append(f'<text class="tick" x="{L - 8}" y="{yy + row / 2 + 3:.1f}" text-anchor="end">{html.escape(lab)}</text>'
                     f'<path class="bar" d="{d}" fill="var(--series-1)" tabindex="0" data-tip="{tip}"/>'
                     f'<text class="val" x="{L + w + 6:.1f}" y="{yy + row / 2 + 3:.1f}">{html.escape(fmt(v, short=True))}</text>')
    parts.append(f'<line class="axis" x1="{L}" x2="{L}" y1="0" y2="{H}"/></svg>')
    table = _table(["Item", "Value", "Detail"], [[html.escape(l), html.escape(fmt(v)), html.escape(e)] for l, v, e in points])
    return (f'<figure class="chart"><figcaption>{html.escape(title)}'
            f'{f"<span>{html.escape(note)}</span>" if note else ""}</figcaption>{"".join(parts)}{table}</figure>')


def heat_table(rows: list[tuple[str, str]], cols: list[tuple[str, str]], value, link=None, title: str = "", note: str = "") -> str:
    """Counts in a grid, each cell shaded light -> dark in one hue (sequential). rows/cols: (id, label);
    value(row_id, col_id) -> number; link(row_id, col_id) -> href or None. Numbers stay in the cell."""
    vals = [value(r, c) for r, _ in rows for c, _ in cols]
    hi = max(vals, default=0) or 1
    head = "".join(f'<th scope="col">{html.escape(l)}</th>' for _, l in cols)
    body = []
    for r, rl in rows:
        cells = []
        for c, cl in cols:
            v = value(r, c)
            if not v:
                cells.append('<td class="z">·</td>')
                continue
            pct = 12 + 78 * (v / hi) ** 0.6           # perceptual spread; never fully white or fully dark
            tip = html.escape(f"{rl} × {cl}: {v:,}")
            inner = f'<a href="{html.escape(link(r, c))}">{v:,}</a>' if link and link(r, c) else f"{v:,}"
            cells.append(f'<td style="--v:{pct:.0f}%" class="{"hi" if pct > 55 else ""}" data-tip="{tip}">{inner}</td>')
        body.append(f'<tr><th scope="row">{html.escape(rl)}</th>{"".join(cells)}</tr>')
    cap = (f'<figcaption>{html.escape(title)}{f"<span>{html.escape(note)}</span>" if note else ""}</figcaption>' if title else "")
    return (f'<figure class="chart">{cap}<div class="scroll"><table class="heat"><thead><tr><th></th>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div></figure>')
