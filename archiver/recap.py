"""Weekly recap: a short news-style article about one week of East Lyme's public meetings.

Gathers the week's agendas and minutes from the archive (meetings held Monday to Sunday, Eastern time,
plus minutes posted that week for earlier meetings, plus agendas for the following week), finds the
meetings' videos on the Town's and the schools' YouTube channels (public channel feeds), and asks the
Claude API to draft the article from those documents only. Every sentence the model writes is tied to
the documents through the API's citations; the script turns them into links and marks any paragraph
without one. The draft goes to reports/recap/<week>.md; the weekly workflow opens a pull request with it,
and nothing is published until the editor merges it.

Usage:
  python archiver/recap.py [--week 2026-W49] [--dry-run] [--pr-body FILE]
    --week      ISO week to recap (default: the last full week before today, Eastern time)
    --dry-run   gather the sources and print the plan; no API call, nothing written
    --pr-body   write a summary for the pull request (sources, checks, cost) to FILE
Needs: ANTHROPIC_API_KEY (or another credential the anthropic SDK accepts) unless --dry-run.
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
MODEL = "claude-opus-5-5"
PRICE_IN, PRICE_OUT = 4.00, 20.00  # US$ per million tokens for MODEL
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
    (r"town meeting", "town-meetings"),
    (r"conservation of natural", "conservation-of-natural-resources-commission"),
    (r"fair rent", "fair-rent-commission"),
    (r"shellfish", "waterford-east-lyme-shellfish-commission"),
    (r"police", "police-commission"),
]
MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
     "november", "december"], 1)}

SYSTEM = """You write a weekly recap of the Town of East Lyme, Connecticut's public meetings for eastlyme.org, \
a resident-run archive of the Town's meeting records. Readers are residents who want to know what their boards \
and commissions did this week without reading every document.

