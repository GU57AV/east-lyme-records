"""Grants to organizations: money the Town of East Lyme (its boards, funds and town meetings) granted,
donated or awarded to outside organizations, as recorded in the minutes, for the website's grant calculator.

Three steps, like recap.py and budget.py, with Claude (a Claude Code scheduled task) in the middle:

  brief    finds passages in minutes that mention money going to an organization, in minutes not yet
           read (newest first, up to --max-chars), and writes a brief with each passage numbered [P1], [P2], ...
  (Claude reads the brief and writes one JSON record per grant, each with an exact quote from the passage.)
  apply    checks every record: the quote must appear word for word in the minutes, and the amount and the
           recipient's name must appear in the quote. Records that pass are added to reports/grants/grants.json;
           the rest are listed for the editor. The minutes read are noted in reports/grants/read.json so they
           aren't read again. Writes reports/grants/README.md and a description for the pull request.
  affiliates  looks each recipient up in the Connecticut Business Registry (data.ct.gov) and saves its listed
           principals (officers, directors, members) to reports/grants/affiliates.json, marking anyone who is or
           was on a Town board or commission (reports/membership.json). Home addresses are never saved. Run by
           the archive workflow, which can reach data.ct.gov.

Exit codes of "brief": 0 brief written, 3 nothing left to read.

Usage:
  python archiver/grants.py brief [--out grants-brief.md] [--max-chars 250000]
  python archiver/grants.py apply --brief grants-brief.md --records grants-records.json [--pr-body pr.md]
  python archiver/grants.py affiliates
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from recap import ROOT, UP, board_names, doc_text, load_docs  # noqa: E402

OUT = ROOT / "reports" / "grants"
DATA, READ, AFF = OUT / "grants.json", OUT / "read.json", OUT / "affiliates.json"
MONEY = r"\$\s?\d[\dOo,]*(?:\.\d\d)?"
CUE = re.compile(
    r"(?i)(?:grant|donat|contribut|award|allocat|disburs|sponsor|stipend|subsid|in support of|to support|"
    r"funding (?:request|for)|request(?:ed|s)? (?:for )?funding|non-?profit|cannabis|ARPA|American Rescue|"
    r"outside agenc|community (?:grant|investment|organization)|scholarship)")
WINDOW = 1000

RULES = """You are extracting grants to organizations from the minutes of the Town of East Lyme, Connecticut's \
boards, commissions and town meetings, for a public grant calculator on eastlyme.org.

What counts: money the Town, one of its boards or funds (for example cannabis revenue, ARPA / American Rescue \
Plan funds, the general fund), or a town meeting granted, donated, awarded, allocated or appropriated TO an \
outside organization: a nonprofit, community group, association, club, business, church, fire company, \
library association or similar. Include school groups only when they are separate organizations (a PTO, a \
booster club), not the school district itself.

What does not count: money the Town receives (state or federal grants to the Town), payments for goods or \
services under a contract or purchase, money moved between Town departments or accounts, the Town's own \
projects, dues or assessments to regional agencies, tax abatements, and grants that are only mentioned, \
proposed or requested but not acted on (record those only if a vote or award is recorded, with the action).

For each grant in the passages, write one JSON object:
  {"p": "P12", "recipient": "Niantic Bay Yacht Club", "amount": 2500, "purpose": "...", "fund": "...",
   "action": "approved", "body": "Board of Selectmen", "date": "2025-03-05", "quote": "..."}
