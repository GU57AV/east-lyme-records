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
import functools
import re
import shutil
import sys
import urllib.parse
from pathlib import Path

import markdown

sys.path.insert(0, str(Path(__file__).resolve().parent))
import charts  # noqa: E402  (inline SVG charts)

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"


@functools.cache
def asset(name: str) -> str:
    """Link to a file in site/static with its content hash, so browsers that cached an older copy (Cloudflare tells
    them to keep files 4 hours) fetch the new one as soon as it changes."""
    import hashlib
    return f"/{name}?v={hashlib.sha256((STATIC / name).read_bytes()).hexdigest()[:10]}"
REPO = "https://github.com/GU57AV/east-lyme-records"
BLOB = REPO + "/blob/main/"
TREE = REPO + "/tree/main/"
RELEASES = REPO + "/releases/download/download/"
SITE_NAME = "East Lyme Watch"
SUBSTACK = "https://eastlyme.substack.com/"
MAX_FILES = 19500
MD_DIRS = ("records", "reports", "charter_code", "changes")
PAGES = Path(__file__).resolve().parent / "pages"  # pages written for the website (About, FOIA how-to)
CONTACT = "hello@eastlyme.org"
FOIA_EMAIL = "foia@eastlyme.org"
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

NAV = [("/records/", "Boards"), ("/budget/", "Budget"), ("/grants/", "Grants"), ("/foia/", "FOIA"), ("/forum/", "Forum"), ("/reports/", "Reports"),
       ("/charter_code/", "Charter & Code"), ("/about/", "About"),
       (SUBSTACK, "Newsletter")]


def discuss(url, title):
    """Discussion box at the bottom of a document or FOIA page; filled in by forum.js."""
    return (f'<section class="discuss" id="discuss" data-page="{esc(url, quote=True)}" data-title="{esc(title, quote=True)}">'
            '<h2>Discussion</h2><p class="small">Loading the discussion…</p></section><script src="/forum.js" defer></script>')


def page(title, body, url, base, description="", built=""):
    nav = "".join(f'<a href="{h}">{t}</a>' for h, t in NAV)
    full_title = SITE_NAME if title == SITE_NAME else f"{title} · {SITE_NAME}"
    desc = description or ("Meetings, budgets and public records of East Lyme, CT, in one place: every board's "
                           "agendas and minutes, the Town and school budget, grants and FOIA help. Independent, "
                           "run by a resident.")
    canon = base + url
    og_image = base.rstrip("/") + "/og.png"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(full_title)}</title>
<meta name="description" content="{esc(desc, quote=True)}">
<link rel="canonical" href="{esc(canon, quote=True)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(SITE_NAME, quote=True)}">
<meta property="og:title" content="{esc(full_title, quote=True)}">
<meta property="og:description" content="{esc(desc, quote=True)}">
<meta property="og:url" content="{esc(canon, quote=True)}">
<meta property="og:image" content="{esc(og_image, quote=True)}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="East Lyme Watch: meetings, budgets and public records of East Lyme, CT, in one place">
<meta name="twitter:card" content="summary_large_image">
<script src="{asset("theme.js")}"></script>
<link rel="stylesheet" href="{asset("style.css")}">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="alternate" type="application/rss+xml" title="New documents" href="/feeds/documents.xml">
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
  <p>East Lyme Watch is an independent, resident-run site that archives East Lyme's public records and tracks its budgets and grants. Source, data and history:
  <a href="{REPO}">GitHub</a>. <a href="/updates/">Get updates</a> · <a href="/downloads/">Download everything</a> · <a href="/search/">Search by title, board and date</a>. Report a problem: <a href="mailto:{CONTACT}">{CONTACT}</a>.
  News and analysis: <a href="{SUBSTACK}">East Lyme Watch on Substack</a>.</p>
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
        html = page(title, body, url, self.base, description, self.built)
        html = re.sub(r'src="/(forum|home|search|updates)\.js"', lambda m: f'src="{asset(m.group(1) + ".js")}"', html)
        f.write_text(html, encoding="utf-8")
        if sitemap:
            self.urls.append(url)

    def board_name(self, slug):
        return self.boards.get(slug, slug.replace("-", " ").title())

    def short_name(self, slug):
        return re.sub(r"^East Lyme (?=.)", "", self.board_name(slug))

    # -- generic Markdown pages
    def md_page(self, rel, extra_top="", src=None):
        """Publish rel (repo-relative Markdown) at its site address. With src, the text comes from that file
        instead (a page written for the website, such as site/pages/about.md for README.md); links in it are
        read as if they were in rel."""
        text = (src or ROOT / rel).read_text(encoding="utf-8")
        title = first_heading(text, Path(rel).stem)
        body = rewrite_links(rel, md_to_html(text))
        body = re.sub(r"(<p>Source: <a [^>]+>[^<]*</a>)<br />\n", r"\1</p>\n<p>", body)
        gh = "" if src else f'<p class="small src"><a href="{BLOB}{rel}">View this page on GitHub</a></p>'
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
        vids = meeting_videos(board, date) if meta.get("kind") in ("agendas", "minutes") else []
        if vids:
            many = len(vids) > 1
            rows.append(("Video", " · ".join(
                f'<a href="https://www.youtube.com/watch?v={esc(v["id"], quote=True)}">'
                f'{esc(v["label"]) if many else "Watch the meeting on YouTube"}</a>' for v in vids)
                + '<br><span class="small">Matched to this meeting by board and date in the video\'s title.</span>'))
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


_VIDEOS = None


