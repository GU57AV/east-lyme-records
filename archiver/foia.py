"""Build foia/INDEX.md from each request folder's request.json."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOIA = ROOT / "foia"


def business_days(a: str | None, b: str | None) -> int | None:
    if not a or not b:
        return None
    d0, d1 = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
    n, d = 0, d0
    while d < d1:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n


def requests() -> list[tuple[Path, dict]]:
    out = []
    for f in sorted(FOIA.glob("*/request.json")):
        if f.parent.name.startswith("_"):
            continue
        try:
            out.append((f.parent, json.loads(f.read_text())))
        except Exception:
            out.append((f.parent, {"subject": "(request.json could not be read)"}))
    return out


def files_for_manifest() -> list[str]:
    rows = []
    for p in sorted(FOIA.rglob("*")):
        if p.is_file() and not p.parent.name.startswith("_") and p.parent != FOIA:
            h = hashlib.sha256(p.read_bytes()).hexdigest()
            rows.append(f"{h}  foia-upload  {p.relative_to(ROOT)}")
    return rows


def write_index() -> None:
    if not FOIA.exists():
        return
    today = dt.date.today().isoformat()
    lines = ["# FOIA requests", "", "Rebuilt automatically from each folder's `request.json`. See the "
             "[README](README.md) to add one.", "",
             "| Sent | Agency | Subject | Status | Business days to first response | Files |",
             "|---|---|---|---|---|---|"]
    rows = requests()
    for folder, r in sorted(rows, key=lambda x: x[1].get("sent") or x[1].get("first_response") or x[0].name, reverse=True):
        first = r.get("first_response") or r.get("acknowledged")
        days = business_days(r.get("sent"), first)
        if days is None and r.get("sent") and r.get("status") == "pending":
            waited = business_days(r.get("sent"), today)
            days_txt = f"none yet ({waited} so far)" + (" ⚠️" if waited and waited > 4 else "")
        else:
            days_txt = "" if days is None else str(days)
        n = sum(1 for p in folder.iterdir() if p.is_file() and p.name != "request.json")
        lines.append(f"| {r.get('sent') or 'not recorded'} | {r.get('agency', '')} | {r.get('subject', '')}"
                     f"{' (contributed by ' + r['submitted_by'] + ')' if r.get('submitted_by') else ''} | "
                     f"{r.get('status', '')}{' (FOIC ' + r['foic_case'] + ')' if r.get('foic_case') else ''} | "
                     f"{days_txt} | [{n} file{'s' if n != 1 else ''}]({folder.name}) |")
    if not rows:
        lines.append("| | | No requests yet. | | | |")
    lines += ["", "⚠️ = no response after more than four business days (see CGS § 1-206(a))."]
    (FOIA / "INDEX.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    write_index()
