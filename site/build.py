#!/usr/bin/env python3
"""Build the public website (eastlyme.org) from the archive.

Turns the archive's Markdown into plain static HTML in _site/:
  - one page per document (records/**.md)
  - each board's index, the board list, the reports, the Charter and Code, the change logs
  - a search page that runs in the reader's browser (titles, boards, dates; no server)
JSON metadata, calendars and originals are not copied: pages link to them on GitHub.
Cloudflare Pages (Free) allows 20,000 files; the build stops if it would go over.

Usage: python site/build.py [--out _site] [--base-url https://eastlyme.org]
Needs: Python 3.9+, the `markdown` package.
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
import sys
import urllib.parse
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
REPO = "https://github.com/GU57AV/east-lyme-records"
BLOB = REPO + "/blob/main/"
TREE = REPO + "/tree/main/"
RELEASES = REPO + "/releases/download/download/"
SITE_NAME = "East Lyme Records"
SUBSTACK = "https://eastlymeprivacy.substack.com/"
MAX_FILES = 19500
MD_DIRS = ("records", "reports", "charter_code", "changes")
KIND = {"agendas": "Agenda", "minutes": "Minutes", "other": "Other document"}

esc = html.escape


# ---------------------------------------------------------------- paths and links

def site_path(rel):
    """Site URL path for a repo-relative Markdown file, or None if it isn't published."""
    rel = rel.replace("\\", "/")
    if rel == "README.md":
        return "/about/"
    if rel == "foia/INDEX.md":
        return "/foia/"
    if rel == "foia/README.md":
        return "/foia/about.html"
    if rel.startswith("foia/") and not rel.startswith("foia/_template"):
        return "/" + (rel[:-3] + ".html" if rel.endswith(".md") else urllib.parse.quote(rel))
    if not rel.endswith(".md") or rel.split("/")[0] not in MD_DIRS:
        return None
    d, name = os.path.split(rel)
    if name in ("README.md", "INDEX.md"):
        return "/" + d + "/"
    return "/" + rel[:-3] + ".html"


def out_file(url):
    p = urllib.parse.unquote(url.lstrip("/"))
    return Path(p + "index.html") if url.endswith("/") else Path(p)


def resolve_link(src_rel, href):
    """Rewrite a link found in src_rel (repo-relative path) for the website."""
    if href.startswith(BLOB):
        target, anchor = _split(href[len(BLOB):])
    elif re.match(r"^[a-z][a-z0-9+.-]*:|^#|^//", href, re.I):
        return href
    else:
        path, anchor = _split(href)
        if path.startswith("/"):
            target = path.lstrip("/")
        else:
            target = os.path.normpath(os.path.join(os.path.dirname(src_rel), path)).replace("\\", "/")
        if target.startswith(".."):
            return href
        if target == ".":
            target = ""
    url = site_path(target)
    if url:
        return url + anchor
    full = ROOT / target
    if full.is_dir() and (full / "request.json").exists():
        return "/" + urllib.parse.quote(target.rstrip("/")) + "/" + anchor
    if full.is_dir():
        for idx in ("README.md", "INDEX.md"):
            if (full / idx).exists() and site_path(f"{target.rstrip('/')}/{idx}"):
                return site_path(f"{target.rstrip('/')}/{idx}") + anchor
        return TREE + target.rstrip("/") + anchor
    if target.startswith("reports/budget/") and target.endswith(".svg") and full.is_file():
        return "/" + urllib.parse.quote(target)  # budget charts, copied by build_budget()
    return BLOB + target + anchor


def _split(h):
    if "#" in h:
        p, a = h.split("#", 1)
        return p, "#" + a
    return h, ""


def rewrite_links(src_rel, body):
    return re.sub(r'(href|src)="([^"]*)"',
                  lambda m: f'{m.group(1)}="{esc(resolve_link(src_rel, html.unescape(m.group(2))), quote=True)}"',
                  body)


# ---------------------------------------------------------------- Markdown

def gh_slug(value, separator="-"):
    v = re.sub(r"[^\w\- ]", "", value.strip().lower())
    return v.replace(" ", separator)


MD = markdown.Markdown(extensions=["tables", "fenced_code", "sane_lists", "toc"],
                       extension_configs={"toc": {"slugify": gh_slug, "permalink": False}})


def md_to_html(text):
    MD.reset()
    out = MD.convert(text)
    return out.replace("<table>", '<div class="tbl"><table>').replace("</table>", "</table></div>")


def first_heading(text, fallback):
    m = re.search(r"^#\s+(.+)$", text, re.M)
    return re.sub(r"[*_`]", "", m.group(1)).strip() if m else fallback


def front_matter(text):
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}, text
    meta = {}
    for line in text[4:end].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] == '"':
                v = v[1:-1].replace('\\"', '"')
            meta[k.strip()] = v
    return meta, text[end + 5:]


# ---------------------------------------------------------------- page template

NAV = [("/records/", "Boards"), ("/budget/", "Budget"), ("/search/", "Search"), ("/foia/", "FOIA"), ("/forum/", "Forum"), ("/reports/", "Reports"),
       ("/charter_code/", "Charter & Code"), ("/downloads/", "Downloads"), ("/about/", "About"),
       (SUBSTACK, "Newsletter")]


def discuss(url, title):
    """Discussion box at the bottom of a document or FOIA page; filled in by forum.js."""
    return (f'<section class="discuss" id="discuss" data-page="{esc(url, quote=True)}" data-title="{esc(title, quote=True)}">'
            '<h2>Discussion</h2><p class="small">Loading the discussion…</p></section><script src="/forum.js" defer></script>')


def page(title, body, url, base, description="", built=""):
    nav = "".join(f'<a href="{h}">{t}</a>' for h, t in NAV)
    full_title = SITE_NAME if title == SITE_NAME else f"{title} · {SITE_NAME}"
    desc = description or "Unofficial resident-run archive of East Lyme, CT public meeting records."
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(full_title)}</title>
<meta name="description" content="{esc(desc, quote=True)}">
<link rel="canonical" href="{esc(base + url, quote=True)}">
<script src="/theme.js"></script>
<link rel="stylesheet" href="/style.css">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="alternate" type="application/rss+xml" title="New documents" href="https://raw.githubusercontent.com/GU57AV/east-lyme-records/main/feeds/documents.xml">
<link rel="alternate" type="application/rss+xml" title="Weekly recap" href="/recap.xml">
<link rel="alternate" type="application/rss+xml" title="Budget updates" href="/budget.xml">
</head>
<body>
<header class="site">
  <a class="brand" href="/"><img src="/favicon.svg" alt="" width="22" height="22">{SITE_NAME}</a>
  <nav>{nav}</nav>
  <form class="qs" action="/search/" role="search"><input name="q" type="search" placeholder="Search" aria-label="Search document titles"></form>
  <button class="theme" id="theme" type="button" aria-label="Switch light or dark theme" title="Light or dark">&#9680;</button>
