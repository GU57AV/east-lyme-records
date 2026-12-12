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
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
REPO = "https://github.com/GU57AV/east-lyme-records"
BLOB = REPO + "/blob/main/"
TREE = REPO + "/tree/main/"
RELEASES = REPO + "/releases/download/download/"
SITE_NAME = "East Lyme Records"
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
    if not rel.endswith(".md") or rel.split("/")[0] not in MD_DIRS:
        return None
    d, name = os.path.split(rel)
    if name in ("README.md", "INDEX.md"):
        return "/" + d + "/"
    return "/" + rel[:-3] + ".html"


def out_file(url):
    p = url.lstrip("/")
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
    if full.is_dir():
        for idx in ("README.md", "INDEX.md"):
            if (full / idx).exists() and site_path(f"{target.rstrip('/')}/{idx}"):
                return site_path(f"{target.rstrip('/')}/{idx}") + anchor
        return TREE + target.rstrip("/") + anchor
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

NAV = [("/records/", "Boards"), ("/search/", "Search"), ("/reports/", "Reports"),
       ("/charter_code/", "Charter & Code"), ("/downloads/", "Downloads"), ("/about/", "About")]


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
<link rel="stylesheet" href="/style.css">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="alternate" type="application/rss+xml" title="New documents" href="https://raw.githubusercontent.com/GU57AV/east-lyme-records/main/feeds/documents.xml">
</head>
<body>
<header class="site">
  <a class="brand" href="/">{SITE_NAME}</a>
  <form class="qs" action="/search/" role="search"><input name="q" type="search" placeholder="Search titles" aria-label="Search document titles"></form>
  <nav>{nav}</nav>
</header>
<p class="banner">Unofficial archive run by a resident. Not a Town of East Lyme website; the Town's
<a href="https://eltownhall.com">eltownhall.com</a> is the official source.</p>
<main>
{body}
</main>
<footer>
  <p>East Lyme Records is an independent public-records archive. Source, data and history:
  <a href="{REPO}">GitHub</a>. Report a problem: <a href="{REPO}/issues">open an issue</a>.</p>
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
                f"<h1>{esc(title)}</h1><table class=\"meta\">{table}</table>"
                f'<p class="note">Unofficial text copy made automatically from the Town\'s file. OCR may contain '
                f'errors; the original is authoritative.</p>'
                f'<pre class="doc">{esc(content)}</pre>')
        self.write(site_path(rel), title, body,
                   description=f"{title}: {self.board_name(board)}, {pretty_date(date)}. Unofficial text copy.")
        return {"t": title, "b": board, "k": meta.get("kind", ""), "d": date, "u": site_path(rel),
                "s": 1 if info.get("subcommittee") else 0, "f": meta.get("first_seen_utc", "")[:10],
                "new": 0 if info.get("seen_in_initial_import") else 1}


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
                    for r, t in sorted(reports, key=lambda x: (x[0].count("/"), x[1])) if "/digest/" not in r)
    digests = sorted((r for r in reports if "/digest/" in r[0]), reverse=True)
    dig = "".join(f'<li><a href="{site_path(r)}">{esc(t)}</a></li>' for r, t in digests)
    if not (out / "reports/index.html").exists():
        site.write("/reports/", "Reports",
                   "<h1>Reports</h1><p>Produced automatically from the archive and updated with every run.</p>"
                   f"<ul>{items}</ul>" + (f"<h2>Weekly digests</h2><ul>{dig}</ul>" if dig else ""))
    if changes and not (out / "changes/index.html").exists():
        lst = "".join(f'<li><a href="{site_path(r)}">{esc(t)}</a></li>' for r, t in sorted(changes, reverse=True))
        site.write("/changes/", "Daily change logs",
                   "<h1>Daily change logs</h1><p>What each day's runs added, changed or found removed.</p>"
                   f"<ul>{lst}</ul>")

    # search data
    blist = sorted({d["b"] for d in docs})
    bidx = {b: i for i, b in enumerate(blist)}
    data = {"boards": [[b, site.short_name(b)] for b in blist],
            "docs": [[d["t"], bidx[d["b"]], d["k"], d["d"], d["u"], d["s"]] for d in docs]}
    (out / "search.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    site.write("/search/", "Search", SEARCH_BODY, description="Search East Lyme meeting records by title, board and date.")

    # downloads
    site.write("/downloads/", "Downloads", DOWNLOADS_BODY.format(rel=RELEASES, repo=REPO))

    # home
    recent = sorted((d for d in docs if d["new"]), key=lambda d: d["f"] + d["d"], reverse=True)[:25]
    upcoming = sorted((d for d in docs if d["d"][:1].isdigit() and d["d"] >= dt.date.today().isoformat()),
                      key=lambda d: d["d"])[:15]
    def rows(lst):
        return "".join(f'<tr><td class="nw">{esc(pretty_date(d["d"]))}</td><td>{esc(site.short_name(d["b"]))}</td>'
                       f'<td><a href="{d["u"]}">{esc(d["t"])}</a></td></tr>' for d in lst)
    board_list = "".join(
        f'<li><a href="/records/{b}/">{esc(site.short_name(b))}</a> <span class="small">'
        f'{sum(1 for d in docs if d["b"] == b):,}</span></li>'
        for b in sorted(blist, key=site.short_name))
    home = HOME_BODY.format(n=f"{len(docs):,}", nb=len(blist), boards=board_list,
                            upcoming=rows(upcoming) or '<tr><td colspan="3">None posted yet.</td></tr>',
                            recent=rows(recent), rel=RELEASES)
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


HOME_BODY = """
<section class="hero">
<h1>East Lyme, CT meeting records</h1>
<p>Agendas and minutes of all of the Town's boards and commissions, plus the Board of Education,
saved as they are posted and kept even if they are later changed or removed. {n} documents from {nb} boards.</p>
<form action="/search/" class="big-search" role="search"><input name="q" type="search"
 placeholder="Search by title, board or date, e.g. zoning 2026 minutes" aria-label="Search"><button>Search</button></form>
</section>
<div class="cols">
<section>
<h2>Upcoming meetings</h2>
<p class="small">Agendas already posted for meetings from today on.</p>
<div class="tbl"><table class="list">{upcoming}</table></div>
<h2>Recently added</h2>
<p class="small">Newest documents found on the Town's sites. Also as an
<a href="https://raw.githubusercontent.com/GU57AV/east-lyme-records/main/feeds/documents.xml">RSS feed</a>.</p>
<div class="tbl"><table class="list">{recent}</table></div>
</section>
<aside>
<h2>Boards and commissions</h2>
<ul class="boards">{boards}</ul>
<h2>More</h2>
<ul>
<li><a href="/charter_code/">Town Charter and Code of Ordinances</a></li>
<li><a href="/reports/scorecard.html">Transparency scorecard</a></li>
<li><a href="/reports/">All reports</a> · <a href="/changes/">Daily change logs</a></li>
<li><a href="/downloads/">Download everything</a></li>
<li><a href="/about/">How this archive works</a></li>
</ul>
</aside>
</div>
"""

SEARCH_BODY = """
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
