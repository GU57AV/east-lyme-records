"""Small inline SVG charts for the website: no scripts and no libraries. Colors come from CSS classes
(.ch-*, in style.css), so charts follow the site's light and dark themes. Every chart has a text alternative
(aria-label plus a <title> on each mark), and callers put the numbers in a table next to it."""
from __future__ import annotations

from html import escape as esc

PALETTE = 4  # .ch-s0 ... .ch-s3


def money(v: float) -> str:
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= div:
            return f"${v / div:,.{1 if abs(v) < 100 * div else 0}f}{suf}"
    return f"${v:,.0f}"


def nice_step(span: float, ticks: int = 4) -> float:
    raw = span / ticks if span > 0 else 1
    mag = 10 ** len(str(int(raw))) / 10 if raw >= 1 else 0.1
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def _frame(w, h, label):
    return [f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(label)}" '
            f'preserveAspectRatio="xMidYMid meet">']


def line(series: list[tuple[str, dict]], label: str, fmt=lambda v: f"{v:,.0f}", w=640, h=300,
         marks: dict | None = None, baseline: float | None = None) -> str:
    """series: [(name, {x label: value})], x labels sorted as strings. marks: {x label: note} draws a dashed
    vertical line with the note. baseline draws a stronger grid line at that value (e.g. 100 for an index)."""
    xs = sorted({x for _, s in series for x in s})
    vals = [v for _, s in series for v in s.values()]
    if not xs or not vals:
        return ""
    lo, hi = min(vals + ([baseline] if baseline is not None else [])), max(vals)
    step = nice_step(hi - lo)
    lo = (lo // step) * step
    hi = -(-hi // step) * step
    legend, lx, row = [], 54, 0  # legend items flow left to right, wrapping by their text length
    for i, (name, _) in enumerate(series):
        width = 28 + 6.6 * len(name)
        if lx + width > w - 10 and lx > 54:
            lx, row = 54, row + 1
        legend.append((i, name, lx, 12 + 20 * row))
        lx += width + 14
    L, R, T, B = 54, 14, 14 + 20 * (row + 1), 30
    pw, ph = w - L - R, h - T - B
    X = lambda i: L + (pw * i / max(1, len(xs) - 1))
    Y = lambda v: T + ph - ph * (v - lo) / ((hi - lo) or 1)
    o = _frame(w, h, label)
    for i, name, lx, ly in legend:
        o.append(f'<rect class="ch-s{i % PALETTE}" x="{lx}" y="{ly - 9}" width="14" height="4" rx="2"/>'
                 f'<text class="ch-t" x="{lx + 20}" y="{ly - 3}">{esc(name)}</text>')
    v = lo
    while v <= hi + step / 2:
        cls = "ch-base" if baseline is not None and abs(v - baseline) < step / 100 else "ch-grid"
        o.append(f'<line class="{cls}" x1="{L}" x2="{w - R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                 f'<text class="ch-t ch-y" x="{L - 6}" y="{Y(v) + 4:.1f}">{esc(fmt(v))}</text>')
        v += step
    every = max(1, round(len(xs) / 8))
    for i, x in enumerate(xs):
        if i % every == 0 or i == len(xs) - 1:
            o.append(f'<text class="ch-t ch-x" x="{X(i):.1f}" y="{h - 10}">{esc(x)}</text>')
    for x, note in (marks or {}).items():
        if x in xs:
            i = xs.index(x)
            o.append(f'<line class="ch-mark" x1="{X(i):.1f}" x2="{X(i):.1f}" y1="{T}" y2="{T + ph}"/>'
                     f'<text class="ch-t ch-note" x="{X(i) + 4:.1f}" y="{T + 12}">{esc(note)}</text>')
    for i, (name, s) in enumerate(series):
        pts = [(X(xs.index(x)), Y(val), x, val) for x, val in sorted(s.items())]
        o.append(f'<polyline class="ch-l{i % PALETTE}" points="' + " ".join(f"{a:.1f},{b:.1f}" for a, b, _, _ in pts) + '"/>')
        for a, b, x, val in pts:
            o.append(f'<circle class="ch-s{i % PALETTE}" cx="{a:.1f}" cy="{b:.1f}" r="3">'
                     f'<title>{esc(name)}, {esc(x)}: {esc(fmt(val))}</title></circle>')
    o.append("</svg>")
    return "".join(o)


def bars(items: list[tuple[str, float]], label: str, fmt=lambda v: f"{v:,.0f}", w=640, h=260,
         highlight: set | None = None, value_labels: bool = True) -> str:
    """Vertical bars, one per (label, value); labels in `highlight` get the accent color."""
    if not items:
        return ""
    hi = max(v for _, v in items) or 1
    step = nice_step(hi)
    hi = -(-hi // step) * step
    L, R, T, B = 54, 10, 16, 30
    pw, ph = w - L - R, h - T - B
    Y = lambda v: T + ph - ph * v / hi
    o = _frame(w, h, label)
    v = 0.0
    while v <= hi + step / 2:
        o.append(f'<line class="ch-grid" x1="{L}" x2="{w - R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                 f'<text class="ch-t ch-y" x="{L - 6}" y="{Y(v) + 4:.1f}">{esc(fmt(v))}</text>')
        v += step
    slot = pw / len(items)
    bw = min(46, slot * 0.72)
    every = max(1, round(len(items) / 12))
    for i, (lab, val) in enumerate(items):
        x = L + slot * i + (slot - bw) / 2
        cls = "ch-s1" if highlight and lab in highlight else "ch-s0"
        o.append(f'<rect class="{cls}" x="{x:.1f}" y="{Y(val):.1f}" width="{bw:.1f}" height="{max(0, T + ph - Y(val)):.1f}" rx="3">'
                 f'<title>{esc(lab)}: {esc(fmt(val))}</title></rect>')
        if value_labels and len(items) <= 12:
            o.append(f'<text class="ch-t ch-v" x="{x + bw / 2:.1f}" y="{Y(val) - 5:.1f}">{esc(fmt(val))}</text>')
        if i % every == 0 or i == len(items) - 1:
            o.append(f'<text class="ch-t ch-x" x="{x + bw / 2:.1f}" y="{h - 10}">{esc(lab)}</text>')
    o.append("</svg>")
    return "".join(o)


def hbars(rows: list[tuple[str, float, str]], label: str, maxv: float = 100, suffix: str = "%", w=640) -> str:
    """Horizontal bars: (label, value, css class) per row, e.g. on-time share by board with a grade color."""
    if not rows:
        return ""
    rh, L, R = 26, 248, 48
    h = rh * len(rows) + 8
    o = _frame(w, h, label)
    for i, (lab, val, cls) in enumerate(rows):
        y = 4 + i * rh
        bw = (w - L - R) * max(0, min(val, maxv)) / maxv
        o.append(f'<text class="ch-t ch-lab" x="{L - 8}" y="{y + 16}">{esc(lab if len(lab) <= 38 else lab[:36] + "…")}</text>'
                 f'<rect class="ch-track" x="{L}" y="{y + 5}" width="{w - L - R}" height="14" rx="7"/>'
                 f'<rect class="{cls}" x="{L}" y="{y + 5}" width="{bw:.1f}" height="14" rx="7">'
                 f'<title>{esc(lab)}: {val:.0f}{suffix}</title></rect>'
                 f'<text class="ch-t" x="{L + bw + 6:.1f}" y="{y + 16}">{val:.0f}{suffix}</text>')
    o.append("</svg>")
    return "".join(o)
