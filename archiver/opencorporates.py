"""Business roles from OpenCorporates (https://opencorporates.com), as a second source beside the
Connecticut Business Registry.

The state registry covers businesses formed or registered in Connecticut. OpenCorporates gathers
company registers from other states and countries too, so a member who is an officer of, say, a
Delaware or Rhode Island company can show up here and not there. Only officer records whose address
is in East Lyme or Niantic are kept (the same filter as the state registry); the address is never
written out.

The API needs a token (free for public-benefit projects: https://opencorporates.com/api_accounts/new).
Set it as the repository secret OPENCORPORATES_API_TOKEN. Without it this source is skipped. Each run
looks up at most OC_PER_RUN members (default 40) not checked in the last 90 days, so a small quota
works through the roster over several weeks. Results are cached in state/opencorporates.json.

Data from OpenCorporates is under the Open Database Licence; the report credits it.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.opencorporates.com/v0.4"
CACHE = ROOT / "state" / "opencorporates.json"
RECHECK_DAYS = 90
LOCAL = re.compile(r"east\s+lyme|niantic|flanders|\b0633[3]\b|\b06357\b", re.I)
SKIP_JURISDICTIONS = {"us_ct"}  # the state registry already covers Connecticut


def _get(path: str, params: dict, token: str) -> dict | None:
    for attempt in range(3):
        r = requests.get(f"{API}/{path}", params=params, headers={"X-API-TOKEN": token}, timeout=60)
        if r.status_code == 429:
            time.sleep(30 * (attempt + 1))
            continue
        if r.status_code in (401, 403):
            raise PermissionError(f"OpenCorporates refused the token (HTTP {r.status_code})")
        if r.status_code >= 400:
            return None
        return r.json()
    return None


def _officers(person: str, token: str) -> list[dict]:
    data = _get("officers/search", {"q": person, "per_page": 100, "inactive": "false"}, token)
    out = []
    for item in (data or {}).get("results", {}).get("officers", []):
        o = item.get("officer", {})
        c = o.get("company") or {}
        if c.get("jurisdiction_code") in SKIP_JURISDICTIONS:
            continue
        if not LOCAL.search(str(o.get("address") or "")):
            continue
        name = str(o.get("name") or "").lower()
        first, last = person.lower().split()[0], person.lower().split()[-1]
        if last not in name.replace(",", " ").split() or first[0] not in {w[0] for w in name.replace(",", " ").split() if w}:
            continue
        out.append({
            "business": c.get("name"),
            "jurisdiction": c.get("jurisdiction_code"),
            "company_url": c.get("opencorporates_url"),
            "position": o.get("position"),
            "officer_name": o.get("name"),
            "end_date": o.get("end_date"),
        })
    return out


def affiliations(people: dict, log=print) -> dict:
    """{person: [hit, ...]} for every person with a cached result, after checking up to OC_PER_RUN more."""
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    token = os.environ.get("OPENCORPORATES_API_TOKEN", "").strip()
    if not token:
        log("OpenCorporates: no OPENCORPORATES_API_TOKEN set; using cached results only")
    else:
        budget = int(os.environ.get("OC_PER_RUN", "40"))
        cutoff = (dt.date.today() - dt.timedelta(days=RECHECK_DAYS)).isoformat()
        due = sorted((p for p in people if cache.get(p, {}).get("checked", "") < cutoff),
                     key=lambda p: cache.get(p, {}).get("checked", ""))
        for person in due[:budget]:
            try:
                hits = _officers(person, token)
            except PermissionError as e:
                log(f"OpenCorporates: {e}; stopping")
                break
            cache[person] = {"checked": dt.date.today().isoformat(), "hits": hits}
            time.sleep(2)
        log(f"OpenCorporates: checked {min(len(due), budget)} of {len(due)} due; "
            f"{sum(1 for p in people if p in cache)}/{len(people)} members have a result")
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True) + "\n")
    return {p: v["hits"] for p, v in cache.items() if p in people and v.get("hits")}
