"""Potential conflicts of interest: starting points (unverified).

For each person named in the attendance lines of a board's minutes (see roster.py), this looks the
name up in the Connecticut Business Registry on data.ct.gov (principals and agents), keeps businesses
whose registry record ties that person or the business to East Lyme or Niantic, and searches that
board's agendas, minutes and notices for the business's name while the person served. Each hit is
listed with the document, a short note on what the surrounding text suggests, and whether the minutes record a recusal that day.

Nothing here is reviewed or verified. A name match can be a different person; a business name in an
agenda can be a different business, a former role, or an item the member had no stake in. The report
says so at the top. Home addresses from the registry are used only to filter to East Lyme and are never
written out.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import family  # noqa: E402
import roster  # noqa: E402
import opencorporates  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
API = "https://data.ct.gov/resource/{}.json"
PRINCIPALS, AGENTS, MASTER = "ka36-64k6", "qh2m-n44y", "n7gp-d28j"
UA = {"User-Agent": "east-lyme-records affiliations check (+https://github.com/GU57AV/east-lyme-records)"}
LOCAL = re.compile(r"\b(?:EAST\s+LYME|NIANTIC|FLANDERS)\b|\b0633[3]\b|\b06357\b", re.I)
REPO_BLOB = "https://github.com/GU57AV/east-lyme-records/blob/main/"
NICK = {"dan": ["daniel"], "bill": ["william"], "will": ["william"], "jim": ["james"], "norm": ["norman"],
        "deb": ["deborah", "debra"], "debbie": ["deborah", "debra"], "rich": ["richard"], "rick": ["richard"],
        "tony": ["anthony"], "dave": ["david"], "mike": ["michael"], "terry": ["terence", "theresa"],
        "kate": ["katherine", "kathryn"], "kathy": ["katherine", "kathleen"], "cathy": ["catherine"],
        "bob": ["robert"], "rob": ["robert"], "joe": ["joseph"], "tom": ["thomas"], "chris": ["christopher"],
        "steve": ["steven", "stephen"], "ed": ["edward"], "jeff": ["jeffrey"], "pat": ["patrick", "patricia"],
        "sue": ["susan"], "liz": ["elizabeth"], "beth": ["elizabeth"], "ron": ["ronald"], "don": ["donald"],
        "ken": ["kenneth"], "larry": ["lawrence"], "matt": ["matthew"], "nick": ["nicholas"], "greg": ["gregory"],
        "jerry": ["gerald"], "andy": ["andrew"], "pete": ["peter"], "sam": ["samuel"], "ben": ["benjamin"],
        "al": ["albert", "alan"], "fred": ["frederick"], "jack": ["john"], "peggy": ["margaret"], "ann": ["anne"]}
SUFFIX = re.compile(r"\b(?:l\.?\s?l\.?\s?c|inc|incorporated|corp|corporation|co|company|ltd|limited|llp|lp|pc|p\.c"
                    r"|pllc|the|of|and|&)\b\.?", re.I)
GENERIC = {"east lyme", "niantic", "flanders", "connecticut", "holdings", "properties", "property", "realty",
           "real estate", "construction", "management", "enterprises", "group", "associates", "services",
           "development", "investments", "partners", "consulting", "trust", "family", "home", "homes",
           "builders", "contracting", "landscaping", "design", "solutions"}


def get(ds: str, params: dict) -> list[dict]:
    for attempt in range(3):
        try:
            r = requests.get(API.format(ds), params=params, headers=UA, timeout=60)
            if r.ok:
                time.sleep(0.4)
                return r.json()
        except requests.RequestException:
            pass
        time.sleep(3 * (attempt + 1))
    return []


def soql(s: str) -> str:
    return s.replace("'", "''").upper()


def registry_rows(people: dict) -> dict:
    """All principal and agent rows for the roster's last names, fetched in batches: {LASTNAME: [hit]}."""
    lasts = sorted({p.split()[-1].upper() for p in people})
    out = {}
    for ds, role in ((PRINCIPALS, "principal"), (AGENTS, "agent")):
        for i in range(0, len(lasts), 40):
            batch = ", ".join(f"'{soql(x)}'" for x in lasts[i:i + 40])
            offset = 0
            while True:
                rows = get(ds, {"$where": f"upper(lastname) in ({batch})", "$limit": 5000, "$offset": offset})
                for row in rows:
                    out.setdefault(str(row.get("lastname", "")).upper(), []).append(
                        {"role": role, "row": row,
                         "business": row.get("business_key") if ds == AGENTS else row.get("business_id")})
                if len(rows) < 5000:
                    break
                offset += 5000
        print(f"  {role} rows fetched", flush=True)
    return out


