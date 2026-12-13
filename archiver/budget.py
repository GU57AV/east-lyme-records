"""Budget analysis: when new budget documents are posted, a short report on what changed and what explanation,
if any, the documents give for the changes.

Two steps around a writer (Claude, run on weekdays as a Claude Code scheduled task in the cloud), like recap.py:

  brief   finds budget documents posted since the archive began following them and not yet covered by a
          published analysis: the Town's budget pages (board "town-budget") and the Board of Education's
          budget packets. It takes one budget at a time (the Town's or the schools'), adds what to compare
          them with (earlier documents for the same fiscal year, last year's matching documents) and recent
          minutes that discuss the budget, and writes a brief with every document as a numbered source [S#].
  finish  turns the [S#] tags into links, marks lines without a source, and checks every dollar amount:
          each one must appear in a source the line cites, unless the writer marked it "(calculated)".
          Draws each ```chart block as reports/budget/<id>-chart<N>.svg after checking every value in it against
          its source. Writes reports/budget/<id>.md, the index, and a description for the pull request.

Exit codes of "brief": 0 brief written, 3 nothing new, 4 an earlier analysis is still waiting for review
(a budget/<id> branch whose report isn't on main yet), so the editor isn't sent overlapping drafts.

Usage:
  python archiver/budget.py brief [--out budget-brief.md] [--no-git-check]
  python archiver/budget.py finish --brief budget-brief.md --body draft.md [--pr-body pr.md]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from recap import ET, MONTHS, ROOT, UP, board_names, doc_text, load_docs  # noqa: E402

OUT = ROOT / "reports" / "budget"
NEW_MAX_CHARS = 120_000    # per new document
CONTEXT_MAX_CHARS = 60_000  # per comparison or minutes document
CONTEXT_BUDGET = 400_000    # all comparison and minutes text together
BUDGET_WORDS = re.compile(r"budget|appropriation|fiscal year|\bfy\s?20\d\d|mill rate|capital improvement", re.I)
SCHOOL_BUDGET = re.compile(r"budget", re.I)

RULES = """You are writing a budget update for eastlyme.org, a resident-run archive of the Town of East Lyme, \
Connecticut's public records. New budget documents have been posted. Residents want to know what changed and \
why, without reading every spreadsheet.

Rules, all of them strict:
- Use only the sources in this brief. Nothing from outside them: no background, no comparisons with other \
towns, no inflation figures, no guesses about reasons, motives or what will happen next.
- End every sentence, bullet and table row with the tag of the source(s) it rests on, like [S3] or [S3][S7]. \
Tag only sources that actually contain what the line says.
- Copy dollar amounts exactly as they appear in the source you cite (same digits, same rounding). If you \
compute anything yourself (a difference, a total, a percentage), write "(calculated)" right after that figure, \
and make sure the figures you computed it from are also in the line with their sources.
- Say plainly which stage each document is (for example department request, First Selectman's proposed, \
Board of Selectmen approved, Board of Finance recommended, adopted, Superintendent's proposed, Board of \
Education workshop) only when the source says so.
- For each change you report, give the explanation the documents give, quoted briefly or closely \
paraphrased, with its source. If the documents give none, say exactly: "No explanation is given in the \
documents." Never supply an explanation of your own.
- Neutral, factual tone. No judgment words ("bloated", "modest", "significant", "only", "just", "sharp").
- Name officials only as the sources name them. Do not name members of the public.
- The texts come from OCR and spreadsheet extraction and may contain errors and scrambled columns. If you can't \
tell with certainty which figure belongs to which line or year, leave it out rather than guess.

