"""Print the columns and one sample row (address fields masked) of the CT business registry datasets."""
import json, re, sys, requests
UA = {"User-Agent": "east-lyme-records conflict checker (+https://github.com/GU57AV/east-lyme-records)"}
for ds in ("ka36-64k6", "qh2m-n44y", "n7gp-d28j"):
    r = requests.get(f"https://data.ct.gov/resource/{ds}.json", params={"$limit": 2}, headers=UA, timeout=60)
    print(ds, r.status_code)
    rows = r.json() if r.ok else []
    if rows:
        row = rows[0]
        for k, v in row.items():
            masked = v if not re.search(r"addr|street|zip|city|state|phone|email", k, re.I) else "<masked>"
            print(f"   {k}: {str(masked)[:60]}")
r = requests.get("https://data.ct.gov/resource/ka36-64k6.json",
                 params={"$where": "upper(name__c) like '%CUNNINGHAM%'", "$limit": 1}, headers=UA, timeout=60)
print("where test", r.status_code, r.text[:200])