</header>
<p class="banner">Unofficial archive run by a resident. Not a Town of East Lyme website; the Town's
<a href="https://eltownhall.com">eltownhall.com</a> is the official source.</p>
<main>
{body}
</main>
<footer>
  <p>East Lyme Records is an independent public-records archive. Source, data and history:
  <a href="{REPO}">GitHub</a>. Report a problem: <a href="{REPO}/issues">open an issue</a>.
  News and analysis: <a href="{SUBSTACK}">East Lyme Privacy on Substack</a>.</p>
  <p class="small">Site built {esc(built)}.</p>
</footer>
</body>
</html>
"""


# ---------------------------------------------------------------- builders

class Site:
    def __init__(self, out, base):
        self.out, self.base = out, base.rstrip("/")
        self.built = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        self.urls = []
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        self.boards = {b["slug"]: b["name"] for b in cfg.get("boards", [])}

    def write(self, url, title, body, description="", sitemap=True):
        f = self.out / out_file(url)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(page(title, body, url, self.base, description, self.built), encoding="utf-8")
        if sitemap:
            self.urls.append(url)

    def board_name(self, slug):
        return self.boards.get(slug, slug.replace("-", " ").title())

    def short_name(self, slug):
        return re.sub(r"^East Lyme (?=.)", "", self.board_name(slug))

    # -- generic Markdown pages
    def md_page(self, rel, extra_top=""):
        text = (ROOT / rel).read_text(encoding="utf-8")
        title = first_heading(text, Path(rel).stem)
        body = rewrite_links(rel, md_to_html(text))
        body = re.sub(r"(<p>Source: <a [^>]+>[^<]*</a>)<br />\n", r"\1</p>\n<p>", body)
        gh = f'<p class="small src"><a href="{BLOB}{rel}">View this page on GitHub</a></p>'
        self.write(site_path(rel), title, extra_top + body + gh)
        return title

    # -- one document
    def record_page(self, rel, text, meta, body_md):
        info = {}
        j = ROOT / (rel[:-3] + ".json")
        if j.exists():
            try:
                info = json.loads(j.read_text(encoding="utf-8"))
            except ValueError:
                info = {}
        title = re.sub(r"\s*\((pdf|docx?)\)\s*$", "", meta.get("title", Path(rel).stem), flags=re.I)
        board = meta.get("board") or info.get("board", "")
        date = record_date(rel, info)
        kind = KIND.get(meta.get("kind", ""), meta.get("kind", "").title())
        m = re.search(r"```text\n(.*)\n```", body_md, re.S)
        content = m.group(1) if m else body_md
        rows = [
            ("Board", f'<a href="/records/{esc(board)}/">{esc(self.board_name(board))}</a>'
                      + (" (subcommittee)" if info.get("subcommittee") else "")),
            ("Type", esc(kind)),
            ("Meeting date", esc(pretty_date(date))),
            ("First archived", esc(meta.get("first_seen_utc", "")[:10])),
        ]
        links = []
        if info.get("original_copy"):
            links.append(f'<a href="{esc(info["original_copy"], quote=True)}">Saved copy of the original</a>')
        if meta.get("source_url"):
            links.append(f'<a href="{esc(meta["source_url"], quote=True)}">Town\'s file</a>')
        if meta.get("listing_page"):
            links.append(f'<a href="{esc(meta["listing_page"], quote=True)}">Town\'s listing page</a>')
        links.append(f'<a href="{BLOB}{esc(rel[:-3])}.json">Details (JSON)</a>')
        links.append(f'<a href="{REPO}/commits/main/{esc(rel)}">History</a>')
        rows.append(("Links", " · ".join(links)))
        versions = info.get("versions") or []
        if len(versions) > 1:
            rows.append(("Versions", f"{len(versions)}: the Town's file changed after it was first archived"))
        if info.get("removed_from_listing_utc"):
            rows.append(("Note", f'<strong>Removed from the Town\'s website</strong> (noticed '
                                 f'{esc(str(info["removed_from_listing_utc"])[:10])}); this archive keeps the copy'))
        rows.append(("SHA-256", f'<code class="hash">{esc(meta.get("sha256", ""))}</code>'))
        table = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows)
        body = (f'<p class="crumbs"><a href="/records/">Boards</a> › <a href="/records/{esc(board)}/">'
                f'{esc(self.board_name(board))}</a></p>'
                f'<p class="kicker">{esc(kind)} · {esc(pretty_date(date))}</p>'
                f"<h1>{esc(title)}</h1><table class=\"meta\">{table}</table>"
                f'<p class="note">Unofficial text copy made automatically from the Town\'s file. OCR may contain '
                f'errors; the original is authoritative.</p>'
                f'<pre class="doc">{esc(content)}</pre>' + discuss(site_path(rel), title))
        self.write(site_path(rel), title, body,
                   description=f"{title}: {self.board_name(board)}, {pretty_date(date)}. Unofficial text copy.")
        return {"t": title, "b": board, "k": meta.get("kind", ""), "d": date, "u": site_path(rel),
                "s": 1 if info.get("subcommittee") else 0, "f": meta.get("first_seen_utc", "")[:10],
                "new": 0 if info.get("seen_in_initial_import") else 1}


SCORE_ALIASES = {"waterford-shellfish commission": "waterford-east-lyme-shellfish-commission",
                 "public library board of trustees": "east-lyme-public-library-meetings-page"}


GRADES = [(90, "A"), (80, "B"), (70, "C"), (60, "D"), (0, "F")]


def _frac(cell):
    m = re.search(r"\((\d+)/(\d+)\)", cell)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def load_scores(site):
    """Per-board share of documents posted on time, for each period table in the transparency scorecard.

    On time: agendas posted at least 24 hours ahead and minutes posted within 7 days. A document that was never
    posted counts as late. Documents that were posted but whose posting time can't be established are left out.
    Returns [(period label, {slug: {...}})] in the scorecard's order."""
    f = ROOT / "reports" / "scorecard.md"
    if not f.exists():
        return []
    names = {re.sub(r"^east lyme ", "", site.board_name(s).lower()).strip(): s for s in site.boards}
    names.update(SCORE_ALIASES)
    periods = []
    for sec in re.split(r"\n## ", f.read_text(encoding="utf-8"))[1:]:
        label, _, rest = sec.partition("\n")
        out = {}
        for line in rest.splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 8 or not cells[1].isdigit():
                continue
            slug = names.get(cells[0].lower())
            if not slug:
                continue
            meetings = int(cells[1])
            a_found, _ = _frac(cells[2])
            a_on, a_timed = _frac(cells[3])
            m_found, m_due = _frac(cells[4])
            m_on, m_timed = _frac(cells[5])
            due = (meetings - (a_found - a_timed)) + (m_due - (m_found - m_timed))
            if due <= 0:
                continue
            pct = round(100 * (a_on + m_on) / due)
            grade = next(g for floor, g in GRADES if pct >= floor)
            out[slug] = {"pct": pct, "grade": grade, "on": a_on + m_on, "due": due, "meetings": meetings}
        if out:
            short = re.sub(r"^Since January 1, (\d{4})$", r"Since \1", label.strip())
            periods.append((short, out))
    return periods


