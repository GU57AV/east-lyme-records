"""Weekly recap: a short news-style article about one week of East Lyme's public meetings.

Two steps around a writer (Claude, run weekly as a Claude Code scheduled task in the cloud):

  brief   gathers the week's agendas and minutes from the archive (meetings held Monday to Sunday, Eastern
          time, plus minutes posted that week for earlier meetings, plus agendas for the following week),
          finds the meetings' videos on the Town's and the schools' YouTube channels (public channel feeds),
          and writes a brief: the writing rules, then every document as a numbered source [S1], [S2], ...
  finish  reads the writer's draft, turns its [S#] tags into numbered links to the archive pages, marks
          every line that has no source, writes reports/recap/<week>.md and the index, and a description
          for the pull request. A draft with no flagged lines is published straight to main; a flagged one goes
          to a pull request for the editor.

Usage:
  python archiver/recap.py brief [--week 2026-W49] [--out recap-brief.md]   (also writes recap-brief.json)
  python archiver/recap.py finish --brief recap-brief.md --body draft.md [--pr-body pr.md]
          (exits 5 if any passage has no source or an unknown tag)
  python archiver/recap.py videos      (run by the archive workflow: saves new meeting videos to state/videos.json)
--week defaults to the last full week before today. "brief" exits with code 3 if the week had no meetings.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET_XML
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "recap"
UP = "../../"  # from reports/recap/ to the repository root
try:
    ET = ZoneInfo("America/New_York")
except Exception:  # Windows without the tzdata package: standard time is close enough for dates
    ET = dt.timezone(dt.timedelta(hours=-5), "ET")
MAX_CHARS = 80_000  # per document; longer texts are cut and the cut is reported
UA = "east-lyme-records weekly recap (+https://github.com/GU57AV/east-lyme-records)"

CHANNELS = {  # public channel feeds (latest 15 videos each)
    "town": "UC8UsDJHPyDKg5zEGXd0uRXg",      # youtube.com/@eltownhall
    "schools": "UC-XhfB7nhyQUw5oSIECvvFg",   # youtube.com/@EastLymePublicSchools
}
# Words in a Town video title -> archive board. First match wins, so the more specific come first.
VIDEO_BOARDS = [
    (r"zoning board of appeals", "zoning-board-of-appeals"),
    (r"board of selectmen", "board-of-selectmen"),
    (r"board of finance", "board-of-finance"),
    (r"planning commission", "planning-commission"),
    (r"zoning commission", "zoning-commission"),
    (r"inland wetlands", "inland-wetlands-agency"),
    (r"water\s*(&|and)?\s*sewer", "water-sewer-commission"),
    (r"town (special )?meeting", "town-meetings"),
    (r"conservation of natural", "conservation-of-natural-resources-commission"),
    (r"fair rent", "fair-rent-commission"),
    (r"shellfish", "waterford-east-lyme-shellfish-commission"),
    (r"police", "police-commission"),
    (r"board of education|\bBOE\b", "board-of-education"),
    (r"\bBOF\b", "board-of-finance"),
    (r"\bBOS\b", "board-of-selectmen"),
    (r"board of assessment appeals", "board-of-assessment-appeals"),
    (r"historic properties", "historic-properties-commission"),
    (r"parks (&|and) rec", "parks-recreation-commission"),
    (r"economic development", "economic-development-commission"),
    (r"harbor", "harbor-mgt-shellfish-commission"),
    (r"aquifer", "aquifer-protection-agency"),
    (r"charter revision", "charter-revision-commission"),
    (r"pension", "pension-board"),
    (r"commission on aging", "commission-on-aging"),
    (r"niantic river watershed", "niantic-river-watershed-committee"),
    (r"town building committee", "town-building-committee"),
]
MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"], 1)}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})  # Jan, Feb, ... as some titles abbreviate
MONTHS["sept"] = 9

RULES = """You are writing the weekly recap of the Town of East Lyme, Connecticut's public meetings for \
eastlyme.org, a resident-run archive of the Town's meeting records. Readers are residents who want to know what their \
boards and commissions did this week without reading every document.

