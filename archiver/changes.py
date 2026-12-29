"""Document auditor: when the Town replaces a posted file, show what changed.

The crawler fingerprints every file it downloads (SHA-256) and keeps each version's original as a release asset.
When a document's fingerprint changes, this script compares the text of the old and new versions and writes
reports/document-changes.md (and .json): which documents changed, when, and a plain summary of the edits:
the wording removed and added, and any changed amounts, dates or vote counts.

The text of each earlier version is kept in versions/ (the crawler saves it there before overwriting the
text copy). For changes found before that folder existed, the old text is recovered once from the git history.

  python archiver/changes.py            rebuild the report
  python archiver/changes.py brief [--out /tmp/changes-brief.md]
          write a brief of the changes that have no plain-English summary yet (exit 3: none)
  python archiver/changes.py apply --brief /tmp/changes-brief.md --records summaries.json
          check the writer's summaries, save them to reports/document-changes-summaries.json and rebuild the report
          (exit 5: some summaries were rejected; the accepted ones are still saved)

The plain-English summaries are written by an AI model from the brief (the scheduled task that runs `brief` and
`apply` each day) and shown on the page labeled as such.
"""

import argparse
import sys

import datetime as dt
import difflib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSIONS = ROOT / "versions"
OUT_MD = ROOT / "reports" / "document-changes.md"
OUT_JSON = ROOT / "reports" / "document-changes.json"
SUMMARIES = ROOT / "reports" / "document-changes-summaries.json"
CATEGORIES = {
    "approved-minutes": "Draft or rough minutes replaced with the approved (or finished) minutes",
    "material-added": "Material added, such as attachments, reports or later minutes",
    "material-removed": "Material removed",
    "correction": "Corrections or revisions to existing wording, names or figures",
    "agenda-change": "Agenda items added, removed or changed",
    "ocr-or-formatting": "Differences in text extraction or layout only; the content appears the same",
    "other": "Other",
}
EXPECTED = {"approved-minutes", "material-added", "ocr-or-formatting"}
SITE = "https://github.com/GU57AV/east-lyme-records"

NUM = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?|\b\d+(?:\.\d+)?\s?%|\b\d{1,2}[-–]\d{1,2}(?:[-–]\d{1,2})?\b|"
                 r"\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2}"
                 r"(?:, \d{4})?|\b\d{1,2}:\d{2}\s?(?:[ap]\.?m\.?)?", re.I)
PAGE_NO = re.compile(r"^\d{1,4}$")


def version_path(md: Path, sha: str) -> Path:
    rel = md.relative_to(ROOT).with_suffix("")
    return VERSIONS / f"{rel}--{sha[:12]}.md"


def body_text(md_text: str) -> str:
    """The extracted document text inside a text copy's ```text block."""
    m = re.search(r"```text\n(.*?)\n```", md_text, re.S)
    return m.group(1) if m else ""


def front_sha(md_text: str) -> str:
    m = re.search(r"^sha256: ([0-9a-f]{64})$", md_text, re.M)
    return m.group(1) if m else ""


def git(*args) -> str:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def from_history(md: Path, sha: str) -> str | None:
    """The text copy that carried this fingerprint, from the git history (needs the history checked out)."""
    rel = md.relative_to(ROOT).as_posix()
    for commit in git("log", "--format=%H", "--", rel).split():
        old = git("show", f"{commit}:{rel}")
        if front_sha(old) == sha:
            return old
    return None


def text_for(md: Path, sha: str) -> str | None:
    """Text of one version: the current text copy, a saved earlier version, or the git history."""
    if md.exists():
        cur = md.read_text(encoding="utf-8")
        if front_sha(cur) == sha:
            return body_text(cur)
    vp = version_path(md, sha)
    if vp.exists():
        return body_text(vp.read_text(encoding="utf-8"))
    old = from_history(md, sha)
    if old is not None:
        vp.parent.mkdir(parents=True, exist_ok=True)
        vp.write_text(old, encoding="utf-8")  # saved, so later runs (shallow checkouts) don't need the history
        return body_text(old)
    return None


def words(t: str) -> list[str]:
    return re.sub(r"\s+", " ", t).strip().split(" ") if t.strip() else []