- "p": the passage number it came from.
- "recipient": the organization's name as the passage gives it, without "the" in front.
- "amount": the dollar amount as a number, exactly as written in the quote. If one motion covers several \
recipients with separate amounts, write one object per recipient.
- "purpose": a few neutral words from the passage on what it is for ("" if not stated).
- "fund": where the money comes from if the passage says (e.g. "cannabis revenue fund", "ARPA"), else "".
- "action": one of "approved" (a vote passed), "awarded" (announced as given), "recommended" (a board \
recommended it to another body that decides), "paid" (reported as paid out), "denied" (a vote failed).
- "body": which board or meeting acted, from the passage's header.
- "date": the meeting date from the passage's header (YYYY-MM-DD).
- "quote": an EXACT, contiguous excerpt from the passage, copied character for character (keep its spelling \
and OCR errors), that contains both the recipient's name and the amount. 300 characters at most.

Rules: only what the passages say; nothing from outside them. If the text is too garbled to be sure of the \
recipient or the amount, leave that grant out. Don't name individual people as recipients. Write the whole \
answer as one JSON array to the file named in your instructions, and nothing else in that file."""


def norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def passages(text: str) -> list[str]:
    """Windows around money near a cue word, merged where they overlap."""
    t = norm_ws(text)
    spans = []
    for m in re.finditer(MONEY, t):
        lo, hi = max(0, m.start() - 250), min(len(t), m.end() + 250)
        if CUE.search(t[lo:hi]):
            spans.append([max(0, m.start() - WINDOW // 2), min(len(t), m.end() + WINDOW // 2)])
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [t[a:b] for a, b in merged]


# ---------------------------------------------------------------- brief

def brief(out: Path, max_chars: int) -> int:
    done = set(load_json(READ, {}).get("read", []))
    names = board_names()
    docs = [d for d in load_docs() if d["kind"] == "minutes"]
    docs.sort(key=lambda d: d["date"], reverse=True)
    ps, used, read, seen_text = [], 0, [], set()
    for d in docs:
        rel = d["md"].relative_to(ROOT).as_posix()
        if rel in done:
            continue
        text = doc_text(d["md"])
        h = hashlib.sha1(norm_ws(text).encode()).hexdigest()
        found = [] if h in seen_text else passages(text)  # signed and unsigned copies of the same minutes
        seen_text.add(h)
        size = sum(len(p) for p in found)
        if found and used + size > max_chars and ps:
            break
        read.append(rel)
        used += size
        for p in found:
            ps.append({"n": f"P{len(ps) + 1}", "md": rel, "board": names.get(d["board"], d["board"]),
                       "date": d["date"].isoformat(), "title": d["title"], "text": p})
    if not read:
        print("All minutes have been read.")
        return 3
    fence = "`" * 3
    L = ["# Brief: grants to organizations in East Lyme minutes", "", "## Rules", "", RULES, "",
         f"## Passages ({len(ps)} from {len(read)} sets of minutes)", ""]
    for p in ps:
        L += [f"### [{p['n']}] {p['board']}, meeting {p['date']}: {p['title']}", "", fence + "text",
              p["text"].replace(fence, "'''"), fence, ""]
    out.write_text("\n".join(L), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps({"read": read, "passages": [
        {k: p[k] for k in ("n", "md", "board", "date", "title")} for p in ps]}, indent=1), encoding="utf-8")
    span = f"{docs[-1]['date']}" if docs else ""
    print(f"{len(ps)} passages from {len(read)} sets of minutes ({used:,} characters). Brief: {out}")
    return 0


# ---------------------------------------------------------------- apply

def ocr_digits(q: str) -> str:
    """Amounts as OCR prints them: '$5O,OOO' -> '$50,000', '$1l,500' -> '$11,500', '$ 2,500' -> '$2,500'."""
    q = q.replace("$ ", "$")
    return re.sub(r"\$[\dOoIl,.]+", lambda m: m.group(0).translate(str.maketrans("OoIl", "0011")), q)


def amount_forms(v: float) -> list[str]:
    i = int(round(v))
    out = [f"{i:,}", str(i)]
    if abs(v - i) > 0.001:
        out = [f"{v:,.2f}", f"{v:.2f}"]
    return out


def key_words(name: str) -> list[str]:
    stop = {"the", "of", "and", "inc", "for", "east", "lyme", "niantic", "association", "club", "society", "fund",
            "foundation", "committee", "center", "council", "llc", "corp", "co", "a"}
    return [w for w in re.findall(r"[a-z0-9']{3,}", name.lower()) if w not in stop] or \
        re.findall(r"[a-z0-9']{3,}", name.lower())


def org_key(name: str) -> str:
    n = re.sub(r"(?i)\b(the|inc|incorporated|llc|corp|corporation|co)\b\.?", " ", name)
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", n.lower()).split())


# OCR misreadings in organization names. Fixed in the recipient's name only: the quote stays as the minutes print it.
NAME_FIXES = [(re.compile(r"\bEastem\b"), "Eastern")]

# Names the minutes write differently (abbreviations, variants) -> one name, so totals combine and the
# Business Registry lookup finds the organization. Keyed by org_key of the name as written.
ALIASES = {
    "nlhhc": "New London Homeless Hospitality Center",
    "nl homeless hospitality center": "New London Homeless Hospitality Center",
    "tvcca": "Thames Valley Council for Community Action",
    "ucfs": "United Community and Family Services",
    "main street organization": "Niantic Main Street",
    "shoreline kitchen and food pantry": "Shoreline Soup Kitchens and Pantries",
    "sexual assault crisis center of eastern ct": "Sexual Assault Crisis Center of Eastern Connecticut",
}


# Records removed by the editor (with the reason), so a later re-read never adds them back.
EXCLUDED = {
    "8956f17ca8b7": "Apr 7, 2025: a passing remark about past ARPA funding to Niantic Main Street, not an award",
    "b588ca94e949": "Apr 7, 2025: a passing remark about past ARPA funding to Niantic Main Street, not an award",
}

# Business Registry search terms for names the minutes shorten or word differently (a reasonable guess at
# the registered name). Terms listed here are also searched statewide, whatever their length.
REGISTRY_TERMS = {
    "safe futures": "SAFE FUTURES",                     # Safe Futures, Inc. (New London)
    "pollinator pathways": "POLLINATOR PATHWAY",        # registered names use the singular
    "care and share": "CARE%SHARE%EAST LYME",           # Care & Share of East Lyme
    "el police cadets": "EAST LYME POLICE%CADET",
    "sec tv": "SOUTHEASTERN CONNECTICUT TELEVISION",
    "vfw": "VETERANS OF FOREIGN WARS%NIANTIC",
    "american legion": "AMERICAN LEGION%NIANTIC",
}


def clean_name(name: str) -> str:
    for pat, rep in NAME_FIXES:
        name = pat.sub(rep, name)
    return ALIASES.get(org_key(name), name)


def apply(brief_path: Path, records_path: Path, pr_path: Path | None) -> int:
    meta = json.loads(brief_path.with_suffix(".json").read_text(encoding="utf-8"))
    by_p = {p["n"]: p for p in meta["passages"]}
    try:
        recs = json.loads(records_path.read_text(encoding="utf-8"))
        assert isinstance(recs, list)
    except (ValueError, AssertionError) as e:
        print(f"Could not read the records: {e}")
        return 1
    data = load_json(DATA, {"grants": []})
    have = {g["id"] for g in data["grants"]}
    ok, rejected = [], []
    texts = {}
    for r in recs:
        why = None
        p = by_p.get(str(r.get("p", "")))
        try:
            amount = float(str(r.get("amount", "")).replace(",", "").replace("$", ""))
        except ValueError:
            amount = 0
        quote = norm_ws(str(r.get("quote", "")))
        recip = norm_ws(str(r.get("recipient", "")))
        if not p:
            why = "unknown passage"
        elif amount <= 0 or not recip or not quote:
            why = "missing recipient, amount or quote"
        else:
            if p["md"] not in texts:
                texts[p["md"]] = norm_ws(doc_text(ROOT / p["md"]))
            if quote not in texts[p["md"]]:
                why = "quote not found word for word in the minutes"
            elif not any(re.search(r"(?<![\d,])" + re.escape(f) + r"(?![\d])", ocr_digits(quote))
                         for f in amount_forms(amount)):
                why = f"amount {amount:,.2f} not in the quote"
            elif not any(w in quote.lower() for w in key_words(recip)):
                why = "recipient's name not in the quote"
            elif r.get("action") not in ("approved", "awarded", "recommended", "paid", "denied"):
                why = f"unknown action {r.get('action')!r}"
        if why:
            rejected.append((r, why))
            continue
        gid = hashlib.sha1(f"{p['md']}|{org_key(recip)}|{amount:.2f}|{quote[:80]}".encode()).hexdigest()[:12]
        if gid in have or gid in EXCLUDED:
            continue
        have.add(gid)
        name = clean_name(recip)
        ok.append({"id": gid, "recipient": name, "org": org_key(name), "amount": amount,
                   "purpose": norm_ws(str(r.get("purpose", ""))), "fund": norm_ws(str(r.get("fund", ""))),
                   "action": r["action"], "body": p["board"], "date": p["date"], "md": p["md"],
                   "title": p["title"], "quote": quote})
    data["grants"] = sorted(data["grants"] + ok, key=lambda g: (g["date"], g["recipient"]), reverse=True)
    OUT.mkdir(parents=True, exist_ok=True)
    DATA.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    read = load_json(READ, {"read": []})
    read["read"] = sorted(set(read["read"]) | set(meta["read"]))
    READ.write_text(json.dumps(read, indent=0) + "\n", encoding="utf-8")
    write_readme(data["grants"])
    if pr_path:
        pr_path.write_text(pr_body(meta, ok, rejected), encoding="utf-8")
    print(f"{len(ok)} grant(s) added, {len(rejected)} rejected; {len(meta['read'])} sets of minutes marked read.")
    for r, why in rejected:
        print(f"  rejected ({why}): {str(r)[:200]}")
    return 0


def counted(grants: list[dict]) -> list[dict]:
    """One record per grant for totals: a grant that appears at several meetings (recommended, then approved,
    then reported as paid) counts once, using its approval. Same organization and amount within 365 days."""
    rank = {"approved": 0, "awarded": 1, "paid": 2, "recommended": 3}
    groups: list[list[dict]] = []
    for g in sorted((g for g in grants if g["action"] != "denied"), key=lambda g: g["date"]):
        for grp in groups:
            last = grp[-1]
            if (last["org"] == g["org"] and abs(last["amount"] - g["amount"]) < 0.01
                    and (dt.date.fromisoformat(g["date"]) - dt.date.fromisoformat(last["date"])).days <= 365):
                grp.append(g)
                break
        else:
            groups.append([g])
    out = []
    for grp in groups:
        best = min(grp, key=lambda g: (rank.get(g["action"], 9), g["date"]))
        out.append({**best, "also": [g["id"] for g in grp if g is not best]})
    return out


def write_readme(grants: list[dict]) -> None:
    c = counted(grants)
    totals: dict = {}
    for g in c:
        t = totals.setdefault(g["org"], {"name": g["recipient"], "total": 0.0, "n": 0, "years": set()})
        t["total"] += g["amount"]
        t["n"] += 1
        t["years"].add(g["date"][:4])
    L = ["# Grants to organizations", "",
         "Money the Town of East Lyme, its boards, funds and town meetings granted, donated or awarded to outside "
         "organizations, as recorded in the minutes. Extracted automatically by an AI model, with every record "
         "checked against the exact words of the minutes it cites, and reviewed before it is published. A grant "
         "recorded at several meetings (recommended, approved, paid) is counted once. Only what the archived "
         "minutes record is included, so totals can be incomplete. On the website: "
         "[eastlyme.org/grants/](https://eastlyme.org/grants/).", "",
         f"{len(c)} grants to {len(totals)} organizations, ${sum(t['total'] for t in totals.values()):,.0f} in all.", "",
         "| Organization | Grants | Total | Years |", "|---|---|---|---|"]
    for t in sorted(totals.values(), key=lambda t: -t["total"]):
        ys = sorted(t["years"])
        L.append(f"| {t['name']} | {t['n']} | ${t['total']:,.0f} | {ys[0]}{'–' + ys[-1] if len(ys) > 1 else ''} |")
    L += ["", "## Every record", "", "| Date | Organization | Amount | Action | Board | Source |", "|---|---|---|---|---|---|"]
    for g in grants:
        L.append(f"| {g['date']} | {g['recipient']} | ${g['amount']:,.2f} | {g['action']} | {g['body']} | "
                 f"[minutes]({UP}{g['md']}) |")
    (OUT / "README.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def pr_body(meta: dict, ok: list[dict], rejected: list) -> str:
    P = ["Automatic extraction of **grants to organizations** from the minutes. **Merging this pull request "
         "publishes them** in the grant calculator on eastlyme.org; close it to discard.", "",
         "Every record below passed the automatic check: its quote appears word for word in the minutes, and the "
         "amount and the organization's name appear in the quote. Still check that each one really is a grant to "
         "an outside organization (not a contract payment or money the Town received), and that the action is right. "
         "Edit `reports/grants/grants.json` in this branch to fix or remove a record.", "",
         f"- Minutes read: {len(meta['read'])}", f"- Passages: {len(meta['passages'])}",
         f"- Grants added: {len(ok)}", f"- Rejected by the check: {len(rejected)}", ""]
    if ok:
        P += ["### Added", "", "| Date | Organization | Amount | Action | Quote |", "|---|---|---|---|---|"]
        for g in ok:
            q = g["quote"].replace("|", "/")
            P.append(f"| {g['date']} | {g['recipient']} | ${g['amount']:,.2f} | {g['action']} | "
                     f"[{q[:140]}{'…' if len(q) > 140 else ''}](https://eastlyme.org/{g['md'][:-3]}) |")
        P.append("")
    if rejected:
        P += ["### Rejected by the check (not added)", ""]
        P += [f"- {why}: {str(r.get('recipient'))} ${r.get('amount')} ({r.get('p')})" for r, why in rejected] + [""]
    return "\n".join(P)


# ---------------------------------------------------------------- affiliates

def affiliates() -> int:
    import requests
    api = "https://data.ct.gov/resource/{}.json"
    MASTER, PRINCIPALS = "n7gp-d28j", "ka36-64k6"
    ua = {"User-Agent": "east-lyme-records grants check (+https://github.com/GU57AV/east-lyme-records)"}
    grants = load_json(DATA, {"grants": []})["grants"]
    orgs = {}
    for g in grants:
        orgs.setdefault(g["org"], g["recipient"])
    members = load_json(ROOT / "reports" / "membership.json", {}).get("history", [])

    def pname(s):
        return " ".join(re.sub(r"[^a-z ]", " ", s.lower()).split())
    officials = {}
    for m in members:
        parts = pname(m["name"]).split()
        if len(parts) >= 2:
            officials.setdefault((parts[0], parts[-1]), []).extend(
                f"{a['board']} ({a.get('start', '')[:4]}–{(a.get('end') or '')[:4]})" for a in m.get("appointments", []))
    old = load_json(AFF, {"orgs": {}})
    out = {"source": "Connecticut Business Registry, data.ct.gov (https://data.ct.gov/d/ka36-64k6)", "orgs": {}}
    for key, name in sorted(orgs.items()):
        try:
            q = name.upper().replace("'", "''")
            q = re.sub(r"^THE\s+", "", q)
            q = re.sub(r"[,.\s]*\b(INC|INCORPORATED|LLC)\b\.?$", "", q).strip(" ,.")
            # "Soup Kitchens and Pantries" = "Soup Kitchens & Pantries"; "River- Save" = "River-Save"
            q = " ".join(re.sub(r"\s*(?:\bAND\b|&|,|-)\s*", "%", q).split())
            q = REGISTRY_TERMS.get(key, q)
            rows = requests.get(api.format(MASTER), headers=ua, timeout=60, params={
                "$select": "id,name,status,business_type,billingcity",
                "$where": f"upper(name) like '%{q}%' AND (upper(billingcity) in ('EAST LYME','NIANTIC','FLANDERS') "
                          f"OR upper(name) like '%EAST LYME%' OR upper(name) like '%NIANTIC%')",
                "$limit": 5}).json()
            scope = "local"
            # Regional nonprofits (New London, Old Saybrook...) aren't registered in East Lyme. Look statewide,
            # but only for names specific enough not to match the wrong group (three words or more).
            if isinstance(rows, list) and not rows and (key in REGISTRY_TERMS or
                                                        len(re.findall(r"[A-Z0-9]{2,}", q)) >= 3):
                rows = requests.get(api.format(MASTER), headers=ua, timeout=60, params={
                    "$select": "id,name,status,business_type,billingcity",
                    "$where": f"upper(name) like '%{q}%'", "$limit": 5}).json()
                scope = "statewide"
        except Exception as e:  # noqa: BLE001
            print(f"{name}: {e}")
            if key in old["orgs"]:
                out["orgs"][key] = old["orgs"][key]
            continue
        if not isinstance(rows, list) or not rows:
            out["orgs"][key] = {"name": name, "match": None}
            continue
        biz = min(rows, key=lambda r: (r.get("status", "").upper() != "ACTIVE", len(r.get("name", ""))))
        try:
            prin = requests.get(api.format(PRINCIPALS), headers=ua, timeout=60, params={
                "$select": "name__c,firstname,lastname,designation", "$where": f"business_id='{biz['id']}'",
                "$limit": 60}).json()
        except Exception:  # noqa: BLE001
            prin = []
        people = []
        for p in prin if isinstance(prin, list) else []:
            full = p.get("name__c") or " ".join(x for x in (p.get("firstname"), p.get("lastname")) if x)
            if not full:
                continue
            parts = pname(full).split()
            town = officials.get((parts[0], parts[-1])) if len(parts) >= 2 else None
            people.append({"name": full.title(), "role": (p.get("designation") or "").title(),
                           "town_boards": sorted(set(town)) if town else []})
        out["orgs"][key] = {"name": name, "match": {"name": biz.get("name"), "status": biz.get("status"),
                                                     "type": biz.get("business_type"), "city": biz.get("billingcity"),
                                                     "scope": scope,
                                                     "url": f"https://service.ct.gov/business/s/onlinebusinesssearch?businessNameEn={biz.get('name', '')}"},
                            "people": sorted(people, key=lambda p: p["name"])}
    out["checked_utc"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    if out["orgs"] != old.get("orgs"):
        OUT.mkdir(parents=True, exist_ok=True)
        AFF.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{sum(1 for o in out['orgs'].values() if o.get('match'))} of {len(out['orgs'])} organizations found in the registry")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("brief")
    b.add_argument("--out", default="grants-brief.md")
    b.add_argument("--max-chars", type=int, default=250_000)
    a = sp.add_parser("apply")
    a.add_argument("--brief", default="grants-brief.md")
    a.add_argument("--records", required=True)
    a.add_argument("--pr-body")
    sp.add_parser("affiliates")
    x = ap.parse_args()
    if x.cmd == "brief":
        return brief(Path(x.out), x.max_chars)
    if x.cmd == "apply":
        return apply(Path(x.brief), Path(x.records), Path(x.pr_body) if x.pr_body else None)
    return affiliates()


if __name__ == "__main__":
    sys.exit(main())
