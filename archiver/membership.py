"""Official board membership and contact directory.

Members come from the Town's OnBoardGOV site (boards.eltownhall.com, linked from each board page as
"Membership Information"): the active seats on each board (name, title, party, seat, term) and the
member list with "All History" (every appointment, with dates). Contacts come from the same site (the
staff contact and phone it lists for each board) and from each board's page on eltownhall.com (the
staff email addresses printed there). OnBoardGOV does not publish members' own email addresses; it
offers a contact form per board instead, which the directory links to.

Writes reports/directory.md (human-readable) and reports/membership.json (everything, including
appointment history, which roster.official() uses for the conflicts check).
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crawl import Fetcher  # noqa: E402
from roster import key  # noqa: E402,F401

ROOT = Path(__file__).resolve().parent.parent
ONB = "https://boards.eltownhall.com"
BOARD_LINK = re.compile(r"boards\.eltownhall\.com/board/(\d+)")
DATES = re.compile(r"(\d{1,2}/\d{1,2}/\d{4})\s*-\s*(\d{1,2}/\d{1,2}/\d{4})?")
# A body with several seats, as opposed to a single appointed official (Tax Collector, Tree Warden)
BODY = re.compile(r"board|commission|committee|agency|council|authority|gateway|trustees", re.I)


def iso(d: str | None) -> str | None:
    if not d:
        return None
    m, day, y = d.split("/")
    return f"{y}-{int(m):02d}-{int(day):02d}"


def text(el) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def full(td) -> str:
    """A cell's text; long values are cut to 'Deputy First Sele...' with the whole value in a tooltip."""
    tip = td.find(attrs={"data-bs-toggle": "tooltip", "title": True})
    return tip["title"].strip() if tip else text(td)