def lookup(person: str, rows: dict) -> list[dict]:
    first, last = person.split()[0], person.split()[-1]
    firsts = {first.lower(), *NICK.get(first.lower(), [])}
    return [h for h in rows.get(last.upper(), [])
            if any(str(h["row"].get("firstname", "")).lower().startswith(f) for f in firsts)]


def business(bid: str, cache: dict) -> dict | None:
    if bid in cache:
        return cache[bid]
    rows = get(MASTER, {"id": bid, "$limit": 1})
    cache[bid] = rows[0] if rows else None
    return cache[bid]


def core_name(name: str) -> str:
    n = re.sub(r"[^\w&' -]", " ", name)
    n = " ".join(SUFFIX.sub(" ", n).split())
    return n


# "Cranberry Meadow Brook", "25 Chesterfield Road": a place, not the business of the same name
PLACE = re.compile(r"\s*(?:brook|river|pond|road|rd|street|st|lane|ln|avenue|ave|drive|dr|way|preserve|trail|park"
                   r"|beach|cove|hill|farm\s+road)\b", re.I)
BOARD_WORDS = None


def board_cores() -> set[str]:
    global BOARD_WORDS
    if BOARD_WORDS is None:
        cfg = json.loads((ROOT / "config.json").read_text())
        BOARD_WORDS = {" ".join(re.sub(r"(?i)^east lyme\s+", "", b["name"]).lower().split()) for b in cfg["boards"]}
    return BOARD_WORDS


def skip_core(core: str, person: str) -> bool:
    """A business named after the member matches every document they sign; one named like a Town body
    (e.g. a nonprofit called the Niantic River Watershed Committee) matches every mention of that body."""
    words = {w.lower() for w in core.split()}
    own = {w.lower() for w in person.split()}
    if words and words <= own | {"&", "sons", "son"}:
        return True
    c = " ".join(core.lower().split())
    return any(c == b or c.endswith(b) or b.endswith(c) for b in board_cores())


def name_pattern(core: str) -> re.Pattern | None:
    words = core.split()
    if not words or core.lower() in GENERIC:
        return None
    if len(words) == 1 and (len(core) < 7 or core.lower() in GENERIC):
        return None
    if all(w.lower() in GENERIC for w in words):
        return None
    pat = r"\s+(?:&|and)?\s*".join(re.escape(w) for w in words)
    return re.compile(rf"\b{pat}\b", re.I)


def docs_by_board() -> dict:
    out = {}
    for md in (ROOT / "records").glob("*/*/*/*/*.md"):
        rel = md.relative_to(ROOT / "records").parts
        if rel[-1] in ("INDEX.md", "README.md") or not re.match(r"\d{4}-\d{2}-\d{2}", md.name):
            continue
        text = md.read_text(errors="ignore")
        i = text.find("```text")
        out.setdefault(rel[0], []).append((md.name[:10], md, text[i:] if i >= 0 else text))
    return out


def recusal_index() -> list[dict]:
    p = ROOT / "reports" / "recusals.json"
    try:
        data = json.loads(p.read_text())
        return data if isinstance(data, list) else data.get("entries", [])
    except Exception:
        return []


def recused(recusals, board: str, date: str, person: str) -> bool:
    last = person.split()[-1].lower()
    return any(r.get("board") == board and r.get("date") == date and last in " ".join(r.get("members", [])).lower()
               for r in recusals)


def boards_names() -> dict:
    cfg = json.loads((ROOT / "config.json").read_text())
    return {b["slug"]: b["name"] for b in cfg["boards"]}