Rules, all of them strict:
- Use only the sources in this brief. Do not add background, history, context or explanations from anywhere else, \
and do not guess at anything they leave out (outcomes, reasons, motives, vote counts, amounts, dates, names).
- End every sentence and every bullet with the tag of the source(s) it rests on, like [S3] or [S3][S7]. \
A sentence you cannot tag does not belong in the recap. Tag only sources that actually say it.
- An agenda only shows what a board planned to discuss. Never describe an agenda item as discussed, decided or \
approved; say it was "on the agenda" or "scheduled". Outcomes come only from minutes.
- If a meeting has an agenda but no minutes yet, say the minutes have not been posted yet.
- Neutral, factual tone, like a wire-service local news brief. No opinions, praise, criticism, adjectives of \
judgment ("controversial", "important", "heated"), or speculation about what will happen.
- Name people only as the sources name them, with the role the sources give them. Do not name members of \
the public who spoke; say "a resident" or "members of the public" instead.
- Keep motions and votes exact: who moved, the result, and the count when the minutes give it.
- Plain language. Spell out abbreviations on first use when the sources make their meaning clear.
- The texts come from OCR and may contain errors. If a passage is too garbled to be sure what it says, leave it out.

Format (Markdown, no title; the page adds its own):
## Highlights
3 to 5 bullets: the week's most consequential decisions or items, each one sentence.
## Meetings
One `### <Board name>, <Weekday> <Month> <day>` section per meeting, in date order, each one to three short \
paragraphs. Minutes posted this week for an earlier meeting get a section too, with its real meeting date.
## Coming up
One bullet per meeting scheduled next week with the main items on its agenda. Leave this section out if there \
are no agendas for next week.

Length: about 500 to 900 words in all. Skip routine items (approval of prior minutes, adjournment, \
correspondence lists) unless something notable happened. Do not add a list of sources; the page adds one."""


# ---------------------------------------------------------------- dates

def week_bounds(week: str | None, today: dt.date) -> tuple[dt.date, dt.date]:
    if week:
        y, w = re.fullmatch(r"(\d{4})-W(\d{2})", week).groups()
        monday = dt.date.fromisocalendar(int(y), int(w), 1)
    else:
        monday = today - dt.timedelta(days=today.weekday() + 7)
    return monday, monday + dt.timedelta(days=6)


def week_id(monday: dt.date) -> str:
    y, w, _ = monday.isocalendar()
    return f"{y}-W{w:02d}"


def day(d: dt.date) -> str:
    return f"{d:%A}, {d:%B} {d.day}"


def span(monday: dt.date) -> str:
    sun = monday + dt.timedelta(days=6)
    if monday.month == sun.month:
        return f"{monday:%b} {monday.day}–{sun.day}, {sun.year}"
    return f"{monday:%b} {monday.day}–{sun:%b} {sun.day}, {sun.year}"


# ---------------------------------------------------------------- archive

def board_names() -> dict:
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    return {b["slug"]: b["name"].replace("East Lyme ", "") for b in cfg.get("boards", [])}


def doc_text(md: Path) -> str:
    t = md.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"```text\n(.*)```", t, re.S)
    return (m.group(1) if m else t).strip()


def load_docs() -> list[dict]:
    out = []
    for side in sorted((ROOT / "records").rglob("*.json")):
        if "watched" in side.parts:
            continue
        m = re.match(r"(\d{4}-\d{2}-\d{2})_", side.name)
        md = side.with_suffix(".md")
        if not m or not md.exists():
            continue
        try:
            meta = json.loads(side.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if not isinstance(meta, dict) or "source_url" not in meta:
            continue
        try:
            when = dt.date.fromisoformat(m.group(1))
        except ValueError:  # a few file names carry impossible dates such as 2024-01-00
            continue
        # The Town sometimes mistypes the year in a file name ("NRWC-December-4-2026-Minutes.pdf" listed on the
        # 2025 page as "NRWC December 4 2025 Minutes"). When the file name's year disagrees with the listing year,
        # use the date in the link text if it has one with that year.
        if str(meta.get("year", "")).isdigit() and str(when.year) != str(meta["year"]):
            lt = re.search(r"([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", meta.get("link_text") or "")
            if lt and lt.group(3) == str(meta["year"]) and lt.group(1).lower() in MONTHS:
                try:
                    when = dt.date(int(lt.group(3)), MONTHS[lt.group(1).lower()], int(lt.group(2)))
                except ValueError:
                    pass
        try:
            seen = dt.datetime.fromisoformat(meta.get("first_seen_utc", ""))
        except ValueError:
            seen = None
        out.append({"meta": meta, "md": md, "date": when, "seen": seen,
                    "board": meta.get("board", ""), "kind": meta.get("kind", ""),
                    "sub": bool(meta.get("subcommittee")),
                    "title": re.sub(r"\s*\((pdf|docx?)\)\s*$", "", meta.get("link_text") or md.stem, flags=re.I)})
    return out


def gather(docs: list[dict], monday: dt.date, sunday: dt.date) -> tuple[list[dict], list[dict]]:
    """Meetings to recap (held this week, or earlier with minutes first posted this week) and next week's."""
    start = dt.datetime(monday.year, monday.month, monday.day, tzinfo=ET)
    end = start + dt.timedelta(days=7)
    keep = [d for d in docs if d["kind"] in ("agendas", "minutes")]
    meetings: dict = {}

    def add(d, bucket):
        key = (d["board"], d["date"], d["sub"])
        mt = bucket.setdefault(key, {"board": d["board"], "date": d["date"], "sub": d["sub"], "docs": []})
        if d not in mt["docs"]:
            mt["docs"].append(d)

    for d in keep:
        posted = d["seen"] is None or d["seen"] < end
        if monday <= d["date"] <= sunday and posted:
            add(d, meetings)
        elif (d["kind"] == "minutes" and d["seen"] and start <= d["seen"] < end
              and monday - dt.timedelta(days=120) <= d["date"] < monday):
            add(d, meetings)
    # an earlier meeting brought in by its minutes also gets its agenda
    for (b, dte, sub), mt in meetings.items():
        if dte < monday:
            for d in keep:
                if d["kind"] == "agendas" and (d["board"], d["date"], d["sub"]) == (b, dte, sub):
                    add(d, meetings)
    nxt: dict = {}
    for d in keep:
        if d["kind"] == "agendas" and sunday < d["date"] <= sunday + dt.timedelta(days=7) and d["seen"] and d["seen"] < end:
            add(d, nxt)
    order = lambda mt: (mt["date"], mt["board"], mt["sub"])
    for mt in list(meetings.values()) + list(nxt.values()):
        mt["docs"].sort(key=lambda d: (d["kind"] != "agendas", d["title"]))
    return sorted(meetings.values(), key=order), sorted(nxt.values(), key=order)


