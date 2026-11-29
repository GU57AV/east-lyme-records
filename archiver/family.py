"""Family-related leads from the public record only.

1. Shared last names: an applicant, owner or petitioner named in a board's agendas or minutes whose last
   name matches a current member of that board. Very common surnames are skipped. Most of these will be
   coincidences; they are leads to check, nothing more.
2. Stated family ties: sentences in minutes where a member's recusal, abstention or disclosure mentions a
   spouse, child, sibling, parent, in-law or other relative.

No outside sources are searched and no list of relatives is kept.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

NAMEP = r"([A-Z][A-Za-z'\-]+(?:\s(?:[A-Z]\.?|and|&|[A-Z][A-Za-z'\-]+)){1,4})"
PARTY = re.compile(r"(?i:application|petition|request|appeal)\s+(?i:of|by|from)\s+" + NAMEP +
                   r"(?=\s*(?:,|for\b|to\b|at\b|\(|-|re\b|\.|;|seeks|requesting))"
                   r"|\b(?i:applicant|owner|petitioner)s?\s*[:\-]\s*" + NAMEP)
ORG = re.compile(r"\b(?:LLC|Inc|Corp|Company|Co|Group|Partners|Trust|Church|Association|Club|Commission|Board"
                 r"|Department|Town|State|CTDOT|Capital|Development|Construction|Services|School|Lake|Place)\b", re.I)
LEAD_WORDS = re.compile(r"^(?:(?:Bond|Reduction|Release|Site|Plan|Special|Permit|Zone|Change|Text|Amendment|Subdivision"
                        r"|Modification|Variance|Appeal|Application|Continuation|Public|Hearing|Case|Regarding|Re)\s+)+")
TITLE = re.compile(r"\b(?:Attorney|Atty|Esq|Mr|Mrs|Ms|Dr)\b\.?", re.I)
COMMON = set("""smith johnson williams brown jones garcia miller davis rodriguez martinez hernandez lopez gonzalez
wilson anderson thomas taylor moore jackson martin lee perez thompson white harris sanchez clark ramirez lewis
robinson walker young allen king wright scott torres nguyen hill flores green adams nelson baker hall rivera
campbell mitchell carter roberts gomez phillips evans turner diaz parker cruz edwards collins reyes stewart
morris morales murphy cook rogers gutierrez ortiz morgan cooper peterson bailey reed kelly howard ramos kim cox
ward richardson watson brooks chavez wood james bennett gray mendoza ruiz hughes price alvarez castillo sanders
patel myers long ross foster jimenez powell jenkins perry russell sullivan bell coleman butler henderson barnes
gonzales fisher vasquez simmons romero jordan patterson alexander hamilton graham reynolds griffin wallace moreno
west cole hayes bryant herrera gibson ellis tran medina aguilar stevens murray ford castro marshall owens harrison
fernandez mcdonald woods washington kennedy wells vargas henry chen freeman webb tucker guzman burns crawford olson
simpson porter hunter gordon mendez silva shaw snyder mason dixon munoz hunt hicks holmes palmer wagner black
robertson boyd rose stone salazar fox warren mills meyer rice schmidt garza daniels ferguson nichols stephens soto
weaver ryan gardner payne grant dunn kelley spencer hawkins arnold pierce vazquez hansen peters santos hart
bradley knight elliott cunningham duncan armstrong hudson carroll lane riley andrews alvarado ray delgado berry
perkins hoffman johnston matthews pena richards contreras willis carpenter lawrence sandoval""".split())
FAM = re.compile(r"\b(?:wife|husband|spouse|son|daughter|brother|sister|father|mother|[a-z]+-in-law|nephew|niece"
                 r"|cousin|uncle|aunt|relative|grand(?:son|daughter|father|mother|child)|family member"
                 r"|step(?:son|daughter|father|mother|child))\b")  # lowercase only: "Sister Mural Project" is a name
VERB = re.compile(r"recus|disclos|abstain|conflict|related to|relationship|stepp?(?:ed)? down"
                  r"|left the (?:room|table|dais)|for the record", re.I)
DEFINITION = re.compile(r"means\s+spouse|immediate family\W+means|\"immediate family\"", re.I)


def body(text: str) -> str:
    i = text.find("```text")
    return " ".join((text[i:] if i >= 0 else text).split())


def parties(text: str) -> set[str]:
    out = set()
    for m in PARTY.finditer(text):
        n = TITLE.sub(" ", (m.group(1) or m.group(2)))
        n = LEAD_WORDS.sub("", " ".join(n.split()))
        if not n or ORG.search(n) or len(n.split()) < 2:
            continue
        out.add(n)
    return out


def surname(name: str) -> str:
    return re.sub(r"[^a-z\-']", "", name.split()[-1].lower())


def sentences_with_family(text: str):
    for m in FAM.finditer(text):
        a = max(text.rfind(". ", 0, m.start()), m.start() - 260)
        b = text.find(". ", m.end())
        b = m.end() + 260 if b < 0 or b - m.end() > 260 else b + 1
        s = text[a + 1 if a >= 0 else 0:b].strip()
        if VERB.search(s) and not DEFINITION.search(s):
            yield s


def leads(people: dict, docs: dict, since: str = "2024-01-01", stated_since: str = "2022-01-01") -> tuple[list[dict], list[dict]]:
    """people: roster {name: {board: span}}; docs: {board: [(date, path, text)]}."""
    current = {}  # board -> {surname: [member names]} for members seen in the board's last 12 months
    for board, items in docs.items():
        dates = [d for d, _, _ in items if "/minutes/" in str(_)]
        latest = max(dates) if dates else "0000"
        cutoff = f"{int(latest[:4]) - 1}{latest[4:]}"
        for name, boards in people.items():
            span = boards.get(board)
            if span and span["last"] >= cutoff:
                current.setdefault(board, {}).setdefault(surname(name), set()).add(name)
    shared, stated, seen = [], [], set()
    for board, items in docs.items():
        members = current.get(board, {})
        for date, path, raw in items:
            if date < stated_since:
                continue
            text = body(raw)
            for p in (parties(text) if date >= since else ()):
                s = surname(p)
                if len(s) < 3 or s in COMMON or s not in members:
                    continue
                own = p in members[s]
                key = (board, date, p)
                if key in seen:
                    continue
                seen.add(key)
                i = text.find(p)
                shared.append({"board": board, "date": date, "party": p, "members": sorted(members[s]),
                               "same_full_name": own, "document": str(path.relative_to(ROOT)),
                               "excerpt": text[max(0, i - 140):i + len(p) + 160] if i >= 0 else ""})
            if "/minutes/" in str(path):
                for s in dict.fromkeys(sentences_with_family(text)):
                    if any(s[:80] in x["statement"] or x["statement"][:80] in s for x in stated if x["document"] == str(path.relative_to(ROOT))):
                        continue
                    stated.append({"board": board, "date": date, "statement": s[:400],
                                   "document": str(path.relative_to(ROOT))})
    return shared, stated