def compare(old: str, new: str) -> dict:
    a, b = words(old), words(new)
    if a == b:
        return {"kind": "same text", "similarity": 1.0, "removed": 0, "added": 0, "edits": [], "numbers": []}
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    edits, removed, added, renumbered = [], 0, 0, 0
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        o, n = a[i1:i2], b[j1:j2]
        if op == "replace" and len(o) == len(n) == 1 and PAGE_NO.match(o[0]) and PAGE_NO.match(n[0]):
            renumbered += 1  # a page or item number shifted, e.g. in a packet's table of contents
            continue
        removed += len(o)
        added += len(n)
        edits.append({"op": op, "before": " ".join(a[max(0, i1 - 6):i1]), "old": " ".join(o),
                      "new": " ".join(n), "after": " ".join(a[i2:i2 + 6]), "size": len(o) + len(n)})
    ratio = sm.ratio()
    old_nums, new_nums = NUM.findall(" ".join(a)), NUM.findall(" ".join(b))
    gone = [n for n in dict.fromkeys(old_nums) if old_nums.count(n) > new_nums.count(n)]
    came = [n for n in dict.fromkeys(new_nums) if new_nums.count(n) > old_nums.count(n)]
    if not edits:
        return {"kind": "renumbered only", "similarity": round(ratio, 3), "removed": 0, "added": 0, "edits": [],
                "numbers": [[], []], "renumbered": renumbered}
    small = removed + added <= 12 and len(edits) <= 3
    return {"kind": "small edit" if small else "content changed", "similarity": round(ratio, 3),
            "removed": removed, "added": added, "edits": edits, "numbers": [gone[:12], came[:12]],
            "renumbered": renumbered}


def change_id(r: dict) -> str:
    return f"{r['old']['sha256'][:12]}-{r['new']['sha256'][:12]}"


def load_summaries() -> dict:
    try:
        return json.loads(SUMMARIES.read_text(encoding="utf-8"))
    except Exception:
        return {}


def clip(s: str, n: int = 220) -> str:
    s = s.replace("|", "\\|").replace("`", "'")
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + " …"


def summary_line(c: dict) -> str:
    if c["kind"] == "same text":
        return "The text is unchanged; only the file itself was re-saved or regenerated."
    if c["kind"] == "renumbered only":
        return f"Only page or item numbers changed ({c['renumbered']} of them); the wording is the same."
    parts = [f"{c['removed']} word(s) removed and {c['added']} added in {len(c['edits'])} place(s); "
             f"{round(c['similarity'] * 100)}% of the text is the same."]
    if c.get("renumbered"):
        parts.append(f"{c['renumbered']} page or item number(s) also shifted (not listed).")
    gone, came = c["numbers"]
    if gone or came:
        parts.append("Figures and dates removed: " + (", ".join(gone) or "none") +
                     ". Added: " + (", ".join(came) or "none") + ".")
    return " ".join(parts)


def original_link(meta: dict, sha: str) -> str:
    cur = meta.get("original_copy") or ""
    if cur.startswith("http") and meta.get("sha256", "")[:12] in cur:
        return cur.replace(meta["sha256"][:12], sha[:12])
    return ""


def audit() -> list[dict]:
    rows = []
    for side in sorted((ROOT / "records").rglob("*.json")):
        try:
            meta = json.loads(side.read_text(encoding="utf-8"))
        except Exception:
            continue
        vers = meta.get("versions") if isinstance(meta, dict) else None
        if not vers or len(vers) < 2:
            continue
        md = side.with_suffix(".md")
        for old, new in zip(vers, vers[1:]):
            t_old, t_new = text_for(md, old["sha256"]), text_for(md, new["sha256"])
            row = {"document": meta.get("link_text") or meta.get("filename"), "board": meta.get("board"),
                   "kind": meta.get("kind"), "page": md.relative_to(ROOT).as_posix(),
                   "source_url": meta.get("source_url"),
                   "old": {"sha256": old["sha256"], "bytes": old.get("bytes"), "retrieved_utc": old.get("retrieved_utc"),
                           "http_last_modified": old.get("http_last_modified"), "original": original_link(meta, old["sha256"])},
                   "new": {"sha256": new["sha256"], "bytes": new.get("bytes"), "retrieved_utc": new.get("retrieved_utc"),
                           "http_last_modified": new.get("http_last_modified"), "original": original_link(meta, new["sha256"])}}
            if t_old is None or t_new is None:
                row["comparison"] = None
            else:
                row["comparison"] = compare(t_old, t_new)
            rows.append(row)
    rows.sort(key=lambda r: r["new"]["retrieved_utc"] or "", reverse=True)
    return rows


def day(iso: str | None) -> str:
    if not iso:
        return "unknown"
    d = dt.datetime.fromisoformat(iso).astimezone(dt.timezone(dt.timedelta(hours=-5)))
    return d.strftime("%b %-d, %Y")


