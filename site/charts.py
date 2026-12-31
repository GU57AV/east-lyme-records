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


# Colors written into each chart as SVG attributes, used only if the stylesheet's .ch-* rules are missing (e.g. a
# browser still holding an older style.css); the stylesheet overrides them, so light and dark themes still apply.
# Without them SVG draws everything black, which vanishes on the dark theme.
FALLBACK = {
    "ch-s0": 'fill="#4fb3a3"', "ch-s1": 'fill="#e0664b"', "ch-s2": 'fill="#d9a441"', "ch-s3": 'fill="#8fa3ff"',
    "ch-l0": 'fill="none" stroke="#4fb3a3" stroke-width="2.5"', "ch-l1": 'fill="none" stroke="#e0664b" stroke-width="2.5"',
    "ch-l2": 'fill="none" stroke="#d9a441" stroke-width="2.5"', "ch-l3": 'fill="none" stroke="#8fa3ff" stroke-width="2.5"',
    "ch-grid": 'stroke="#6b6d85" stroke-opacity=".5"', "ch-base": 'stroke="#8e90a6"',
    "ch-mark": 'stroke="#8e90a6" stroke-dasharray="4 4"',
    "ch-ref": 'fill="none" stroke="#aeb0c2" stroke-width="2.5" stroke-dasharray="7 5"', "ch-refdot": 'fill="#aeb0c2"', "ch-track": 'fill="#8e90a6" fill-opacity=".25"', "ch-range": 'fill="#e0664b" fill-opacity=".25"',
    "ch-ga": 'fill="#2f9e6b"', "ch-gb": 'fill="#4fb3a3"', "ch-gc": 'fill="#d9a441"', "ch-gd": 'fill="#e0823b"',
    "ch-gf": 'fill="#d2503a"',
}
TEXT_FALLBACK = 'fill="#8e90a6" font-size="12" font-family="system-ui, sans-serif"'
ANCHOR = {"ch-y": "end", "ch-lab": "end", "ch-x": "middle", "ch-v": "middle"}


def _fallback(svg: str) -> str:
    import re

    def add(m):
        tag, classes = m.group(1), m.group(2).split()
        extra = [FALLBACK[c] for c in classes if c in FALLBACK]
        if tag == "text":
            extra.append(TEXT_FALLBACK)
            extra += [f'text-anchor="{ANCHOR[c]}"' for c in classes if c in ANCHOR][:1]
        return f'<{tag} class="{m.group(2)}" ' + " ".join(extra) + " " if extra else m.group(0)

    return re.sub(r'<(\w+) class="([^"]+)" ', add, svg)


def responsive(wide: str, narrow: str) -> str:
    """Two drawings of one chart: SVG text scales with the chart, so a wide chart squeezed onto a phone has
    unreadably small labels. Phones get the narrow drawing (CSS .cw-wide / .cw-narrow in style.css)."""
    if not wide:
        return ""
    return f'<div class="cw-wide">{wide}</div><div class="cw-narrow">{narrow}</div>'


def _frame(w, h, label):
    return [f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(label)}" '
            f'preserveAspectRatio="xMidYMid meet">']