# ---------------------------------------------------------------- videos

def fetch_feed(channel_id: str) -> list[dict]:
    url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        root = ET_XML.fromstring(r.read())
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
    return [{"id": e.findtext("yt:videoId", "", ns), "title": e.findtext("a:title", "", ns)}
            for e in root.findall("a:entry", ns)]


def parse_video(title: str) -> tuple[str, dt.date, str] | None:
    """(board slug, meeting date, label) from a Town or Board of Education video title, or None."""
    m = re.match(r"East Lyme, CT (.+?) (\d{2})/(\d{2})/(\d{4})\s*$", title)
    if m:
        name = m.group(1)
        for pat, slug in VIDEO_BOARDS:
            if re.search(pat, name, re.I):
                d = dt.date(int(m.group(4)), int(m.group(2)), int(m.group(3)))
                return slug, d, name
        return None
    m = re.match(r"Board of Education:\s*([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", title)
    if m and m.group(1).lower() in MONTHS:
        return "board-of-education", dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2))), title
    # Other titles that name a board and a date (older Town videos, other school formats)
    d = None
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4}|\d{2})\b", title)
    if m:
        y = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
        try:
            d = dt.date(y, int(m.group(1)), int(m.group(2)))
        except ValueError:
            d = None
    if not d:
        m = re.search(r"\b([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", title)
        if m and m.group(1).lower() in MONTHS:
            try:
                d = dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
            except ValueError:
                d = None
    if d:
        for pat, slug in VIDEO_BOARDS:
            if re.search(pat, title, re.I):
                return slug, d, re.sub(r"^East Lyme,? CT\s*", "", title).strip()
    return None


VIDEOS = ROOT / "state" / "videos.json"  # meeting videos seen in the channel feeds, kept by save_videos()