def write(rows: list[dict]) -> None:
    sums = load_summaries()
    content = [r for r in rows if r["comparison"] and r["comparison"]["kind"] not in ("same text", "renumbered only")]
    same = [r for r in rows if r["comparison"] and r["comparison"]["kind"] in ("same text", "renumbered only")]
    unknown = [r for r in rows if not r["comparison"]]
    L = ["# Changed documents", "",
         "When the Town replaces a file it has already posted, the archive keeps both versions. This page compares "
         "the text of each pair and summarizes what changed. It is produced automatically from the archive's text "
         "copies, which can contain OCR errors; open the two originals to confirm any change before relying on it. "
         "Many replacements are routine, such as draft minutes replaced with approved minutes or attachments added "
         "to a packet. The \"What changed\" summaries are written by an AI model from the two versions and labeled; "
         "the counts, excerpts and links below them are computed directly. The archive began watching the Town's "
         "pages in November 2026, so only replacements since then appear here; a file replaced or removed before "
         "then can't be compared.", "",
         f"{len(rows)} replacement(s) of {len({r['page'] for r in rows})} document(s): {len(content)} with changed "
         f"text, {len(same)} with the same text in a re-saved file"
         + (f", {len(unknown)} not yet compared" if unknown else "") + ".", ""]
    if content:
        L += ["## Text changed", ""]
        for r in content:
            c = r["comparison"]
            o, n = r["old"], r["new"]
            links = " · ".join(x for x in [
                f"[archive page]({'../' + r['page']})",
                f"[earlier original]({o['original']})" if o["original"] else "",
                f"[newer original]({n['original']})" if n["original"] else "",
                f"[Town's file]({r['source_url']})" if r["source_url"] else ""] if x)
            s = sums.get(change_id(r))
            plain = ([f"**What changed:** {s['summary']} _({CATEGORIES.get(s['category'], 'Other')}"
                      + ("; expected" if s['category'] in EXPECTED else "") + ". Summary written by an AI model.)_", ""]
                     if s else [])
            L += [f"### {clip(r['document'], 160)}", "",
                  f"Board: {r['board']} · {r['kind']} · first version saved {day(o['retrieved_utc'])}, "
                  f"replacement found {day(n['retrieved_utc'])} · {c['kind']}", "",
                  *plain, summary_line(c), "", links, "",
                  "| Before | After |", "|---|---|"]
            shown = sorted(sorted(c["edits"], key=lambda e: -e["size"])[:8], key=c["edits"].index)
            for e in shown:
                ctx_b, ctx_a = clip(e["before"], 80), clip(e["after"], 80)
                L.append(f"| …{ctx_b} **{clip(e['old']) or '(nothing)'}** {ctx_a}… | "
                         f"…{ctx_b} **{clip(e['new']) or '(removed)'}** {ctx_a}… |")
            if len(c["edits"]) > 8:
                L.append(f"| {len(c['edits']) - 8} smaller change(s) not shown: see the two originals | |")
            L.append("")
    if same:
        L += ["## Same text, new file", "",
              "The file's fingerprint changed but its wording did not: usually a regenerated PDF, new file metadata, "
              "or only shifted page numbers.", "",
              "| Document | Board | Replacement found |", "|---|---|---|"]
        L += [f"| [{clip(r['document'], 120)}]({'../' + r['page']}) | {r['board']} | {day(r['new']['retrieved_utc'])} |"
              for r in same[:25]]
        if len(same) > 25:
            L.append(f"| {len(same) - 25} more, listed in [document-changes.json]({SITE}/blob/main/reports/document-changes.json) | | |")
        L.append("")
    if unknown:
        L += ["## Not yet compared", "", "The text of one version is not in the archive yet.", ""]
        L += [f"- [{clip(r['document'], 120)}]({'../' + r['page']}) ({day(r['new']['retrieved_utc'])})" for r in unknown]
        L.append("")
    OUT_MD.write_text("\n".join(L), encoding="utf-8")
    OUT_JSON.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")