def run():
    people = roster.official()
    names = boards_names()
    docs = docs_by_board()
    recusals = recusal_index()
    cache, matches, affiliated, checked = {}, [], 0, 0
    rows = registry_rows(people)
    oc = opencorporates.affiliations(people)
    for person, boards in sorted(people.items()):
        checked += 1
        if checked % 25 == 0:
            print(f"  {checked}/{len(people)} names checked, {len(matches)} matches so far", flush=True)
        local = {}
        for h in lookup(person, rows):
            row, bid = h["row"], h["business"]
            if not bid:
                continue
            b = business(bid, cache)
            if not b:
                continue
            addr = " ".join(str(v) for k, v in {**row, **b}.items() if re.search(r"city|zip|address|street", k))
            if not LOCAL.search(addr):
                continue  # ties to East Lyme/Niantic only; the address itself is never written out
            local.setdefault(bid, {"business": b.get("name"), "status": b.get("status"),
                                   "account": b.get("accountnumber"), "roles": set()})["roles"].add(h["role"])
        for h in oc.get(person, []):
            if h.get("end_date") or not h.get("business"):
                continue
            k = "oc:" + (h.get("company_url") or h["business"])
            local.setdefault(k, {"business": h["business"], "status": None, "account": None,
                                 "source": "OpenCorporates", "source_url": h.get("company_url"),
                                 "jurisdiction": h.get("jurisdiction"), "roles": set()})["roles"].add(
                (h.get("position") or "officer").lower())
        if local:
            affiliated += 1
        for bid, info in local.items():
            core = core_name(info["business"] or "")
            pat = None if skip_core(core, person) else name_pattern(core)
            if not pat:
                continue
            for board, span in boards.items():
                lo = (dt.date.fromisoformat(span["first"]) - dt.timedelta(days=365)).isoformat()
                hi = (dt.date.fromisoformat(span["last"]) + dt.timedelta(days=365)).isoformat()
                for date, md, text in docs.get(board, []):
                    if not (lo <= date <= hi):
                        continue
                    m = next((x for x in pat.finditer(text) if not PLACE.match(text, x.end())), None)
                    if not m:
                        continue
                    ex = " ".join(text[max(0, m.start() - 160):m.end() + 160].split())
                    matches.append({
                        "board": board, "board_name": names.get(board, board), "member": person,
                        "member_seen": f"{span['first']} to {span['last']}", "business": info["business"],
                        "business_status": info["status"], "registry_account": info["account"],
                        "registry_roles": sorted(info["roles"]), "date": date,
                        "source": info.get("source", "CT Business Registry"), "source_url": info.get("source_url"),
                        "jurisdiction": info.get("jurisdiction"),
                        "document": str(md.relative_to(ROOT)), "excerpt": ex,
                        "recusal_recorded": recused(recusals, board, date, person),
                    })
    shared, stated = family.leads(people, docs)
    for x in shared + stated:
        x["board_name"] = names.get(x["board"], x["board"])
    write(matches, checked, affiliated, shared, stated)
    print(f"{checked} names checked, {affiliated} with East Lyme registry ties, {len(matches)} document matches")


ROLE_WORDS = {"agent": "registered agent", "principal": "a principal (owner, officer or member)"}
ACTION = re.compile(r"\b(?:applica(?:nt|tion)|petition(?:er)?|permit|variance|special\s+permit|site\s+plan|motion|moved"
                    r"|second(?:ed)?|vot(?:e|ed|ing)|approv(?:e|ed|al)|den(?:y|ied)|award(?:ed)?|contract|bid|rfp|proposal"
                    r"|invoice|payment|paid|purchase|quote|lease|license|fund(?:s|ing|ed)?|appropriat\w*)\b", re.I)


LABELS = {
    "venue": "Meeting place or address; likely not a conflict",
    "report": "Member's own report; an open disclosure",
    "action": "Near a vote, application, contract or payment; check",
    "unclear": "Context unclear; read the document",
}


def context(m: dict) -> str:
    """venue | report | action | unclear, from the words around the business name."""
    ex = m["excerpt"]
    last = m["member"].split()[-1]
    pat = name_pattern(core_name(m["business"] or ""))
    hit = pat.search(ex) if pat else None
    before = ex[max(0, hit.start() - 100):hit.start()] if hit else ""
    if hit and re.search(r"(?:location|meeting|held|meet)\b[^.]{0,80}(?:\bat|\(|:)\s*$", before, re.I):
        return "venue"
    if re.search(rf"\b(?:Mr|Mrs|Ms|Dr)\.?\s+{re.escape(last)}\b.{{0,40}}\b(?:report|update|present|shar|note|explain)",
                 ex, re.I | re.S):
        return "report"
    if ACTION.search(ex):
        return "action"
    return "unclear"


def explain(m: dict) -> str:
    """A plain-language note on why this was flagged and what the surrounding text suggests."""
    roles = " and ".join(ROLE_WORDS.get(r, r) for r in m["registry_roles"])
    biz = m["business"].rstrip(".") if m["business"] else ""
    src = ("OpenCorporates (" + (m.get("jurisdiction") or "another jurisdiction") + ")"
           if m.get("source") == "OpenCorporates" else "the state business registry")
    why = (f"Flagged because {src} lists {m['member']} as {roles} of {biz}, "
           f"and that name appears in this {m['board_name'].replace('East Lyme ', '')} document.")
    ctx = {
        "venue": "The business is named as the meeting place or an address, not as a matter before the board, so "
                 "this is likely not a conflict.",
        "report": "The member appears to mention the business in their own report, which is an open disclosure. It "
                  "matters only if the board acts on something that benefits the business and the member takes part.",
        "action": "The business appears near an application, vote, contract, payment or funding. Check whether the "
                  "board acted on it and whether the member took part or stepped aside.",
        "unclear": "The surrounding text doesn't show why the business is mentioned; read the document.",
    }[context(m)]
    rec = " A recusal by the member is recorded for that meeting." if m["recusal_recorded"] else ""
    return f"{why} {ctx}{rec}"

