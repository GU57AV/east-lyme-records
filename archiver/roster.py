"""Board member roster read from the attendance lines of archived minutes.

Minutes usually open with "Present:" or "Members present:". This reads the names listed there (full
first and last names only; initials can't be matched to anything) and records, for each board, when
each person appears. Staff and guests ("Also present", "Staff") are left out. OCR errors mean a stray
name now and then, so a person needs two or more appearances on a board to count.
"""

from __future__ import annotations

import collections
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

START = re.compile(r"(?:(?:regular\s+)?members?\s+present|commissioners?\s+present|selectm[ae]n\s+present"
                   r"|board\s+members?\s+present|^\s*present)\s*:?", re.I | re.M)
STOP = re.compile(r"also\s+present|\babsent\b|staff\s*:|members?\s+absent|absent\s*:|excused|guests?\s*:|public\s*:"
                  r"|others?\s+present|in\s+attendance|call(?:ed)?\s+to\s+order|recording\s+secretary"
                  r"|ex[\s-]?officio|liaison|\b1\s*[.)]?\s+call|\bi\.\s|pledge", re.I)
ROLE = re.compile(r"\b(?:vice\s+chair(?:man|woman|person)?|chair(?:man|woman|person)?|secretary|treasurer"
                  r"|alternates?|alt\.|members?|commissioners?|selectm[ae]n|first|deputy|via\s+zoom"
                  r"|via\s+phone|by\s+phone|remotely|present|ex\s+officio|mr\.|mrs\.|ms\.|dr\.)\b", re.I)
NAME = re.compile(r"\b([A-Z][a-z]{1,15}(?:\s[A-Z]\.)?\s(?:Mc|Mac|O'|D'|De|Di|Van\s|St\.\s?)?[A-Z][a-z]{2,20}"
                  r"(?:-[A-Z][a-z]{2,20})?)\b")
NOT_NAMES = {"East Lyme", "Town Hall", "Public Safety", "Zoom Meeting", "Regular Meeting", "Special Meeting",
             "Board Members", "Town Meeting", "Police Commission", "Planning Commission", "Zoning Commission",
             "Main Street", "Pennsylvania Avenue", "Community Center", "High School", "Public Hearing"}


def attendance(text: str) -> str:
    i = text.find("```text")
    head = text[i:i + 4000] if i >= 0 else text[:4000]
    m = START.search(head)
    if not m:
        return ""
    seg = head[m.end():m.end() + 700]
    s = STOP.search(seg)
    return seg[:s.start()] if s else seg


def names(seg: str) -> list[str]:
    seg = ROLE.sub(" ", seg)
    seg = re.sub(r"\(\s*[\d:.\s]*(?:a\.?m\.?|p\.?m\.?)?\s*\)", " ", seg)  # arrival times
    seg = re.sub(r"[;,&]|\band\b", " , ", seg)
    out = []
    for part in seg.split(","):
        for n in NAME.findall(" ".join(part.split())):
            if n not in NOT_NAMES:
                out.append(n)
    return out


def build(min_seen: int = 3, since: str = "2022-01-01") -> dict:
    seen = collections.defaultdict(lambda: collections.defaultdict(list))
    for md in (ROOT / "records").glob("*/*/*/minutes/*.md"):
        board = md.relative_to(ROOT / "records").parts[0]
        date = md.name[:10]
        if not re.match(r"\d{4}-\d{2}-\d{2}", date) or date < since:
            continue
        for n in set(names(attendance(md.read_text(errors="ignore")))):
            seen[n][board].append(date)
    roster = {}
    for n, boards in seen.items():
        keep = {b: {"first": min(d), "last": max(d), "count": len(d)} for b, d in boards.items() if len(d) >= min_seen}
        if keep:
            roster[n] = keep
    return roster



SUFFIX = re.compile(r",?\s+(?:jr|sr|ii|iii|iv|v|esq|phd|md)\.?$", re.I)


def key(name: str) -> str:
    """'Norman B. Peck III' -> 'Norman Peck': the form the minutes roster and the registry lookup use."""
    n = SUFFIX.sub("", " ".join(name.replace("\u00a0", " ").split()))
    parts = [p for p in n.split() if not re.fullmatch(r"[A-Z]\.?", p)]
    return f"{parts[0]} {parts[-1]}" if len(parts) >= 2 else n


def official(since: str = "2022-01-01", fallback: bool = True) -> dict:
    """Roster from the Town's official membership records (reports/membership.json, see membership.py):
    each person's appointments to each archived board, as date spans. Boards with no official list
    (e.g. committees not on the membership site) fall back to the minutes attendance roster when
    fallback is set. Town meetings are left out: every elector may attend and vote."""
    import datetime as _dt
    path = ROOT / "reports" / "membership.json"
    if not path.exists():
        return build()
    data = json.loads(path.read_text())
    today = _dt.date.today().isoformat()
    slugs = collections.defaultdict(list)
    for slug, t in data.get("town_pages", {}).items():
        if t.get("onboard_id") and slug != "town-meetings":
            slugs[t["onboard_id"]].append(slug)
    out = collections.defaultdict(dict)
    for person in data.get("history", []):
        name = key(person["name"])
        for a in person["appointments"]:
            for slug in slugs.get(a.get("board_id"), []):
                start = a.get("start") or since
                end = min(a.get("end") or today, today)
                if end < since:
                    continue
                cur = out[name].get(slug)
                lo = min(start, cur["first"]) if cur else start
                hi = max(end, cur["last"]) if cur else end
                out[name][slug] = {"first": max(lo, since), "last": hi, "count": 0,
                                   "source": "official"}
    if fallback:
        mapped = {s for v in slugs.values() for s in v} | {"town-meetings"}
        for name, boards in build(since=since).items():
            for slug, span in boards.items():
                if slug not in mapped:
                    out[name].setdefault(slug, {**span, "source": "minutes"})
    return {k: v for k, v in out.items() if v}

if __name__ == "__main__":
    r = build()
    print(len(r), "people")
    by_board = collections.Counter(b for v in r.values() for b in v)
    for b, c in by_board.most_common():
        print(f"{c:4} {b}")
    (ROOT / "state").mkdir(exist_ok=True)
    print(json.dumps(dict(list(sorted(r.items()))[:15]), indent=1)[:2500])