RULES = """You are summarizing, for residents, how a document the Town of East Lyme had already posted was changed when
the Town replaced it. For each change [C#] below you get the document's name, its board and kind, the dates, and the
edits found by comparing the text of the two versions word for word: the words before and after each edit, what was
removed and what was added. The text comes from PDFs and OCR, so it can contain errors and odd line breaks.

For each change write:
- "summary": one to three plain sentences, at most 450 characters, saying what changed in the document, as the edits
  show it. Be concrete (which section, what kind of material) and neutral. Describe, don't judge: no words like
  "suspicious", "secretly", "hid" or "fixed a mistake" unless the edits plainly show a correction of a figure or name.
  Many replacements are routine: draft minutes replaced with approved minutes, rough notes replaced with finished
  minutes, attachments or later minutes added to a packet. Say so when that is what the edits show.
  Don't quote more than a few words, don't include links, and don't name members of the public.
- "category": exactly one of: """ + ", ".join(f"{k} ({v})" for k, v in CATEGORIES.items()) + """.

If the edits are too garbled to tell what changed, say that the text extraction differs and use ocr-or-formatting.
Write only what the edits support.
"""


def brief(out: Path) -> int:
    rows = audit()
    write(rows)
    sums = load_summaries()
    todo = [r for r in rows if r["comparison"] and r["comparison"]["kind"] not in ("same text", "renumbered only")
            and change_id(r) not in sums]
    if not todo:
        print("No changes waiting for a summary.")
        return 3
    L = ["# Brief: summaries of changed documents", "", "## Rules", "", RULES, "## Changes", ""]
    ids = {}
    for i, r in enumerate(todo, 1):
        c = r["comparison"]
        ids[f"C{i}"] = change_id(r)
        L += [f"### [C{i}] {r['document']}", "",
              f"Board: {r['board']} · kind: {r['kind']} · first version saved {day(r['old']['retrieved_utc'])} · "
              f"replacement found {day(r['new']['retrieved_utc'])}", "",
              summary_line(c), "", f"Edits ({len(c['edits'])}, largest first, up to 40):", ""]
        for e in sorted(c["edits"], key=lambda e: -e["size"])[:40]:
            L += [f"- before: …{clip(e['before'], 120)}", f"  removed: {clip(e['old'], 700) or '(nothing)'}",
                  f"  added: {clip(e['new'], 700) or '(nothing)'}", f"  after: {clip(e['after'], 120)}…"]
        L.append("")
    L += ["## Output", "", "Write a JSON array to the records file, one object per change, like",
          '[{"id": "C1", "summary": "...", "category": "approved-minutes"}]', ""]
    out.write_text("\n".join(L), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps(ids, indent=1), encoding="utf-8")
    print(f"{len(todo)} change(s) to summarize: {out}")
    return 0


BANNED = re.compile(r"https?://|\b(suspicious|secretly|hid|hidden|cover[- ]?up|scrub)", re.I)


def apply(brief_path: Path, records_path: Path) -> int:
    ids = json.loads(brief_path.with_suffix(".json").read_text(encoding="utf-8"))
    recs = json.loads(records_path.read_text(encoding="utf-8"))
    sums, bad = load_summaries(), []
    for rec in recs if isinstance(recs, list) else []:
        cid, s, cat = ids.get(str(rec.get("id"))), str(rec.get("summary", "")).strip(), rec.get("category")
        why = ("unknown id" if not cid else "category not in the list" if cat not in CATEGORIES else
               "empty or longer than 450 characters" if not s or len(s) > 450 else
               "contains a link or a judgment word" if BANNED.search(s) else "")
        if why:
            bad.append(f"{rec.get('id')}: {why}")
            continue
        sums[cid] = {"summary": s, "category": cat, "written_utc": dt.datetime.now(dt.timezone.utc).isoformat(
            timespec="seconds")}
    SUMMARIES.write_text(json.dumps(sums, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    write(audit())
    print(f"Saved {len(recs) - len(bad) if isinstance(recs, list) else 0} summary(ies); {len(bad)} rejected.")
    for b in bad:
        print("  rejected:", b)
    missing = set(ids) - {str(r.get("id")) for r in recs if isinstance(r, dict)} if isinstance(recs, list) else set(ids)
    if missing:
        print("  no summary for:", ", ".join(sorted(missing)))
    return 5 if bad or missing else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd")
    b = sp.add_parser("brief"); b.add_argument("--out", default="/tmp/changes-brief.md")
    a = sp.add_parser("apply"); a.add_argument("--brief", default="/tmp/changes-brief.md"); a.add_argument("--records", required=True)
    args = ap.parse_args()
    if args.cmd == "brief":
        return brief(Path(args.out))
    if args.cmd == "apply":
        return apply(Path(args.brief), Path(args.records))
    rows = audit()
    write(rows)
    n = sum(1 for r in rows if r["comparison"] and r["comparison"]["kind"] not in ("same text", "renumbered only"))
    print(f"{len(rows)} replacement(s); {n} with changed text. Wrote {OUT_MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