def record_date(rel, info):
    m = re.match(r"(\d{4}-\d{2}-\d{2})_", Path(rel).name)
    if m:
        return m.group(1)
    if info.get("meeting_date"):
        return str(info["meeting_date"])[:10]
    if info.get("upload_folder"):
        return "~" + info["upload_folder"]
    return ""


def pretty_date(d):
    if not d:
        return "unknown"
    approx = d.startswith("~")
    d = d.lstrip("~")
    try:
        if len(d) == 10:
            s = dt.date.fromisoformat(d).strftime("%B %d, %Y").replace(" 0", " ")
        else:
            s = "uploaded " + dt.datetime.strptime(d, "%Y-%m").strftime("%B %Y")
    except ValueError:
        s = d
    return ("about " if approx and len(d) == 10 else "") + s


def build(out, base):
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    site = Site(out, base)

    # static assets
    for f in STATIC.iterdir():
        shutil.copy2(f, out / f.name)

    # records and other Markdown
    docs, reports, changes = [], [], []
    md_files = sorted(p for d in MD_DIRS for p in (ROOT / d).rglob("*.md"))
    for p in md_files:
        rel = p.relative_to(ROOT).as_posix()
        text = p.read_text(encoding="utf-8", errors="replace")
        meta, rest = front_matter(text)
        if rel.startswith("records/") and meta.get("sha256"):
            docs.append(site.record_page(rel, text, meta, rest))
        else:
            title = site.md_page(rel)
            if rel.startswith("reports/"):
                reports.append((rel, title))
            elif rel.startswith("changes/"):
                changes.append((rel, title))

    # About = README
    site.md_page("README.md")

    # reports index
    items = "".join(f'<li><a href="{site_path(r)}">{esc(t)}</a></li>'
                    for r, t in sorted(reports, key=lambda x: (x[0].count("/"), x[1]))
                    if "/digest/" not in r and "/recap/" not in r and "/budget/" not in r)
    digests = sorted((r for r in reports if "/digest/" in r[0]), reverse=True)
    dig = "".join(f'<li><a href="{site_path(r)}">{esc(t)}</a></li>' for r, t in digests)
    recaps = sorted((r for r in reports if re.search(r"/recap/20\d\d-W", r[0])), reverse=True)
    rec = "".join(f'<li><a href="{site_path(r)}">{esc(t)}</a></li>' for r, t in recaps)
    budgets = sorted((r for r in reports if re.search(r"/budget/(town|school)-", r[0])),
                     key=lambda r: budget_date(r[0]), reverse=True)
    bud = "".join(f'<li><a href="{site_path(r)}">{esc(t)}</a> <span class="small">{esc(budget_date(r))}</span></li>'
                  for r, t in budgets)
    if not (out / "reports/index.html").exists():
        site.write("/reports/", "Reports",
                   "<h1>Reports</h1><p>Produced automatically from the archive and updated with every run.</p>"
                   f"<ul>{items}</ul>"
                   + (f'<h2>Weekly recaps</h2><p class="small">Written automatically from the week\'s agendas and '
                      f'minutes and checked before publishing. <a href="/reports/recap/">About the recaps</a> · <a href="/recap.xml">RSS feed</a></p>'
                      f"<ul>{rec}</ul>" if rec else "")
                   + (f'<h2>Budget updates</h2><p class="small">What changed when new Town or school budget documents '
                      f'were posted, and what explanation the documents give. Written automatically and checked before '
                      f'publishing. <a href="/reports/budget/">About the budget updates</a> · <a href="/budget.xml">RSS '
                      f'feed</a></p><ul>{bud}</ul>' if bud else "")
                   + (f"<h2>Weekly digests</h2><ul>{dig}</ul>" if dig else ""))
    if changes and not (out / "changes/index.html").exists():
        lst = "".join(f'<li><a href="{site_path(r)}">{esc(t)}</a></li>' for r, t in sorted(changes, reverse=True))
        site.write("/changes/", "Daily change logs",
                   "<h1>Daily change logs</h1><p>What each day's runs added, changed or found removed.</p>"
                   f"<ul>{lst}</ul>")

    foia_count = build_foia(site)
    build_recap_feed(site)
    build_budget(site)
    build_budget_page(site)

    # search data
    blist = sorted({d["b"] for d in docs})
    bidx = {b: i for i, b in enumerate(blist)}
    data = {"boards": [[b, site.short_name(b)] for b in blist],
            "docs": [[d["t"], bidx[d["b"]], d["k"], d["d"], d["u"], d["s"]] for d in docs]}
    (out / "search.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    site.write("/search/", "Search", SEARCH_BODY, description="Search East Lyme meeting records by title, board and date.")

    # forum (the pages are shells; forum.js fills them from /api/)
    site.write("/forum/", "Forum", FORUM_BODY, description="Discuss East Lyme's public meetings and records.")
    site.write("/forum/t/", "Forum topic", '<div id="forum-thread"><p class="small">Loading…</p></div>'
               '<script src="/forum.js" defer></script>', sitemap=False)

    # downloads
    site.write("/downloads/", "Downloads", DOWNLOADS_BODY.format(rel=RELEASES, repo=REPO))

    # home
    today = dt.date.today()
    recent = sorted((d for d in docs if d["new"]), key=lambda d: d["f"] + d["d"], reverse=True)
    upcoming = sorted((d for d in docs if d["d"][:1].isdigit() and d["d"] >= today.isoformat()), key=lambda d: d["d"])
    month_ago = (today - dt.timedelta(days=30)).isoformat()
    added30 = sum(1 for d in recent if d["f"] >= month_ago)
    years = sorted(int(d["d"].lstrip("~")[:4]) for d in docs if d["d"].lstrip("~")[:4].isdigit())
    first_year = next((y for y in years if y >= 1990), years[0] if years else today.year)
    counts = {b: sum(1 for d in docs if d["b"] == b) for b in blist}

    def items(lst, n):
        return "".join(f'<li><a href="{d["u"]}">{esc(d["t"])}</a><span>{esc(site.short_name(d["b"]))} · '
                       f'{esc(pretty_date(d["d"]))}</span></li>' for d in lst[:n]) or "<li>Nothing yet.</li>"
    nxt = upcoming[0] if upcoming else None
    cards = (
        '<div class="card"><p class="kicker">Coming up</p>'
        + (f'<h3><a href="{nxt["u"]}">{esc(site.short_name(nxt["b"]))}</a></h3><p class="when">{esc(pretty_date(nxt["d"]))}</p>'
           if nxt else "<h3>No agendas posted yet</h3>")
        + f'<ul class="mini">{items(upcoming[1:], 4)}</ul></div>'
        f'<div class="card"><p class="kicker">Just added</p><h3>{added30:,} new in 30 days</h3>'
        f'<ul class="mini">{items(recent, 5)}</ul></div>'
        '<div class="card"><p class="kicker">Transparency</p><h3><a href="/reports/scorecard.html">Scorecard</a></h3>'
        '<p>How reliably each board posts agendas 24 hours ahead and minutes within 7 days, as state law requires.</p>'
        '<p><a href="/reports/">All reports</a> · <a href="/changes/">Daily change logs</a></p></div>'
        '<div class="card"><p class="kicker">The law</p><h3><a href="/charter_code/">Charter &amp; Code</a></h3>'
        '<p>The Town Charter and Code of Ordinances, with every section linkable, plus ordinances adopted since.</p>'
        '<p><a href="/charter_code/new-ordinances.html">New ordinances</a></p></div>'
        f'<div class="card"><p class="kicker">Public records requests</p><h3><a href="/foia/">FOIA</a></h3>'
        f'<p>{foia_count} Freedom of Information request{"" if foia_count == 1 else "s"} to East Lyme agencies, '
        'with everything that came back: contracts, policies, audits, emails and studies.</p>'
        '<p><a href="/foia/about.html">Add a request</a></p></div>'
        f'<div class="card"><p class="kicker">Newsletter</p><h3><a href="{SUBSTACK}">East Lyme Privacy</a></h3>'
        '<p>Reporting and analysis drawn from these records, on Substack.</p>'
        f'<p><a href="{SUBSTACK}">Read and subscribe</a></p></div>')
    scores = load_scores(site)

    periods = scores

    def bcard(b):
        sc = ""
        for i, (label, data) in enumerate(periods):
            d = data.get(b)
            hide = " hidden" if i else ""
            if d:
                g = d["grade"].lower()
                sc += (f'<span class="sc" data-period="{i}"{hide}>'
                       f'<span class="srow"><span class="grade g{g}">{d["grade"]}</span>'
                       f'<span class="spct"><b>{d["pct"]}%</b> posted on time</span></span>'
                       f'<span class="bar g{g}"><i class="w{max(5, round(d["pct"] / 5) * 5)}"></i></span>'
                       f'<span class="sdetail">{d["on"]} of {d["due"]} agendas and minutes on time · '
                       f'{d["meetings"]} meeting{"" if d["meetings"] == 1 else "s"}</span></span>')
            else:
                sc += (f'<span class="sc" data-period="{i}"{hide}><span class="srow">'
                       f'<span class="grade gnone">–</span><span class="spct">No grade for this period</span></span></span>')
        if not periods:
            sc = '<span class="srow"><span class="spct">No grade yet</span></span>'
        return (f'<a class="bcard" href="/records/{b}/"><span class="bname">{esc(site.short_name(b))}</span>'
                f'<span class="brow"><span class="bnum">{counts[b]:,}</span><span class="bdocs">documents</span></span>'
                f'{sc}</a>')
    toggle = "".join(f'<button type="button" class="ptab" data-period="{i}" aria-pressed="{"true" if i == 0 else "false"}">'
                     f'{esc(label)}</button>' for i, (label, _) in enumerate(periods))
    bcards = "".join(bcard(b) for b in sorted(blist, key=lambda b: -counts[b]))
    home = HOME_BODY.format(recap=latest_budget() + latest_recap(), budget_banner=budget_banner(), n=f"{len(docs):,}", nb=len(blist), added=f"{added30:,}", fy=first_year, ly=today.year,
                            cards=cards, bcards=bcards, asof=esc(site.built), toggle=toggle)
    site.write("/", SITE_NAME, home)

    # 404, robots, sitemap
    (out / "404.html").write_text(page("Not found", "<h1>Page not found</h1><p>Try the <a href=\"/search/\">search</a> "
                                       "or the <a href=\"/records/\">list of boards</a>.</p>", "/404.html", site.base,
                                       built=site.built), encoding="utf-8")
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {site.base}/sitemap.xml\n", encoding="utf-8")
    sm = "".join(f"<url><loc>{esc(site.base + u)}</loc></url>\n" for u in site.urls)
    (out / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                                     '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                                     f"{sm}</urlset>\n", encoding="utf-8")

    n = sum(1 for _ in out.rglob("*") if _.is_file())
    big = [p for p in out.rglob("*") if p.is_file() and p.stat().st_size > 24 * 1024 * 1024]
    print(f"Built {n:,} files ({len(docs):,} documents) in {out}")
    if n > MAX_FILES:
        sys.exit(f"Too many files for Cloudflare Pages Free: {n:,} > {MAX_FILES:,}")
    if big:
        sys.exit(f"Files over 24 MB: {big}")


def build_recap_feed(site):
    """RSS feed of the published weekly recaps (reports/recap/), newest first, with each recap's full text and
    absolute links, at /recap.xml. Rebuilt with the site, so a recap enters the feed when its pull request is merged."""
    from email.utils import format_datetime
    files = sorted((ROOT / "reports" / "recap").glob("20*-W*.md"), reverse=True)[:20]
    items = []
    for f in files:
        rel = f.relative_to(ROOT).as_posix()
        text = f.read_text(encoding="utf-8")
        title = first_heading(text, f.stem).replace("This week in East Lyme: ", "Week of ")
        body = re.sub(r"\A#[^\n]*\n", "", text)
        html_body = rewrite_links(rel, md_to_html(body))
        html_body = re.sub(r'(href|src)="/', lambda m: f'{m.group(1)}="{site.base}/', html_body)
        y, w = re.match(r"(\d{4})-W(\d{2})", f.stem).groups()
        when = dt.datetime.combine(dt.date.fromisocalendar(int(y), int(w), 1) + dt.timedelta(days=7),
                                   dt.time(12), dt.timezone.utc)  # the Monday after the week, when it's drafted
        url = site.base + site_path(rel)
        items.append(f"<item><title>{esc(title)}</title><link>{esc(url)}</link>"
                     f'<guid isPermaLink="true">{esc(url)}</guid><pubDate>{format_datetime(when)}</pubDate>'
                     f"<description>{esc(html_body)}</description></item>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>'
           f"<title>East Lyme Records: weekly recap</title><link>{esc(site.base)}/reports/recap/</link>"
           "<description>A short article each week about what East Lyme's boards and commissions did, drafted "
           "automatically from the meeting agendas and minutes and checked before publishing. Unofficial; the "
           "Town's records are the official source.</description><language>en-us</language>"
           + "".join(items) + "</channel></rss>\n")
    (site.out / "recap.xml").write_text(xml, encoding="utf-8")
    return len(items)


def budget_date(rel):
    m = re.search(r"(20\d\d-\d\d-\d\d)-[0-9a-f]{6}\.md$", rel)
    return m.group(1) if m else ""


def budget_files():
    return sorted((f for f in (ROOT / "reports" / "budget").glob("*.md") if budget_date(f.name)),
                  key=lambda f: budget_date(f.name), reverse=True)


def build_budget(site):
    """Budget updates (reports/budget/): copy their chart images, and write the RSS feed /budget.xml with each
    update's full text, absolute links and charts. Updates reach main only when the editor merges their PR."""
    from email.utils import format_datetime
    base = ROOT / "reports" / "budget"
    for svg in base.glob("*.svg"):
        dest = site.out / "reports" / "budget" / svg.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(svg, dest)
    items = []
    for f in budget_files()[:20]:
        rel = f.relative_to(ROOT).as_posix()
        text = f.read_text(encoding="utf-8")
        html_body = rewrite_links(rel, md_to_html(re.sub(r"\A#[^\n]*\n", "", text)))
        html_body = re.sub(r'(href|src)="/', lambda m: f'{m.group(1)}="{site.base}/', html_body)
        when = dt.datetime.combine(dt.date.fromisoformat(budget_date(f.name)), dt.time(17), dt.timezone.utc)
        url = site.base + site_path(rel)
        items.append(f"<item><title>{esc(first_heading(text, f.stem))}</title><link>{esc(url)}</link>"
                     f'<guid isPermaLink="true">{esc(url)}</guid><pubDate>{format_datetime(when)}</pubDate>'
                     f"<description>{esc(html_body)}</description></item>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>'
           f"<title>East Lyme Records: budget updates</title><link>{esc(site.base)}/reports/budget/</link>"
           "<description>When the Town of East Lyme or its schools post new budget documents: what changed and "
           "what explanation the documents give. Drafted automatically from the documents and checked before "
           "publishing. Unofficial; the Town's and the school district's documents are the official source."
           "</description><language>en-us</language>" + "".join(items) + "</channel></rss>\n")
    (site.out / "budget.xml").write_text(xml, encoding="utf-8")
    return len(items)


FY_RE = re.compile(r"(20\d\d)\s*[-/–]\s*(?:20)?(\d\d)(?!\d)")


def fy_of(*texts):
    """'2027-28' from the first 'YYYY-YYYY' / 'YYYY-YY' pair (consecutive years) in the texts, else ''."""
    for t in texts:
        m = re.search(r"\bfy\s?(\d\d)\s*[-–]\s*(\d\d)(?!\d)", t or "", re.I)  # "fy14-15"
        if m and int(m.group(2)) == (int(m.group(1)) + 1) % 100:
            return f"20{m.group(1)}-{m.group(2)}"
        for a, b in FY_RE.findall(t or ""):
            if int(b) == (int(a) + 1) % 100:
                return f"{a}-{b}"
        m = re.search(r"\bFY\s?(?:20)?(\d\d)\b", t or "", re.I)
        if m:
            end = 2000 + int(m.group(1))
            return f"{end - 1}-{str(end)[2:]}"
    return ""


def budget_documents():
    """Archived budget documents: [(scope, fiscal year, stage, title, record page URL, first seen)], newest
    first. Town: the Finance department's budget pages (board town-budget). Schools: Board of Education
    budget packets. The fiscal year comes from the Town page a document was listed on, else its name, else
    (school packets, named only by meeting date) the latest fiscal year in its first page."""
    out = []
    for side in (ROOT / "records").glob("*/*/*/*/*.json"):
        board = side.parts[-5]
        if board not in ("town-budget", "board-of-education"):
            continue
        try:
            m = json.loads(side.read_text(encoding="utf-8"))
        except ValueError:
            continue
        title = re.sub(r"\s*\((?:pdf|docx?|xlsx?)\)\s*$", "", m.get("link_text") or m.get("filename") or side.stem, flags=re.I)
        md = side.with_suffix(".md")
        url = site_path(md.relative_to(ROOT).as_posix()) if md.exists() else None
        if not url or m.get("removed_from_listing_utc"):
            continue
        if board == "town-budget":
            parts = [p for p in urllib.parse.urlparse(m.get("listing_page", "")).path.split("/") if p]
            sub = parts[parts.index("budget-information") + 1:] if "budget-information" in parts else []
            fy = fy_of(" ".join(sub), title, m.get("filename", ""))
            stage = sub[1].replace("-", " ") if len(sub) > 1 else ""
            stage = re.sub(r"(?i)\b(fiscal year|fy)\s*\d{4}\s*\d{4}|\bbudget fiscal year \d{4} \d{4}|\bfy\d{4} \d{4}", "", stage)
            stage = " ".join(stage.split()).strip(" -")
            stage = re.sub(r"(?i)\b(first|board|selectm[ae]n|finance|town|meeting|proposed|approved|adopted|budget)\b",
                           lambda w: w.group(0).capitalize() if w.group(0).lower() not in ("proposed", "approved",
                                                                "adopted", "budget") else w.group(0).lower(), stage)
            stage = stage[:1].upper() + stage[1:]
            out.append(("town", fy, stage, title, url, m.get("first_seen_utc", "")))
        elif m.get("kind") == "other" and re.search(r"budget", title, re.I):
            fy = fy_of(title, m.get("filename", ""))
            if not fy:
                head = md.read_text(encoding="utf-8", errors="replace")[:8000]
                pairs = [int(a) for a, b in FY_RE.findall(head) if int(b) == (int(a) + 1) % 100]
                fy = f"{max(pairs)}-{str(max(pairs) + 1)[2:]}" if pairs else ""
            out.append(("school", fy, "", title, url, m.get("first_seen_utc", "")))
    return sorted(out, key=lambda r: (r[1], r[5]), reverse=True)


def budget_banner():
    """Prominent home-page box, near the top, pointing to /budget/: the newest budget document and update."""
    docs = budget_documents()
    if not docs:
        return ""
    newest = max(docs, key=lambda r: r[5])
    upd = budget_files()
    latest = ""
    if upd:
        t = first_heading(upd[0].read_text(encoding="utf-8"), upd[0].stem)
        latest = (f'<li>Latest analysis: <a href="{site_path(upd[0].relative_to(ROOT).as_posix())}">{esc(t)}</a> '
                  f'<span class="small">({esc(pretty_date(budget_date(upd[0].name)))})</span></li>')
    who = "Town" if newest[0] == "town" else "Schools"
    posted = pretty_date(newest[5][:10]) if newest[5] else ""
    return (f'<section class="budget-banner"><div><p class="kicker">Budget{" " + esc(newest[1]) if newest[1] else ""}'
            f' · review the numbers</p><h2><a href="/budget/">Where is the money going?</a></h2>'
            f'<p>The Town and school budget documents, every year since 2010, with plain-language updates on what '
            f'changed and what reasons the documents give.</p><ul>'
            f'<li>Newest document: <a href="{newest[4]}">{esc(newest[3])}</a> <span class="small">({who}'
            f'{", posted " + esc(posted) if posted else ""})</span></li>{latest}</ul></div>'
            f'<a class="cta" href="/budget/">Review the budget &rarr;</a></section>')


def build_budget_page(site):
    docs = budget_documents()
    upd = budget_files()
    ups = "".join(f'<li><a href="{site_path(f.relative_to(ROOT).as_posix())}">'
                  f'{esc(first_heading(f.read_text(encoding="utf-8"), f.stem))}</a> '
                  f'<span class="small">{esc(pretty_date(budget_date(f.name)))}</span></li>' for f in upd[:12])
    parts = ['<p class="kicker">Town of East Lyme and East Lyme Public Schools</p><h1>Budget</h1>',
             '<p class="lede">Where the money goes, year by year: the budget documents the Town and the Board of '
             'Education post, saved here as they are posted, and short updates on what changed each time new ones '
             'appear. Every document links to the Town\'s original file. The fiscal year runs July 1 to June 30.</p>',
             '<h2>Budget updates</h2>',
             '<p class="small">Written automatically when new budget documents are posted: what changed, and what '
             'explanation, if any, the documents give, with charts over the years. Every statement and number links '
             'to its source, and each update is checked before it is published. '
             '<a href="/reports/budget/">About the updates</a> · <a href="/budget.xml">RSS feed</a></p>',
             f'<ul>{ups}</ul>' if ups else '<p>The first update will appear here when the next budget documents are '
             'posted.</p>']
    for scope, head, note in (("school", "School budget", "Budget workshop packets presented to the Board of Education."),
                              ("town", "Town budget", "From the Finance department's budget pages: department "
                               "requests, the First Selectman's proposed budget, the Board of Selectmen's and Board of "
                               "Finance's versions, and supporting documents.")):
        rows = [d for d in docs if d[0] == scope]
        parts.append(f'<h2>{head}</h2><p class="small">{note}</p>')
        if not rows:
            parts.append('<p>Being added to the archive; check back in a day.</p>')
            continue
        years = sorted({d[1] for d in rows}, reverse=True)
        for i, fy in enumerate(years):
            yd = [d for d in rows if d[1] == fy]
            stages = {}
            for d in sorted(yd, key=lambda d: (d[2], d[3])):
                stages.setdefault(d[2], []).append(d)
            inner = "".join((f'<h4>{esc(st)}</h4>' if st else "")
                            + "<ul>" + "".join(f'<li><a href="{d[4]}">{esc(d[3])}</a></li>' for d in ds) + "</ul>"
                            for st, ds in stages.items())
            label = f"Fiscal year {fy}" if fy else "Year not stated"
            parts.append(f'<details{" open" if i == 0 else ""}><summary><b>{esc(label)}</b> '
                         f'<span class="small">({len(yd)} document{"" if len(yd) == 1 else "s"})</span></summary>'
                         f'{inner}</details>')
    site.write("/budget/", "Budget", "".join(parts),
               description="East Lyme's Town and school budget documents by fiscal year, with updates on what changed.")


def latest_budget():
    """Home page block for a budget update published in the last 45 days (so it shows in budget season only)."""
    files = budget_files()
    if not files or dt.date.fromisoformat(budget_date(files[0].name)) < dt.date.today() - dt.timedelta(days=45):
        return ""
    rel = files[0].relative_to(ROOT).as_posix()
    text = files[0].read_text(encoding="utf-8")
    m = re.search(r"^## What was posted[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    hl = rewrite_links(rel, md_to_html(m.group(1).strip())) if m else ""
    url = site_path(rel)
    return (f'<div class="recap"><p class="kicker">Budget update · written automatically, checked before publishing</p>'
            f'<h3><a href="{url}">{esc(first_heading(text, files[0].stem))}</a></h3>{hl}'
            f'<p class="small"><a href="{url}">What changed and why</a> · '
            f'<a href="/reports/budget/">All budget updates</a> · <a href="/budget.xml">RSS feed</a></p></div>')


def latest_recap():
    """Home page block for the newest weekly recap (reports/recap/). Recaps reach main only when the editor
    merges the pull request with the draft, so whatever is here has been approved."""
    files = sorted((ROOT / "reports" / "recap").glob("20*-W*.md"), reverse=True)
    if not files:
        return ""
    rel = files[0].relative_to(ROOT).as_posix()
    text = files[0].read_text(encoding="utf-8")
    title = first_heading(text, files[0].stem).replace("This week in East Lyme: ", "Week of ")
    m = re.search(r"^## Highlights[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    hl = rewrite_links(rel, md_to_html(m.group(1).strip())) if m else ""
    url = site_path(rel)
    return (f'<div class="recap"><p class="kicker">Weekly recap · written automatically, checked before publishing</p>'
            f'<h3><a href="{url}">{esc(title)}</a></h3>{hl}'
            f'<p class="small"><a href="{url}">Read the recap</a> (numbers in brackets link to each source) · '
            f'<a href="/reports/recap/">All recaps</a> · <a href="/recap.xml">RSS feed</a></p></div>')


STATUS = {"pending": "Pending", "partial": "Partly answered", "complete": "Complete", "denied": "Denied",
          "withdrawn": "Withdrawn", "appealed": "Appealed to the FOI Commission"}


def build_foia(site):
    """FOIA section from foia/<request>/request.json. New request folders appear automatically."""
    base = ROOT / "foia"
    if not base.is_dir():
        return 0
    reqs = []
    for d in sorted(base.iterdir()):
        if not d.is_dir() or d.name.startswith(("_", ".")) or not (d / "request.json").exists():
            continue
        try:
            info = json.loads((d / "request.json").read_text(encoding="utf-8"))
        except ValueError:
            continue
        url = "/foia/" + urllib.parse.quote(d.name) + "/"
        files = sorted(f for f in d.rglob("*") if f.is_file() and f.name != "request.json")
        rows = []
        for f in files:
            rel = f.relative_to(ROOT).as_posix()
            if f.suffix == ".md":
                site.md_page(rel)
                href, kind = site_path(rel), "page"
            else:
                dest = site.out / out_file("/" + rel)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dest)
                href = "/" + urllib.parse.quote(rel)
                kind = "machine-read text" if f.name.endswith(".ocr.txt") else f.suffix.lstrip(".").upper()
            size = f.stat().st_size
            rows.append(f'<tr><td><a href="{esc(href, quote=True)}">{esc(f.relative_to(d).as_posix())}</a></td>'
                        f'<td class="nw">{esc(kind)}</td><td class="nw">{size / 1024 / 1024:.1f} MB</td></tr>'
                        if size > 1024 * 1024 else
                        f'<tr><td><a href="{esc(href, quote=True)}">{esc(f.relative_to(d).as_posix())}</a></td>'
                        f'<td class="nw">{esc(kind)}</td><td class="nw">{max(1, size // 1024)} KB</td></tr>')
        status = STATUS.get(info.get("status") or "", (info.get("status") or "").title())
        facts = [("Agency", esc(info.get("agency") or "")), ("Status", esc(status)),
                 ("Sent", esc(pretty_date(info.get("sent") or ""))
                  + (f" ({esc(info['sent_by'])})" if info.get("sent_by") else ""))]
        for key, label in (("acknowledged", "Acknowledged"), ("first_response", "First response"),
                           ("completed", "Completed")):
            if info.get(key):
                facts.append((label, esc(pretty_date(info[key]))))
        if info.get("foic_case"):
            facts.append(("FOI Commission case", esc(str(info["foic_case"]))))
        if info.get("submitted_by"):
            facts.append(("Contributed by", esc(str(info["submitted_by"]))))
        table = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in facts)
        notes = f'<h2>Notes</h2><p>{esc(info["notes"])}</p>' if info.get("notes") else ""
        body = (f'<p class="crumbs"><a href="/foia/">FOIA requests</a></p>'
                f'<p class="kicker">Freedom of Information request · {esc(status)}</p>'
                f'<h1>{esc(info.get("subject") or d.name)}</h1><table class="meta">{table}</table>{notes}'
                f'<h2>Files ({len(files)})</h2><div class="tbl"><table><tr><th>File</th><th>Type</th><th>Size</th></tr>'
                f'{"".join(rows)}</table></div>'
                f'<p class="small src"><a href="{TREE}foia/{urllib.parse.quote(d.name)}">This request on GitHub</a>'
                ' (history and fingerprints)</p>' + discuss(url, info.get("subject") or d.name))
        site.write(url, info.get("subject") or d.name, body,
                   description=f"FOIA request to {info.get('agency', '')}: {info.get('subject', '')}")
        reqs.append((info, url, len(files), status))

    if (base / "README.md").exists():
        site.md_page("foia/README.md")
    reqs.sort(key=lambda r: r[0].get("sent") or "", reverse=True)
    cards = "".join(
        f'<a class="fcard" href="{u}"><span class="kicker">{esc(pretty_date(i.get("sent") or ""))} · {esc(st)}</span>'
        f'<span class="ftitle">{esc(i.get("subject") or "")}</span><span class="fmeta">{esc(i.get("agency") or "")}'
        f' · {n} file{"" if n == 1 else "s"}</span></a>' for i, u, n, st in reqs)
    site.write("/foia/", "FOIA requests",
               '<p class="kicker">Freedom of Information Act · CGS § 1-200</p><h1>Public records requests</h1>'
               '<p class="lede">Requests made to East Lyme agencies under Connecticut\'s Freedom of Information Act, '
               'with everything that came back, so anyone can read what was asked, what was released and how long it took.</p>'
               f'<div class="fgrid">{cards}</div>'
               '<h2>Add a request</h2><p>Made a request to an East Lyme agency? It can be added here, with the '
               'response. See <a href="/foia/about.html">how to add a request</a>, or use the '
               f'<a href="{REPO}/issues/new?template=foia-submission.yml">submission form</a> '
               '(a free GitHub account is needed; black out personal information first).</p>',
               description="Connecticut FOIA requests to East Lyme agencies and the records released.")
    return len(reqs)


HOME_BODY = """
<section class="hero">
<div class="hero-main">
<p class="kicker">East Lyme, Connecticut · from the records</p>
<h1>What is East Lyme deciding?</h1>
<p class="lede">Every agenda and set of minutes from the Town's boards and commissions and the Board of Education,
saved the moment they're posted and kept even if they're later changed or taken down. Every page links to the original.</p>
<form action="/search/" class="big-search" role="search">
<label for="hq">Find a document</label>
<div><input id="hq" name="q" type="search" placeholder="e.g. zoning minutes 2026, budget, Niantic" aria-label="Search">
<button>Search</button></div></form>
</div>
<div class="stats">
<div class="stat"><b>{n}</b><span>documents archived from {nb} boards</span></div>
<div class="stat hot"><b>{added}</b><span>new documents in the last 30 days</span></div>
<div class="stat"><b>{fy}–{ly}</b><span>years of meetings covered</span></div>
</div>
</section>
{budget_banner}<section class="band">
<div class="band-head"><h2>This week</h2><span class="asof">Updated {asof}</span></div>
{recap}<div class="cards">{cards}</div>
</section>
<section class="band">
<div class="band-head"><h2>Boards and commissions</h2><a class="asof" href="/records/">Full list</a></div>
<p class="small scorenote"><b>Grades</b> show the share of each board's agendas and minutes posted on time, from the
<a href="/reports/scorecard.html">transparency scorecard</a>: agendas at least 24 hours before the meeting and minutes
within 7 days after it, as state law requires. A document never posted counts as late. A: 90% and up, B: 80%, C: 70%,
D: 60%, F: below 60%. Unofficial and automatic.</p>
<div class="ptabs" role="group" aria-label="Period">{toggle}</div>
<div class="bgrid">{bcards}</div>
<script src="/home.js" defer></script>
</section>
"""

FORUM_BODY = """
<p class="kicker">Talk it over</p>
<h1>Forum</h1>
<p class="lede">Discuss what East Lyme's boards are deciding, the records behind it, and what residents can do.
Every document and FOIA request page also has its own discussion at the bottom.</p>
<div class="rules small"><b>House rules.</b> Sign in with a Google account; your name shows as first name and last
initial. Stick to public business and the records. Be civil: no personal attacks, no threats, and no one's personal
information (home addresses, phone numbers, family). Moderators may hide posts or close accounts that break these
rules. This forum is run by a resident, not the Town of East Lyme.</div>
<div id="forum-list"><p class="small">Loading…</p></div>
<script src="/forum.js" defer></script>
"""

SEARCH_BODY = """
<p class="kicker">Search the archive</p>
<h1>Search</h1>
<form id="sf" class="big-search" role="search">
<input id="q" name="q" type="search" placeholder="Words from the title, board or date" aria-label="Search" autofocus>
</form>
<div class="filters">
<label>Board <select id="fb"><option value="">All boards</option></select></label>
<label>Type <select id="fk"><option value="">All types</option><option value="agendas">Agendas</option>
<option value="minutes">Minutes</option><option value="other">Other</option></select></label>
<label>Year <select id="fy"><option value="">Any year</option></select></label>
</div>
<p id="count" class="small">Loading…</p>
<div class="tbl"><table class="list" id="res"></table></div>
<p class="small">This searches document titles, boards and dates. To search the full text of every document, use the
<a href="/downloads/">text download or the searchable database</a>, or
<a href="https://github.com/search?q=repo%3AGU57AV%2Feast-lyme-records+path%3Arecords&amp;type=code">GitHub's code search</a>.</p>
<script src="/search.js"></script>
"""

DOWNLOADS_BODY = """
<p class="kicker">Take it with you</p>
<h1>Download everything</h1>
<p>Rebuilt every day from the archive.</p>
<div class="tbl"><table>
<tr><th>Download</th><th>What it is</th><th>Opens with</th></tr>
<tr><td><a href="{rel}east-lyme-records-index.csv">Index of every document (CSV)</a></td><td>One row per document: date, board, title, links to the Town's original and a saved copy</td><td>Excel, Numbers, Google Sheets</td></tr>
<tr><td><a href="{rel}east-lyme-records-text.zip">Text of every document (ZIP)</a></td><td>Every agenda, minutes and notice as a plain text file, in folders by board and year, plus the Charter and Code</td><td>Any computer: unzip and search</td></tr>
<tr><td><a href="{rel}east-lyme-records.sqlite">Searchable database (SQLite)</a></td><td>All of the above in one file with full-text search</td><td><a href="https://sqlitebrowser.org">DB Browser for SQLite</a></td></tr>
</table></div>
<h2>Follow along (RSS)</h2>
<ul>
<li><a href="https://raw.githubusercontent.com/GU57AV/east-lyme-records/main/feeds/documents.xml">New documents</a></li>
<li><a href="https://raw.githubusercontent.com/GU57AV/east-lyme-records/main/feeds/alerts.xml">Alerts</a></li>
<li><a href="https://raw.githubusercontent.com/GU57AV/east-lyme-records/main/feeds/reminders.xml">Deadline reminders</a></li>
<li><a href="https://raw.githubusercontent.com/GU57AV/east-lyme-records/main/feeds/calendar.xml">Town calendar changes</a></li>
<li><a href="https://raw.githubusercontent.com/GU57AV/east-lyme-records/main/feeds/digest.xml">Weekly digest</a></li>
<li><a href="https://eastlyme.org/recap.xml">Weekly recap</a> (the full article each week)</li>
<li><a href="https://eastlyme.org/budget.xml">Budget updates</a> (what changed when new budget documents are posted)</li>
</ul>
<p>Everything else (metadata, fingerprints, blockchain proofs, full history) is in the
<a href="{repo}">GitHub repository</a>.</p>
"""


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "_site"))
    ap.add_argument("--base-url", default="https://eastlyme.org")
    a = ap.parse_args()
    build(Path(a.out), a.base_url)