Rules, all of them strict:
- Use only the documents provided. Do not add background, history, context or explanations from outside them, \
and do not guess at anything they leave out (outcomes, reasons, motives, vote counts, amounts, dates, names).
- Every factual sentence must be supported by a passage in the documents, so that it can be cited.
- An agenda only shows what a board planned to discuss. Never describe an agenda item as discussed, decided or \
approved; say it was "on the agenda" or "scheduled". Outcomes come only from minutes.
- If a meeting has an agenda but no minutes yet, say the minutes have not been posted yet.
- Neutral, factual tone, like a wire-service local news brief. No opinions, praise, criticism, adjectives of \
judgment ("controversial", "important", "heated"), or speculation about what will happen.
- Name people only as the documents name them, with the role the documents give them. Do not name members of \
the public who spoke; say "a resident" or "members of the public" instead.
- Keep motions and votes exact: who moved, the result, and the count when the minutes give it.
- Plain language. Spell out abbreviations on first use when the documents make their meaning clear.
- OCR text may contain errors. If a passage is too garbled to be sure what it says, leave it out.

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
correspondence lists) unless something notable happened."""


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
    return None


def find_videos(meetings: list[dict]) -> tuple[dict, list[str], list[str]]:
    """{(board, date): [video]} for the meetings, plus unmatched recent meeting videos and feed errors."""
    found, unmatched, errors = {}, [], []
    wanted = {(mt["board"], mt["date"]) for mt in meetings}
    dates = [mt["date"] for mt in meetings]
    for name, cid in CHANNELS.items():
        try:
            entries = fetch_feed(cid)
        except Exception as e:  # the recap still works without videos
            errors.append(f"{name} channel feed: {e}")
            continue
        for v in entries:
            p = parse_video(v["title"])
            if not p:
                continue
            slug, d, label = p
            v = dict(v, url=f"https://www.youtube.com/watch?v={v['id']}", label=label)
            if (slug, d) in wanted:
                found.setdefault((slug, d), []).append(v)
            elif dates and min(dates) <= d <= max(dates):
                unmatched.append(f"[{v['title']}]({v['url']})")
    return found, unmatched, errors


# ---------------------------------------------------------------- the draft

def sources(meetings: list[dict], nxt: list[dict], names: dict, monday: dt.date) -> tuple[list[dict], list[str]]:
    """Numbered sources (one per document) and notes about cut texts."""
    out, notes = [], []
    for group, mts in (("this week", meetings), ("next week", nxt)):
        for mt in mts:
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
                out.append({"doc": d, "link": UP + d["md"].relative_to(ROOT).as_posix().replace(" ", "%20"),
                            "title": f"{kind} — {board} — meeting {when} — {d['title']}", "text": text})
    return out, notes


def prompt(srcs: list[dict], meetings: list[dict], nxt: list[dict], names: dict, monday: dt.date, sunday: dt.date):
    blocks = [{"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": s["text"]},
               "title": s["title"], "citations": {"enabled": True}} for s in srcs]

    def lst(mts):
        rows = []
        for mt in mts:
            have = sorted({"agenda" if d["kind"] == "agendas" else "minutes" for d in mt["docs"]})
            rows.append(f"- {names.get(mt['board'], mt['board'])}{' (subcommittee)' if mt['sub'] else ''}, "
                        f"{day(mt['date'])}: {' and '.join(have)}")
        return "\n".join(rows) or "- none"
    blocks.append({"type": "text", "text":
                   f"Write the recap for the week of {day(monday)} to {day(sunday)}, {sunday.year}.\n\n"
                   f"Meetings to cover (with the documents available for each):\n{lst(meetings)}\n\n"
                   f"Meetings scheduled next week:\n{lst(nxt)}"})
    return blocks


def draft(blocks: list) -> tuple[list, dict]:
    import anthropic
    client = anthropic.Anthropic()
    with client.beta.messages.stream(
        model=MODEL,
        max_tokens=64000,
        thinking={"type": "adaptive"},
        output_config={"effort": "high"},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # if the model declines, the API reruns the request on a fallback model
        system=SYSTEM,
        messages=[{"role": "user", "content": blocks}],
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason == "refusal":
        sys.exit(f"The model declined to write the recap: {msg.stop_details}")
    if msg.stop_reason == "max_tokens":
        sys.exit("The recap was cut off at the output limit.")
    u = msg.usage
    usage = {"model": msg.model, "in": u.input_tokens + (u.cache_read_input_tokens or 0)
             + (u.cache_creation_input_tokens or 0), "out": u.output_tokens, "request_id": msg._request_id}
    return [b for b in msg.content if b.type == "text"], usage


def render(text_blocks: list, srcs: list[dict]) -> tuple[str, list[str], set]:
    """Markdown with a numbered source link after each cited passage; flags paragraphs with no citation."""
    num: dict = {}  # source index -> number shown to readers, in order of first use
    parts = []
    for b in text_blocks:
        parts.append(b.text)
        cites = []
        for c in (b.citations or []):
            i = getattr(c, "document_index", None)
            if i is None or not 0 <= i < len(srcs):
                continue
            n = num.setdefault(i, len(num) + 1)
            if n not in cites:
                cites.append(n)
        if cites:
            mark = "".join(f"[[{n}]]({srcs[i]['link']})" for i, n in sorted(num.items(), key=lambda x: x[1])
                           if n in cites)
            # keep the marker before a line break so it stays with its sentence
            stripped = parts[-1].rstrip("\n")
            parts[-1] = stripped + mark + parts[-1][len(stripped):]
    body = "".join(parts).strip()
    # "transfer [1]." -> "transfer.[1]": source numbers go after the punctuation that ends the passage
    body = re.sub(r"((?:\[\[\d+\]\]\([^)\s]*\))+)([.,;:])", r"\2\1", body)
    flagged, out = [], []
    for para in re.split(r"\n{2,}", body):
        lines = []
        for line in para.split("\n"):
            s = line.strip()
            is_claim = s and not s.startswith("#") and not re.fullmatch(r"[-*_]{3,}", s)
            if is_claim and "](" + UP not in s:
                flagged.append(s)
                line += " **⚠ No source cited: check or remove before merging.**"
            lines.append(line)
        out.append("\n".join(lines))
    return "\n\n".join(out), flagged, set(num)


def write_page(monday, sunday, body, srcs, used, meetings, nxt, videos, names, usage) -> str:
    wid = week_id(monday)
    L = [f"# This week in East Lyme: {span(monday)}", "",
         "> **Written automatically.** An AI model (Claude, by Anthropic) drafted this recap from the agendas and "
         "minutes linked in it; numbers in brackets link to the document each statement comes from. The site's "
         "editor checked the draft before publishing, but it can still contain mistakes. The Town's own records "
         "are the official source. Unofficial; not affiliated with the Town of East Lyme.", "",
         body, "", "## Documents and videos", "",
         "| Meeting | Agenda | Minutes | Video |", "|---|---|---|---|"]

    def row(mt):
        ag = [s for s in srcs if s["doc"] in mt["docs"] and s["doc"]["kind"] == "agendas"]
        mi = [s for s in srcs if s["doc"] in mt["docs"] and s["doc"]["kind"] == "minutes"]
        cell = lambda lst, none: " · ".join(f"[{'view' if len(lst) == 1 else s['doc']['title']}]({s['link']})"
                                            for s in lst) or none
        vids = videos.get((mt["board"], mt["date"]), [])
        vid = " · ".join(f"[watch]({v['url']})" for v in vids) or "—"
        name = names.get(mt["board"], mt["board"]) + (" (subcommittee)" if mt["sub"] else "")
        return f"| {name}, {mt['date']:%b} {mt['date'].day} | {cell(ag, '—')} | {cell(mi, 'not posted yet')} | {vid} |"
    L += [row(mt) for mt in meetings] + [row(mt) for mt in nxt]
    L += ["", "Videos are listed when the Town or the school district has posted a recording on YouTube. "
          "Meetings of other boards are not recorded.", "",
          f"_Drafted {dt.datetime.now(ET):%b} {dt.datetime.now(ET).day}, {dt.datetime.now(ET).year} by "
          f"`{usage.get('model', MODEL)}` from {len(srcs)} documents. "
          f"[All weekly recaps](README.md) · [Weekly digest for the same week](../digest/{wid}.md)._", ""]
    return "\n".join(L)


def write_index() -> None:
    rows = []
    for p in sorted(OUT.glob("20*-W*.md"), reverse=True):
        first = p.read_text(encoding="utf-8").splitlines()[0].lstrip("# ")
        rows.append(f"- [{first.replace('This week in East Lyme: ', 'Week of ')}]({p.name})")
    (OUT / "README.md").write_text("\n".join(
        ["# Weekly recaps", "",
         "A short article each week about what East Lyme's boards and commissions did, drafted automatically by "
         "an AI model from the meeting agendas and minutes in this archive and checked by the site's editor "
         "before it is published. Every statement links to the document it comes from. For the full list of "
         "documents posted each week, see the [weekly digests](../digest/README.md).", ""] + rows) + "\n",
        encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--week")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--pr-body")
    a = ap.parse_args()
    monday, sunday = week_bounds(a.week, dt.datetime.now(ET).date())
    wid = week_id(monday)
    names = board_names()
    meetings, nxt = gather(load_docs(), monday, sunday)
    if not meetings:
        print(f"{wid}: no meetings with documents; nothing to recap.")
        return 0
    srcs, notes = sources(meetings, nxt, names, monday)
    videos, unmatched, feed_errors = find_videos(meetings + nxt)
    chars = sum(len(s["text"]) for s in srcs)
    print(f"{wid} ({span(monday)}): {len(meetings)} meetings, {len(nxt)} next week, {len(srcs)} documents, "
          f"{chars:,} characters (~{chars // 4:,} tokens), {sum(map(len, videos.values()))} videos")
    for s in srcs:
        print(f"  {s['title'][:150]}")
    for n in notes + feed_errors:
        print("  note:", n)
    if a.dry_run:
        return 0
    text_blocks, usage = draft(prompt(srcs, meetings, nxt, names, monday, sunday))
    body, flagged, used = render(text_blocks, srcs)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{wid}.md").write_text(write_page(monday, sunday, body, srcs, used, meetings, nxt, videos, names, usage),
                                   encoding="utf-8")
    write_index()
    cost = usage["in"] / 1e6 * PRICE_IN + usage["out"] / 1e6 * PRICE_OUT
    print(f"Wrote reports/recap/{wid}.md: {usage['in']:,} tokens in, {usage['out']:,} out, about ${cost:.2f}")
    if a.pr_body:
        unused = [s["title"] for i, s in enumerate(srcs) if i not in used]
        P = [f"Automatic draft of the weekly recap for **{span(monday)}**. "
             f"**Merging this pull request publishes it** on eastlyme.org; close it to discard.", "",
             "Before merging, read it against the linked documents: every statement should match its source, "
             "agenda items must not be described as decided, and nothing should go beyond the documents. "
             "Edit the file in this branch to fix anything.", "",
             f"- Sources: {len(srcs)} documents from {len(meetings)} meetings this week and {len(nxt)} next week; "
             f"{len(used)} cited",
             f"- Model: `{usage['model']}`; {usage['in']:,} input and {usage['out']:,} output tokens, "
             f"about ${cost:.2f} (request `{usage['request_id']}`)", ""]
        if flagged:
            P += [f"### ⚠ {len(flagged)} passage(s) without a cited source", "",
                  "Marked in the text. Check each one against the documents, or remove it.", ""]
            P += [f"- {f[:200]}" for f in flagged] + [""]
        if unused:
            P += ["### Documents not cited", ""] + [f"- {t}" for t in unused] + [""]
        if unmatched:
            P += ["### Videos from these dates not matched to a meeting", ""] + [f"- {u}" for u in unmatched] + [""]
        if notes or feed_errors:
            P += ["### Notes", ""] + [f"- {n}" for n in notes + feed_errors] + [""]
        Path(a.pr_body).write_text("\n".join(P), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
