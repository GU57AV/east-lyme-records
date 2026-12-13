"""East Lyme's grand list and spending by fiscal year, from the State of Connecticut's open data (data.ct.gov),
saved to state/town_finance.json for the Budget page's "property values and spending" chart.

Series (fiscal year = July 1 to June 30, named by the year it ends; a grand list dated October 1 of year Y
pays for fiscal year Y+2, which is how the state's own Municipal Fiscal Indicators line them up):
  net_grand_list        assessed value of taxable property, after exemptions (Net Grand List by Town)
  equalized_grand_list  the state's estimate of full market value (Equalized Net Grand List by Town)
  total_spending        audited total expenditures (Municipal Fiscal Indicators: Individual Town Data)
  property_tax          property tax revenue, audited (same)
  adopted_budget        adopted budget as certified for the state's municipal spending cap (Municipal Spending
                        Cap Report; certain items such as debt service may be excluded under CGS § 4-66l)
  cpi_new_england       prices: the Consumer Price Index for All Urban Consumers, New England (BLS series
                        CUUR0110SA0, December 2017 = 100; there is no Connecticut-only CPI), averaged over each
                        fiscal year's months; the current, unfinished fiscal year averages the months published

Usage: python archiver/finance.py   (a handful of requests; run by the archive workflow)
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "state" / "town_finance.json"
TOWN = "EAST LYME"
UA = {"User-Agent": "east-lyme-records finance check (+https://github.com/GU57AV/east-lyme-records)"}

SOURCES = {
    "net_grand_list": ("webp-fgt3", "Net Grand List by Town", "town_name", "year", "total_net_grand_list", 2),
    "equalized_grand_list": ("8rr8-a322", "Equalized Net Grand List by Town", "town_name", "grand_list_year",
                             "total_equalized", 2),
    "total_spending": ("ej6f-y2wf", "Municipal Fiscal Indicators: Individual Town Data", "town", "fiscal_year_end",
                       "total_expenditures", 0),
    "property_tax": ("ej6f-y2wf", "Municipal Fiscal Indicators: Individual Town Data", "town", "fiscal_year_end",
                     "property_tax_revenues", 0),
    "adopted_budget": ("anen-a5ei", "Municipal Spending Cap Report", "town_name", "fiscal_year",
                       "current_fiscal_year_budget", 0),
}


def fetch(ds: str, town_col: str, year_col: str, val_col: str) -> list[dict]:
    r = requests.get(f"https://data.ct.gov/resource/{ds}.json", headers=UA, timeout=60, params={
        "$select": f"{year_col},{val_col}", "$where": f"upper({town_col})='{TOWN}'", "$order": year_col,
        "$limit": 500})
    r.raise_for_status()
    return r.json()


CPI_SERIES = "CUUR0110SA0"


def fetch_cpi() -> tuple[dict, str]:
    """New England CPI-U by fiscal year (average of July..June), and a note on the unfinished year if any."""
    this = dt.date.today().year
    months = {}
    for start in range(2017, this + 1, 10):  # the keyless API returns at most 10 years per request
        r = requests.post("https://api.bls.gov/publicAPI/v2/timeseries/data/", headers=UA, timeout=60,
                          json={"seriesid": [CPI_SERIES], "startyear": str(start), "endyear": str(min(start + 9, this))})
        r.raise_for_status()
        d = r.json()
        if d.get("status") != "REQUEST_SUCCEEDED":
            raise ValueError(f"BLS: {d.get('status')} {d.get('message')}")
        for row in d["Results"]["series"][0]["data"]:
            if row["period"].startswith("M") and row["period"] != "M13" and row["value"] not in ("-", ""):
                months[(int(row["year"]), int(row["period"][1:]))] = float(row["value"])
    by_fy = {}
    for (y, m), v in months.items():
        by_fy.setdefault(y + 1 if m >= 7 else y, []).append(((y, m), v))
    out, notes = {}, []
    first = min(months)
    for fy, vals in sorted(by_fy.items()):
        if (fy - 1, 7) < first:
            continue  # a fiscal year that began before the series starts
        out[str(fy)] = round(sum(v for _, v in vals) / len(vals), 3)
        have = {k for k, _ in vals}
        last = max(have)
        gaps = [dt.date(y, m, 1) for y, m in ((fy - 1 + (m < 7), m) for m in (7, 8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6))
                if (y, m) not in have and (y, m) < last]
        if gaps:  # months BLS didn't publish, e.g. October 2025, not collected during the federal shutdown
            notes.append(f"Fiscal year {fy} averages its other months; BLS published no figure for "
                         + ", ".join(f"{d:%B %Y}" for d in gaps) + ".")
        if fy == max(by_fy) and last != (fy, 6):
            notes.append(f"Fiscal year {fy} is not finished: its figure averages July {fy - 1} to "
                         f"{dt.date(*last, 1):%B %Y}.")
    return out, " ".join(notes)


def main() -> int:
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    out = {"town": "East Lyme", "series": {}, "sources": {}}
    for key, (ds, name, tcol, ycol, vcol, shift) in SOURCES.items():
        try:
            rows = fetch(ds, tcol, ycol, vcol)
        except (requests.RequestException, ValueError) as e:
            print(f"{key}: {e}; keeping the saved series", file=sys.stderr)
            if key in old.get("series", {}):
                out["series"][key], out["sources"][key] = old["series"][key], old["sources"][key]
            continue
        vals = {}
        for r in rows:
            try:
                fy, v = int(r[ycol]) + shift, float(r[vcol])
            except (KeyError, ValueError, TypeError):
                continue
            if v > 0:
                vals[str(fy)] = round(v)
        out["series"][key] = dict(sorted(vals.items()))
        out["sources"][key] = {"dataset": name, "url": f"https://data.ct.gov/d/{ds}"}
    try:
        out["series"]["cpi_new_england"], note = fetch_cpi()
        out["sources"]["cpi_new_england"] = {
            "dataset": "Consumer Price Index, New England (BLS CUUR0110SA0)",
            "url": f"https://data.bls.gov/timeseries/{CPI_SERIES}", "note": note}
    except (requests.RequestException, ValueError, KeyError, IndexError) as e:
        print(f"cpi_new_england: {e}; keeping the saved series", file=sys.stderr)
        if "cpi_new_england" in old.get("series", {}):
            out["series"]["cpi_new_england"] = old["series"]["cpi_new_england"]
            out["sources"]["cpi_new_england"] = old["sources"]["cpi_new_england"]
    if out["series"] == old.get("series") and out["sources"] == old.get("sources"):
        print("no change")
        return 0
    out["fetched_utc"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    OUT.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print("saved", ", ".join(f"{k}: {min(v)}-{max(v)}" for k, v in out["series"].items() if v))
    return 0


if __name__ == "__main__":
    sys.exit(main())