def write(matches: list[dict], checked: int, affiliated: int, shared=(), stated=()):
    now = dt.datetime.now(dt.timezone.utc)
    matches.sort(key=lambda m: (m["date"], m["board"], m["member"]), reverse=True)
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "conflicts.json").write_text(json.dumps(
        {"updated_utc": now.isoformat(timespec="seconds"), "unverified": True, "matches": [{**m, "context": context(m), "why": explain(m)} for m in matches],
         "shared_surnames": [{k: v for k, v in x.items() if k not in ("party", "excerpt")} for x in shared], "stated_family_ties": list(stated)}, indent=1) + "\n")
    lines = [
        "# Potential conflicts of interest: starting points",
        "",
        "> **Caution: not confirmed.** This information has not been reviewed, verified or confirmed. It is purely a",
        "> lead for potential investigation before anything can be confirmed, not a finding that any conflict exists.",
        "> It is generated automatically: a name match may be a different person with the same name, a business name",
        "> may refer to a different business or a past role, and a shared last name usually means nothing at all.",
        "> Check the registry entry and the document before drawing any conclusion.",
        "",
        f"_Updated {now.strftime('%b %d, %Y')}. {checked} board members checked; "
        f"{affiliated} have a Connecticut Business Registry record tied to East Lyme or Niantic; "
        f"{len(matches)} document mentions found._",
        "",
        "**How it works.** Names are the board's appointed members since 2022, from the Town's official membership",
        "records ([directory](directory.md)); meeting attendees, applicants and staff are not checked as members.",
        "Committees with no official list fall back to the attendance lines of their minutes. Each name is looked up as a principal or",
        "agent in the [Connecticut Business Registry](https://data.ct.gov/d/ka36-64k6), keeping only businesses whose",
        "registry record ties the person or the business to East Lyme or Niantic. Each business name is then searched",
        "in that board's agendas, minutes and notices from a year before to a year after the person's term.",
        "Registry home addresses are used only for that filter and are not shown. For what the rules require, see the",
        "Town's Code of Ethics (§ 35.18) and the [recusal list](recusals.md).",
        "",
        "Officer records from other states come from [OpenCorporates](https://opencorporates.com) when an API token is",
        "configured (Connecticut is left to the state registry), under the Open Database Licence; only records with an",
        "East Lyme or Niantic address are kept, and members are checked a few dozen a week.",
        "",
    ]
    if not matches:
        lines.append("No document mentions found.")
    else:
        lines += ["| Date | Board | Member | Registry business (role) | What the text suggests | Recusal recorded that day | Document |",
                  "|---|---|---|---|---|---|---|"]
        for m in matches:
            acct = f" #{m['registry_account']}" if m.get("registry_account") else ""
            if m.get("source") == "OpenCorporates":
                acct = f" ([OpenCorporates]({m['source_url']}))" if m.get("source_url") else " (OpenCorporates)"
            status = f", {m['business_status']}" if m.get("business_status") else ""
            lines.append(f"| {m['date']} | {m['board_name']} | {m['member']} | {m['business']}{acct} "
                         f"({'/'.join(m['registry_roles'])}{status}) | {LABELS[context(m)]} | {'Yes' if m['recusal_recorded'] else 'No'} | "
                         f"[text]({REPO_BLOB}{m['document']}) |")
    lines += ["", "## Same last name as a current member", "",
              "Meetings since 2024 where an applicant, owner or petitioner named in the board's agenda or minutes",
              "shares a last name with a member who attended that board in its latest 12 months of minutes. The other",
              "party is not named here (see the linked document). Very common surnames are skipped. **Most of these are",
              "likely coincidences.** A shared name says nothing about a relationship; it is only a prompt to check.", ""]
    if shared:
        lines += ["| Date | Board | Member | Lead | Document |", "|---|---|---|---|---|"]
        for x in sorted(shared, key=lambda x: x["date"], reverse=True):
            lead = ("A party on this agenda has the same full name as the member (possibly the member)"
                    if x["same_full_name"] else
                    "A party on this agenda shares the member's last name. Possible family relationship; not confirmed")
            lines.append(f"| {x['date']} | {x['board_name']} | {', '.join(x['members'])} | {lead} | "
                         f"[text]({REPO_BLOB}{x['document']}) |")
    else:
        lines.append("None found.")
    lines += ["", "## Family ties stated in the minutes", "",
              "Sentences in minutes since 2022 where a recusal, abstention or disclosure mentions a spouse, child,",
              "sibling, parent, in-law or other relative. These are the minutes' own words.", ""]
    if stated:
        for x in sorted(stated, key=lambda x: x["date"], reverse=True):
            lines.append(f"- **{x['date']}, {x['board_name']}:** \"{x['statement']}\" ([minutes]({REPO_BLOB}{x['document']}))")
    else:
        lines.append("None found.")
    lines += ["", "To report an error, open an issue on this repository."]
    (ROOT / "reports" / "conflicts.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    run()