def onboard_boards(html: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for a in soup.find_all("a", href=re.compile(r"^/board/\d+$")):
        name = text(a)
        if name and not name.startswith("Details"):
            out.setdefault(a["href"].rsplit("/", 1)[1], name)
    return out


def onboard_board(html: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    seats = []
    table = soup.find("table", id="board-seats-table") or soup.find("table", class_="board-member-table")
    if table:
        heads = [text(th).lower() for th in table.find("thead").find_all("th")]
        for tr in table.find("tbody").find_all("tr"):
            cells = [full(td) for td in tr.find_all(["th", "td"])]
            if len(cells) < len(heads):
                continue
            row = dict(zip(heads, cells))
            link = tr.find("a", href=re.compile(r"/board-members/\d+"))
            name = text(link) if link else row.get("member name", "")
            name = re.sub(r"\s*This seat is inherited by:.*$", "", name).strip()
            if not name or re.fullmatch(r"(?i)\(?\s*(?:vacant|vacancy)\s*\)?|-", name):
                seats.append({"member": None, "title": row.get("title"), "seat": row.get("seat name"),
                              "status": "Vacant"})
                continue
            term = DATES.search(row.get("calculated term", ""))
            seats.append({
                "member": name, "member_id": link["href"].rsplit("/", 1)[1] if link else None,
                "title": row.get("title"), "party": row.get("political party"),
                "seat": re.sub(r"\s*\(N/A\)", "", row.get("seat name", "")), "status": row.get("status"),
                "start": iso(row.get("start date")), "term_start": iso(term.group(1)) if term else None,
                "term_end": iso(term.group(2)) if term else None,
            })
    contact = {}
    box = soup.find(id="board-contact-information") or soup.find("dl")
    dl = box.find("dl") if box and box.name != "dl" else box
    if dl:
        for dt_ in dl.find_all("dt"):
            dd = dt_.find_next_sibling("dd")
            label = text(dt_).lower()
            if label == "email":
                a = dd.find("a", href=True) if dd else None
                if a:
                    contact["contact_form"] = urljoin(ONB, a["href"])
            elif label == "website":
                contact["website"] = text(dd)
            elif label == "contact":
                contact["contact"] = text(dd)
            elif label == "contact phone":
                contact["phone"] = text(dd)
            else:
                contact[label] = text(dd)
    for a in soup.find_all("a", href=re.compile(r"^mailto:", re.I)):
        contact.setdefault("emails", []).append(a["href"][7:].split("?")[0])
    return {"seats": seats, "contact": contact}


def member_history(html: str) -> list[dict]:
    """The /board-members/ table: one row per person, with parallel lists of boards, seats and dates."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    table = soup.find("table")
    if not table:
        return out
    for tr in table.find("tbody").find_all("tr"):
        a = tr.find("a", href=re.compile(r"/board-members/\d+"))
        if not a:
            continue
        cells = tr.find_all("td")
        boards = [(li.find("a")["href"].rsplit("/", 1)[1] if li.find("a") else None, text(li))
                  for li in cells[0].find_all("li")] if cells else []
        seats = [text(li) for li in cells[1].find_all("li")] if len(cells) > 2 else []
        dates = [text(li) for li in cells[-1].find_all("li")] if cells else []
        name = a.get("title") or text(a)
        if "," in name and not a.get("title"):
            last, first = [p.strip() for p in name.split(",", 1)]
            name = f"{first} {last}"
        appts = []
        n = max(len(boards), len(dates))
        for i in range(n):
            bid, bname = boards[i] if i < len(boards) else boards[-1] if boards else (None, "")
            m = DATES.search(dates[i]) if i < len(dates) else None
            appts.append({"board_id": bid, "board": bname, "seat": seats[i] if i < len(seats) else None,
                          "start": iso(m.group(1)) if m else None, "end": iso(m.group(2)) if m else None})
        out.append({"name": name, "member_id": a["href"].rsplit("/", 1)[1], "appointments": appts})
    return out


def town_contacts(html: str) -> tuple[str | None, list[dict]]:
    """The OnBoardGOV board linked from a Town board page, and the staff emails printed on it."""
    soup = BeautifulSoup(html, "html.parser")
    links = soup.find_all("a", href=BOARD_LINK)
    pick = next((a for a in links if "member" in text(a).lower()), links[0] if links else None)
    m = BOARD_LINK.search(pick["href"]).group(1) if pick else None
    seen, people = set(), []
    for a in soup.find_all("a", href=re.compile(r"^mailto:", re.I)):
        email = a["href"][7:].split("?")[0].strip().lower()
        p = a.find_parent(["p", "li", "td", "div"])
        name = text(p.find("strong")) if p and p.find("strong") else ""
        role = text(p.find("em")) if p and p.find("em") else ""
        shown = text(a).lower()
        if not name and p:
            # "William Mulholland, Zoning Official billm@..." on one line
            before = text(p).split(text(a))[0].strip(" ,:-")
            bits = [b.strip() for b in before.split(",")]
            name, role = bits[0][-60:], ", ".join(bits[1:])[-80:]
        m2 = re.match(r"(?i)(jr|sr|ii|iii|iv)\.?(?:,\s*|\s+|$)(.*)", role or "")
        if m2:
            name, role = f"{name}, {m2.group(1)}", m2.group(2)
        if len(name.split()) < 2:
            name = ""
        k = (email, name)
        if k in seen:
            continue
        seen.add(k)
        entry = {"name": name or None, "role": role or None, "email": email}
        if "@" in shown and shown != email:
            entry["link_differs"] = shown  # the address shown on the page is not the one the link opens
        people.append(entry)
    return m, people


class Poster:
    """POST through the same session and delay as the Fetcher (the 'All History' filter is a form)."""

    def __init__(self, f: Fetcher):
        self.f = f

    def post(self, url: str, data: dict):
        wait = self.f.delay - (time.monotonic() - self.f._last)
        if wait > 0:
            time.sleep(wait)
        r = self.f.s.post(url, data=data, timeout=60)
        self.f._last = time.monotonic()
        r.raise_for_status()
        return r


def collect(f: Fetcher, log=print) -> dict:
    cfg = json.loads((ROOT / "config.json").read_text())
    log("OnBoardGOV board list")
    boards = onboard_boards(f.get(ONB + "/").text)
    log(f"  {len(boards)} boards and offices")

    log("Member history")
    r = f.get(ONB + "/board-members/")
    soup = BeautifulSoup(r.text, "html.parser")
    form = soup.find("form", attrs={"name": "board_member"})
    data = {i["name"]: i.get("value", "") for i in form.find_all("input") if i.get("name")} if form else {}
    data["board_member[active]"] = "0"
    history = member_history(Poster(f).post(ONB + "/board-members/", data).text) if form else []
    active = member_history(r.text)
    log(f"  {len(active)} active members, {len(history)} in all history")

    details = {}
    for bid, name in boards.items():
        log(f"  board {bid} {name}")
        details[bid] = {"name": name, "url": f"{ONB}/board/{bid}", **onboard_board(f.get(f"{ONB}/board/{bid}").text)}

    town = {}
    for b in cfg["boards"]:
        log(f"  town page {b['slug']}")
        try:
            onb, staff = town_contacts(f.get(b["url"]).text)
        except Exception as e:  # noqa: BLE001
            log(f"    skipped: {e}")
            continue
        town[b["slug"]] = {"name": b["name"], "url": b["url"], "onboard_id": onb, "staff": staff}

    # Map archive boards to OnBoardGOV boards: the page's own link first, then the name.
    def norm(s):
        return " ".join(re.sub(r"(?i)^east lyme\s+|[^a-z ]", " ", s.lower()).replace(" and ", " ").split())
    by_name = {norm(v): k for k, v in boards.items()}
    for slug, t in town.items():
        if not t["onboard_id"]:
            n = norm(t["name"])
            t["onboard_id"] = by_name.get(n) or next((k for nm, k in by_name.items() if n and (n in nm or nm in n)), None)

    return {"updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "source": ONB, "boards": details, "history": history or active, "town_pages": town}


def write(data: dict):
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "membership.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    staff_by_onb = {}
    for slug, t in data["town_pages"].items():
        if t.get("onboard_id"):
            staff_by_onb.setdefault(t["onboard_id"], []).append(t)
    upd = data["updated_utc"][:10]
    lines = [
        "# Boards, members and contacts",
        "",
        f"_Updated {upd}. Members, seats and terms come from the Town's membership site,"
        f" [boards.eltownhall.com]({ONB}); email addresses come from each board's page on"
        " [eltownhall.com](https://eltownhall.com):"
        " some board pages list members' Town email addresses, shown where they do; otherwise each board's"
        " **contact form** link reaches its listed contact. Where a page shows one address but its link opens"
        " another, both are noted. Machine-readable:"
        " [membership.json](membership.json)._",
        "",
    ]
    bodies = {k: v for k, v in data["boards"].items() if BODY.search(v["name"])}
    officials = {k: v for k, v in data["boards"].items() if k not in bodies}

    def contact_lines(bid, b, listed=frozenset()):
        c = b.get("contact", {})
        out = []
        who = ", ".join(x for x in (c.get("contact"), c.get("phone")) if x)
        if who:
            out.append(f"- Contact: {who}")
        if c.get("contact_form"):
            out.append(f"- Email the board's contact: [contact form]({c['contact_form']})")
        for e in c.get("emails", []):
            out.append(f"- Email: {e}")
        for t in staff_by_onb.get(bid, []):
            for s in t["staff"]:
                if s["email"] in listed:
                    continue
                label = ", ".join(x for x in (s.get("name"), s.get("role")) if x) or "Staff"
                note = f" (the page shows {s['link_differs']}, but the link opens {s['email']})" if s.get("link_differs") else ""
                out.append(f"- {label}: [{s['email']}](mailto:{s['email']}){note}")
            out.append(f"- Town page: [{t['url']}]({t['url']})")
        out.append(f"- Membership page: [{b['url']}]({b['url']})")
        return out

    lines += ["## Contents", ""]
    for bid, b in sorted(bodies.items(), key=lambda x: x[1]["name"]):
        anchor = re.sub(r"[^a-z0-9 -]", "", b["name"].lower()).replace(" ", "-")
        lines.append(f"- [{b['name']}](#{anchor})")
    lines += ["- [Appointed officials](#appointed-officials)", ""]

    for bid, b in sorted(bodies.items(), key=lambda x: x[1]["name"]):
        lines += [f"## {b['name']}", ""]
        filled = [s for s in b["seats"] if s.get("member")]
        vacant = [s for s in b["seats"] if not s.get("member")]
        emails = {key(x["name"]): x for t in staff_by_onb.get(bid, []) for x in t["staff"] if x.get("name")}
        by_last = {}
        for x in (x for t in staff_by_onb.get(bid, []) for x in t["staff"] if x.get("name")):
            by_last.setdefault(key(x["name"]).split()[-1].lower(), []).append(x)
        listed = set()
        if filled:
            lines += ["| Member | Title | Party | Seat | Term | Email (Town page) |", "|---|---|---|---|---|---|"]
            for s in filled:
                term = " to ".join(x for x in (s.get("term_start"), s.get("term_end")) if x)
                e = emails.get(key(s["member"]))
                if not e:  # "Tony" for "Anthony", "Candace" for "Candice": same board, same last name
                    same = by_last.get(key(s["member"]).split()[-1].lower(), [])
                    e = same[0] if len(same) == 1 else None
                cell = ""
                if e:
                    listed.add(e["email"])
                    cell = f"[{e['email']}](mailto:{e['email']})"
                    if e.get("link_differs"):
                        cell += f" (page shows {e['link_differs']})"
                lines.append(f"| {s['member']} | {s.get('title') or ''} | {s.get('party') or ''} | "
                             f"{s.get('seat') or ''} | {term} | {cell} |")
            lines.append("")
        else:
            lines += ["_No active members listed._", ""]
        if vacant:
            lines += [f"_{len(vacant)} vacant seat{'s' if len(vacant) != 1 else ''}._", ""]
        lines += contact_lines(bid, b, listed) + [""]

    lines += ["## Appointed officials", "", "| Office | Holder | Term | Contact |", "|---|---|---|---|"]
    for bid, b in sorted(officials.items(), key=lambda x: x[1]["name"]):
        holders = [s for s in b["seats"] if s.get("member")]
        who = "; ".join(s["member"] for s in holders) or "_vacant_"
        term = "; ".join(" to ".join(x for x in (s.get("term_start"), s.get("term_end")) if x) for s in holders)
        c = b.get("contact", {})
        cc = ", ".join(x for x in (c.get("contact"), c.get("phone")) if x)
        lines.append(f"| [{b['name']}]({b['url']}) | {who} | {term} | {cc} |")
    lines.append("")
    (ROOT / "reports" / "directory.md").write_text("\n".join(lines))


if __name__ == "__main__":
    cfg = json.loads((ROOT / "config.json").read_text())
    f = Fetcher(cfg["user_agent"], cfg["delay_seconds"])
    d = collect(f)
    write(d)
    print(f"{len(d['boards'])} boards, {len(d['history'])} people in history, "
          f"{sum(1 for t in d['town_pages'].values() if t.get('onboard_id'))}/{len(d['town_pages'])} archive boards mapped")