def save_videos() -> int:
    """Add the meeting videos now in both channel feeds to state/videos.json. The feeds list only the latest
    15 videos and some places (the cloud sandbox that writes the recap) cannot reach YouTube, so the archive
    workflow calls this on every run and the recap reads the saved list. Returns the number of new videos."""
    try:
        saved = json.loads(VIDEOS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    added = 0
    for name, cid in CHANNELS.items():
        try:
            entries = fetch_feed(cid)
        except Exception as e:
            print(f"{name} channel feed: {e}")
            continue
        for v in entries:
            p = parse_video(v["title"])
            if not p or v["id"] in saved:
                continue
            slug, d, label = p
            saved[v["id"]] = {"title": v["title"], "board": slug, "date": d.isoformat(), "label": label,
                              "channel": name, "first_seen_utc": now}
            added += 1
    VIDEOS.write_text(json.dumps(dict(sorted(saved.items(), key=lambda kv: (kv[1]["date"], kv[0]))),
                                 indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return added


CHANNEL_PAGES = {  # full channel listings, read with yt-dlp (titles and ids only; no video is downloaded)
    "town": ["https://www.youtube.com/channel/UC8UsDJHPyDKg5zEGXd0uRXg/videos"],
    "schools": ["https://www.youtube.com/channel/UC-XhfB7nhyQUw5oSIECvvFg/videos",
                "https://www.youtube.com/channel/UC-XhfB7nhyQUw5oSIECvvFg/streams"],
}
FULL_STAMP = ROOT / "state" / "videos_full.json"  # when the full listing last ran, and titles it couldn't match


def save_videos_full(days: int = 7) -> int:
    """Add every meeting video on both channels to state/videos.json, from the channels' full listings (the
    feeds only show the latest 15). Runs at most once every `days` days. Lists titles and ids only, the same
    as browsing the channel page; nothing is downloaded. If YouTube refuses the listing, it waits for the next
    run: no cookies, proxies or other workarounds. Returns the number of new videos."""
    import shutil, subprocess
    try:
        stamp = json.loads(FULL_STAMP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stamp = {}
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    last = stamp.get("last_full_utc")
    if last and now - dt.datetime.fromisoformat(last) < dt.timedelta(days=days):
        print(f"full channel listing ran {last[:10]}; next after {days} days")
        return 0
    if not shutil.which("yt-dlp"):
        print("yt-dlp is not installed; skipping the full channel listing")
        return 0
    try:
        saved = json.loads(VIDEOS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    added, unmatched, ok = 0, [], False
    for name, pages in CHANNEL_PAGES.items():
        for url in pages:
            r = subprocess.run(["yt-dlp", "--flat-playlist", "--ignore-errors", "--print", "%(id)s\t%(title)s", url],
                               capture_output=True, text=True, timeout=600)
            lines = [l for l in r.stdout.splitlines() if "\t" in l]
            print(f"{name}: {len(lines)} videos listed from {url.rsplit('/', 1)[-1]}")
            ok = ok or bool(lines)
            for line in lines:
                vid, title = line.split("\t", 1)
                p = parse_video(title)
                if not p:
                    unmatched.append(title)
                    continue
                if vid in saved:
                    continue
                slug, d, label = p
                saved[vid] = {"title": title, "board": slug, "date": d.isoformat(), "label": label,
                              "channel": name, "first_seen_utc": now.isoformat(), "from": "channel listing"}
                added += 1
    if not ok:
        print("no videos listed (YouTube may have refused); will try again next run")
        return 0
    VIDEOS.write_text(json.dumps(dict(sorted(saved.items(), key=lambda kv: (kv[1]["date"], kv[0]))),
                                 indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    FULL_STAMP.write_text(json.dumps({"last_full_utc": now.isoformat(),
                                      "unmatched_titles": sorted(set(unmatched))}, indent=1,
                                     ensure_ascii=False) + "\n", encoding="utf-8")
    return added


def find_videos(meetings: list[dict]) -> tuple[dict, list[str], list[str]]:
    """{(board, date): [video]} for the meetings, plus unmatched meeting videos from those dates and notes.
    Reads the saved list (state/videos.json) and, where YouTube is reachable, the live feeds too."""
    videos, errors = {}, []
    try:
        for vid, v in json.loads(VIDEOS.read_text(encoding="utf-8")).items():
            videos[vid] = (v["board"], dt.date.fromisoformat(v["date"]), v["title"])
    except (OSError, ValueError) as e:
        errors.append(f"No saved video list ({VIDEOS.name}): {e}")
    for name, cid in CHANNELS.items():
        try:
            for v in fetch_feed(cid):
                p = parse_video(v["title"])
                if p and v["id"] not in videos:
                    videos[v["id"]] = (p[0], p[1], v["title"])
        except Exception as e:  # expected in the cloud sandbox; the saved list covers it
            if not videos:
                errors.append(f"{name} channel feed: {e}")
    found, unmatched = {}, []
    wanted = {(mt["board"], mt["date"]) for mt in meetings}
    dates = [mt["date"] for mt in meetings]
    for vid, (slug, d, title) in videos.items():
        v = {"id": vid, "title": title, "url": f"https://www.youtube.com/watch?v={vid}"}
        if (slug, d) in wanted:
            found.setdefault((slug, d), []).append(v)
        elif dates and min(dates) <= d <= max(dates):
            unmatched.append(f"[{title}]({v['url']})")
    return found, unmatched, errors


# ---------------------------------------------------------------- step 1: the brief

def sources(meetings: list[dict], nxt: list[dict], names: dict, monday: dt.date) -> tuple[list[dict], list[str]]:
    """Numbered sources S1, S2, ... (one per document) and notes about missing or cut texts."""
    out, notes = [], []
    for group, mts in (("this week", meetings), ("next week", nxt)):
        for mt in mts:
            mt["srcs"] = []
            for d in mt["docs"]:
                text = doc_text(d["md"])
                if not text:
                    notes.append(f"No text for {d['title']} (scanned, OCR found nothing).")
                    continue
                if len(text) > MAX_CHARS:
                    notes.append(f"Text of {d['title']} cut to {MAX_CHARS:,} of {len(text):,} characters.")
                    text = text[:MAX_CHARS]
                board = names.get(d["board"], d["board"]) + (" (subcommittee)" if d["sub"] else "")
                when = day(d["date"])
                if group == "this week" and d["date"] < monday:
                    when += " (earlier meeting; minutes posted this week)"
                kind = "Agenda" if d["kind"] == "agendas" else "Minutes"
                n = len(out) + 1
                mt["srcs"].append(n)
                out.append({"n": n, "kind": d["kind"], "doc_title": d["title"],
                            "link": UP + d["md"].relative_to(ROOT).as_posix().replace(" ", "%20"),
                            "title": f"{kind} — {board} — meeting {when} — {d['title']}", "text": text})
    return out, notes


def meeting_rows(mts: list[dict], names: dict, videos: dict) -> list[dict]:
    return [{"name": names.get(mt["board"], mt["board"]) + (" (subcommittee)" if mt["sub"] else ""),
             "date": mt["date"].isoformat(), "srcs": mt["srcs"],
             "videos": [v["url"] for v in videos.get((mt["board"], mt["date"]), [])]} for mt in mts]


def write_brief(path: Path, monday, sunday, srcs, meetings, nxt, names, videos, unmatched, notes) -> None:
    def lst(mts):
        rows = []
        for mt in mts:
            tags = "".join(f"[S{n}]" for n in mt["srcs"]) or "(no readable documents)"
            rows.append(f"- {names.get(mt['board'], mt['board'])}{' (subcommittee)' if mt['sub'] else ''}, "
                        f"{day(mt['date'])}: {tags}")
        return "\n".join(rows) or "- none"
    fence = "`" * 3
    L = [f"# Brief: weekly recap for {day(monday)} to {day(sunday)}, {sunday.year}", "",
         "## Rules", "", RULES, "",
         "## Meetings to cover (sources for each)", "", lst(meetings), "",
         "## Meetings scheduled next week", "", lst(nxt), "", "## Sources", ""]
    for s in srcs:
        L += [f"### [S{s['n']}] {s['title']}", "", fence + "text", s["text"].replace(fence, "'" * 3), fence, ""]
    path.write_text("\n".join(L), encoding="utf-8")
    meta = {"week": week_id(monday), "monday": monday.isoformat(),
            "sources": [{k: s[k] for k in ("n", "kind", "doc_title", "link", "title")} for s in srcs],
            "meetings": meeting_rows(meetings, names, videos), "next": meeting_rows(nxt, names, videos),
            "unmatched_videos": unmatched, "notes": notes}
    path.with_suffix(".json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- step 2: check and publish the draft

TAG = re.compile(r"\s*((?:\[S\d+(?:\s*,\s*S?\d+)*\])+)")


def render(body: str, srcs: list[dict]) -> tuple[str, list[str], set, list[str]]:
    """Turn [S3] / [S3][S5] / [S3, S5] tags into numbered links to the archive pages. Returns the Markdown,
    lines without any source, the source numbers used, and tags naming sources that don't exist."""
    by_n = {s["n"]: s for s in srcs}
    num: dict = {}  # source number -> number shown to readers, in order of first use
    bad: list = []

    def sub(m):
        out = []
        for n in (int(x) for x in re.findall(r"\d+", m.group(1))):
            if n not in by_n:
                bad.append(f"S{n}")
                continue
            link = f"[[{num.setdefault(n, len(num) + 1)}]]({by_n[n]['link']})"
            if link not in out:
                out.append(link)
        return "".join(out)
    body = TAG.sub(sub, body.strip())
    # "transfer[1]." -> "transfer.[1]": source numbers go after the punctuation that ends the passage
    body = re.sub(r"((?:\[\[\d+\]\]\([^)\s]*\))+)([.,;:])", r"\2\1", body)
    flagged, out = [], []
    for line in body.split("\n"):
        s = line.strip()
        is_claim = s and not s.startswith("#") and not re.fullmatch(r"[-*_]{3,}", s)
        if is_claim and "](" + UP not in s:
            flagged.append(s)
            line += " **⚠ No source cited: check or remove before merging.**"
        out.append(line)
    return "\n".join(out), flagged, set(num), bad


def write_page(meta: dict, body: str) -> str:
    monday = dt.date.fromisoformat(meta["monday"])
    by_n = {s["n"]: s for s in meta["sources"]}
    now = dt.datetime.now(ET)
    L = [f"# This week in East Lyme: {span(monday)}", "",
         "> **Written automatically.** An AI model (Claude, by Anthropic) drafted this recap from the agendas and "
         "minutes linked in it; numbers in brackets link to the document each statement comes from. Every statement "
         "is checked automatically for a source, but the recap is published without an editor's review and can "
         "contain mistakes. The Town's own records "
         "are the official source. Unofficial; not affiliated with the Town of East Lyme.", "",
         body, "", "## Documents and videos", "",
         "| Meeting | Agenda | Minutes | Video |", "|---|---|---|---|"]

    def cell(lst, none):
        return " · ".join(f"[{'view' if len(lst) == 1 else s['doc_title']}]({s['link']})" for s in lst) or none
    for mt in meta["meetings"] + meta["next"]:
        d = dt.date.fromisoformat(mt["date"])
        ss = [by_n[n] for n in mt["srcs"]]
        vid = " · ".join(f"[watch]({u})" for u in mt["videos"]) or "—"
        L.append(f"| {mt['name']}, {d:%b} {d.day} | {cell([s for s in ss if s['kind'] == 'agendas'], '—')} "
                 f"| {cell([s for s in ss if s['kind'] == 'minutes'], 'not posted yet')} | {vid} |")
    L += ["", "Videos are listed when the Town or the school district has posted a recording on YouTube. "
          "Meetings of other boards are not recorded.", "",
          f"_Drafted {now:%b} {now.day}, {now.year} by Claude from {len(meta['sources'])} documents. "
          f"[All weekly recaps](README.md) · [Weekly digest for the same week](../digest/{meta['week']}.md)._", ""]
    return "\n".join(L)


def write_index() -> None:
    rows = []
    for p in sorted(OUT.glob("20*-W*.md"), reverse=True):
        first = p.read_text(encoding="utf-8").splitlines()[0].lstrip("# ")
        rows.append(f"- [{first.replace('This week in East Lyme: ', 'Week of ')}]({p.name})")
    (OUT / "README.md").write_text("\n".join(
        ["# Weekly recaps", "",
         "A short article each week about what East Lyme's boards and commissions did, drafted automatically by "
         "an AI model from the meeting agendas and minutes in this archive and published automatically, without "
         "an editor's review. Every statement is checked automatically for a source and links to the document it comes from. For the full list of "
         "documents posted each week, see the [weekly digests](../digest/README.md).", "",
         "**Follow by RSS:** paste [https://eastlyme.org/recap.xml](https://eastlyme.org/recap.xml) into any news-reader "
         "app, or into a free RSS-to-email service such as [follow.it](https://follow.it) to get each recap by email.",
         ""] + rows) + "\n",
        encoding="utf-8")


def pr_body(meta: dict, flagged: list, used: set, bad: list) -> str:
    monday = dt.date.fromisoformat(meta["monday"])
    unused = [s["title"] for s in meta["sources"] if s["n"] not in used]
    P = [f"Automatic draft of the weekly recap for **{span(monday)}**. "
         f"**Merging this pull request publishes it** on eastlyme.org; close it to discard.", "",
         "Before merging, read it against the linked documents: every statement should match its source, "
         "agenda items must not be described as decided, and nothing should go beyond the documents. "
         "Edit the file in this branch to fix anything.", "",
         f"- Sources: {len(meta['sources'])} documents from {len(meta['meetings'])} meetings this week and "
         f"{len(meta['next'])} next week; {len(used)} cited", ""]
    if flagged:
        P += [f"### ⚠ {len(flagged)} passage(s) without a cited source", "",
              "Marked in the text. Check each one against the documents, or remove it.", ""]
        P += [f"- {f[:200]}" for f in flagged] + [""]
    if bad:
        P += ["### ⚠ Tags naming sources that don't exist (removed)", "", ", ".join(sorted(set(bad))), ""]
    if unused:
        P += ["### Documents not cited", ""] + [f"- {t}" for t in unused] + [""]
    if meta["unmatched_videos"]:
        P += ["### Videos from these dates not matched to a meeting", ""]
        P += [f"- {u}" for u in meta["unmatched_videos"]] + [""]
    if meta["notes"]:
        P += ["### Notes", ""] + [f"- {n}" for n in meta["notes"]] + [""]
    return "\n".join(P)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("brief", help="gather a week's documents into a brief for the writer")
    b.add_argument("--week")
    b.add_argument("--out", default="recap-brief.md")
    v = sp.add_parser("videos", help="save the meeting videos now in the channel feeds to state/videos.json")
    v.add_argument("--full", action="store_true", help="also read the full channel listings (at most weekly)")
    f = sp.add_parser("finish", help="check the draft, link its sources, write reports/recap/<week>.md")
    f.add_argument("--brief", default="recap-brief.md")
    f.add_argument("--body", required=True, help="the draft: Markdown with [S#] source tags")
    f.add_argument("--pr-body", help="write a pull request description to this file")
    a = ap.parse_args()

    if a.cmd == "videos":
        print(f"{save_videos()} new meeting video(s) saved to state/{VIDEOS.name}")
        if a.full:
            print(f"{save_videos_full()} more from the full channel listings")
        return 0

    if a.cmd == "brief":
        monday, sunday = week_bounds(a.week, dt.datetime.now(ET).date())
        names = board_names()
        meetings, nxt = gather(load_docs(), monday, sunday)
        if not meetings:
            print(f"{week_id(monday)}: no meetings with documents; nothing to recap.")
            return 3
        srcs, notes = sources(meetings, nxt, names, monday)
        videos, unmatched, feed_errors = find_videos(meetings + nxt)
        out = Path(a.out)
        write_brief(out, monday, sunday, srcs, meetings, nxt, names, videos, unmatched, notes + feed_errors)
        chars = sum(len(s["text"]) for s in srcs)
        print(f"{week_id(monday)} ({span(monday)}): {len(meetings)} meetings, {len(nxt)} next week, "
              f"{len(srcs)} sources ({chars:,} characters), {sum(map(len, videos.values()))} videos. "
              f"Brief: {out} (+ {out.with_suffix('.json').name})")
        for n in notes + feed_errors:
            print("  note:", n)
        return 0

    meta = json.loads(Path(a.brief).with_suffix(".json").read_text(encoding="utf-8"))
    body = Path(a.body).read_text(encoding="utf-8")
    body = re.sub(r"\A\s*#\s[^\n]*\n", "", body)  # the page adds its own title
    body, flagged, used, bad = render(body, meta["sources"])
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{meta['week']}.md").write_text(write_page(meta, body), encoding="utf-8")
    write_index()
    if a.pr_body:
        Path(a.pr_body).write_text(pr_body(meta, flagged, used, bad), encoding="utf-8")
    print(f"Wrote reports/recap/{meta['week']}.md: {len(used)} of {len(meta['sources'])} sources cited, "
          f"{len(flagged)} passage(s) without a source, {len(set(bad))} unknown tag(s).")
    for s in flagged:
        print("  no source:", s[:160])
    return 5 if (flagged or bad) else 0  # 5: needs the editor (the draft goes to a pull request, not main)


if __name__ == "__main__":
    sys.exit(main())