def line(series: list[tuple[str, dict]], label: str, fmt=lambda v: f"{v:,.0f}", w=640, h=300,
         marks: dict | None = None, baseline: float | None = None, reference: tuple = ()) -> str:
    """series: [(name, {x label: value})], x labels sorted as strings. marks: {x label: note} draws a dashed
    vertical line with the note. baseline draws a stronger grid line at that value (e.g. 100 for an index).
    reference: names of series drawn as a dashed neutral line (e.g. inflation) that use no palette color."""
    cls_of, k = {}, 0
    for name, _ in series:
        if name in reference:
            cls_of[name] = ("ch-ref", "ch-refdot")
        else:
            cls_of[name] = (f"ch-l{k % PALETTE}", f"ch-s{k % PALETTE}")
            k += 1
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
        key = (f'<line class="ch-ref" x1="{lx}" x2="{lx + 16}" y1="{ly - 7}" y2="{ly - 7}"/>' if name in reference
               else f'<rect class="{cls_of[name][1]}" x="{lx}" y="{ly - 9}" width="14" height="4" rx="2"/>')
        o.append(key + f'<text class="ch-t" x="{lx + 20}" y="{ly - 3}">{esc(name)}</text>')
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
        lc, dc = cls_of[name]
        o.append(f'<polyline class="{lc}" points="' + " ".join(f"{a:.1f},{b:.1f}" for a, b, _, _ in pts) + '"/>')
        for a, b, x, val in pts:
            o.append(f'<circle class="{dc}" cx="{a:.1f}" cy="{b:.1f}" r="{2.5 if name in reference else 3}">'
                     f'<title>{esc(name)}, {esc(x)}: {esc(fmt(val))}</title></circle>')
    o.append("</svg>")
    return _fallback("".join(o))