def meeting_videos(board, date):
    """YouTube videos of a board's meeting on a date, from state/videos.json (saved by archiver/recap.py from the
    Town's and the schools' channels). Matched by board and date from the video title."""
    global _VIDEOS
    if _VIDEOS is None:
        _VIDEOS = {}
        try:
            saved = json.loads((ROOT / "state" / "videos.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        for vid, v in saved.items():
            _VIDEOS.setdefault((v["board"], v["date"]), []).append({"id": vid, "label": v.get("label") or v["title"]})
    return _VIDEOS.get((board, date), [])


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
    # the archive's RSS feeds (feeds/, rewritten by every archive run, which also rebuilds the site), served at
    # /feeds/ so readers get short eastlyme.org addresses; the raw GitHub addresses keep working too
    (out / "feeds").mkdir()
    for f in (ROOT / "feeds").glob("*.xml"):
        shutil.copy2(f, out / "feeds" / f.name)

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
    site.md_page("README.md", src=PAGES / "about.md")  # the README is for GitHub; the site has its own About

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
                      f'minutes and published automatically; every statement links to its source. <a href="/reports/recap/">About the recaps</a> · <a href="/recap.xml">RSS feed</a></p>'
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
    build_grants_page(site)

    # search data
    blist = sorted({d["b"] for d in docs})  # includes town-budget: its documents are searchable too
    bidx = {b: i for i, b in enumerate(blist)}
    data = {"boards": [[b, site.short_name(b)] for b in blist],
            "docs": [[d["t"], bidx[d["b"]], d["k"], d["d"], d["u"], d["s"]] for d in docs]}
    (out / "search.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    site.write("/search/", "Search", SEARCH_BODY, description="Search East Lyme meeting records by title, board and date.")

    # forum (the pages are shells; forum.js fills them from /api/)
    site.write("/forum/", "Forum", FORUM_BODY, description="Discuss East Lyme's public meetings and records.")
    site.write("/forum/t/", "Forum topic", '<div id="forum-thread"><p class="small">Loading…</p></div>'
               '<script src="/forum.js" defer></script>', sitemap=False)

    # get updates
    site.write("/updates/", "Get updates", UPDATES_BODY.format(substack=SUBSTACK),
               description="Follow East Lyme's meetings, budgets and new public records with free RSS feeds: no "
                           "account, no email, no tracking.")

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
    # Meetings in the next 7 days with an agenda posted, one line per meeting (an amended agenda is listed with it)
    week_end = (today + dt.timedelta(days=7)).isoformat()
    meets = {}
    for d in upcoming:
        if d["d"] <= week_end:
            meets.setdefault((d["d"], d["b"]), []).append(d)
    # Scheduled meetings whose agenda isn't posted yet, from the deadlines report (reports/upcoming.md)
    pending = []
    up = ROOT / "reports" / "upcoming.md"
    if up.exists():
        for row in re.findall(r"^\| [^|]+ \| Agenda \| ([^|]+) \| ([^|]+) \| not posted yet \|$",
                              up.read_text(encoding="utf-8"), re.M):
            try:
                md = dt.datetime.strptime(row[1].strip(), "%a %b %d, %Y").date()
            except ValueError:
                continue
            # weekend dates read from scanned schedules are usually misreads; shown only once an agenda is posted
            if today <= md <= today + dt.timedelta(days=7) and md.weekday() < 5:
                pending.append((md.isoformat(), row[0].strip()))
    lines = []
    entries = [(dd, 0, b, ds) for (dd, b), ds in meets.items()] + [(dd, 1, n, None) for dd, n in pending]
    for dd, kind, b, ds in sorted(entries, key=lambda e: (e[0], e[1])):
        if kind:
            lines.append(f'<li><span class="cd">{esc(pretty_date(dd))}</span><b>{esc(b)}</b>'
                         '<span class="cs">agenda not posted yet</span></li>')
            continue
        links = " · ".join(f'<a href="{x["u"]}">{"Amended agenda" if "amend" in x["t"].lower() else "Agenda"}</a>'
                           for x in ds[:3])
        lines.append(f'<li><span class="cd">{esc(pretty_date(dd))}</span><b>{esc(site.short_name(b))}</b>'
                     f'<span class="cs">{links}</span></li>')
    coming = ('<div class="recap coming"><p class="kicker">Coming up · the next seven days</p>'
              + (f'<ul class="coming-list">{"".join(lines)}</ul>' if lines else
                 '<p>No meetings known yet for the next seven days.</p>')
              + '<p class="small">From posted agendas and each board\'s published schedule; special meetings appear once '
                'they are noticed, and a scheduled meeting may be cancelled. '
                '<a href="/reports/upcoming.html">Upcoming posting deadlines</a> · '
                '<a href="/reports/calendar.html">Calendar</a></p></div>')
    cards = (
        f'<div class="card"><p class="kicker">Just added</p><h3>{added30:,} new in 30 days</h3>'
        f'<ul class="mini">{items(recent, 5)}</ul></div>'
        '<div class="card"><p class="kicker">Transparency</p><h3><a href="/reports/scorecard.html">Scorecard</a></h3>'
        '<p>How reliably each board posts agendas 24 hours ahead and minutes within 7 days, as state law requires.</p>'
        '<p><a href="/reports/">All reports</a> · <a href="/reports/document-changes.html">Changed documents</a> · <a href="/changes/">Daily change logs</a></p></div>'
        '<div class="card"><p class="kicker">The law</p><h3><a href="/charter_code/">Charter &amp; Code</a></h3>'
        '<p>The Town Charter and Code of Ordinances, with every section linkable, plus ordinances adopted since.</p>'
        '<p><a href="/charter_code/new-ordinances.html">New ordinances</a></p></div>'
        f'<div class="card"><p class="kicker">Public records requests</p><h3><a href="/foia/">FOIA</a></h3>'
        f'<p>{foia_count} Freedom of Information request{"" if foia_count == 1 else "s"} to East Lyme agencies, '
        'with everything that came back: contracts, policies, audits, emails and studies.</p>'
        '<p><a href="/foia/about.html">Add a request</a></p></div>'
        f'<div class="card"><p class="kicker">Newsletter</p><h3><a href="{SUBSTACK}">East Lyme Watch</a></h3>'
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
    home = HOME_BODY.format(mill=home_mill(), recap=latest_recap() + coming + latest_budget(), budget_banner=budget_banner(), numbers=numbers_band(docs, periods, site), n=f"{len(docs):,}", nb=len(blist), added=f"{added30:,}", fy=first_year, ly=today.year,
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
    absolute links, at /recap.xml. Rebuilt with the site, so a recap enters the feed as soon as it reaches main."""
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
           f"<title>East Lyme Watch: weekly recap</title><link>{esc(site.base)}/reports/recap/</link>"
           "<description>A short article each week about what East Lyme's boards and commissions did, drafted "
           "automatically from the meeting agendas and minutes and published without an editor's review. Unofficial; the "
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
           f"<title>East Lyme Watch: budget updates</title><link>{esc(site.base)}/reports/budget/</link>"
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
        # when the archive first saved it; blank for files saved in a board's first (initial) import, when years
        # of old documents are saved at once, so an old file isn't shown as newly posted
        seen = "" if m.get("seen_in_initial_import") else m.get("first_seen_utc", "")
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
            out.append(("town", fy, stage, title, url, seen))
        elif m.get("kind") == "other" and re.search(r"budget", title, re.I):
            fy = fy_of(title, m.get("filename", ""))
            if not fy:
                head = md.read_text(encoding="utf-8", errors="replace")[:8000]
                pairs = [int(a) for a, b in FY_RE.findall(head) if int(b) == (int(a) + 1) % 100]
                fy = f"{max(pairs)}-{str(max(pairs) + 1)[2:]}" if pairs else ""
            out.append(("school", fy, "", title, url, seen))
    return sorted(out, key=lambda r: (r[1], r[5]), reverse=True)


def budget_banner():
    """Prominent home-page box, near the top, pointing to /budget/: the newest budget document and update."""
    docs = budget_documents()
    if not docs:
        return ""
    # the newest document posted since the archive started watching; failing that, the latest fiscal year's
    newest = max(docs, key=lambda r: r[5]) if any(r[5] for r in docs) else docs[0]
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


BUDGET_PARTS = ("board_of_education", "town_operations", "debt_and_capital")
BUDGET_PART_NAMES = {"board_of_education": "Board of Education", "town_operations": "Town operations",
                     "debt_and_capital": "Debt and capital"}


def adopted_budgets() -> dict:
    """The Town's adopted budgets by fiscal year, read by hand from its budget summaries (site/data). Each year's
    parts must add up to its total, or the build stops."""
    data = json.loads((Path(__file__).resolve().parent / "data" / "adopted_budgets.json").read_text(encoding="utf-8"))
    out = {}
    for y, r in data["years"].items():
        parts = r["town_operations"] + r["debt_service"] + r["capital"] + r["board_of_education"]
        if parts != r["total"]:
            raise SystemExit(f"adopted_budgets.json FY{y}: parts add up to {parts:,}, not the total {r['total']:,}")
        out[y] = {**r, "debt_and_capital": r["debt_service"] + r["capital"]}
    return out


def town_finance():
    """The state's open data (state/town_finance.json, refreshed by the archive bot) plus the Town's own adopted
    budgets. The state's 'spending cap' budget figure is not used: it leaves out costs such as debt service and
    special education, so it is far below the real budget."""
    f = ROOT / "state" / "town_finance.json"
    try:
        fin = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except ValueError:
        fin = {}
    ser = fin.setdefault("series", {})
    ser.pop("adopted_budget", None)
    fin.get("sources", {}).pop("adopted_budget", None)
    bud = adopted_budgets()
    ser["adopted_budget"] = {y: r["total"] for y, r in bud.items()}
    ser["school_budget"] = {y: r["board_of_education"] for y, r in bud.items()}
    ser["town_budget"] = {y: r["total"] - r["board_of_education"] for y, r in bud.items()}
    fin["budgets"] = bud
    return fin


FIN_NAMES = {"adopted_budget": "Adopted budget (total)", "school_budget": "Board of Education",
             "town_budget": "Town (operations, debt, capital)", "cpi_new_england": "Prices (New England CPI)",
             "total_spending": "Total spending (audited)",
             "property_tax": "Property tax collected (audited)", "net_grand_list": "Grand list (assessed)",
             "equalized_grand_list": "Grand list (market value, state estimate)"}


def pct(a, b):
    return 100 * (b - a) / a


def growth_chart(fin, base="2019", keys=("adopted_budget", "net_grand_list", "equalized_grand_list", "cpi_new_england"),
                 w=640, h=300):
    """Index chart: each series as a share of its value in fiscal year `base` (= 100)."""
    ser = fin.get("series", {})
    out = []
    for k in keys:
        s = ser.get(k, {})
        if base in s:
            out.append((FIN_NAMES[k], {f"FY{y[2:]}": 100 * v / s[base] for y, v in s.items() if y >= base}))
    marks = {"FY23": "Revaluation"} if any("FY23" in s for _, s in out) else None
    return charts.line(out, f"Growth since fiscal year {base}, {base} = 100", fmt=lambda v: f"{v:.0f}", w=w, h=h,
                       marks=marks, baseline=100, reference=(FIN_NAMES["cpi_new_england"],))


def budget_chart(bud, w=640, h=320):
    """The adopted budget each year, stacked: Board of Education, Town operations, debt and capital."""
    return charts.stacked([(f"FY{y[2:]}", [r[p] for p in BUDGET_PARTS]) for y, r in sorted(bud.items())],
                          [BUDGET_PART_NAMES[p] for p in BUDGET_PARTS], "Adopted budget by fiscal year, by part",
                          fmt=charts.money, w=w, h=h)


ITEMS = (("total", "Total budget"), ("board_of_education", "Board of Education"),
         ("town_operations", "Town operations"), ("debt_service", "Debt service"), ("capital", "Cash capital"))


def item_growth_chart(bud, cpi=None, w=640, h=300):
    """Each budget item as a share of its first year's amount (= 100), so their growth can be compared, with
    prices (New England CPI) as a dashed line: a part above it grew faster than inflation."""
    ys = sorted(bud)
    # same colors as the stacked chart: schools, Town operations, debt; then the total
    out = [(name, {f"FY{y[2:]}": 100 * bud[y][k] / bud[ys[0]][k] for y in ys})
           for k, name in (ITEMS[1], ITEMS[2], ITEMS[3], ITEMS[0])]
    if cpi and ys[0] in cpi:
        out.append((FIN_NAMES["cpi_new_england"], {f"FY{y[2:]}": 100 * cpi[y] / cpi[ys[0]] for y in ys if y in cpi}))
    return charts.line(out, f"Growth of each part of the budget since fiscal year {ys[0]}, {ys[0]} = 100",
                       fmt=lambda v: f"{v:.0f}", w=w, h=h, baseline=100, reference=(FIN_NAMES["cpi_new_england"],))


def item_growth_table(bud, cpi=None, cpi_src=None):
    """Change from the year before for every item, plus the whole period and the average yearly rate, with
    prices (New England CPI) alongside when available."""
    ys = sorted(bud)
    first, last, n = ys[0], ys[-1], len(ys) - 1
    cpi = cpi if cpi and first in cpi and last in cpi else None
    head = "".join(f"<th>{esc(name)}</th>" for _, name in ITEMS) + (f"<th>{esc(FIN_NAMES['cpi_new_england'])}</th>" if cpi else "")
    rows = ""
    for y in reversed(ys):
        prev = str(int(y) - 1)
        cells = "".join(f'<td class="nw">{charts.money(bud[y][k])}'
                        + (f' <span class="small">({pct(bud[prev][k], bud[y][k]):+.1f}%)</span>' if prev in bud else "")
                        + "</td>" for k, _ in ITEMS)
        if cpi:
            cells += (f'<td class="nw">{pct(cpi[prev], cpi[y]):+.1f}%</td>' if y in cpi and prev in cpi
                      else '<td class="nw">–</td>')
        rows += f"<tr><th>FY{y}</th>{cells}</tr>"
    tot = "".join(f'<td class="nw"><b>{pct(bud[first][k], bud[last][k]):+.0f}%</b></td>' for k, _ in ITEMS)
    avg = "".join(f'<td class="nw">{100 * ((bud[last][k] / bud[first][k]) ** (1 / n) - 1):+.1f}%</td>' for k, _ in ITEMS)
    lead = ""
    if cpi:
        c = pct(cpi[first], cpi[last])
        tot += f'<td class="nw"><b>{c:+.0f}%</b></td>'
        avg += f'<td class="nw">{100 * ((cpi[last] / cpi[first]) ** (1 / n) - 1):+.1f}%</td>'
        above = [name for k, name in ITEMS[1:4] if pct(bud[first][k], bud[last][k]) > c + 0.5]
        below = [name for k, name in ITEMS[1:4] if pct(bud[first][k], bud[last][k]) < c - 0.5]
        t = pct(bud[first]["total"], bud[last]["total"])
        real = bud[last]["total"] * cpi[first] / cpi[last]
        lead = (f'<p>From fiscal year {first} to {last}, prices in New England rose <b>{c:.0f}%</b> and the budget '
                f'grew <b>{t:.0f}%</b>, so it grew {"faster than" if t > c + 0.5 else "slower than" if t < c - 0.5 else "about as fast as"} '
                f'inflation. In fiscal year {first} dollars, the fiscal year {last} budget is about '
                f'<b>{charts.money(real)}</b> (calculated), against {charts.money(bud[first]["total"])} in {first}. '
                + (f'Faster than inflation: {", ".join(above)}. ' if above else "")
                + (f'Slower than inflation: {", ".join(below)}.' if below else "") + '</p>')
    note = ""
    if cpi:
        src = cpi_src or {}
        note = (f' Prices: the Consumer Price Index for All Urban Consumers, New England (there is no Connecticut-only '
                f'index), from the <a href="{esc(src.get("url", "https://data.bls.gov/timeseries/CUUR0110SA0"))}">'
                f'Bureau of Labor Statistics</a>, averaged over each fiscal year\'s months. {esc(src.get("note", ""))}')
    return (lead + f'<div class="tbl"><table><tr><th>Fiscal year</th>{head}</tr>'
            f'<tr><th>FY{first}–FY{last}</th>{tot}</tr><tr><th>Average per year</th>{avg}</tr>{rows}</table></div>'
            '<p class="small">Each amount is followed by its change from the year before. Cash capital is small and '
            'swings from year to year, so it is left out of the chart. "Average per year" is the steady yearly '
            'rate that gives the same overall change.' + note + '</p>')


def growth_summary(fin, base="2019"):
    """Plain sentences comparing budget and grand list growth; every figure is computed from the state data."""
    ser = fin.get("series", {})
    bud, net, eq = (ser.get(k, {}) for k in ("adopted_budget", "net_grand_list", "equalized_grand_list"))
    if not (base in bud and base in net):
        return ""
    end = max(y for y in bud if y in net)
    b, n = pct(bud[base], bud[end]), pct(net[base], net[end])
    sch, twn = ser.get("school_budget", {}), ser.get("town_budget", {})
    split = ""
    if base in sch and end in sch:
        split = (f" Within the budget, the Board of Education's share grew {pct(sch[base], sch[end]):.0f}% and the "
                 f"Town's (operations, debt and capital) {pct(twn[base], twn[end]):.0f}%; in fiscal year {end} the "
                 f"schools were {100 * sch[end] / bud[end]:.0f}% of the total.")
    txt = (f"From fiscal year {base} to {end}, the adopted budget grew <b>{b:.0f}%</b> and the assessed grand list "
           f"grew <b>{n:.0f}%</b>, so the budget grew {'faster' if b > n else 'slower' if b < n else 'at the same rate'}. "
           "The assessed figure includes the jump from the town-wide revaluation of October 2021, first taxed in "
           "fiscal year 2023." + split)
    cpi = ser.get("cpi_new_england", {})
    if base in cpi and end in cpi:
        txt += (f" Prices in New England (the dashed line) rose {pct(cpi[base], cpi[end]):.0f}% over the same "
                "years.")
    if base in eq:
        e_end = max(eq)
        e = pct(eq[base], eq[e_end])
        b2 = pct(bud[base], bud[e_end]) if e_end in bud else None
        txt += (f" The state's estimate of full market value (the equalized grand list), which isn't affected by "
                f"revaluations, grew <b>{e:.0f}%</b> from {base} to {e_end}"
                + (f", while the budget grew {b2:.0f}% over the same years." if b2 is not None else "."))
    return f'<p>{txt} <span class="small">(Percentages calculated from the figures below.)</span></p>'


def finance_table(fin):
    ser = fin.get("series", {})
    keys = [k for k in ("adopted_budget", "school_budget", "town_budget", "total_spending", "property_tax",
                        "net_grand_list", "equalized_grand_list")
            if ser.get(k)]
    years = sorted({y for k in keys for y in ser[k]}, reverse=True)
    head = "".join(f"<th>{esc(FIN_NAMES[k])}</th>" for k in keys)
    rows = ""
    for y in years:
        cells = ""
        for k in keys:
            v, prev = ser[k].get(y), ser[k].get(str(int(y) - 1))
            ch = f' <span class="small">({pct(prev, v):+.1f}%)</span>' if v and prev else ""
            cells += f'<td class="nw">{"$" + format(v, ",") + ch if v else "–"}</td>'
        rows += f"<tr><th>FY{y}</th>{cells}</tr>"
    srcs = " · ".join(f'<a href="{esc(v["url"])}">{esc(v["dataset"])}</a>'
                      for v in {d["url"]: d for d in fin.get("sources", {}).values()}.values())
    bud = fin.get("budgets", {})
    budsrc = " · ".join(f'<a href="{esc(r["source"])}" title="{esc(r["source_title"] + ", column " + r["column"], quote=True)}">'
                        f'FY{y}</a>' for y, r in sorted(bud.items()))
    notes = "".join(f' FY{y}: {esc(r["note"])}' for y, r in sorted(bud.items()) if r.get("note"))
    return (f'<details><summary>The numbers, by fiscal year (change from the year before)</summary><div class="tbl"><table>'
            f'<tr><th>Fiscal year</th>{head}</tr>{rows}</table></div></details>'
            f'<p class="small">Budgets: the Town of East Lyme\'s adopted General Fund budget for each year, from its own '
            f'budget summaries ({budsrc}); every year\'s parts add up to its total.{notes} Spending, property tax and '
            f'grand lists: State of Connecticut open data, {srcs}. A fiscal year runs July 1 to June 30 and is named by '
            'the year it ends; a grand list dated October 1 pays for the fiscal year that begins 21 months later.</p>')



def notes_caveat(m):
    """One sentence for the projection: it does not include turning the bond anticipation notes into bonds.
    The effect is the debt section's conversion estimate, less the debt increase the projection already assumes."""
    f = ROOT / "site" / "data" / "town_debt.json"
    if not f.exists():
        return ""
    d = json.loads(f.read_text(encoding="utf-8"))
    cv, n = d.get("conversion"), d.get("notes_outstanding", {}).get("fy2027_cost")
    if not cv or not n:
        return ""
    P, carry = cv["principal"], n["interest"] + n["fees"] + n["paydown"]
    yearly = [P * k["rate"] / (1 - (1 + k["rate"]) ** -k["years"]) if k["shape"] == "level"
              else P / k["years"] + P * k["rate"] for k in cv["cases"]]
    bd, rv = m["p"]["budget"], m["p"]["revenue"]
    assumed = bd.get("debt_service_increase", {}).get("mid", 0)
    gl = m["cases"]["mid"]["grand_list"]
    mills = sorted(1000 * max(0, y - carry - assumed) / rv["collection_rate"] / gl for y in yearly)
    return (f' <b>Not included:</b> turning the Town\'s about {charts.money(P)} of bond anticipation notes into '
            'long-term bonds. The archived records don\'t show a bond sale scheduled yet. If it happens in time for '
            f'FY{m["p"]["fiscal_year"]}, our estimate is that it would add about {mills[0]:.1f} to {mills[-1]:.1f} mills '
            '(see <a href="#debt-notes-bonded">the debt section</a>); part of the notes paid for water projects '
            'charged to ratepayers, so the effect on taxes may be smaller.')


def mill_projection():
    """FY2028 mill-rate projection from site/data/mill_rate_projection.json: low, current and high cases.
    Each case: (grand list, budget, levy, mill rate, change in real-property taxes)."""
    f = ROOT / "site" / "data" / "mill_rate_projection.json"
    if not f.exists():
        return None
    p = json.loads(f.read_text(encoding="utf-8"))
    pr, gl, bd, rv = p["prior"], p["grand_list"], p["budget"], p["revenue"]
    pg = pr["grand_list"]
    prior_re = pg["real_property_gross"] - pg["real_property_exemptions"]
    prior_re_tax = prior_re * pr["mill_rate"] / 1000

    def grand_list(cap):
        other = (pg["motor_vehicles"] + pg["personal_property"]) * (1 + gl["vehicles_and_personal_property_growth"])
        if gl.get("actual"):
            return gl["actual"], gl["actual"] - other
        re_ = (gl["market_value_real_property"]["value"] * (1 + gl["price_growth"]["value"])
               * (1 + gl["new_construction"]) * gl["legal_ratio"] * cap - gl["real_property_exemptions"])
        return re_ + other, re_

    fy0 = adopted_budgets().get(str(pr["fiscal_year"]), {})
    def budget(school, town, debt_up):
        if bd.get("total"):
            return bd["total"]
        return (fy0["board_of_education"] * (1 + school) + fy0["town_operations"] * (1 + town)
                + bd["debt_service"] + debt_up + bd["capital"])

    def levy_for(b):
        return (b - rv["non_tax"] - rv["fund_balance"] - rv["other_tax"]) / rv["collection_rate"]

    cases = {}
    for name, gk, bk in (("low", "low", "low"), ("mid", "mid", "mid"), ("high", "high", "high")):
        total, re_ = grand_list(gl["capture"][gk] if "capture" in gl else 1)
        b = budget(bd["school_growth"][bk], bd["town_growth"][bk], bd.get("debt_service_increase", {}).get(bk, 0))
        levy = levy_for(b)
        mill = 1000 * levy / total
        prior_other = pg["net_total"] - prior_re
        cases[name] = {"grand_list": total, "budget": b, "levy": levy, "mill": mill,
                       "re_tax_change": 100 * (re_ * mill / 1000 / prior_re_tax - 1),
                       "other_tax_change": 100 * ((total - re_) * mill / (prior_other * pr["mill_rate"]) - 1),
                       "all_tax_change": 100 * (total * mill / (pg["net_total"] * pr["mill_rate"]) - 1),
                       "gl_change": 100 * (total / pg["net_total"] - 1)}
    same_gl = 1000 * cases["mid"]["levy"] / (pg["net_total"] * 1.01)  # one more year of ordinary growth
    at_target = 1000 * levy_for(budget(bd["target_growth"], bd["town_growth"]["mid"],
                                       bd.get("debt_service_increase", {}).get("mid", 0))) / cases["mid"]["grand_list"]
    return {"p": p, "cases": cases, "same_gl": same_gl, "at_target": at_target, "fy0_total": fy0.get("total")}


def source_links(p):
    out = []
    for s_ in p.get("sources", []):
        href = site_path(s_["path"]) if s_.get("path") else s_.get("url", "")
        out.append(f'<li><a href="{esc(href, quote=True)}">{esc(s_["title"])}</a></li>')
    return "<ul class=\"small\">" + "".join(out) + "</ul>"


def mill_box(m):
    """Small box at the top right of the Budget page."""
    if not m:
        return ""
    p, c = m["p"], m["cases"]
    fy, prior = p["fiscal_year"], p["prior"]
    if p.get("adopted_mill_rate"):
        head, big, rng = f"FY{fy} mill rate", f'{p["adopted_mill_rate"]:.2f}', "set by the Board of Finance"
    else:
        head = f"FY{fy} mill rate, projected"
        big = f'about {c["mid"]["mill"]:.1f}'
        rng = f'range {c["low"]["mill"]:.1f} to {c["high"]["mill"]:.1f}'
    old = p.get("history") or []
    prev = (f'<p>Was {old[-1]["mill_rate"]:.1f} on {esc(pretty_date(old[-1]["date"]))}. '
            f'<a href="#mill-history">What changed</a></p>' if old else "")
    reval = (f'<p>FY{prior["fiscal_year"]}: {prior["mill_rate"]:.2f}. The rate falls because the 2026 revaluation '
             f'raises assessments; taxes still go up.</p><ul class="mb-t">'
             f'<li>Homes, land and buildings: <b>about {c["mid"]["re_tax_change"]:+.0f}%</b></li>'
             f'<li>Cars and business equipment: about {c["mid"]["other_tax_change"]:+.0f}%</li>'
             f'<li>All property tax: about {c["mid"]["all_tax_change"]:+.0f}% '
             f'({charts.money(c["mid"]["levy"])})</li></ul>{prev}' if p["grand_list"].get("revaluation") else
             f'<p>FY{prior["fiscal_year"]}: {prior["mill_rate"]:.2f}.</p>')
    return (f'<aside class="millbox" aria-label="{esc(head)}"><p class="mb-k">{esc(head)}</p>'
            f'<p class="mb-n">{esc(big)} <span>mills</span></p><p class="mb-r">{esc(rng)}</p>{reval}'
            f'<p class="mb-u">Updated {esc(pretty_date(p["updated"]))} · <a href="#mill-rate">How it\'s calculated</a></p>'
            '</aside>')


def home_mill():
    """The projected mill rate as the first card beside the home page's headline, linking to the Budget page."""
    m = mill_projection()
    if not m:
        return ""
    p, c = m["p"], m["cases"]
    fy, prior = p["fiscal_year"], p["prior"]
    if p.get("adopted_mill_rate"):
        head, big, sub = f"FY{fy} mill rate", f'{p["adopted_mill_rate"]:.2f}', "set by the Board of Finance"
    else:
        head, big = f"FY{fy} mill rate, projected", f'{c["mid"]["mill"]:.1f}'
        sub = f'range {c["low"]["mill"]:.1f}–{c["high"]["mill"]:.1f}, down from {prior["mill_rate"]:.2f}'
    why = (f'Revaluation lowers the rate, but homeowners\' taxes are projected to rise about '
           f'{c["mid"]["re_tax_change"]:.0f}%.' if p["grand_list"].get("revaluation") else "")
    return (f'<a class="stat millcard" href="/budget/#mill-rate"><span class="mc-k">{esc(head)}</span>'
            f'<b>{esc(big)} <small>mills</small></b><span>{esc(sub)}. {esc(why)}</span>'
            f'<span class="mc-go">See the budget and how it\'s calculated &rarr;</span></a>')


def mill_history(m):
    """Chart and log of every published projection; the last point is the current calculation (or the rate set)."""
    p, c = m["p"], m["cases"]
    if not p.get("history"):
        return ""
    now = {"date": p["updated"], "mill_rate": c["mid"]["mill"], "low": c["low"]["mill"], "high": c["high"]["mill"],
           "why": p.get("updated_why", "")}
    if p.get("adopted_mill_rate"):
        now.update(mill_rate=p["adopted_mill_rate"], low=p["adopted_mill_rate"], high=p["adopted_mill_rate"])
    log = p["history"] + [now]
    day = lambda r: f'{dt.date.fromisoformat(r["date"]):%b} {int(r["date"][8:])}'
    pts = [(day(r), r["mill_rate"], r["low"], r["high"]) for r in log]
    label = f'Projected FY{p["fiscal_year"]} mill rate at each update: ' + ", ".join(f"{x} {v:.1f}" for x, v, _, _ in pts)
    rows = "".join(f'<li><b>{r["mill_rate"]:.1f} mills</b> <span class="small">(range {r["low"]:.1f} to {r["high"]:.1f}) · '
                   f'{esc(pretty_date(r["date"]))}</span><br>{esc(r["why"])}.</li>' for r in reversed(log))
    return ('<h3 id="mill-history">How the projection has changed</h3>'
            '<p class="small">One point for each update; the bar behind it is the range from the lower to the higher '
            'case. The scale does not start at zero.</p>'
            f'<div class="chartbox">{charts.responsive(charts.track(pts, label), charts.track(pts, label, w=380, h=260))}</div>'
            f'<ul class="mill-log">{rows}</ul>')


def mill_section(m):
    if not m:
        return ""
    p, c = m["p"], m["cases"]
    fy, pr, gl, bd, rv = p["fiscal_year"], p["prior"], p["grand_list"], p["budget"], p["revenue"]
    mid = c["mid"]
    gm, gp, gc = gl["market_value_real_property"], gl["price_growth"], gl["capture"]
    gl_txt = (f'the October 1, 2026 grand list, signed by the Assessor: {charts.money(gl["actual"])}' if gl.get("actual") else
              f'the October 1, 2026 grand list is a <b>revaluation</b>, the first since 2021. The state estimates East '
              f'Lyme\'s real property was worth about {charts.money(gm["value"])} around April 2024, yet it is '
              f'assessed at {charts.money(pr["grand_list"]["real_property_gross"])}, well under the '
              f'{100 * gl["legal_ratio"]:.0f}% of market value the law requires. Home prices in the Norwich–New London '
              f'area rose about {100 * gp["value"]:.0f}% from then to October 2026 (federal house price index). '
              f'Revaluations here have not caught all of a rise: the 2016 one picked up about 95% of the market '
              f'change, the 2021 one, in a fast-rising market, about 77 to 87%. Taking {100 * gc["mid"]:.0f}% '
              f'(we tried {100 * gc["high"]:.0f}% to {100 * gc["low"]:.0f}%), the grand list grows about '
              f'<b>{mid["gl_change"]:.0f}%</b>, to about {charts.money(mid["grand_list"])} '
              f'({c["high"]["gl_change"]:.0f}% to {c["low"]["gl_change"]:.0f}%). Vehicles and business '
              f'property are not revalued.')
    sg, tg, ly = bd["school_growth"], bd["town_growth"], bd["last_year_school"]
    bd_txt = (f'the {esc(bd["status"])} FY{fy} budget: {charts.money(bd["total"])}' if bd.get("total") else
              f'we use the latest figure from each side. The schools\' preliminary request is <b>{100 * sg["mid"]:.2f}%</b> '
              f'above FY{pr["fiscal_year"]} (we tried {100 * sg["low"]:.0f}% to {100 * sg["high"]:.2f}%). The Town has not '
              f'published a request yet, so its side uses the Board of Finance\'s target of '
              f'<b>{100 * tg["mid"]:.2f}%</b> (we tried {100 * tg["low"]:.0f}% to {100 * tg["high"]:.1f}%). With debt '
              f'payments up about {charts.money(bd.get("debt_service_increase", {}).get("mid", 0))} for new borrowing '
              f'and cash capital held at FY{pr["fiscal_year"]}\'s amount, that is a budget of about '
              f'<b>{charts.money(mid["budget"])}</b> ({100 * (mid["budget"] / m["fy0_total"] - 1):+.1f}%).</p>'
              f'<p><b>The school figure is a request, not an adopted budget, and may be cut.</b> At the same stage last '
              f'year the schools asked for {100 * ly["requested"]:.2f}% and {100 * ly["adopted"]:.2f}% was adopted. If the '
              f'schools also came in at the {100 * bd["target_growth"]:.2f}% target, the rate would be about '
              f'<b>{m["at_target"]:.1f}</b>.' + notes_caveat(m))
    rows = "".join(f'<tr><th>{lbl}</th><td class="nw">{charts.money(x["grand_list"])} ({x["gl_change"]:+.0f}%)</td>'
                   f'<td class="nw">{charts.money(x["budget"])}</td><td class="nw">{charts.money(x["levy"])}</td>'
                   f'<td class="nw"><b>{x["mill"]:.2f}</b></td><td class="nw">{x["re_tax_change"]:+.0f}%</td></tr>'
                   for lbl, x in (("Lower", c["low"]), ("Current figures", mid), ("Higher", c["high"])))
    return (f'<h2 id="mill-rate">The FY{fy} mill rate: a projection</h2>'
            f'<p>The mill rate is the tax per $1,000 of assessed value. It is set each spring from two things: how much '
            f'the budget needs from property taxes, and the grand list it is spread over. For FY{fy}, {gl_txt}</p>'
            f'<p>For the budget, {bd_txt}</p>'
            f'<p>Taking out {charts.money(rv["non_tax"])} of state aid, fees and interest, '
            f'{charts.money(rv["fund_balance"])} from the Town\'s savings (fund balance), and {charts.money(rv["other_tax"])} of back taxes '
            f'and interest, and allowing for {100 - 100 * rv["collection_rate"]:.0f}% of taxes not collected, the '
            f'Town would need to bill about <b>{charts.money(mid["levy"])}</b> in property tax, '
            f'{100 * (mid["levy"] / pr["levy"] - 1):.1f}% more than FY{pr["fiscal_year"]}. That gives a mill rate of '
            f'about <b>{mid["mill"]:.1f}</b>, down from {pr["mill_rate"]:.2f}. Without the revaluation it would '
            f'have been about {m["same_gl"]:.1f}.</p>'
            f'<p><b>A lower rate does not mean a lower bill.</b> Because homes are revalued and cars are not, '
            f'homeowners carry more of the total: real-property taxes as a whole would change by about '
            f'<b>{mid["re_tax_change"]:+.0f}%</b>. A home whose assessment rises more than the town average pays more '
            f'than that; one that rises less pays less.</p>'
            '<div class="tbl"><table><tr><th>Case</th><th>Grand list</th><th>Budget</th><th>Taxes to bill</th>'
            f'<th>Mill rate</th><th>Real-property taxes</th></tr>{rows}</table></div>' + mill_history(m) +
            f'<p class="small">Calculated by East Lyme Watch, not by the Town. The method reproduces the FY{pr["fiscal_year"]} '
            f'rate exactly ({pr["mill_rate"]:.2f}) from that year\'s budget and grand list. "Lower" pairs a revaluation that '
            'catches more of the price rise with a lean budget; "Higher" the reverse. Not included: a phase-in of '
            'the revaluation, which the Town may vote; changes in state aid. This projection is '
            f'updated as figures come in: the grand list by January 31, 2027, then the proposed and adopted budgets. '
            f'{esc(rv.get("note", ""))}</p>'
            '<p class="small">Sources:</p>' + source_links(p))


def finance_section():
    fin = town_finance()
    if not fin.get("series"):
        return ""
    bud = fin.get("budgets", {})
    cpi = fin.get("series", {}).get("cpi_new_england")
    latest = max(bud) if bud else None
    lead = ""
    if latest:
        r = bud[latest]
        lead = ('<h2 id="adopted">The budget, year by year</h2>'
                f'<p>The fiscal year {latest} budget is <b>{charts.money(r["total"])}</b>: the Board of Education '
                f'{charts.money(r["board_of_education"])} ({100 * r["board_of_education"] / r["total"]:.0f}%), Town '
                f'operations {charts.money(r["town_operations"])}, and debt payments and capital '
                f'{charts.money(r["debt_and_capital"])}.</p>'
                f'<div class="chartbox">{charts.responsive(budget_chart(bud), budget_chart(bud, w=380, h=320))}</div>'
                '<h2 id="items">How fast each part is growing</h2>'
                '<p class="small">Each line starts at 100 in the first year; a line at 140 means that part is 40% '
                'bigger than it was then. The dashed line is prices (inflation): a part above it grew faster than '
                'prices, a part below it slower.</p>'
                f'<div class="chartbox">{charts.responsive(item_growth_chart(bud, cpi), item_growth_chart(bud, cpi, w=380, h=300))}</div>'
                + item_growth_table(bud, cpi, fin.get("sources", {}).get("cpi_new_england")))
    return (lead + '<h2 id="growth">Is the budget growing faster than property values?</h2>'
            '<p class="small">The grand list is the total value of taxable property in town; the budget is mostly '
            'paid for by taxing it. When the budget grows faster than the grand list, the tax rate goes up.</p>'
            f'<div class="chartbox">{charts.responsive(growth_chart(fin), growth_chart(fin, w=380, h=300))}</div>'
            f'{growth_summary(fin)}{finance_table(fin)}')


FOIA_FINANCE = "/foia/2026-12-29_finance_fy2025-26-financial-records/"


def debt_section():
    """Town debt: debt payments by year, what the records say is owed, borrowing against repayment, and a
    calculated scenario for turning the bond anticipation notes into bonds. Facts come from site/data/town_debt.json
    (each with its source); the scenario is calculated here and labeled as an estimate."""
    f = ROOT / "site" / "data" / "town_debt.json"
    if not f.exists():
        return ""
    d = json.loads(f.read_text(encoding="utf-8"))
    bud = adopted_budgets()
    ys = sorted(bud)
    first, last = ys[0], ys[-1]
    src = lambda path, text: f'<a href="{esc(site_path(path) or "", quote=True)}">{text}</a>'
    m = lambda v: "$" + format(round(v), ",")

    # 1. Debt payments by year
    items = [(f"FY{y[2:]}", bud[y]["debt_service"]) for y in ys]
    shares = [100 * bud[y]["debt_service"] / bud[y]["total"] for y in ys]
    chart_label = "Debt payments in the adopted budget by fiscal year: " + ", ".join(
        f"{lab} {charts.money(v)}" for lab, v in items)
    pay = (f'<p>Debt payments (principal and interest on the Town\'s bonds and notes) are <b>{charts.money(bud[last]["debt_service"])}</b> '
           f'in the fiscal year {last} budget, up {pct(bud[first]["debt_service"], bud[last]["debt_service"]):.0f}% from '
           f'{charts.money(bud[first]["debt_service"])} in {first}. They have stayed between {min(shares):.1f}% and '
           f'{max(shares):.1f}% of the whole budget each year. Cash capital (projects paid for outright) was '
           f'{charts.money(bud[last]["capital"])} in {last}.</p>'
           f'<div class="chartbox">{charts.responsive(charts.bars(items, chart_label, fmt=charts.money), charts.bars(items, chart_label, fmt=charts.money, w=380, h=260))}</div>')

    # 2. Bonds and notes, and what is owed
    n = d["notes_outstanding"]
    c = n["fy2027_cost"]
    carry = c["interest"] + c["fees"] + c["paydown"]
    explain = ('<h3 id="debt-kinds">Bonds and notes</h3>'
               '<p>The Town borrows in two ways. <b>Bonds</b> are long-term loans, usually repaid over about 20 years, '
               'principal and interest each year, like a mortgage. <b>Bond anticipation notes</b> are short-term loans, '
               'usually for one year, taken out while projects are under way and their final cost is not known; the '
               'Town pays interest on them but little principal, and when they come due it either pays them off with '
               'a bond sale or rolls them into new notes. Connecticut limits how long notes can be rolled over and '
               'requires some principal to be paid after the first two years.</p>')
    rows = "".join(f'<tr><td style="white-space:normal">{esc(o["label"])}<br><span class="small">{esc(o["note"])}</span></td>'
                   f'<td class="nw"><b>{charts.money(o["amount"])}</b></td><td class="nw">{src(o["path"], esc(o["as_of"]))}</td></tr>'
                   for o in d["outstanding"])
    rows += (f'<tr><td style="white-space:normal">Bond anticipation notes<br><span class="small">{esc(n["detail"])}</span></td>'
             f'<td class="nw"><b>{charts.money(n["amount"])}</b></td><td class="nw">{src(n["path"], "sold " + esc(n["sold"]))}</td></tr>')
    owed = (explain + '<h3 id="debt-owed">How much is owed</h3>'
            '<p>The records give different totals for the Town\'s long-term debt, and none of them explains the '
            'others. The likeliest reasons are that the Town\'s debt service schedule covers only the general fund\'s '
            'bonds, not all water and sewer debt, and that some totals include future interest. On top of the bonds '
            f'are about <b>{charts.money(n["amount"])}</b> of bond anticipation notes (up from about '
            f'{charts.money(n["earlier"]["amount"])} in {src(n["earlier"]["path"], "January 2025")}).</p>'
            '<div class="tbl"><table><tr><th>What the records say</th><th>Amount</th><th>Source</th></tr>'
            f'{rows}</table></div>'
            f'<p class="small">The notes sold in August 2025 were for one year, so they came due around August 2026. '
            f'The archive does not yet show whether they were rolled over or turned into bonds. The fiscal year 2027 '
            f'budget sets aside {m(c["interest"])} for note interest, {m(c["fees"])} for fees and {m(c["paydown"])} '
            f'of required note paydown, about {charts.money(carry)} in all.</p>')

    # 3. Borrowing against repayment
    frows = "".join(f'<tr><td style="white-space:normal">{src(r["path"], esc(r["what"]))}</td><td class="nw">{charts.money(r["amount"])}</td></tr>'
                    for r in d["flow"])
    arows = "".join(f'<li>{esc(a["what"])}: {m(a["amount"])}</li>' for a in d["authorized_2026"])
    atot = sum(a["amount"] for a in d["authorized_2026"])
    flow = ('<h3 id="debt-flow">Borrowing more than it repays</h3>'
            '<p>The Board of Finance has been told that the Town repays about $4.9 million of principal a year but '
            'borrows about $6 million, so its debt grows by about $1 million a year. In March 2026 the budget '
            'discussion called it a "debt spiral". The stated goal is an "inflection point" where the Town repays '
            'more each year than it borrows, by spending more cash on capital projects and limiting new borrowing '
            'to about what is repaid.</p>'
            f'<div class="tbl"><table><tr><th>Figure from the records</th><th>Amount</th></tr>{frows}</table></div>'
            f'<p>The four bond authorizations voted on July 1, 2026 total <b>{m(atot)}</b>:</p><ul>{arows}</ul>'
            f'<p class="small">{esc(d["authorized_2026_note"])}</p>')

    # 4. Scenario: turning the notes into bonds
    pr = json.loads((ROOT / "site" / "data" / "mill_rate_projection.json").read_text(encoding="utf-8"))["prior"]
    P, cv = d["conversion"]["principal"], d["conversion"]
    srows = ""
    incs = []
    for k in cv["cases"]:
        r, yrs = k["rate"], k["years"]
        yearly = P * r / (1 - (1 + r) ** -yrs) if k["shape"] == "level" else P / yrs + P * r
        inc = yearly - carry
        incs.append(inc)
        srows += (f'<tr><th>{esc(k["label"])}</th><td class="nw">{charts.money(yearly)}</td>'
                  f'<td class="nw">{"+" if inc >= 0 else ""}{charts.money(inc)}</td>'
                  f'<td class="nw">{100 * inc / pr["levy"]:.1f}%</td>'
                  f'<td class="nw">{1000 * inc / pr["grand_list"]["net_total"]:.2f}</td></tr>')
    scen = ('<h3 id="debt-notes-bonded">If the notes are turned into bonds: an estimate</h3>'
            f'<p>Bonding about {charts.money(P)} of notes means repaying principal every year instead of mostly '
            f'interest. Compared with the about {charts.money(carry)} the notes cost in the fiscal year {pr["fiscal_year"]} '
            f'budget, yearly debt payments would rise by about <b>{charts.money(min(incs))} to {charts.money(max(incs))}</b>, '
            f'depending on the interest rate and how repayment is spread out.</p>'
            '<div class="tbl"><table><tr><th>How the bonds are structured</th><th>Yearly payment</th>'
            f'<th>Change</th><th>Share of FY{pr["fiscal_year"] % 100} tax</th>'
            f'<th>Mills</th></tr>{srows}</table></div>'
            f'<p class="small">Calculated by East Lyme Watch, not by the Town. "Level payments" means the same total '
            f'each year; "equal principal" pays the same principal each year, so the first year is the highest. '
            f'"Change" is against what the notes cost today. Share of tax is against the fiscal year {pr["fiscal_year"]} '
            f'property tax levy of {charts.money(pr["levy"])}; mills are at the fiscal year {pr["fiscal_year"]} grand list. '
            f'The October 2026 revaluation will change what a mill is worth from fiscal year 2028, so the share of '
            f'property tax is the steadier measure. {esc(cv["note"])} Bonds that are repaid at the same time also '
            f'retire, which offsets part of the increase; the archive does not have the full repayment schedules to '
            f'show by how much.</p>')

    # 5. Ratios, as ranges
    fin = town_finance()
    eq = fin.get("series", {}).get("equalized_grand_list", {})
    ratio = ""
    if eq:
        ey = max(eq)
        lo = min(o["amount"] for o in d["outstanding"]) + n["amount"]
        hi = max(o["amount"] for o in d["outstanding"]) + n["amount"]
        res = d["residents"]
        ratio = ('<h3 id="debt-ratios">Debt measured against the town</h3>'
                 f'<p>Bonds plus notes come to about {charts.money(lo)} to {charts.money(hi)}, depending on which '
                 f'bond figure is right. That is about <b>{100 * lo / eq[ey]:.1f}% to {100 * hi / eq[ey]:.1f}%</b> of '
                 f'the state\'s estimate of the full market value of taxable property in town (the equalized grand '
                 f'list for fiscal year {ey}, {charts.money(eq[ey])}), and about <b>{m(round(lo / res, -2))} to {m(round(hi / res, -2))} '
                 f'per resident</b> (about {res:,} residents, the figure the {src(d["residents_path"], "Finance Director used in June 2026")}). '
                 'Connecticut\'s legal limit on town debt is a multiple of the Town\'s yearly tax collections, far '
                 'above these amounts; the limit that matters in practice is what the budget can carry. If the '
                 'larger bond figures already include the notes, the top of each range is too high.</p>')

    srcs = "".join(f'<li>{src(s_["path"], esc(s_["title"]))}</li>' for s_ in d["sources_extra"])
    wait = ('<h3 id="debt-next">What would settle the numbers</h3>'
            '<p>The Town\'s <b>official statement</b> for a bond or note sale lists every bond and note it owes, its '
            'water and sewer debt, borrowing that is authorized but not yet issued, and its legal debt limit. The one '
            'for the August 2025 notes was an attachment to the Board of Finance minutes but is not in the archive. '
            f'A <a href="{FOIA_FINANCE}">records request for the Town\'s fiscal year 2025-26 financial records</a> is '
            'pending; this section will be updated with the official figures when they arrive.</p>'
            f'<p class="small">Figures read from the records listed in each table, last checked '
            f'{esc(pretty_date(d["updated"]))}. Debt payments by year: the adopted budgets in the section above. '
            f'Other sources:</p><ul class="small">{srcs}</ul>')
    return '<h2 id="debt">Town debt</h2>' + pay + owed + flow + scen + ratio + wait



def neighbor_data():
    """Mill rates and tax base for East Lyme and nearby towns from the State's open data
    (site/data/neighbor_towns.json points at the downloaded raw files), with any corrections applied."""
    f = ROOT / "site" / "data" / "neighbor_towns.json"
    if not f.exists():
        return None
    cfg = json.loads(f.read_text(encoding="utf-8"))
    raw = {}
    for r in ([cfg["raw"]] if isinstance(cfg["raw"], str) else cfg["raw"]):
        raw.update(json.loads((ROOT / r).read_text(encoding="utf-8")))
    for c in cfg.get("corrections", []):
        raw[c["town"]].setdefault(c["fiscal_year"], {})[c["field"]] = c["value"]
    return cfg, raw


def neighbors_section():
    """Why Old Lyme's and Waterford's mill rates are lower than East Lyme's: the rate each town sets, the rate
    on market value (equalized), tax and spending per resident, the mix of property, and State aid."""
    nd = neighbor_data()
    if not nd:
        return ""
    cfg, d = nd
    T = ["EAST LYME", "OLD LYME", "WATERFORD"]
    nm = {t: cfg["towns"][t]["name"] for t in T}
    m = lambda v: "$" + format(round(v), ",")
    pop = {t: d[t]["CY2024"]["population"] for t in T}
    note = cfg["notes"]
    link = lambda key, txt: f'<a href="{esc(note[key]["url"], quote=True)}">{txt}</a>'

    # 1. Today's rates
    rows = "".join(
        f'<tr><td>{nm[t]}</td><td class="nw"><b>{d[t]["2027"]["mill_rate"]:.2f}</b></td>'
        f'<td class="nw">{m(d[t]["2027"]["levy_total"])}</td><td class="nw">{m(d[t]["2027"]["levy_total"] / pop[t])}</td>'
        f'<td>{esc(cfg["towns"][t]["last_reval"])}</td></tr>' for t in T)
    ol_jump = pct(d["OLD LYME"]["2025"]["levy_total"], d["OLD LYME"]["2026"]["levy_total"])
    today = ('<p>For 2026-27, East Lyme\'s mill rate is the highest of the three. But a mill rate is only the total '
             'tax a town needs divided by the assessed value of its property, and two things that have nothing to do '
             'with spending move it: <b>how much taxable property a town has per resident</b>, and <b>how long ago '
             'it last revalued</b>. East Lyme actually collects less property tax per resident than either neighbor.</p>'
             '<div class="tbl"><table><tr><th>2026-27</th><th>Mill rate</th><th>Property tax billed</th>'
             f'<th>Per resident</th><th>Last revaluation</th></tr>{rows}</table></div>')

    # 2. Revaluation resets the rate
    def mill_series(t):
        s = {}
        for y in range(2014, 2028):
            x = d[t].get(str(y), {})
            v = x.get("mill_rate") or x.get("mfi_mill_rate_real_estate_personal")
            if v:
                s[f"FY{str(y)[2:]}"] = v
        return s
    ser = [(nm[t], mill_series(t)) for t in T]
    lab = "Mill rate by fiscal year: " + "; ".join(
        f'{n} ' + ", ".join(f"{k} {v:.2f}" for k, v in sorted(s.items())) for n, s in ser)
    chart1 = charts.responsive(charts.line(ser, lab, fmt=lambda v: f"{v:.0f}"),
                               charts.line(ser, lab, fmt=lambda v: f"{v:.0f}", w=380, h=280))
    proj = mill_projection()
    proj_txt = (f' East Lyme\'s own revaluation, for the October 1, 2026 grand list, takes effect in July 2027; '
                f'<a href="#mill-rate">our projection</a> puts its rate at about <b>{proj["cases"]["mid"]["mill"]:.1f}</b>.'
                if proj else "")
    reval = ('<h3 id="neighbors-reval">Revaluation resets the rate</h3>'
             '<p>Every five years each town revalues its homes and land at current market prices. When values rise, '
             'the rate falls, even though the town collects as much as before or more. '
             f'Old Lyme\'s rate dropped from {d["OLD LYME"]["2025"]["mill_rate"]:.2f} to '
             f'{d["OLD LYME"]["2026"]["mill_rate"]:.2f} in 2025-26 after its October 2024 revaluation, while the tax it '
             f'billed went <i>up</i> {ol_jump:.1f}%. {link("old_lyme_reval", "Its finance board said")} that with no '
             f'change in spending the rate would have been about 15.5. {link("waterford_rate_drop", "Waterford\'s rate fell")} '
             f'from {d["WATERFORD"]["2023"]["mill_rate"]:.2f} to {d["WATERFORD"]["2024"]["mill_rate"]:.2f} in 2023-24, '
             f'and East Lyme\'s from {d["EAST LYME"]["2022"]["mill_rate"]:.2f} to {d["EAST LYME"]["2023"]["mill_rate"]:.2f} '
             f'in 2022-23, each after a revaluation.{proj_txt} Waterford has also revalued for October 2026.</p>'
             f'<div class="chartbox">{chart1}</div>'
             '<p class="small">So comparing mill rates in a year when one town has just revalued and another has '
             'not mostly compares how old their assessments are.</p>')

    # 3. Equalized: tax per $1,000 of market value
    def eq_series(t):
        s = {}
        for y in range(2014, 2024):
            x = d[t][str(y)]
            s[f"FY{str(y)[2:]}"] = 1000 * x["mfi_current_year_adjusted_tax"] / x["mfi_equalized_net_grand_list"]
        for y in (2024, 2025):
            s[f"FY{str(y)[2:]}"] = 1000 * d[t][str(y)]["levy_total"] / d[t][f"FY{y}"]["engl"]
        return s
    eser = [(nm[t], eq_series(t)) for t in T]
    eq = {t: dict(eser[i][1]) for i, t in enumerate(T)}
    elab = "Property tax per $1,000 of market value (equalized mill rate) by fiscal year: " + "; ".join(
        f'{n} ' + ", ".join(f"{k} {v:.1f}" for k, v in sorted(s.items())) for n, s in eser)
    chart2 = charts.responsive(charts.line(eser, elab, fmt=lambda v: f"{v:.0f}"),
                               charts.line(eser, elab, fmt=lambda v: f"{v:.0f}", w=380, h=280))
    e25 = {t: eq[t]["FY25"] for t in T}
    fair = ('<h3 id="neighbors-equalized">The fair comparison: tax per $1,000 of market value</h3>'
            '<p>The State estimates what all the taxable property in each town is actually worth, from sales, every '
            'year. Dividing the tax each town bills by that market value gives an <b>equalized mill rate</b>: the tax '
            'per $1,000 of real value, whatever year a town last revalued. On that basis, in 2024-25 (the latest year '
            f'the State has estimated), East Lyme\'s rate was <b>{e25["EAST LYME"]:.1f}</b>, Old Lyme\'s '
            f'<b>{e25["OLD LYME"]:.1f}</b> and Waterford\'s <b>{e25["WATERFORD"]:.1f}</b>. In dollars, that is about '
            f'{m(100 * e25["EAST LYME"])}, {m(100 * e25["OLD LYME"])} and {m(100 * e25["WATERFORD"])} a year for each '
            '$100,000 of market value. Over the past twelve years East Lyme and Waterford have stayed close, sometimes '
            'one higher and sometimes the other, while Old Lyme has been lower every year.</p>'
            f'<div class="chartbox">{chart2}</div>'
            '<p class="small">2013-14 to 2022-23: the State\'s Municipal Fiscal Indicators (adjusted tax levy divided by '
            'the equalized net grand list). 2023-24 and 2024-25: calculated here from the State\'s tax levy and '
            'equalized grand list figures. These are town-wide averages; an individual bill also depends on how '
            'close a property\'s assessment is to its market value.</p>')

    # 4. Per resident
    g_ol = d["OLD LYME"]["GL2024"]
    mx_ol = g_ol["gl_residential"] / g_ol["gl_total"]
    def per(t, k, y="2025"):
        return d[t][y][k] / pop[t]
    rows = [("Market value of taxable property", lambda t: d[t]["FY2025"]["engl"] / pop[t]),
            ("Property tax billed", lambda t: per(t, "levy_total")),
            ("Budgeted spending", lambda t: per(t, "budget_total_expenditures")),
            ("State aid in the budget", lambda t: per(t, "budget_revenues_from_state_of_ct"))]
    trs = "".join(f'<tr><td>{lab_}</td>' + "".join(f'<td class="nw">{m(fn(t))}</td>' for t in T) + '</tr>'
                  for lab_, fn in rows)
    debt = {t: d[t]["2023"]["mfi_bonded_long_term_debt"] / d[t]["2023"]["mfi_population_state_dept_of_public_health"] for t in T}
    trs += '<tr><td>Long-term debt (June 2023)</td>' + "".join(f'<td class="nw">{m(debt[t])}</td>' for t in T) + '</tr>'
    pp = {t: d[t]["FY2023"]["education_per_pupil"] for t in T}
    trs += '<tr><td>School spending per pupil (2022-23)</td>' + "".join(f'<td class="nw">{m(pp[t])}</td>' for t in T) + '</tr>'
    perres = ('<h3 id="neighbors-per-resident">Per resident, East Lyme taxes and spends the least</h3>'
              '<div class="tbl"><table><tr><th>2024-25, per resident</th>' + "".join(f'<th>{nm[t]}</th>' for t in T)
              + f'</tr>{trs}</table></div>'
              '<p><b>Old Lyme</b> has about '
              f'{d["OLD LYME"]["FY2025"]["engl"] / pop["OLD LYME"] / (d["EAST LYME"]["FY2025"]["engl"] / pop["EAST LYME"]):.1f} '
              f'times as much taxable property per resident as East Lyme, nearly all of it homes ({100 * mx_ol:.0f}% of its grand list). Its '
              'residents pay more tax per person and the town spends more per person, but the cost is spread over far '
              'more property value, so the rate is lower. It also carries much less debt per resident. '
              f'{esc(note["old_lyme_schools"]["text"])}</p>')

    # 5. Business property
    def mix(t):
        g = d[t]["GL2024"]
        tot = g["gl_total"]
        return {"Homes": g["gl_residential"] / tot, "Business": (g["gl_commercial"] + g["gl_industrial"] + g["gl_personal_property"]) / tot,
                "Personal property": g["gl_personal_property"] / tot}
    mx = {t: mix(t) for t in T}
    parts_ = [(nm[t], [100 * mx[t]["Homes"], 100 * mx[t]["Business"], 100 * (1 - mx[t]["Homes"] - mx[t]["Business"])]) for t in T]
    names_ = ["Homes", "Business property", "Apartments, vehicles and other"]
    slab = "Make-up of each town's October 2024 grand list, percent: " + "; ".join(
        f'{n}: ' + ", ".join(f'{k} {v:.0f}%' for k, v in zip(names_, vals)) for n, vals in parts_)
    pfmt = lambda v: f"{v:.0f}%"
    hb = charts.responsive(charts.stacked(parts_, names_, slab, fmt=pfmt),
                           charts.stacked(parts_, names_, slab, fmt=pfmt, w=380, h=300))
    wpp = d["WATERFORD"]["2027"]["levy_personal_property"]
    biz = ('<h3 id="neighbors-business">Waterford\'s businesses carry much of its tax</h3>'
           f'<p>Homes make up {100 * mx["EAST LYME"]["Homes"]:.0f}% of East Lyme\'s grand list and '
           f'{100 * mx["OLD LYME"]["Homes"]:.0f}% of Old Lyme\'s, but only {100 * mx["WATERFORD"]["Homes"]:.0f}% of Waterford\'s. '
           f'Business property (stores, offices, industry and business equipment) is {100 * mx["WATERFORD"]["Business"]:.0f}% '
           f'of Waterford\'s, against {100 * mx["EAST LYME"]["Business"]:.0f}% of East Lyme\'s. Business equipment and '
           f'other personal property alone is {100 * mx["WATERFORD"]["Personal property"]:.0f}% of Waterford\'s grand list, '
           f'and its tax on it is {m(wpp)} in 2026-27, {100 * wpp / d["WATERFORD"]["2027"]["levy_total"]:.0f}% of all the '
           f'property tax it bills. {link("dominion", "Dominion Energy")}, which owns the Millstone nuclear plant, '
           'has long been its largest taxpayer. Waterford spends more per resident than East Lyme, and its rate on '
           'market value is a little higher, but it can keep its mill rate lower because so much of the bill falls '
           'on business property.</p>'
           f'<div class="chartbox">{hb}</div>')

    # 6. State aid
    st = d["EAST LYME"]["2025"]["budget_revenues_from_state_of_ct"]
    aid_mills = 1000 * st / d["EAST LYME"]["FY2025"]["net_grand_list"]
    aid = ('<h3 id="neighbors-aid">State aid helps East Lyme more</h3>'
           f'<p>East Lyme\'s 2024-25 budget counted on {m(st)} from the State, against '
           f'{m(d["OLD LYME"]["2025"]["budget_revenues_from_state_of_ct"])} for Old Lyme and '
           f'{m(d["WATERFORD"]["2025"]["budget_revenues_from_state_of_ct"])} for Waterford, much of it school aid, which the '
           'State gives more of to towns with less property wealth per resident. Without it, East Lyme\'s rate that '
           f'year would have been about {aid_mills:.1f} mills higher (calculated).</p>')

    region = region_section(cfg, d)
    bottom = ('<p><b>In short:</b> East Lyme\'s higher mill rate comes mainly from having less taxable property '
              'per resident than Old Lyme, and far less business property than Waterford, plus the timing of '
              'revaluations; on these figures, not from spending more. That also means the levers are different here: the rate falls '
              'when the budget grows more slowly than the grand list, and more taxable property, residential or '
              'business, spreads the cost further.</p>')
    srcs = "".join(f'<li><a href="{esc(s_["url"], quote=True)}">{esc(s_["title"])}</a></li>' for s_ in cfg["sources"])
    fix = "".join(f'<li>{esc(c["why"])} <a href="{esc(c["url"], quote=True)}">Source</a>.</li>' for c in cfg.get("corrections", []))
    foot = ('<p class="small">Calculated by East Lyme Watch from State of Connecticut data; budget figures are '
            'adopted budgets, not final spending. Population: State Department of Public Health estimates for 2024. '
            f'Updated {esc(pretty_date(cfg["updated"]))}.</p>'
            + (f'<p class="small">Correction to State data used here:</p><ul class="small">{fix}</ul>' if fix else "")
            + f'<p class="small">Sources:</p><ul class="small">{srcs}</ul>')
    return ('<h2 id="neighbors">Why are Old Lyme\'s and Waterford\'s mill rates lower?</h2>'
            + today + reval + fair + perres + biz + aid + bottom + region + foot)


def region_section(cfg, d):
    """The same measures for other nearby towns people compare East Lyme with: one table and a bar chart of the
    rate on market value, with a few plain-English points drawn from the figures."""
    R = [t for t in cfg.get("region", []) if t in d]
    if len(R) <= 3:
        return ""
    tw = cfg["towns"]
    nm = {t: tw[t]["name"] for t in R}
    m = lambda v: "$" + format(round(v), ",")
    pop = {t: d[t]["CY2024"]["population"] for t in R}
    note = cfg["notes"]
    link = lambda key, txt: f'<a href="{esc(note[key]["url"], quote=True)}">{txt}</a>'
    eq = {t: 1000 * d[t]["2025"]["levy_total"] / d[t]["FY2025"]["engl"] for t in R}
    mv = {t: d[t]["FY2025"]["engl"] / pop[t] for t in R}
    tax = {t: d[t]["2025"]["levy_total"] / pop[t] for t in R}
    aid = {t: d[t]["2025"]["budget_revenues_from_state_of_ct"] / pop[t] for t in R}
    spend = {t: d[t]["2025"]["budget_total_expenditures"] / pop[t] for t in R}
    order = sorted(R, key=lambda t: -eq[t])

    def rv(t):
        x = tw[t]
        txt = esc(x["last_reval"].replace("October 1, ", "Oct. "))
        return f'<a href="{esc(x["reval_url"], quote=True)}">{txt}</a>' if x.get("reval_url") else txt
    rows = "".join(
        f'<tr><td>{"<b>" + nm[t] + "</b>" if t == "EAST LYME" else nm[t]}</td>'
        f'<td class="nw">{d[t]["2027"]["mill_rate"]:.2f}</td><td class="nw">{rv(t)}</td>'
        f'<td class="nw"><b>{eq[t]:.1f}</b></td><td class="nw">{m(mv[t])}</td><td class="nw">{m(tax[t])}</td>'
        f'<td class="nw">{m(spend[t])}</td><td class="nw">{m(aid[t])}</td></tr>' for t in order)
    table = ('<div class="tbl"><table><tr><th>Town</th><th>Mill rate 2026-27</th><th>Revalued</th>'
             '<th>Tax per $1,000 of value</th><th>Value per resident</th>'
             '<th>Tax per resident</th><th>Spending per resident</th>'
             f'<th>State aid per resident</th></tr>{rows}</table></div>'
             '<p class="small">Sorted by tax per $1,000 of market value. All columns but the mill rate are for 2024-25: '
             'value is the State\'s estimate of market value; spending and State aid are from adopted budgets.</p>')
    hmax = max(eq.values())
    top = -(-hmax // 5) * 5
    bl = "Property tax per $1,000 of market value, 2024-25: " + "; ".join(f"{nm[t]} {eq[t]:.1f}" for t in order)
    bar_rows = [(nm[t], eq[t], "ch-s0" if t == "EAST LYME" else "ch-s3") for t in order]
    f1 = lambda v: f"{v:.1f}"
    chart = charts.responsive(charts.hbars(bar_rows, bl, maxv=top, fmt=f1),
                              charts.hbars(bar_rows, bl, maxv=top, w=380, fmt=f1))
    rank = order.index("EAST LYME") + 1
    words = {1: "highest", 2: "second-highest", 3: "third-highest", 4: "fourth-highest", 5: "fifth-highest",
             6: "sixth-highest", 7: "seventh-highest"}
    words_n = {4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight"}
    dfile = ROOT / cfg["districts"] if cfg.get("districts") else None
    dist = json.loads(dfile.read_text(encoding="utf-8")) if dfile and dfile.exists() else {"districts": [], "notes": {}}
    dtot = {t: sum(x["levy"] for x in dist["districts"] if x["town"] == t) for t in R}
    town27 = {t: d[t]["2027"]["levy_total"] / pop[t] for t in R}
    tax27 = {t: (d[t]["2027"]["levy_total"] + dtot[t]) / pop[t] for t in R}
    order27 = sorted(R, key=lambda t: -tax27[t])
    tl = "Town and district property tax billed per resident, 2026-27: " + "; ".join(f"{nm[t]} {m(tax27[t])}" for t in order27)
    t_rows = [(nm[t], tax27[t], "ch-s0" if t == "EAST LYME" else "ch-s3") for t in order27]
    t_top = -(-max(tax27.values()) // 1000) * 1000
    chart_tax = charts.responsive(charts.hbars(t_rows, tl, maxv=t_top, fmt=m),
                                  charts.hbars(t_rows, tl, maxv=t_top, w=380, fmt=m))
    biz_share = {t: (lambda g: (g["gl_commercial"] + g["gl_industrial"] + g["gl_personal_property"]) / g["gl_total"])(d[t]["GL2024"]) for t in R}
    rank27 = order27.index("EAST LYME") + 1
    kinds = {"fire": "fire district", "borough": "borough", "beach": "beach association"}
    drows = ""
    for t in sorted(R, key=lambda t: -dtot[t] / pop[t]):
        xs = [x for x in dist["districts"] if x["town"] == t]
        if xs:
            ks = sorted({x["kind"] for x in xs}, key=list(kinds).index)
            desc = ", ".join(f'{sum(1 for x in xs if x["kind"] == k)} {kinds[k]}{"" if sum(1 for x in xs if x["kind"] == k) == 1 else ("s" if k != "beach" else "s")}'
                             for k in ks)
            ms = [x["mill"] for x in xs if x["mill"] is not None]
            rng = (f'{min(ms):g} to {max(ms):g}' if len(ms) > 1 else f'{ms[0]:g}') if ms else "—"
            drows += (f'<tr><td>{nm[t]}</td><td>{desc}</td><td class="nw">{rng}</td><td class="nw">{m(dtot[t])}</td>'
                      f'<td class="nw">{m(dtot[t] / pop[t])}</td></tr>')
        else:
            drows += f'<tr><td>{nm[t]}</td><td>none listed</td><td>—</td><td>—</td><td>—</td></tr>'
    dnotes = "".join(f' {esc(v)}' for k, v in dist.get("notes", {}).items() if k in R)
    st = "STONINGTON"
    st_up = tax27[st] > tax27["EAST LYME"] if st in R else False
    per_res = ('<h4 id="neighbors-tax-per-resident">Tax billed per resident</h4>'
               '<p>The mill rate is a rate; what a town actually collects is its levy. In some towns, property owners in '
               'a fire district, borough or beach association also pay that district\'s own tax, billed with or '
               'alongside the town\'s. Adding those district taxes to each town\'s 2026-27 levy and dividing by '
               f'population, East Lyme bills about <b>{m(tax27["EAST LYME"])}</b> per resident, {words[rank27]} of these '
               f'{words_n[len(R)]} towns, against {m(tax27["OLD LYME"])} in Old Lyme and {m(tax27["WATERFORD"])} in '
               'Waterford, the two towns with lower mill rates people point to most.'
               + (f' Stonington moves above East Lyme once its districts are counted: {m(town27[st])} per resident '
                  f'for the town alone, {m(tax27[st])} with its borough and fire districts.' if st_up else '')
               + '</p>'
               f'<div class="chartbox">{chart_tax}</div>'
               '<h4 id="neighbors-districts">Fire districts and other taxing districts, 2026-27</h4>'
               '<div class="tbl"><table><tr><th>Town</th><th>Districts</th><th>Extra mills</th><th>Billed</th>'
               f'<th>Per resident, town-wide</th></tr>{drows}</table></div>'
               '<p class="small">Only owners of property inside a district pay its tax, so the extra mills apply to '
               'part of each town; "per resident" spreads the total over the whole town. East Lyme\'s and Old Lyme\'s '
               'are beach associations; Stonington\'s are mostly fire districts. From the State\'s mill rate and tax levy datasets, '
               f'which list districts that bill through the town.{dnotes}</p>'
               '<p class="small">This is all property tax billed, town and district, divided by residents (2024 State population estimates), '
               'not what a typical household pays. It includes tax on business property and on homes owned by people '
               f'who live elsewhere, which matters most in Waterford, where business property is '
               f'{100 * biz_share["WATERFORD"]:.0f}% of the grand list, and in any town with many second homes.</p>')
    st, nst, led, mon = "STONINGTON", "NORTH STONINGTON", "LEDYARD", "MONTVILLE"
    pts = []
    if st in R:
        pts.append(f'<li><b>Stonington</b>, like Old Lyme, has more property value per resident: about '
                   f'{mv[st] / mv["EAST LYME"]:.1f} times East Lyme\'s ({m(mv[st])} against {m(mv["EAST LYME"])}). Its '
                   f'residents paid a little less property tax per person ({m(tax[st])} against {m(tax["EAST LYME"])}), '
                   'but spread over more value, and with assessments a year newer, its rate is far lower. '
                   f'{link("stonington_districts", "Its property owners also pay a separate fire district tax")}, '
                   'not counted here.</li>')
    if nst in R and led in R:
        pts.append(f'<li><b>North Stonington</b> and <b>Ledyard</b> both revalued for October 2025, so their rates fell '
                   f'for 2026-27: North Stonington\'s from {d[nst]["2026"]["mill_rate"]:.2f} to '
                   f'{d[nst]["2027"]["mill_rate"]:.2f}, and Ledyard\'s from {d[led]["2026"]["mill_rate"]:.2f} to '
                   f'{d[led]["2027"]["mill_rate"]:.2f}. A year earlier both were higher than East Lyme\'s '
                   f'{d["EAST LYME"]["2026"]["mill_rate"]:.2f}. On market value, North Stonington was a little below East '
                   f'Lyme in 2024-25 and Ledyard was the highest of these towns.</li>')
    if mon in R:
        pts.append(f'<li><b>Montville</b>\'s rate ({d[mon]["2027"]["mill_rate"]:.2f}) is higher than East Lyme\'s, but '
                   f'on market value the two were about the same in 2024-25 ({eq[mon]:.1f} and {eq["EAST LYME"]:.1f}). '
                   'Like East Lyme it last revalued in October 2021 and revalues again for October 2026.</li>')
    if all(t in R for t in (nst, led, mon)):
        pts.append(f'<li>Ledyard, Montville and North Stonington have less property value per resident than East Lyme or '
                   f'close to it, and get much more State aid per resident ({m(aid[led])}, {m(aid[mon])} and '
                   f'{m(aid[nst])}, against {m(aid["EAST LYME"])}). Their residents also paid less property tax per person.</li>')
    return ('<h3 id="neighbors-region">And other nearby towns?</h3>'
            '<p>The same measures for four more towns people often compare with East Lyme. On the fair measure, tax per '
            f'$1,000 of market value, East Lyme had the {words[rank]} rate of these {words_n[len(R)]} towns in 2024-25, near the middle.</p>'
            + table + f'<div class="chartbox">{chart}</div><ul>{"".join(pts)}</ul>' + per_res
            + '<p class="small">Mill rates here are each town\'s own rate; in some towns, property owners in special '
            'districts pay more on top. Groton is left out because its city and districts tax separately, which makes '
            'town-wide figures hard to compare.</p>')

def build_budget_page(site):
    docs = budget_documents()
    upd = budget_files()
    ups = "".join(f'<li><a href="{site_path(f.relative_to(ROOT).as_posix())}">'
                  f'{esc(first_heading(f.read_text(encoding="utf-8"), f.stem))}</a> '
                  f'<span class="small">{esc(pretty_date(budget_date(f.name)))}</span></li>' for f in upd[:12])
    mill = mill_projection()
    parts = [mill_box(mill), '<p class="kicker">Town of East Lyme and East Lyme Public Schools</p><h1>Budget</h1>',
             '<p class="lede">Where the money goes, year by year: the budget documents the Town and the Board of '
             'Education post, saved here as they are posted, and short updates on what changed each time new ones '
             'appear. Every document links to the Town\'s original file. The fiscal year runs July 1 to June 30.</p>',
             finance_section(), mill_section(mill), neighbors_section(), debt_section(),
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


def grant_data():
    """Published grants (reports/grants/, added by merged pull requests), one record per grant for totals."""
    sys.path.insert(0, str(ROOT / "archiver"))
    try:
        import grants as g
    except Exception:  # noqa: BLE001
        return [], {}
    data = g.load_json(g.DATA, {"grants": []})["grants"]
    return g.counted(data), g.load_json(g.AFF, {"orgs": {}}).get("orgs", {})


def grants_by_year(gr):
    by = {}
    for x in gr:
        by[x["date"][:4]] = by.get(x["date"][:4], 0) + x["amount"]
    return sorted(by.items())


def build_grants_page(site):
    gr, aff = grant_data()
    head = ('<p class="kicker">Money the Town gives to organizations</p><h1>Grants</h1>'
            '<p class="lede">Grants, donations and awards the Town of East Lyme, its boards, funds and town meetings '
            'gave to outside organizations, as recorded in the minutes: nonprofits, community groups and businesses. '
            'Add them up by organization and years below.</p>'
            '<p class="small">Found and checked automatically: each record links to the minutes it comes from, and '
            'its quoted words, amount and organization were checked against them before an editor reviewed it. A '
            'grant recorded at several meetings (recommended, approved, paid) is counted once. Only grants recorded '
            'in the archived minutes are included, so totals can be incomplete. '
            '<a href="/reports/grants/">About the data</a>.</p>')
    if not gr:
        site.write("/grants/", "Grants", head + "<p><b>The first grants are being read from the minutes now</b> and "
                   "will appear here once they've been reviewed.</p>",
                   description="Grants the Town of East Lyme gave to organizations, from the minutes.")
        return
    years = sorted({x["date"][:4] for x in gr})
    rows = [{"o": x["org"], "r": x["recipient"], "a": x["amount"], "y": x["date"][:4], "d": x["date"],
             "p": x["purpose"], "f": x["fund"], "b": x["body"], "u": site_path(x["md"]) or ""} for x in gr]
    orgs = {}
    for x in gr:
        o = orgs.setdefault(x["org"], {"name": x["recipient"], "total": 0.0, "n": 0})
        o["total"] += x["amount"]
        o["n"] += 1
    opts = "".join(f'<option value="{esc(k)}">{esc(v["name"])}</option>'
                   for k, v in sorted(orgs.items(), key=lambda kv: kv[1]["name"].lower()))
    yopts = lambda sel: "".join(f'<option{" selected" if y == sel else ""}>{y}</option>' for y in years)
    chart = charts.responsive(*(charts.bars(grants_by_year(gr), "Grants to organizations by year", fmt=charts.money, w=w)
                                for w in (640, 380)))
    top = sorted(orgs.items(), key=lambda kv: -kv[1]["total"])[:12]
    def top_chart(w):
        svg = charts.hbars([(v["name"], v["total"], "ch-s0") for _, v in top], "Largest recipients, all years",
                           maxv=max(v["total"] for _, v in top), suffix="", w=w)
        return re.sub(r">(\d+(?:\.\d+)?)</text>", lambda m: ">" + charts.money(float(m.group(1))) + "</text>", svg)
    topchart = charts.responsive(top_chart(640), top_chart(380)) if top else ""
    org_html = []
    for k, v in sorted(orgs.items(), key=lambda kv: -kv[1]["total"]):
        a = aff.get(k, {})
        ppl = a.get("people") or []
        reg = a.get("match")
        if reg:
            plist = "".join(f'<li>{esc(p["name"])}{" (" + esc(p["role"]) + ")" if p.get("role") else ""}'
                            + (f'<span class="tag">Town board: {esc("; ".join(p["town_boards"]))}</span>' if p["town_boards"] else "")
                            + "</li>" for p in ppl)
            affil = (f'<p class="small">Affiliates listed in the state business registry for '
                     f'<a href="{esc(reg["url"], quote=True)}">{esc(reg["name"] or "")}</a>'
                     f'{" (" + esc(reg["status"]) + ")" if reg.get("status") else ""}:</p>'
                     + (f"<ul>{plist}</ul>" if plist else '<p class="small">No people listed.</p>'))
        else:
            affil = '<p class="small">Not found in the state business registry under this name.</p>' if a else ""
        org_html.append(f'<div class="org" data-org="{esc(k)}"><h3>{esc(v["name"])}</h3><p>{v["n"]} grant'
                        f'{"" if v["n"] == 1 else "s"}, {charts.money(v["total"])} in all</p>{affil}</div>')
    body = (head
            + f'<div class="chartbox">{chart}</div>'
            + '<h2>Grant calculator</h2><div class="calc">'
            f'<label>Organization<select id="go" multiple size="6"><option value="" selected>All organizations</option>{opts}</select></label>'
            f'<label>From<select id="gy0">{yopts(years[0])}</select></label>'
            f'<label>To<select id="gy1">{yopts(years[-1])}</select></label>'
            '<label>Search<input id="gq" type="search" placeholder="Purpose, fund, board"></label></div>'
            '<p class="calc-total" id="gt"></p><p class="small" id="gn"></p>'
            '<div class="tbl"><table class="list" id="gtab"></table></div>'
            + (f'<h2>Largest recipients</h2><div class="chartbox">{topchart}</div>' if topchart else "")
            + '<h2>Organizations and their affiliates</h2><p class="small">Affiliates are the principals (officers, '
            'directors or members) the Connecticut business registry lists for an organization with a matching name; a '
            'match by name can be wrong, and listings can be out of date. "Town board" marks someone whose name matches a '
            'current or former member of a Town board or commission in the Town\'s membership records; it does not mean '
            'they had any role in the grant.</p>' + "".join(org_html)
            + '<script type="application/json" id="gdata">' + json.dumps(rows).replace("</", "<\\/") + '</script>'
            + GRANTS_JS)
    site.write("/grants/", "Grants", body, description="Grants the Town of East Lyme gave to organizations, by year and recipient.")


GRANTS_JS = """<script>
(() => {
  const rows = JSON.parse(document.getElementById('gdata').textContent);
  const $ = id => document.getElementById(id);
  const money = v => '$' + v.toLocaleString('en-US', {maximumFractionDigits: 0});
  const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
  function run() {
    const orgs = [...$('go').selectedOptions].map(o => o.value).filter(Boolean);
    const y0 = $('gy0').value, y1 = $('gy1').value, q = $('gq').value.trim().toLowerCase();
    const hit = rows.filter(r => (!orgs.length || orgs.includes(r.o)) && r.y >= y0 && r.y <= y1 &&
      (!q || (r.p + ' ' + r.f + ' ' + r.b + ' ' + r.r).toLowerCase().includes(q)));
    const total = hit.reduce((s, r) => s + r.a, 0);
    $('gt').textContent = money(total);
    $('gn').textContent = hit.length + ' grant' + (hit.length === 1 ? '' : 's') + ', ' + y0 + (y1 !== y0 ? '–' + y1 : '') +
      (orgs.length ? ', ' + orgs.length + ' organization' + (orgs.length === 1 ? '' : 's') : ', all organizations');
    $('gtab').innerHTML = '<tr><th>Date</th><th>Organization</th><th>Amount</th><th>Purpose</th><th>Fund</th><th>Board</th></tr>' +
      hit.map(r => '<tr><td class="nw"><a href="' + esc(r.u) + '">' + esc(r.d) + '</a></td><td>' + esc(r.r) + '</td><td class="nw">' +
        money(r.a) + '</td><td>' + esc(r.p) + '</td><td>' + esc(r.f) + '</td><td>' + esc(r.b) + '</td></tr>').join('');
  }
  ['go', 'gy0', 'gy1', 'gq'].forEach(id => $(id).addEventListener('input', run));
  run();
})();
</script>"""


# Home tiles are 340-600px wide; drawing their charts at about that size keeps the labels readable.
TILE_W, TILE_H = 420, 270


def numbers_band(docs, periods, site):
    """Home page: a grid of charts, each opening the page with its details."""
    tiles = []
    fin = town_finance()
    if fin.get("series"):
        tiles.append(("Budget and property values", "/budget/#growth", "Growth since fiscal year 2019 (2019 = 100)",
                      growth_chart(fin, w=TILE_W, h=TILE_H), "Compare budget growth with the grand list"))
        bud = fin.get("budgets", {})
        if bud:
            tiles.append(("Adopted budget", "/budget/#growth", "Town and school budget by fiscal year",
                          budget_chart(bud, w=TILE_W, h=TILE_H), "Budget documents, year by year"))
    this_year = dt.date.today().year
    per_year = {}
    for d in docs:
        y = (d.get("d") or "")[:4]
        if d.get("k") == "minutes" and y.isdigit() and this_year - 11 <= int(y) <= this_year:
            per_year[y] = per_year.get(y, 0) + 1
    if per_year:
        tiles.append(("Meetings on the record", "/records/", f"Sets of minutes archived, by meeting year ({this_year} so far)",
                      charts.bars(sorted(per_year.items()), "Minutes archived by meeting year", w=TILE_W, h=TILE_H,
                                  highlight={str(this_year)}), "Browse every board"))
    if periods:
        label, data = periods[0]
        top = sorted(data.items(), key=lambda kv: -kv[1]["meetings"])[:10]
        rows = [(site.short_name(b), d["pct"], f"ch-g{d['grade'].lower()}") for b, d in top]
        tiles.append(("Posted on time", "/reports/scorecard.html",
                      f"Agendas and minutes posted on time, {label.lower()}, the 10 busiest boards",
                      charts.hbars(rows, "Share posted on time by board", w=TILE_W), "See the transparency scorecard"))
    gr, _ = grant_data()
    if gr:
        tiles.append(("Grants", "/grants/", "Grants to organizations by year, from the minutes",
                      charts.bars(grants_by_year(gr), "Grants to organizations by year", fmt=charts.money, w=TILE_W, h=TILE_H),
                      "Add up grants by organization"))
    if not tiles:
        return ""
    cells = "".join(f'<a class="ntile" href="{u}"><span class="kicker">{esc(k)}</span><span class="ncap">{esc(c)}</span>'
                    f'{svg}<span class="nmore">{esc(more)} &rarr;</span></a>' for k, u, c, svg, more in tiles)
    return (f'<section class="band"><div class="band-head"><h2>By the numbers</h2>'
            f'<span class="asof">Click a chart for the details</span></div><div class="ngrid">{cells}</div></section>')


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
    """Home page block for the newest weekly recap (reports/recap/). A draft whose every passage cites a source
    is pushed straight to main by the weekly task; a flagged draft waits in a pull request for the editor."""
    files = sorted((ROOT / "reports" / "recap").glob("20*-W*.md"), reverse=True)
    if not files:
        return ""
    rel = files[0].relative_to(ROOT).as_posix()
    text = files[0].read_text(encoding="utf-8")
    title = first_heading(text, files[0].stem).replace("This week in East Lyme: ", "Week of ")
    m = re.search(r"^## Highlights[ \t]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    hl = rewrite_links(rel, md_to_html(m.group(1).strip())) if m else ""
    url = site_path(rel)
    return (f'<div class="recap"><p class="kicker">Weekly recap · written and published automatically</p>'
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
        site.md_page("foia/README.md", src=PAGES / "foia.md")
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
               '<h2>Share a request you made</h2><p>Made a request to an East Lyme agency? Email it, with what '
               f'came back, to <a href="mailto:{FOIA_EMAIL}">{FOIA_EMAIL}</a>. Nothing is posted until it has been '
               'reviewed, and contact details are never published. <a href="/foia/about.html">What to include</a>.</p>',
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
{mill}<div class="stat"><b>{n}</b><span>documents archived from {nb} boards</span></div>
<div class="stat hot"><b>{added}</b><span>new documents in the last 30 days</span></div>
<div class="stat"><b>{fy}–{ly}</b><span>years of meetings covered</span></div>
</div>
</section>
<section class="band thisweek">
<div class="band-head"><h2>This week</h2><span class="asof">Updated {asof}</span></div>
{recap}<div class="cards">{cards}</div>
</section>
{budget_banner}{numbers}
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
<div class="rules small"><b>How it works.</b> To post, create an account with a <b>passkey</b>: you pick the name
others see, and your phone or computer keeps the key (you unlock it with your face, fingerprint or device PIN). No
email, no password, no Google or Facebook, and nothing about you is stored except that name. A new account's first few
posts are checked by a moderator before everyone can see them.<br><b>House rules.</b> Stick to public business and the records. Be civil: no personal attacks, no threats, and no one's personal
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

FEEDS = (
    ("Weekly recap", "/recap.xml", "Start here. A plain-language article each week on what the Town's boards "
     "discussed and decided, checked against the minutes."),
    ("Budget updates", "/budget.xml", "What changed when the Town posts new budget documents, with charts."),
    ("New documents", "/feeds/documents.xml", "Every agenda, minutes, notice and other document as soon as the "
     "archive finds it on the Town's website. Busy: dozens a week."),
    ("Deadline reminders", "/feeds/reminders.xml", "A heads-up about a day before an agenda or minutes is due "
     "and hasn't been posted yet."),
    ("Town calendar changes", "/feeds/calendar.xml", "Meetings added to, moved on, or removed from the Town "
     "calendar."),
    ("Alerts", "/feeds/alerts.xml", "Possible missed posting deadlines, watched topics, ordinance notices, and "
     "documents the Town changed or removed. Leads to look into, not findings."),
    ("Weekly digest", "/feeds/digest.xml", "One short weekly list of meetings, new documents, changes and alerts."),
)
UPDATES_BODY = """
<p class="kicker">Follow along</p>
<h1>Get updates</h1>
<p>You can follow this site with <b>RSS</b>, a free and private way to get new posts from websites you choose. A feed
reader app checks the site for you and shows what's new, like an inbox for websites. You don't need an account
here, you don't give anyone your email, and nobody can track what you read.</p>

<h2>1. Get a feed reader</h2>
<ul>
<li><b>Feedly</b> or <b>Inoreader</b>: free, in a web browser and on iPhone and Android.</li>
<li><b>NetNewsWire</b>: free, for iPhone, iPad and Mac.</li>
<li><b>Feeder</b>: free, for Android.</li>
</ul>
<p class="small">Any feed reader works. Some email apps, such as Thunderbird and Outlook, can follow feeds too.</p>

<h2>2. Add the feeds you want</h2>
<p>In your reader, choose <b>Add</b> or <b>Follow</b> and paste the address of a feed below. Not sure where to start?
Add the <b>Weekly recap</b>.</p>
<div class="feeds">
""" + "".join(
    f'<div class="feed"><h3>{name}</h3><p>{what}</p><p class="addr"><code>https://eastlyme.org{path}</code> '
    f'<button type="button" class="btn copy" data-copy="https://eastlyme.org{path}">Copy address</button> '
    f'<a href="{path}">Open</a></p></div>' for name, path, what in FEEDS).replace("{", "{{").replace("}", "}}") + """
</div>

<h2>Prefer email?</h2>
<p>The <a href="{substack}">East Lyme Watch newsletter on Substack</a> sends news and analysis by email.</p>
<script src="/updates.js" defer></script>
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
<p><a href="/updates/">Get updates</a> explains how to follow these in a feed reader.</p>
<ul>
<li><a href="https://eastlyme.org/feeds/documents.xml">New documents</a></li>
<li><a href="https://eastlyme.org/feeds/alerts.xml">Alerts</a></li>
<li><a href="https://eastlyme.org/feeds/reminders.xml">Deadline reminders</a></li>
<li><a href="https://eastlyme.org/feeds/calendar.xml">Town calendar changes</a></li>
<li><a href="https://eastlyme.org/feeds/digest.xml">Weekly digest</a></li>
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