Format (Markdown):
# <one-line title, e.g. "Town budget 2027-28: First Selectman's proposed budget" or "School budget 2027-28: \
second budget workshop">
## What was posted
2 to 4 bullets: which documents, which budget and fiscal year, which stage, and the bottom-line total if given.
## What changed
A short paragraph on the overall change, then a Markdown table of the main changes (at most 15 rows), \
columns: Item | Before | Now | Change | Explanation in the documents. "Before" is the comparison the documents \
themselves make (usually the current year's adopted budget, or the previous stage); name it in the paragraph.
## Explanations given
Bullets summarizing the reasons the documents give for the main changes, each with its source.
## Not explained in the documents
Bullets for the larger changes the documents give no reason for. Leave the section out if there are none.

## Over the years
Only if the sources give the same figure for three or more fiscal years (for example the adopted total, or \
one department's budget): one or two charts, each in a fenced block like this, right under this heading:

```chart
{"title": "Adopted school budget by fiscal year", "type": "bar", "unit": "$",
 "series": [{"name": "Adopted budget", "points": [
   {"label": "2025-26", "value": 63512345, "source": "S9"},
   {"label": "2026-27", "value": 66026886, "source": "S1"},
   {"label": "2027-28 (requested)", "value": 71235026, "source": "S1"}]}]}
```

"type" is "bar" or "line"; up to 4 series and 12 points. Every value must be a figure printed in the source \
named next to it, copied exactly as a plain number (no calculated values in charts). Label stages that aren't \
final ("requested", "proposed"). After each chart, one sentence on what it shows, with its sources. Leave the \
section out if the sources don't give enough years.

Length: about 400 to 900 words plus the table."""


# ---------------------------------------------------------------- picking the documents

def is_budget_doc(d: dict) -> str | None:
    """'town' or 'school' when the document is part of a budget, else None."""
    if d["board"] == "town-budget":
        return "town"
    if d["board"] == "board-of-education" and d["kind"] == "other" and SCHOOL_BUDGET.search(d["title"]):
        return "school"
    return None


def fiscal_year(d: dict) -> str:
    """'2027-28' from the title or the page it was listed on; '' if unknown."""
    hay = f"{d['title']} {d['meta'].get('listing_page', '')} {d['meta'].get('filename', '')}"
    m = re.search(r"(20\d\d)\s*[-/–]\s*(20)?(\d\d)", hay)
    if m and int(m.group(3)) == (int(m.group(1)) + 1) % 100:
        return f"{m.group(1)}-{m.group(3)}"
    m = re.search(r"\bFY\s?(20)?(\d\d)\b", hay, re.I)
    if m:
        end = 2000 + int(m.group(2))
        return f"{end - 1}-{str(end)[2:]}"
    # No year in the name (e.g. "Budget Workshop - Dec 14 2026 - Agenda Packet"): the latest fiscal year the
    # first pages mention, which is the budget being prepared ("2027-2028 PRELIMINARY BUDGET").
    if "_fy" not in d:
        pairs = [int(a) for a, _, b in re.findall(r"(20\d\d)\s*[-/–]\s*(20)?(\d\d)\b", doc_text(d["md"])[:6000])
                 if int(b) == (int(a) + 1) % 100]
        d["_fy"] = f"{max(pairs)}-{str(max(pairs) + 1)[2:]}" if pairs else ""
    return d["_fy"]


def analyzed_urls() -> set:
    out = set()
    for p in OUT.glob("*.json"):
        try:
            out |= set(json.loads(p.read_text(encoding="utf-8")).get("analyzed", []))
        except ValueError:
            pass
    return out


def pending_branch() -> str | None:
    """A budget/<id> branch on GitHub whose report hasn't reached main: an analysis still under review."""
    try:
        r = subprocess.run(["git", "ls-remote", "--heads", "origin", "budget/*"], cwd=ROOT,
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in r.stdout.splitlines():
        ref = line.split("\t")[-1].removeprefix("refs/heads/")
        bid = ref.removeprefix("budget/")
        if not (OUT / f"{bid}.md").exists():
            return ref
    return None


def similar(a: str, b: str) -> float:
    wa = set(re.findall(r"[a-z]{3,}", a.lower())) - {"pdf", "budget", "the", "and", "for"}
    wb = set(re.findall(r"[a-z]{3,}", b.lower())) - {"pdf", "budget", "the", "and", "for"}
    return len(wa & wb) / max(1, len(wa | wb))


def pick(docs: list[dict]) -> tuple[str, list[dict], list[dict]] | None:
    """(scope, new documents, context documents) for the oldest unanalyzed batch, or None."""
    done = analyzed_urls()
    fresh = [d for d in docs if is_budget_doc(d) and d["meta"]["source_url"] not in done
             and not d["meta"].get("seen_in_initial_import") and d["seen"]]
    if not fresh:
        return None
    first = min(fresh, key=lambda d: d["seen"])
    scope, fy = is_budget_doc(first), fiscal_year(first)
    # everything new for the same budget, posted within a week of the first one, goes in one analysis
    new = sorted((d for d in fresh if is_budget_doc(d) == scope and fiscal_year(d) == fy
                  and d["seen"] - first["seen"] < dt.timedelta(days=7)), key=lambda d: d["seen"])
    new_urls = {d["meta"]["source_url"] for d in new}
    others = [d for d in docs if is_budget_doc(d) == scope and d["meta"]["source_url"] not in new_urls
              and (d["seen"] is None or d["seen"] <= new[-1]["seen"])]
    ctx = []
    same = [d for d in others if fy and fiscal_year(d) == fy]  # earlier stages of this budget
    ctx += sorted(same, key=lambda d: d["seen"] or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
    # the matching documents from up to five earlier years, for the trend (and the charts)
    for back in range(1, 6) if fy else ():
        a = int(fy[:4]) - back
        year = [d for d in others if fiscal_year(d) == f"{a}-{str(a + 1)[2:]}"]
        for n in new:
            best = max(year, key=lambda d: similar(d["title"], n["title"]), default=None)
            if best and similar(best["title"], n["title"]) >= 0.4 and best not in ctx:
                ctx.append(best)
    # minutes of the boards that deal with this budget, last 120 days, that discuss it
    boards = {"town": ("board-of-finance", "board-of-selectmen"), "school": ("board-of-education", "board-of-finance")}[scope]
    since = new[-1]["seen"].date() - dt.timedelta(days=75)
    mins = [d for d in docs if d["board"] in boards and d["kind"] == "minutes" and since <= d["date"]
            and BUDGET_WORDS.search(doc_text(d["md"])[:200_000])]
    # one copy per meeting: the Board of Education posts minutes and signed minutes separately
    per_meeting = {}
    for d in sorted(mins, key=lambda d: ("signed" not in d["title"].lower(), d["title"])):
        key = (d["board"], d["date"], re.sub(r"(?i)\bsigned\b|\bminutes?\b|\W", "", d["title"])[:40])
        per_meeting.setdefault(key, d)
    ctx += sorted(per_meeting.values(), key=lambda d: d["date"], reverse=True)[:10]
    return scope, new, ctx


# ---------------------------------------------------------------- step 1: the brief

def stage_note(d: dict) -> str:
    lp = d["meta"].get("listing_page", "")
    page = lp.rstrip("/").rsplit("/", 1)[-1].replace("-", " ") if lp else ""
    return f"listed on the Town page '{page}'" if d["board"] == "town-budget" and page else ""


def make_sources(new: list[dict], ctx: list[dict], names: dict) -> tuple[list[dict], list[str]]:
    srcs, notes, used = [], [], 0
    for role, group in (("NEW", new), ("COMPARE", ctx)):
        for d in group:
            text = doc_text(d["md"])
            if not text:
                notes.append(f"No text for {d['title']} (scanned, OCR found nothing).")
                continue
            cap = NEW_MAX_CHARS if role == "NEW" else CONTEXT_MAX_CHARS
            if role == "COMPARE" and used + min(len(text), cap) > CONTEXT_BUDGET:
                notes.append(f"Left out for length: {d['title']}")
                continue
            if len(text) > cap:
                notes.append(f"Text of {d['title']} cut to {cap:,} of {len(text):,} characters.")
                text = text[:cap]
            if role == "COMPARE":
                used += len(text)
            kind = {"minutes": "Minutes", "agendas": "Agenda"}.get(d["kind"], "Document")
            when = f"posted {d['seen'].astimezone(ET):%b} {d['seen'].astimezone(ET).day}, {d['seen'].year}" if d["seen"] else ""
            bits = [role, kind, names.get(d["board"], d["board"]), d["kind"] != "minutes" and fiscal_year(d) and f"FY {fiscal_year(d)}",
                    d["kind"] == "minutes" and f"meeting {d['date']:%b} {d['date'].day}, {d['date'].year}",
                    when, stage_note(d), d["title"]]
            srcs.append({"n": len(srcs) + 1, "role": role, "title": " — ".join(b for b in bits if b),
                         "doc_title": d["title"], "url": d["meta"]["source_url"],
                         "md": d["md"].relative_to(ROOT).as_posix(),
                         "link": UP + d["md"].relative_to(ROOT).as_posix().replace(" ", "%20"), "text": text})
    return srcs, notes


def write_brief(path: Path, scope: str, new: list[dict], srcs: list[dict], notes: list[str]) -> str:
    fy = fiscal_year(new[0])
    bid = f"{scope}-{fy or 'unknown'}-{new[-1]['seen'].astimezone(ET):%Y-%m-%d}-" + \
        hashlib.sha1("".join(sorted(d["meta"]["source_url"] for d in new)).encode()).hexdigest()[:6]
    who = {"town": "the Town of East Lyme's budget", "school": "the East Lyme Public Schools budget"}[scope]
    fence = "`" * 3
    L = [f"# Brief: budget update on {who}{' for fiscal year ' + fy if fy else ''}", "", "## Rules", "", RULES, "",
         "## What is in this brief", "",
         "Sources marked NEW were just posted: they are what this update is about. Sources marked COMPARE are "
         "earlier documents for the same budget, last year's matching documents, and recent minutes that "
         "discuss the budget; use them for the comparison and for explanations.", "", "## Sources", ""]
    for s in srcs:
        L += [f"### [S{s['n']}] {s['title']}", "", fence + "text", s["text"].replace(fence, "'" * 3), fence, ""]
    path.write_text("\n".join(L), encoding="utf-8")
    meta = {"id": bid, "scope": scope, "fy": fy, "analyzed": [d["meta"]["source_url"] for d in new],
            "sources": [{k: s[k] for k in ("n", "role", "title", "doc_title", "url", "md", "link")} for s in srcs],
            "notes": notes}
    path.with_suffix(".json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    return bid


# ---------------------------------------------------------------- step 2: check the draft

TAG = re.compile(r"\s*((?:\[S\d+(?:\s*,\s*S?\d+)*\])+)")
MONEY = re.compile(r"\$\s?\d(?:[\d,]*\d)?(?:\.\d+)?(?:\s?(?:million|billion|thousand|[MBK])\b)?", re.I)


def norm_amount(a: str) -> str:
    return re.sub(r"[\s$]", "", a).lower()


def in_source(amount: str, text: str) -> bool:
    """The amount's digits appear in the source as a number (with or without $, spaces or a trailing .00)."""
    core = re.sub(r"[^\d,.]", "", amount).rstrip(".")
    if not core:
        return True
    variants = {core, core.replace(",", "")}
    if core.endswith(".00"):
        variants |= {core[:-3], core[:-3].replace(",", "")}
    flat = text.replace(" ", "")
    return any(re.search(r"(?<![\d.,])" + re.escape(v) + r"(?![\d])", flat) for v in variants)


def render(body: str, meta: dict) -> tuple[str, dict]:
    by_n = {s["n"]: s for s in meta["sources"]}
    texts = {}

    def text_of(n):
        if n not in texts:
            p = ROOT / by_n[n]["md"]
            texts[n] = doc_text(p) if p.exists() else ""
        return texts[n]
    num: dict = {}
    report = {"no_source": [], "bad_tags": [], "unverified": [], "calculated": [], "charts": []}
    body = charts(body, meta, meta["id"], report)
    lines = body.strip().split("\n")
    out = []
    for i, line in enumerate(lines):
        s = line.strip()
        tags = [int(x) for m in TAG.finditer(line) for x in re.findall(r"\d+", m.group(1))]
        cited = [n for n in tags if n in by_n]
        report["bad_tags"] += [f"S{n}" for n in tags if n not in by_n]
        # dollar amounts: each must be in a cited source unless marked (calculated)
        for m in MONEY.finditer(line):
            after = line[m.end():m.end() + 16].lower()
            if "(calculated)" in after or "calculated" in after:
                report["calculated"].append(f"{m.group(0)} — {s[:140]}")
            elif not cited or not any(in_source(m.group(0), text_of(n)) for n in cited):
                report["unverified"].append(f"{m.group(0)} — {s[:140]}")
        def sub(m):
            links = []
            for n in (int(x) for x in re.findall(r"\d+", m.group(1))):
                if n in by_n:
                    link = f"[[{num.setdefault(n, len(num) + 1)}]]({by_n[n]['link']})"
                    if link not in links:
                        links.append(link)
            return "".join(links)
        line = TAG.sub(sub, line)
        line = re.sub(r"((?:\[\[\d+\]\]\([^)\s]*\))+)([.,;:])", r"\2\1", line)
        is_header = s.startswith("|") and i + 1 < len(lines) and re.fullmatch(r"\|?[\s:|-]+\|?", lines[i + 1].strip())
        is_rule = bool(re.fullmatch(r"\|?[\s:|-]+\|?", s)) or bool(re.fullmatch(r"[-*_]{3,}", s))
        if (s and not s.startswith(("#", "<details", "</details", "![", "**⚠ Chart"))
                and not is_header and not is_rule and "](" + UP not in line):
            report["no_source"].append(s[:200])
            line += " **⚠ No source cited: check or remove before merging.**"
        out.append(line)
    # mark unverified amounts in the text so they can't be missed
    text = "\n".join(out)
    for u in {x.split(" — ")[0] for x in report["unverified"]}:
        text = text.replace(u, f"{u} **⚠ amount not found in the cited source**", 1)
    report["used"] = sorted(num)
    return text, report


CHART = re.compile(r"```chart\s*\n(.*?)\n```", re.S)
COLORS = ["#2a6fb0", "#d9822b", "#3a9a5b", "#8e5bb5"]


def money_label(v: float, unit: str) -> str:
    if unit != "$":
        return f"{v:,.0f}{(' ' + unit) if unit else ''}"
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= div:
            return f"${v / div:,.{1 if abs(v) < 100 * div else 0}f}{suf}"
    return f"${v:,.0f}"


def nice_max(v: float) -> float:
    if v <= 0:
        return 1
    mag = 10 ** (len(str(int(v))) - 1)
    for step in (1, 2, 2.5, 5, 10):
        if v <= step * mag:
            return step * mag
    return 10 * mag


def chart_svg(spec: dict) -> str:
    """A plain SVG bar or line chart: no scripts, readable without the page's CSS, values printed on it."""
    from html import escape as e
    series = spec["series"][:4]
    labels = []
    for s in series:
        for p in s["points"][:12]:
            if p["label"] not in labels:
                labels.append(p["label"])
    vals = [float(p["value"]) for s in series for p in s["points"][:12]]
    top, unit = nice_max(max(vals + [0])), spec.get("unit", "$")
    W, H, L, R, T, B = 720, 380, 78, 16, 46 + 18 * (len(series) > 1), 64
    pw, ph = W - L - R, H - T - B
    y = lambda v: T + ph - ph * v / top
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
           f'font-family="system-ui,-apple-system,Segoe UI,Roboto,sans-serif" font-size="12" role="img" '
           f'aria-label="{e(spec["title"])}"><rect width="{W}" height="{H}" fill="#fff"/>',
           f'<text x="{L}" y="22" font-size="15" font-weight="600" fill="#222">{e(spec["title"])}</text>']
    for i, s in enumerate(series if len(series) > 1 else []):
        x0 = L + i * 170
        out.append(f'<rect x="{x0}" y="34" width="11" height="11" fill="{COLORS[i]}"/>'
                   f'<text x="{x0 + 16}" y="44" fill="#333">{e(s["name"][:24])}</text>')
    for k in range(5):
        v = top * k / 4
        out.append(f'<line x1="{L}" x2="{W - R}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#e4e4e4"/>'
                   f'<text x="{L - 6}" y="{y(v) + 4:.1f}" text-anchor="end" fill="#666">{money_label(v, unit)}</text>')
    slot = pw / max(1, len(labels))
    for j, lab in enumerate(labels):
        cx = L + slot * (j + 0.5)
        words, lines = lab.split(), [""]
        for w in words:
            if len(lines[-1]) + len(w) > 14 and lines[-1]:
                lines.append("")
            lines[-1] = (lines[-1] + " " + w).strip()
        for n, ln in enumerate(lines[:3]):
            out.append(f'<text x="{cx:.1f}" y="{T + ph + 16 + 13 * n}" text-anchor="middle" fill="#333">{e(ln)}</text>')
    if spec.get("type") == "line":
        for i, s in enumerate(series):
            pts = [(L + slot * (labels.index(p["label"]) + 0.5), y(float(p["value"])), p) for p in s["points"][:12]]
            out.append(f'<polyline fill="none" stroke="{COLORS[i]}" stroke-width="2.5" points="'
                       + " ".join(f"{a:.1f},{b:.1f}" for a, b, _ in pts) + '"/>')
            for a, b, p in pts:
                out.append(f'<circle cx="{a:.1f}" cy="{b:.1f}" r="3.5" fill="{COLORS[i]}"/>'
                           f'<text x="{a:.1f}" y="{b - 8:.1f}" text-anchor="middle" font-size="11" fill="#333">'
                           f'{money_label(float(p["value"]), unit)}</text>')
    else:
        bw = min(56, slot * 0.8 / len(series))
        for i, s in enumerate(series):
            for p in s["points"][:12]:
                j = labels.index(p["label"])
                x0 = L + slot * (j + 0.5) - bw * len(series) / 2 + bw * i
                v = float(p["value"])
                out.append(f'<rect x="{x0:.1f}" y="{y(v):.1f}" width="{bw - 2:.1f}" height="{T + ph - y(v):.1f}" '
                           f'fill="{COLORS[i]}"><title>{e(s["name"])}, {e(p["label"])}: {money_label(v, unit)}</title></rect>'
                           f'<text x="{x0 + bw / 2 - 1:.1f}" y="{y(v) - 5:.1f}" text-anchor="middle" font-size="11" '
                           f'fill="#333">{money_label(v, unit)}</text>')
    out.append(f'<line x1="{L}" x2="{W - R}" y1="{T + ph}" y2="{T + ph}" stroke="#999"/></svg>')
    return "\n".join(out) + "\n"


def charts(body: str, meta: dict, bid: str, report: dict) -> str:
    """Replace each ```chart block with a drawn chart (reports/budget/<id>-chart<N>.svg), its sources, and the
    numbers as a table. Every value must be printed in the source cited for it."""
    by_n = {s["n"]: s for s in meta["sources"]}
    count = 0

    def one(m):
        nonlocal count
        try:
            spec = json.loads(m.group(1))
            pts = [p for s in spec["series"] for p in s["points"]]
            assert spec.get("title") and pts and all("value" in p and "label" in p for p in pts)
        except (ValueError, KeyError, TypeError, AssertionError) as ex:
            report["charts"].append(f"chart left out: its data could not be read ({ex})")
            return ""
        bad, cites = [], []
        for s in spec["series"]:
            for p in s["points"]:
                n = int(re.sub(r"\D", "", str(p.get("source", ""))) or 0)
                if n not in by_n:
                    bad.append(f"{s['name']} {p['label']}: no valid source")
                    continue
                cites.append(n)
                text = doc_text(ROOT / by_n[n]["md"])
                v = float(p["value"])
                forms = [f"{v:,.0f}", f"{v:.0f}", f"{v:,.2f}"] if v == int(v) else [f"{v:,.2f}", f"{v:.2f}"]
                if not any(in_source(f, text) for f in forms):
                    bad.append(f"{s['name']} {p['label']}: {v:,.0f} not found in S{n}")
        if bad:
            report["charts"] += [f"chart \"{spec['title']}\" left out — " + "; ".join(bad)]
            return (f"**⚠ Chart \"{spec['title']}\" left out: some of its values were not found in the cited "
                    "sources (listed in the pull request).**")
        count += 1
        name = f"{bid}-chart{count}.svg"
        (OUT / name).write_text(chart_svg(spec), encoding="utf-8")
        tags = "".join(f"[S{n}]" for n in dict.fromkeys(cites))
        rows = ["| Series | Period | Amount |", "|---|---|---|"]
        rows += [f"| {s['name']} | {p['label']} | ${float(p['value']):,.0f} [S{int(re.sub(r'[^0-9]', '', str(p['source'])))}] |"
                 if spec.get("unit", "$") == "$" else
                 f"| {s['name']} | {p['label']} | {float(p['value']):,.0f} [S{int(re.sub(r'[^0-9]', '', str(p['source'])))}] |"
                 for s in spec["series"] for p in s["points"]]
        return (f"![{spec['title']}]({name})\n\nChart data from the sources {tags}.\n\n"
                "<details><summary>Chart numbers</summary>\n\n" + "\n".join(rows) + "\n\n</details>")
    return CHART.sub(one, body)


def write_page(meta: dict, title: str, body: str) -> str:
    now = dt.datetime.now(ET)
    new = [s for s in meta["sources"] if s["role"] == "NEW"]
    L = [f"# {title}", "",
         "> **Written automatically.** An AI model (Claude, by Anthropic) drafted this budget update from the "
         "budget documents and minutes linked in it; numbers in brackets link to the document each statement comes "
         "from, and figures marked \"calculated\" were worked out from those documents. The site's editor checked "
         "the draft before publishing, but it can still contain mistakes. The Town's and the school district's "
         "own documents are the official source. Unofficial; not affiliated with the Town of East Lyme.", "",
         body, "", "## Documents", "", "**Newly posted:**", ""]
    L += [f"- [{s['doc_title']}]({s['link']}) ([original]({s['url']}))" for s in new]
    L += ["", f"_Drafted {now:%b} {now.day}, {now.year} by Claude from {len(meta['sources'])} documents. "
          "[All budget updates](README.md)._", ""]
    return "\n".join(L)


def write_index() -> None:
    rows = []
    for p in sorted(OUT.glob("*.md"), key=lambda p: p.stem.split("-", 3)[-1], reverse=True):
        if p.name == "README.md":
            continue
        first = p.read_text(encoding="utf-8").splitlines()[0].lstrip("# ")
        m = re.search(r"(20\d\d-\d\d-\d\d)", p.stem)
        rows.append(f"- [{first}]({p.name}){' — ' + m.group(1) if m else ''}")
    (OUT / "README.md").write_text("\n".join(
        ["# Budget updates", "",
         "When the Town or the school district posts new budget documents, a short report on what changed and "
         "what explanation, if any, the documents give. Drafted automatically by an AI model from the budget "
         "documents and minutes in this archive and checked by the site's editor before it is published. Every "
         "statement links to the document it comes from; figures the model worked out itself are marked "
         "\"calculated\".", "",
         "**Follow by RSS:** [https://eastlyme.org/budget.xml](https://eastlyme.org/budget.xml)", ""] + rows) + "\n",
        encoding="utf-8")


def pr_body(meta: dict, rep: dict) -> str:
    new = [s for s in meta["sources"] if s["role"] == "NEW"]
    P = ["Automatic draft of a **budget update**. **Merging this pull request publishes it** on eastlyme.org; "
         "close it to discard.", "",
         "Before merging, check it against the linked documents, especially the numbers: every amount should match "
         "its source, figures marked \"calculated\" should be right, and every explanation should come from the "
         "documents. Edit the file in this branch to fix anything.", "",
         f"- New documents analyzed: {len(new)}", f"- Sources in the brief: {len(meta['sources'])}; "
         f"{len(rep['used'])} cited", ""]
    if rep["unverified"]:
        P += [f"### ⚠ {len(rep['unverified'])} amount(s) not found in the cited source", ""]
        P += [f"- {x}" for x in rep["unverified"]] + [""]
    if rep["charts"]:
        P += ["### ⚠ Charts left out", ""] + [f"- {x}" for x in rep["charts"]] + [""]
    if rep["calculated"]:
        P += [f"### {len(rep['calculated'])} calculated figure(s) to verify", ""]
        P += [f"- {x}" for x in rep["calculated"]] + [""]
    if rep["no_source"]:
        P += [f"### ⚠ {len(rep['no_source'])} line(s) without a cited source", ""]
        P += [f"- {x}" for x in rep["no_source"]] + [""]
    if rep["bad_tags"]:
        P += ["### ⚠ Tags naming sources that don't exist (removed)", "", ", ".join(sorted(set(rep["bad_tags"]))), ""]
    P += ["### Newly posted documents", ""] + [f"- [{s['doc_title']}]({s['url']})" for s in new] + [""]
    if meta["notes"]:
        P += ["### Notes", ""] + [f"- {n}" for n in meta["notes"]] + [""]
    return "\n".join(P)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("brief")
    b.add_argument("--out", default="budget-brief.md")
    b.add_argument("--no-git-check", action="store_true", help="don't look for analyses still under review")
    f = sp.add_parser("finish")
    f.add_argument("--brief", default="budget-brief.md")
    f.add_argument("--body", required=True)
    f.add_argument("--pr-body")
    a = ap.parse_args()

    if a.cmd == "brief":
        if not a.no_git_check and (ref := pending_branch()):
            print(f"An earlier budget update is still waiting for review ({ref}); nothing to do until it's merged "
                  "or its branch is deleted.")
            return 4
        docs = load_docs()
        got = pick(docs)
        if not got:
            print("No new budget documents.")
            return 3
        scope, new, ctx = got
        srcs, notes = make_sources(new, ctx, board_names())
        out = Path(a.out)
        bid = write_brief(out, scope, new, srcs, notes)
        print(f"{bid}: {len(new)} new {scope} budget document(s), {len(srcs)} sources "
              f"({sum(len(s['text']) for s in srcs):,} characters). Brief: {out} (+ {out.with_suffix('.json').name})")
        for d in new:
            print("  new:", d["title"])
        for n in notes:
            print("  note:", n)
        return 0

    meta = json.loads(Path(a.brief).with_suffix(".json").read_text(encoding="utf-8"))
    body = Path(a.body).read_text(encoding="utf-8").strip()
    m = re.match(r"#\s+([^\n]+)\n", body)
    title = re.sub(TAG, "", m.group(1)).strip() if m else f"Budget update {meta['id']}"
    if m:
        body = body[m.end():]
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob(meta["id"] + "-chart*.svg"):
        old.unlink()
    body, rep = render(body, meta)
    (OUT / f"{meta['id']}.md").write_text(write_page(meta, title, body), encoding="utf-8")
    (OUT / f"{meta['id']}.json").write_text(json.dumps(
        {"id": meta["id"], "scope": meta["scope"], "fy": meta["fy"], "analyzed": meta["analyzed"]},
        indent=1) + "\n", encoding="utf-8")
    write_index()
    if a.pr_body:
        Path(a.pr_body).write_text(pr_body(meta, rep), encoding="utf-8")
    print(f"Wrote reports/budget/{meta['id']}.md: {len(rep['used'])} of {len(meta['sources'])} sources cited, "
          f"{len(rep['unverified'])} unverified amount(s), {len(rep['calculated'])} calculated, "
          f"{len(rep['no_source'])} line(s) without a source, {len(set(rep['bad_tags']))} unknown tag(s), "
          f"{len(list(OUT.glob(meta['id'] + '-chart*.svg')))} chart(s).")
    for x in rep["charts"]:
        print("  chart problem:", x)
    for x in rep["unverified"]:
        print("  amount not in cited source:", x)
    for x in rep["no_source"]:
        print("  no source:", x[:160])
    return 0


if __name__ == "__main__":
    sys.exit(main())