def track(points: list[tuple[str, float, float, float]], label: str, fmt=lambda v: f"{v:.1f}", w=640, h=280) -> str:
    """How an estimate changed, one step per update, evenly spaced: (label, value, low, high). A line joins the
    values; a bar behind each shows its range. The axis does not start at zero, so callers should show values."""
    if not points:
        return ""
    lo, hi = min(p[2] for p in points), max(p[3] for p in points)
    step = nice_step(hi - lo)
    lo, hi = (lo // step) * step, -(-hi // step) * step
    L, R, T, B = 44, 14, 14, 30
    pw, ph = w - L - R, h - T - B
    X = lambda i: L + pw * (i + 0.5) / len(points)
    Y = lambda v: T + ph - ph * (v - lo) / ((hi - lo) or 1)
    o = _frame(w, h, label)
    v = lo
    while v <= hi + step / 2:
        o.append(f'<line class="ch-grid" x1="{L}" x2="{w - R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                 f'<text class="ch-t ch-y" x="{L - 6}" y="{Y(v) + 4:.1f}">{v:g}</text>')
        v += step
    bw = min(26, pw / len(points) * 0.5)
    for i, (x, val, a, b) in enumerate(points):
        o.append(f'<rect class="ch-range" x="{X(i) - bw / 2:.1f}" y="{Y(b):.1f}" width="{bw:.1f}" '
                 f'height="{Y(a) - Y(b):.1f}" rx="4"><title>{esc(x)}: range {esc(fmt(a))} to {esc(fmt(b))}</title></rect>')
    o.append('<polyline class="ch-l1" points="' + " ".join(f"{X(i):.1f},{Y(p[1]):.1f}" for i, p in enumerate(points)) + '"/>')
    every = max(1, round(len(points) / (w / 80)))
    for i, (x, val, a, b) in enumerate(points):
        o.append(f'<circle class="ch-s1" cx="{X(i):.1f}" cy="{Y(val):.1f}" r="4.5"><title>{esc(x)}: {esc(fmt(val))}</title></circle>')
        if i % every == 0 or i == len(points) - 1:
            o.append(f'<text class="ch-t ch-v" x="{X(i):.1f}" y="{Y(val) - 10:.1f}">{esc(fmt(val))}</text>'
                     f'<text class="ch-t ch-x" x="{X(i):.1f}" y="{h - 10}">{esc(x)}</text>')
    o.append("</svg>")
    return _fallback("".join(o))


def bars(items: list[tuple[str, float]], label: str, fmt=lambda v: f"{v:,.0f}", w=640, h=260,
         highlight: set | None = None, value_labels: bool = True) -> str:
    """Vertical bars, one per (label, value); labels in `highlight` get the accent color."""
    if not items:
        return ""
    hi = max(v for _, v in items) or 1
    step = nice_step(hi)
    hi = -(-hi // step) * step
    L, R, T, B = 54, 10, 24, 30  # T leaves room for the tallest bar's value label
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
    return _fallback("".join(o))


def stacked(items: list[tuple[str, list[float]]], names: list[str], label: str, fmt=lambda v: f"{v:,.0f}",
            w=640, h=300) -> str:
    """Stacked vertical bars: (label, [part per name]) per bar, bottom part first, with a legend and each bar's
    total above it. Part i uses color .ch-s{i}."""
    if not items:
        return ""
    hi = max(sum(parts) for _, parts in items) or 1
    step = nice_step(hi)
    hi = -(-hi // step) * step
    legend, lx, row = [], 54, 0
    for i, name in enumerate(names):
        width = 28 + 6.6 * len(name)
        if lx + width > w - 10 and lx > 54:
            lx, row = 54, row + 1
        legend.append((i, name, lx, 12 + 20 * row))
        lx += width + 14
    L, R, T, B = 54, 10, 20 * (row + 1) + 24, 30
    pw, ph = w - L - R, h - T - B
    Y = lambda v: T + ph - ph * v / hi
    o = _frame(w, h, label)
    for i, name, lx, ly in legend:
        o.append(f'<rect class="ch-s{i % PALETTE}" x="{lx}" y="{ly - 10}" width="12" height="12" rx="2"/>'
                 f'<text class="ch-t" x="{lx + 18}" y="{ly}">{esc(name)}</text>')
    v = 0.0
    while v <= hi + step / 2:
        o.append(f'<line class="ch-grid" x1="{L}" x2="{w - R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/>'
                 f'<text class="ch-t ch-y" x="{L - 6}" y="{Y(v) + 4:.1f}">{esc(fmt(v))}</text>')
        v += step
    slot = pw / len(items)
    bw = min(46, slot * 0.72)
    for i, (lab, parts) in enumerate(items):
        x = L + slot * i + (slot - bw) / 2
        base = 0.0
        for j, part in enumerate(parts):
            o.append(f'<rect class="ch-s{j % PALETTE}" x="{x:.1f}" y="{Y(base + part):.1f}" width="{bw:.1f}" '
                     f'height="{max(0, Y(base) - Y(base + part)):.1f}"><title>{esc(lab)}, {esc(names[j])}: '
                     f'{esc(fmt(part))}</title></rect>')
            base += part
        o.append(f'<text class="ch-t ch-v" x="{x + bw / 2:.1f}" y="{Y(base) - 5:.1f}">{esc(fmt(base))}</text>'
                 f'<text class="ch-t ch-x" x="{x + bw / 2:.1f}" y="{h - 10}">{esc(lab)}</text>')
    o.append("</svg>")
    return _fallback("".join(o))


def hbars(rows: list[tuple[str, float, str]], label: str, maxv: float = 100, suffix: str = "%", w=640, fmt=None) -> str:
    """Horizontal bars: (label, value, css class) per row, e.g. on-time share by board with a grade color.
    `fmt` formats the value labels (default: whole number plus `suffix`)."""
    fmt = fmt or (lambda v: f"{v:.0f}{suffix}")
    if not rows:
        return ""
    rh, R = 26, 48
    L = min(248, round(w * 0.4))  # label column; long names are shortened to fit it
    room = int((L - 8) / 6.3)
    h = rh * len(rows) + 8
    o = _frame(w, h, label)
    for i, (lab, val, cls) in enumerate(rows):
        y = 4 + i * rh
        bw = (w - L - R) * max(0, min(val, maxv)) / maxv
        o.append(f'<text class="ch-t ch-lab" x="{L - 8}" y="{y + 16}">{esc(lab if len(lab) <= room else lab[:room - 1].rstrip() + "…")}</text>'
                 f'<rect class="ch-track" x="{L}" y="{y + 5}" width="{w - L - R}" height="14" rx="7"/>'
                 f'<rect class="{cls}" x="{L}" y="{y + 5}" width="{bw:.1f}" height="14" rx="7">'
                 f'<title>{esc(lab)}: {fmt(val)}</title></rect>'
                 f'<text class="ch-t" x="{L + bw + 6:.1f}" y="{y + 16}">{fmt(val)}</text>')
    o.append("</svg>")
    return _fallback("".join(o))
