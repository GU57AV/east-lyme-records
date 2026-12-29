#!/usr/bin/env python3
"""Unofficial archiver for East Lyme, CT public meeting records.

Crawls the board pages listed in config.json, finds every agenda/minutes
document linked from the yearly listing pages, and stores for each one:

  * the original file, unmodified                (records/.../<name>.pdf)
  * a searchable text copy with a metadata header (records/.../<name>.md)
  * a JSON sidecar with provenance and checksums  (records/.../<name>.json)

It also writes a dated change report (changes/YYYY-MM-DD.md) and a browsable
index per board. Files are never deleted: if a document disappears from the
Town's listing or changes, the sidecar records it and git keeps the old copy.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
from notify import notify, record, repo_url  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DOC_EXT = (".pdf", ".doc", ".docx")
MIN_CHARS_PER_PAGE = 40  # below this, treat a PDF as scanned and OCR it


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def log(msg: str) -> None:
    print(msg, flush=True)


class Fetcher:
    def __init__(self, user_agent: str, delay: float):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = user_agent
        self.delay = delay
        self._last = 0.0

    def get(self, url: str, **kw) -> requests.Response:
        for attempt in range(4):
            wait = self.delay - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                r = self.s.get(url, timeout=60, **kw)
                self._last = time.monotonic()
                if r.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(f"HTTP {r.status_code}")
                return r
            except (requests.RequestException,) as e:
                self._last = time.monotonic()
                backoff = 5 * (2 ** attempt)
                log(f"  retry {attempt + 1} for {url}: {e}; sleeping {backoff}s")
                time.sleep(backoff)
        raise RuntimeError(f"giving up on {url}")


def main_links(html: str, page_url: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    main = soup.find("main") or soup.find("article") or soup.body or soup
    out = []
    for a in main.find_all("a", href=True):
        out.append((urljoin(page_url, a["href"]).split("#")[0], " ".join(a.get_text().split())))
    return out


def is_doc(url: str) -> bool:
    return urlparse(url).path.lower().endswith(DOC_EXT)


def classify(listing_url: str, link_text: str, doc_url: str) -> dict:
    slug = urlparse(listing_url).path.rstrip("/").rsplit("/", 1)[-1].lower()
    name = unquote(urlparse(doc_url).path.rsplit("/", 1)[-1])
    hay = f"{slug} {link_text} {name}".lower()
    if "minute" in slug:
        kind = "minutes"
    elif "agenda" in slug:
        kind = "agendas"
    elif "minute" in hay:
        kind = "minutes"
    elif "agenda" in hay:
        kind = "agendas"
    else:
        kind = "other"
    m = re.search(r"(?<!\d)(19|20)\d{2}(?!\d)", slug)
    upload = re.search(r"/wp-content/uploads/(\d{4})/(\d{2})/", urlparse(doc_url).path)
    year = m.group(0) if m else (upload.group(1) if upload else "unknown")
    sub = "subcommittee" if re.search(r"sub-?committee", slug) else ""
    return {
        "kind": kind,
        "year": year,
        "subcommittee": bool(sub),
        "upload_folder": f"{upload.group(1)}-{upload.group(2)}" if upload else None,
        "filename": name,
    }


def safe_name(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-")
    return name or "document"


def pdf_pages(path: Path) -> int:
    try:
        out = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True, timeout=60).stdout
        m = re.search(r"^Pages:\s+(\d+)", out, re.M)
        return int(m.group(1)) if m else 0
    except Exception:
        return 0


def extract_text(path: Path) -> tuple[str, str]:
    """Return (text, method). Never modifies the original file."""
    if path.suffix.lower() in (".html", ".htm"):
        soup = BeautifulSoup(path.read_bytes(), "html.parser")
        for t in soup(["script", "style"]):
            t.decompose()
        return "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip()), "html text"
    if path.suffix.lower() != ".pdf":
        return "", "none (not a PDF)"
    try:
        text = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True,
                              text=True, timeout=300).stdout
    except Exception:
        text = ""
    pages = max(pdf_pages(path), 1)
    if len(text.strip()) >= MIN_CHARS_PER_PAGE * pages:
        return text, "pdftotext"
    with tempfile.TemporaryDirectory() as td:
        if shutil.which("ocrmypdf"):
            sidecar = Path(td) / "out.txt"
            r = subprocess.run(["ocrmypdf", "--skip-text", "--quiet", "--sidecar", str(sidecar),
                                str(path), str(Path(td) / "out.pdf")], capture_output=True, text=True,
                               timeout=1800)
            if r.returncode == 0 and sidecar.exists():
                return sidecar.read_text(errors="replace"), "ocrmypdf (OCR)"
        if shutil.which("tesseract") and shutil.which("pdftoppm"):
            subprocess.run(["pdftoppm", "-r", "300", "-png", str(path), str(Path(td) / "p")],
                           capture_output=True, timeout=1800)
            parts = []
            for img in sorted(Path(td).glob("p-*.png")):
                r = subprocess.run(["tesseract", str(img), "-", "--psm", "3"], capture_output=True,
                                   text=True, timeout=600)
                parts.append(r.stdout)
            if any(p.strip() for p in parts):
                return "\f".join(parts), "tesseract (OCR)"
    return text, "pdftotext (little or no text found)"


def write_text_copy(md_path: Path, meta: dict, text: str) -> None:
    head = [
        "---",
        f"title: {json.dumps(meta['link_text'] or meta['filename'])}",
        f"board: {meta['board']}",
        f"kind: {meta['kind']}",
        f"source_url: {meta['source_url']}",
        f"listing_page: {meta['listing_page']}",
        f"sha256: {meta['sha256']}",
        f"text_method: {meta['text_method']}",
        f"first_seen_utc: {meta['first_seen_utc']}",
        "---",
        "",
        "> Unofficial text copy made automatically from the Town's file. OCR may contain errors; "
        f"the original is authoritative: {meta.get('original_copy') or meta['source_url']}",
        "",
        "```text",
        text.replace("```", "'''").rstrip(),
        "```",
        "",
    ]
    md_path.write_text("\n".join(head), encoding="utf-8")


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def crawl_board(f: Fetcher, board: dict, full: bool = True, quick: bool = False,
                checks: dict | None = None) -> tuple[list[dict], bool]:
    """Return ([{url, link_text, listing_page}], complete) for every document.
    `checks` records when each listing page was read, for posting-window evidence."""
    base = board["url"]
    base_path = urlparse(base).path
    html = f.get(base).text
    if checks is not None:
        checks[base] = now_utc()
    listings = []
    for url, text in main_links(html, base):
        p = urlparse(url)
        if p.netloc == urlparse(base).netloc and p.path.startswith(base_path) and p.path.rstrip("/") != base_path.rstrip("/"):
            if not is_doc(url) and url not in listings:
                listings.append(url)
    if not full:
        # Daily runs only re-read the current and previous year's listings to keep load low;
        # full runs (initial import, weekly recheck, manual) read everything.
        yr = dt.date.today().year
        recent = {str(yr), str(yr - 1), str(yr + 1)}
        listings = [u for u in listings if any(y in urlparse(u).path for y in recent)
                    or not re.search(r"(19|20)\d{2}", urlparse(u).path)]
    if quick:
        # Frequent checks between daily runs: only this year's (and next year's) agenda pages,
        # so a newly posted agenda's posting time is known to within a few hours.
        yr = dt.date.today().year
        listings = [u for u in listings if re.search(r"agenda", urlparse(u).path, re.I)
                    and any(str(y) in urlparse(u).path for y in (yr, yr + 1))]
    log(f"[{board['slug']}] {len(listings)} listing pages"
        f"{' (current agendas only)' if quick else '' if full else ' (recent years only)'}")
    found, seen, complete = [], set(), True
    # Documents linked directly from the board page count too.
    pages = [(base, html, 0)] + [(u, None, 1) for u in listings]
    depth = int(board.get("depth", 1))  # 2: listing pages have listing pages of their own (the Town's budget pages)
    queued = {base} | set(listings)
    for url, body, level in pages:  # pages grows while it is read when depth > 1
        if body is None:
            r = f.get(url)
            if r.status_code != 200:
                log(f"  skip listing {url}: HTTP {r.status_code}")
                complete = False
                continue
            body = r.text
            if checks is not None:
                checks[url] = now_utc()
        if 1 <= level < depth:
            lp = urlparse(url).path.rstrip("/")
            for sub, _ in main_links(body, url):
                sp = urlparse(sub)
                if (sp.netloc == urlparse(base).netloc and sp.path.startswith(lp + "/") and not is_doc(sub)
                        and sub not in queued):
                    queued.add(sub)
                    pages.append((sub, None, level + 1))
        for doc, text in main_links(body, url):
            if is_doc(doc) and doc not in seen:
                seen.add(doc)
                found.append({"url": doc, "link_text": text, "listing_page": url})
    log(f"[{board['slug']}] {len(found)} documents linked")
    return found, complete


def run(args) -> int:
    cfg = load_json(ROOT / args.config, None)
    if not cfg:
        log("config not found")
        return 1
    ua = cfg.get("user_agent", "east-lyme-records-archiver")
    if os.environ.get("GITHUB_REPOSITORY"):  # a fork identifies itself as the fork, not this repository
        ua = re.sub(r"\(\+https://github\.com/[^)]*\)", f"(+https://github.com/{os.environ['GITHUB_REPOSITORY']})", ua)
    f = Fetcher(ua, float(cfg.get("delay_seconds", 2)))
    state_path = ROOT / "state" / "state.json"
    state = load_json(state_path, {"initial_import_complete": False, "runs": 0})
    imported = set(state.get("boards_imported", []))
    if not imported and state.get("initial_import_complete"):
        imported = {"board-of-selectmen"}  # archive started with this board only
    initial = any(b["slug"] not in imported for b in cfg["boards"])
    today = dt.date.today().isoformat()
    report = {"new": [], "changed": [], "removed": [], "restored": [], "errors": []}
    init_report = {"new": [], "changed": [], "removed": [], "restored": [], "errors": []}
    processed = 0
    incomplete = False
    deadline = time.monotonic() + args.time_budget * 60 if args.time_budget else float("inf")
    # Individually watched files (e.g., the code publisher's list of new ordinances) are
    # checked on every run, since each is a single request.
    watch_report = {"new": [], "changed": [], "removed": [], "restored": [], "errors": []}
    for w in cfg.get("watch", []):
        try:
            process_watch(f, cfg, w, watch_report)
        except Exception as e:
            watch_report["errors"].append(f"{w['url']}: {e}")
    if any(watch_report.values()):
        write_report(today, watch_report, False, False, heading="Watched files")
        items = watch_report["new"] + watch_report["changed"] + watch_report["removed"]
        if items:
            notify("East Lyme: new-ordinance list or a linked ordinance changed",
                   "\n".join(x.split(" — ")[0] for x in items[:8]) + ("\n…" if len(items) > 8 else ""),
                   priority="high", tags=["scroll"], click=repo_url("charter_code/new-ordinances.md"))
        write_manifest()
    write_new_ordinances(cfg)
    if not initial and not args.force and state.get("last_full_run_utc"):
        age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(state["last_full_run_utc"])
        if age < dt.timedelta(hours=float(cfg.get("min_hours_between_runs", 20))):
            log(f"last full run {age} ago; doing a quick check of current agenda pages")
            args.quick = True

    # Town calendar: one request per month, recent and upcoming months every run.
    try:
        import towncal
        cal = towncal.sync(f, cfg, state, deadline, quick=args.quick, log=log)
        towncal.write_changes(today, cal)
        for kind in ("new", "changed", "removed", "restored"):
            for line in cal[kind]:
                record(line.split(" — ")[0], line, repo_url("reports/calendar.md"), feed="calendar")
        if cal["new"] or cal["changed"] or cal["removed"]:
            write_manifest()
    except Exception as e:  # noqa: BLE001  (the calendar is a cross-check; never block the archive)
        log(f"calendar sync failed: {e}")

    # Rotating verification: each full run re-downloads (conditionally) the N archived documents
    # checked longest ago, so silent replacements are caught without re-checking everything at once.
    verified_path = ROOT / "state" / "verified.json"
    verified = load_json(verified_path, {})
    verify_set: set[str] = set()
    if args.verify and not initial and not args.quick:
        pool = []
        for side in (ROOT / "records").rglob("*.json"):
            if side.parent.name == "linked" or "watched" in side.parts:
                continue
            m = load_json(side, None)
            if m and m.get("source_url") and not m.get("removed_from_listing_utc"):
                recent = m.get("year", "") >= str(dt.date.today().year - 1)
                last = verified.get(m["source_url"], m.get("first_seen_utc", ""))
                pool.append((not recent, last, m["source_url"]))
        pool.sort()
        verify_set = {u for _, _, u in pool[:args.verify]}
        log(f"verifying {len(verify_set)} archived documents (recent years first, oldest check first)")

    prev_checks = dict(state.get("listing_checks", {}))
    page_checks: dict = {}
    for board in cfg["boards"]:
        bdir = ROOT / "records" / board["slug"]
        binit = board["slug"] not in imported  # this board's first (initial) import
        brep = init_report if binit else report
        board_incomplete = False
        if binit and (args.quick or time.monotonic() > deadline):
            incomplete = incomplete or not args.quick
            continue
        try:
            full = binit or args.recheck or args.force
            cache = state.setdefault("doc_cache", {}).get(board["slug"])
            fresh = cache and (dt.datetime.now(dt.timezone.utc)
                               - dt.datetime.fromisoformat(cache["at"])) < dt.timedelta(hours=24)
            if binit and fresh:
                # During the initial import, reuse the document list from the last full read of the
                # listing pages (less than a day old) instead of re-reading ~70 pages every batch.
                docs, complete = cache["docs"], False
                log(f"[{board['slug']}] using cached list of {len(docs)} documents from {cache['at']}")
            else:
                docs, complete = crawl_board(f, board, full and not args.quick, args.quick, page_checks)
                complete = complete and full and not args.quick  # removals only after reading every listing
                if binit:
                    state["doc_cache"][board["slug"]] = {"at": now_utc(), "docs": docs}
        except Exception as e:
            brep["errors"].append(f"{board['slug']}: crawl failed: {e}")
            incomplete = True  # never treat a failed crawl as a finished import
            continue
        live_urls = {d["url"] for d in docs}
        if board.get("highbond"):
            # The Board of Education's own meeting portal (Diligent Community / HighBond).
            try:
                import highbond
                pdocs, _, pending = highbond.crawl(f, board, state, full and not args.quick, args.quick,
                                                   page_checks, deadline, log)
                docs = docs + [d for d in pdocs if d["url"] not in live_urls]
                if pending:
                    incomplete = board_incomplete = True
            except Exception as e:  # noqa: BLE001
                brep["errors"].append(f"{board['slug']}: portal crawl failed: {e}")
                incomplete = board_incomplete = True

        by_url = normalize_names(bdir)  # source URL -> sidecar path (also date-prefixes old names)
        for d in docs:
            c = ({"kind": d["kind"], "year": d["year"], "subcommittee": d["subcommittee"],
                  "upload_folder": None, "filename": d["filename"]} if "kind" in d
                 else classify(d["listing_page"], d["link_text"], d["url"]))
            folder = bdir / ("subcommittee" if c["subcommittee"] else "board") / c["year"] / c["kind"]
            ext = Path(c["filename"]).suffix.lower() or ".pdf"
            if d["url"] in by_url:
                side = by_url[d["url"]]
                folder, stem = side.parent, side.stem
            else:
                stem = dated_stem(c["filename"], d["link_text"], c["year"], c["upload_folder"])
                side = folder / f"{stem}.json"
                if side.exists():  # same name from a different URL: keep both
                    stem = f"{stem}--{hashlib.sha1(d['url'].encode()).hexdigest()[:8]}"
                    side = folder / f"{stem}.json"
            meta = load_json(side, None)

            if meta and meta.get("removed_from_listing_utc"):
                meta.pop("removed_from_listing_utc", None)
                brep["restored"].append(d["url"])
                side.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

            if meta and not args.recheck and d["url"] not in verify_set:
                continue  # already archived; re-checked on a rotating schedule (see --verify)
            if (args.max_new and processed >= args.max_new) or time.monotonic() > deadline:
                incomplete = True
                board_incomplete = True
                continue

            headers = {}
            if meta and meta.get("etag"):
                headers["If-None-Match"] = meta["etag"]
            if meta and meta.get("http_last_modified"):
                headers["If-Modified-Since"] = meta["http_last_modified"]
            try:
                r = f.get(d["url"], headers=headers)
            except Exception as e:
                brep["errors"].append(f"{d['url']}: {e}")
                continue
            verified[d["url"]] = now_utc()
            if r.status_code == 304:
                continue
            if r.status_code != 200:
                brep["errors"].append(f"{d['url']}: HTTP {r.status_code}")
                continue
            data = r.content
            sha = hashlib.sha256(data).hexdigest()
            if meta and meta.get("sha256") == sha:
                continue
            processed += 1
            folder.mkdir(parents=True, exist_ok=True)
            doc_path = folder / f"{stem}{ext}"
            doc_path.write_bytes(data)
            first_seen = meta["first_seen_utc"] if meta else now_utc()
            history = (meta or {}).get("versions", [])
            history.append({"sha256": sha, "bytes": len(data), "retrieved_utc": now_utc(),
                            "http_last_modified": r.headers.get("Last-Modified")})
            text, method = extract_text(doc_path)
            stored = store_original(cfg, board["slug"], c["year"], doc_path, stem, ext, sha)
            new_meta = {
                "board": board["slug"],
                "kind": c["kind"],
                "year": c["year"],
                "subcommittee": c["subcommittee"],
                "link_text": d["link_text"],
                "filename": c["filename"],
                "source_url": d["url"],
                "listing_page": d["listing_page"],
                "upload_folder": c["upload_folder"],
                "first_seen_utc": first_seen,
                "seen_in_initial_import": binit if not meta else meta.get("seen_in_initial_import", binit),
                # The last time the listing page was read without this document on it: the document
                # was posted after this moment and no later than first_seen_utc.
                "not_on_site_at_utc": (meta or {}).get("not_on_site_at_utc") if meta
                else (None if binit else prev_checks.get(d["listing_page"])),
                "sha256": sha,
                "bytes": len(data),
                "pages": pdf_pages(doc_path) if ext == ".pdf" else None,
                "http_last_modified": r.headers.get("Last-Modified"),
                "etag": r.headers.get("ETag"),
                "text_method": method,
                "original_copy": stored,
                "versions": history,
            }
            new_meta.update(d.get("extra", {}))
            side.write_text(json.dumps(new_meta, indent=2) + "\n", encoding="utf-8")
            old_md = folder / f"{stem}.md"
            if meta and old_md.exists() and meta.get("sha256"):
                # Keep the replaced version's text for the document auditor (archiver/changes.py).
                keep = ROOT / "versions" / f"{old_md.relative_to(ROOT).with_suffix('')}--{meta['sha256'][:12]}.md"
                keep.parent.mkdir(parents=True, exist_ok=True)
                keep.write_text(old_md.read_text(encoding="utf-8"), encoding="utf-8")
            write_text_copy(old_md, new_meta, text)
            (brep["changed"] if meta else brep["new"]).append(
                f"{d['link_text'] or c['filename']} — {d['url']}")
            log(f"  {'changed' if meta else 'new'}: {d['url']} ({method})")

        # Mark documents that vanished from the Town's listing (files are kept).
        for side in (bdir.rglob("*.json") if bdir.exists() and complete else []):
            meta = load_json(side, None)
            if (meta and meta.get("source_url") not in live_urls and not meta.get("removed_from_listing_utc")
                    and meta.get("source") != "highbond"):
                meta["removed_from_listing_utc"] = now_utc()
                side.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
                brep["removed"].append(f"{meta.get('link_text') or meta.get('filename')} — {meta['source_url']}")

        write_index(bdir, board)
        if binit and not board_incomplete:
            imported.add(board["slug"])
            state.get("doc_cache", {}).pop(board["slug"], None)
            log(f"[{board['slug']}] initial import complete")

    state.setdefault("listing_checks", {}).update(page_checks)
    write_master_index(cfg, imported)
    state["boards_imported"] = sorted(imported)
    state["initial_import_complete"] = all(b["slug"] in imported for b in cfg["boards"])
    if not incomplete and not args.quick:
        state.pop("doc_cache", None)
        state["last_full_run_utc"] = now_utc()
    state["runs"] = state.get("runs", 0) + 1
    state["last_run_utc"] = now_utc()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    if verified:
        verified_path.write_text(json.dumps(verified, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    write_report(today, init_report, True, incomplete, heading="Initial import of newly added boards")
    write_report(today, report, False, False)
    if report["removed"] or report["changed"]:
        gone, changed = report["removed"], report["changed"]
        notify(f"East Lyme: {len(gone)} document(s) removed, {len(changed)} changed on the Town site",
               "\n".join(("Removed: " + x.split(" — ")[0]) for x in gone[:6])
               + ("\n" if gone and changed else "")
               + "\n".join(("Changed: " + x.split(" — ")[0]) for x in changed[:6]),
               priority="high", tags=["eyes"], click=repo_url(f"changes/{today}.md"))
    write_manifest()
    if cfg.get("wayback_new_documents"):
        submit_wayback(f, report["new"] + report["changed"])
    log(f"done: {len(report['new'])} new, {len(init_report['new'])} imported, {len(report['changed'])} changed, "
        f"{len(report['removed'])} removed, {len(report['errors']) + len(init_report['errors'])} errors"
        + (" (more remain; run again)" if incomplete else ""))
    return 0


def archive_single(f: Fetcher, cfg: dict, url: str, name: str, folder: Path, slug: str,
                   release_tag: str, report: dict, force: bool = False) -> bytes | None:
    """Fetch one file at a fixed address and archive a new version whenever its content changes.
    Returns the file's bytes when it was downloaded (new or changed), else None."""
    side = folder / f"{slug}.json"
    meta = load_json(side, None)
    headers = {}
    if meta and meta.get("etag") and not force:
        headers["If-None-Match"] = meta["etag"]
    if meta and meta.get("http_last_modified") and not force:
        headers["If-Modified-Since"] = meta["http_last_modified"]
    r = f.get(url, headers=headers)
    if r.status_code == 304:
        return None
    if r.status_code != 200:
        if meta and r.status_code == 404 and not meta.get("removed_from_listing_utc"):
            meta["removed_from_listing_utc"] = now_utc()
            side.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
            report["removed"].append(f"{name} (HTTP 404) — {url}")
        else:
            report["errors"].append(f"{url}: HTTP {r.status_code}")
        return None
    data = r.content
    sha = hashlib.sha256(data).hexdigest()
    if meta and meta.get("sha256") == sha:
        return data
    folder.mkdir(parents=True, exist_ok=True)
    ext = Path(urlparse(url).path).suffix.lower() or ".pdf"
    doc_path = folder / f"{slug}{ext}"
    doc_path.write_bytes(data)
    text, method = extract_text(doc_path)
    stored = store_original(cfg, "watched", release_tag, doc_path, slug, ext, sha)
    lm = r.headers.get("Last-Modified")
    versions = (meta or {}).get("versions", [])
    versions.append({"sha256": sha, "bytes": len(data), "retrieved_utc": now_utc(),
                     "http_last_modified": lm, "original_copy": stored})
    new_meta = {
        "board": "watched", "kind": "watched-file", "year": "", "subcommittee": False,
        "link_text": name, "filename": Path(urlparse(url).path).name,
        "source_url": url, "listing_page": url, "upload_folder": None,
        "first_seen_utc": meta["first_seen_utc"] if meta else now_utc(),
        "seen_in_initial_import": meta.get("seen_in_initial_import", True) if meta else True,
        "sha256": sha, "bytes": len(data), "pages": pdf_pages(doc_path) if ext == ".pdf" else None,
        "http_last_modified": lm, "etag": r.headers.get("ETag"),
        "text_method": method, "original_copy": stored, "versions": versions,
    }
    side.write_text(json.dumps(new_meta, indent=2) + "\n", encoding="utf-8")
    write_text_copy(folder / f"{slug}.md", new_meta, text)
    (report["changed"] if meta else report["new"]).append(f"{name} (server last-modified: {lm}) — {url}")
    log(f"  watched {'changed' if meta else 'first copy'}: {url}")
    return data


def pdf_links(data: bytes) -> list[str]:
    """Web links embedded in a PDF's link annotations."""
    found = re.findall(rb"/URI\s*\(([^)]*)\)", data)
    out = []
    for raw in found:
        u = raw.decode("latin-1").strip()
        if u.lower().startswith(("http://", "https://")) and u not in out:
            out.append(u)
    return out


def pdf_link_rows(data: bytes) -> list[str]:
    """Link targets in top-to-bottom page order (duplicates kept), from a PDF whose link
    annotations are stored as plain objects. Empty if the layout can't be read."""
    try:
        objs = {int(m.group(1)): m.group(2) for m in re.finditer(rb"(\d+)\s+0\s+obj\s*(.*?)endobj", data, re.S)}
        acts = {}
        for n, b in objs.items():
            u = re.search(rb"/URI\s*\(([^)]*)\)", b)
            if u and re.search(rb"/S\s*/URI", b):
                acts[n] = u.group(1).decode("latin-1")
        anns = []
        for n, b in objs.items():
            if re.search(rb"/Subtype\s*/Link", b):
                r = re.search(rb"/Rect\s*\[\s*([\d.\-]+)\s+([\d.\-]+)", b)
                a = re.search(rb"/A\s+(\d+)\s+0\s+R", b)
                inline = re.search(rb"/URI\s*\(([^)]*)\)", b)
                target = acts.get(int(a.group(1))) if a else (inline.group(1).decode("latin-1") if inline else None)
                if r and target:
                    anns.append((-float(r.group(2)), float(r.group(1)), target))
        return [u for _, _, u in sorted(anns)]
    except Exception:
        return []


def als_rows(text: str) -> list[dict]:
    """Entries in the Advance Legislative Service list: ordinance no., date adopted, subject."""
    rows, cur = [], None
    for line in text.splitlines():
        m = re.match(r"\s*No\.\s*([-\w]*)\s+(\d{1,2}/\d{1,2}/\d{2,4})\s+(.*\S)", line)
        if m:
            cur = {"number": m.group(1).strip("-") or None, "adopted": m.group(2), "subject": m.group(3).strip()}
            rows.append(cur)
        elif cur and line.strip() and line.startswith(" " * 20):
            cur["subject"] += " " + line.strip()
        elif not line.strip():
            cur = None
    return rows


def process_watch(f: Fetcher, cfg: dict, w: dict, report: dict) -> None:
    folder = ROOT / "records" / "watched" / w["slug"]
    rows_file = folder / "rows.json"
    force = bool(w.get("follow_links")) and not rows_file.exists()  # one-time backfill of rows.json
    data = archive_single(f, cfg, w["url"], w["name"], folder, w["slug"], w["slug"], report, force=force)
    if data is not None and w.get("follow_links"):
        md = folder / f"{w['slug']}.md"
        text = md.read_text(encoding="utf-8", errors="replace") if md.exists() else ""
        rows, order = als_rows(text), pdf_link_rows(data)
        mapped = bool(rows) and len(rows) == len(order)
        for i, row in enumerate(rows):
            row["url"] = order[i] if mapped else None
        sm = re.search(r"passed\s+since\s+([A-Z][a-z]+\.?\s+\d{1,2},\s+\d{4})", text)
        since = sm.group(1) if sm else None
        prev = load_json(rows_file, None)
        folder.mkdir(parents=True, exist_ok=True)
        rows_file.write_text(json.dumps({"list_sha256": hashlib.sha256(data).hexdigest(), "mapped": mapped,
                                         "since": since, "rows": rows, "links_in_order": order},
                                        indent=2) + "\n", encoding="utf-8")
        if prev and prev.get("rows") is not None:
            new_edition_alert(w, prev, rows, since)
    if not w.get("follow_links"):
        return
    links_file = folder / "links.json"
    known = load_json(links_file, {})
    if data is None:
        current = [u for u, v in known.items() if not v.get("unlinked_utc")]
    else:
        current = pdf_links(data)
        host = urlparse(w["url"]).netloc
        if w.get("same_host_only", True):
            current = [u for u in current if urlparse(u).netloc == host]
        for u in current:
            if u not in known:
                known[u] = {"first_linked_utc": now_utc()}
            known[u].pop("unlinked_utc", None)
        for u, v in known.items():
            if u not in current and not v.get("unlinked_utc"):
                v["unlinked_utc"] = now_utc()
                report["removed"].append(f"Link removed from {w['name']} — {u}")
        folder.mkdir(parents=True, exist_ok=True)
        links_file.write_text(json.dumps(known, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    # Every document the list links to is hashed and re-checked on each run.
    for u in current:
        name = Path(urlparse(u).path).name
        archive_single(f, cfg, u, f"{name} (linked from {w['name']})", folder / "linked",
                       safe_name(Path(name).stem), w["slug"], report)


_releases: set[str] = set()


def store_original(cfg: dict, board: str, year: str, path: Path, stem: str, ext: str, sha: str) -> str:
    """Keep the original file. With storage 'release' (default on GitHub), upload it as a
    GitHub Release asset named with its checksum, so every version is kept without
    bloating the git history. Returns where the copy lives."""
    mode = cfg.get("original_storage", "release")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if mode != "release" or not repo or not shutil.which("gh"):
        return str(path.relative_to(ROOT))
    tag = f"{board}-{year}"
    asset = f"{stem}--{sha[:12]}{ext}"
    if tag not in _releases:
        if subprocess.run(["gh", "release", "view", tag], capture_output=True).returncode != 0:
            subprocess.run(["gh", "release", "create", tag, "--title", f"{board} {year} originals",
                            "--notes", "Original files as downloaded from eltownhall.com. Unofficial archive; "
                            "file names end with the first 12 characters of the SHA-256 checksum."],
                           capture_output=True)
        _releases.add(tag)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / asset
        shutil.copyfile(path, tmp)
        r = subprocess.run(["gh", "release", "upload", tag, str(tmp)], capture_output=True, text=True)
    if r.returncode != 0 and "already" not in (r.stderr + r.stdout).lower():
        log(f"  release upload failed for {asset}: {r.stderr.strip()}")
        return str(path.relative_to(ROOT))
    path.unlink()  # originals live in the release, not in git
    return f"https://github.com/{repo}/releases/download/{tag}/{asset}"


def write_manifest() -> None:
    """Write a dated manifest of every archived file's SHA-256 when the set of hashes changes.
    The workflow stamps each new manifest with OpenTimestamps (Bitcoin-anchored proof)."""
    rows = []
    sides = (sorted((ROOT / "records").rglob("*.json")) + sorted((ROOT / "charter_code").rglob("*.json"))
             + sorted((ROOT / "calendar").rglob("*.json")))
    for side in sides:
        m = load_json(side, None)
        if isinstance(m, dict) and m.get("sha256") and m.get("source_url"):
            rows.append(f"{m['sha256']}  {m['source_url']}  {side.relative_to(ROOT).with_suffix('')}")
    try:
        import foia
        foia.write_index()
        rows += foia.files_for_manifest()
    except Exception as e:  # noqa: BLE001
        print(f"FOIA folder skipped: {e}")
    if not rows:
        return
    rows.sort(key=lambda r: r.split("  ", 2)[2])
    body = "\n".join(rows) + "\n"
    mdir = ROOT / "manifests"
    mdir.mkdir(exist_ok=True)
    previous = sorted(mdir.glob("*.txt"))
    if previous:
        old = previous[-1].read_text(encoding="utf-8")
        if old.split("\n\n", 1)[-1] == body:
            return
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    header = (f"# East Lyme Records (unofficial) manifest {stamp}\n"
              f"# {len(rows)} documents. Each line: SHA-256 of the original file, source URL, archive path.\n"
              "# A matching .ots file is an OpenTimestamps proof that this exact list existed by the\n"
              "# time of the Bitcoin block it names. Verify at https://opentimestamps.org\n\n")
    (mdir / f"{stamp}.txt").write_text(header + body, encoding="utf-8")
    log(f"manifest written: manifests/{stamp}.txt ({len(rows)} documents)")


def write_report(today: str, rep: dict, initial: bool, incomplete: bool, heading: str = "") -> None:
    if not any(rep.values()):
        return
    out = ROOT / "changes" / f"{today}.md"
    out.parent.mkdir(exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%H:%M UTC")
    lines = [f"# Changes found {today}", ""] if not out.exists() else []
    lines += [f"### {heading + ' — ' if heading else ''}check at {stamp}", ""]
    if initial:
        lines += ["_Initial import: these documents were already on the Town website when the archive "
                  "started, so the dates here show when they were archived, not when the Town posted them._", ""]
    if incomplete:
        lines += ["_Import in progress; more documents will be added on the next run._", ""]
    for key, title in (("new", "New documents"), ("changed", "Documents whose content changed"),
                       ("removed", "Documents no longer linked on the Town website (copies kept)"),
                       ("restored", "Documents linked again"), ("errors", "Errors")):
        if rep[key]:
            lines += [f"## {title} ({len(rep[key])})", ""] + [f"- {x}" for x in rep[key]] + [""]
    mode = "a" if out.exists() else "w"
    with out.open(mode, encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun",
                                      "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
MON = (r"(jan(?:uary|uay)?|feb(?:ruary|uary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
       r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")


def _mk(y, m, d):
    try:
        y = int(y)
        y = y + 2000 if y < 100 else y
        if not 1990 <= y <= 2100:
            return None
        return dt.date(y, int(m), int(d))
    except Exception:
        return None


def meeting_date(*texts, default_year=None):
    """Best-effort meeting date from a document's title or file name."""
    for t in texts:
        if not t:
            continue
        s = re.sub(r"[_+]", " ", t)
        s = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", s, flags=re.I)  # 17Jan2024 -> 17 Jan 2024
        low = s.replace("-", " ").replace(".", " ").replace(",", " ").lower()
        # Multi-day titles ("March 13-14 2017", "April 6, 8, 9 & 27 2020"): take the first day and the
        # four-digit year, so a second day number is never read as a two-digit year.
        m = re.search(MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?"
                      r"(?:\s+(?:&|and)?\s*\d{1,2}(?:st|nd|rd|th)?)+\s+(\d{4})\b", low)
        if m and (d := _mk(m.group(3), MONTHS[m.group(1)[:3]], m.group(2))):
            return d
        m = re.search(MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?\s+(\d{4}|\d{2})\b", low)
        if m:
            yy = m.group(3)
            # "March 9-11" listed under 2020 is a day range, not March 9, 2011.
            if (len(yy) == 2 and default_year and str(default_year).isdigit()
                    and abs(2000 + int(yy) - int(default_year)) > 1):
                yy = str(default_year)
            if d := _mk(yy, MONTHS[m.group(1)[:3]], m.group(2)):
                return d
        m = re.search(r"\b(\d{1,2})\s+" + MON + r"\s+(\d{4}|\d{2})\b", low)
        if m and (d := _mk(m.group(3), MONTHS[m.group(2)[:3]], m.group(1))):
            return d
    for t in texts:
        if not t:
            continue
        s = re.sub(r"[_+.\-/]", " ", t)
        m = re.search(r"\b(19|20)(\d{2})\s+(\d{1,2})\s+(\d{1,2})\b", s)
        if m and (d := _mk(m.group(1) + m.group(2), m.group(3), m.group(4))):
            return d
        m = re.search(r"\b(\d{1,2})\s+(\d{1,2})\s+((?:19|20)?\d{2})\b", s)
        if m and (d := _mk(m.group(3), m.group(1), m.group(2))):
            return d
        m = re.search(r"(?<!\d)(\d{2})(\d{2})(20\d{2})(?!\d)", s)  # 09162026
        if m and (d := _mk(m.group(3), m.group(1), m.group(2))):
            return d
        m = re.search(r"(?<!\d)(\d{2})(\d{2})(\d{2})(?!\d)", s)  # 091620
        if m and (d := _mk(m.group(3), m.group(1), m.group(2))):
            return d
    if default_year:  # e.g. "November 4 Supporting Documentation" listed under a given year
        for t in texts:
            if not t:
                continue
            s = re.sub(r"[_+.\-/,]", " ", t).lower()
            m = re.search(MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b", s)
            if m and (d := _mk(default_year, MONTHS[m.group(1)[:3]], m.group(2))):
                return d
    return None


DATED = re.compile(r"^(\d{4}-\d{2}-\d{2})_")


def dated_stem(filename: str, link_text: str, year: str, upload_folder: str | None) -> str:
    """File name used in the archive: meeting date first, so folders list in date order."""
    base = safe_name(Path(filename).stem)
    d = meeting_date(filename, link_text, default_year=year if str(year).isdigit() else None)
    if d:
        prefix = d.isoformat()
    elif upload_folder:
        prefix = f"{upload_folder}-00"
    else:
        prefix = f"{year if str(year).isdigit() else '0000'}-00-00"
    return f"{prefix}_{base}"


def normalize_names(bdir: Path) -> dict:
    """Give every archived document in a board a date-prefixed name (renaming its .json, .md and any
    local original together) and return a map of source URL -> sidecar path."""
    by_url = {}
    if not bdir.exists():
        return by_url
    for side in sorted(bdir.rglob("*.json")):
        m = load_json(side, None)
        if not isinstance(m, dict) or "source_url" not in m:
            continue
        if not DATED.match(side.stem):
            fname = m.get("filename") or m["source_url"].rsplit("/", 1)[-1]
            new_stem = dated_stem(fname, m.get("link_text", ""), m.get("year", ""), m.get("upload_folder"))
            if side.stem.endswith(tuple(f"--{h}" for h in [hashlib.sha1(m["source_url"].encode()).hexdigest()[:8]])):
                new_stem += "--" + hashlib.sha1(m["source_url"].encode()).hexdigest()[:8]
            target = side.with_name(new_stem + ".json")
            if not target.exists():
                for old in side.parent.glob(side.stem + ".*"):
                    if old.stem == side.stem:
                        old.rename(old.with_name(new_stem + old.suffix))
                if m.get("original_copy") and not str(m["original_copy"]).startswith("http"):
                    oc = Path(m["original_copy"])
                    m["original_copy"] = str(oc.with_name(new_stem + oc.suffix))
                    target.write_text(json.dumps(m, indent=2) + "\n", encoding="utf-8")
                side = target
        by_url[m["source_url"]] = side
    return by_url


def write_index(bdir: Path, board: dict) -> None:
    """Board index, newest meeting first. Dates come from each document's title or file name;
    when none is found, the month the Town uploaded it is used for ordering (shown with ~)."""
    if not bdir.exists():
        return
    rows = []
    for side in bdir.rglob("*.json"):
        m = load_json(side, None)
        if not isinstance(m, dict) or "source_url" not in m:
            continue
        rel = side.relative_to(bdir)
        orig = m.get("original_copy") or ""
        if orig and not orig.startswith("http"):
            orig = os.path.relpath(ROOT / orig, bdir)
        fname = m.get("filename") or m["source_url"].rsplit("/", 1)[-1]
        yr = m.get("year", "")
        d = meeting_date(m.get("link_text"), fname, default_year=yr if yr.isdigit() else None)
        if d:
            shown, key = d.strftime("%b %-d, %Y"), d.isoformat()
        elif m.get("upload_folder"):
            shown, key = f"~{m['upload_folder']} (posted)", m["upload_folder"] + "-00"
        else:
            shown, key = (yr if yr.isdigit() else ""), (yr + "-00-00" if yr.isdigit() else "")
        rows.append((key, shown, m.get("subcommittee"), m.get("kind", ""), m.get("link_text") or fname,
                     str(rel.with_suffix(".md")), orig, m.get("first_seen_utc", "")[:10],
                     m.get("removed_from_listing_utc")))
    # Newest meeting first; within a meeting, agendas before minutes, then by title.
    # File path is the final tie-breaker so identical titles keep a fixed order from run to run
    # (rglob order varies by filesystem, which otherwise reshuffles rows and creates empty commits).
    rows.sort(key=lambda r: r[5])
    rows.sort(key=lambda r: str(r[4]).lower())
    rows.sort(key=lambda r: r[3])
    rows.sort(key=lambda r: r[0], reverse=True)
    lines = [f"# {board['name']} — archived documents", "",
             f"Source: <{board['url']}>  ",
             "Unofficial archive, newest meeting first. **Date** is the meeting date taken from the document's "
             "title; \u201c~\u201d marks documents with no date in the title, placed by the month the Town "
             "uploaded them. **Archived** is the date this archive first saw the document.", "",
             "| Date | Body | Type | Document | Text | Original | Archived |", "|---|---|---|---|---|---|---|"]
    for key, shown, sub, kind, title, md, doc, seen, removed in rows:
        flag = " (removed from Town site)" if removed else ""
        title = str(title).replace("|", "\\|")
        lines.append(f"| {shown} | {'Subcommittee' if sub else 'Board'} | {kind} | {title}{flag} | "
                     f"[text]({md.replace(' ', '%20')}) | {'[original](' + doc.replace(' ', '%20') + ')' if doc else ''} | {seen} |")
    (bdir / "INDEX.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def new_edition_alert(w: dict, prev: dict, rows: list[dict], since: str | None) -> None:
    """When the publisher's new-ordinance list resets (its 'passed since' date moves forward or earlier
    entries drop off), a new annual edition of the Code has probably been published. Open an issue
    asking for the updated Charter and Code to be downloaded."""
    key = lambda r: (r.get("adopted"), " ".join(r.get("subject", "").split()).lower())
    dropped = [r for r in prev["rows"] if key(r) not in {key(x) for x in rows}]
    moved = bool(since and prev.get("since") and since != prev.get("since"))
    if not (moved or dropped):
        return
    alerts = ROOT / "state" / "edition_alerts.json"
    done = load_json(alerts, [])
    sig = f"{since}|{len(dropped)}|{len(rows)}"
    if sig in done:
        return
    edition = "unknown"
    readme = ROOT / "charter_code" / "README.md"
    if readme.exists():
        m = re.search(r"current through \*\*(.+?)\*\*", readme.read_text(encoding="utf-8"))
        edition = m.group(1) if m else edition
    lines = ["The publisher's list of new East Lyme ordinances has reset, which usually means American Legal "
             "Publishing has released a new annual edition of the Code with those ordinances folded in.", ""]
    if moved:
        lines.append(f"- The list now covers ordinances passed since **{since}** (it was {prev.get('since')}).")
    if dropped:
        lines.append(f"- {len(dropped)} ordinance(s) dropped off the list, probably now in the Code:")
        lines += [f"  - {r['adopted']}: {r['subject']}" for r in dropped]
    lines += ["", f"The copy hosted in this archive is current through **{edition}**.", "",
              "**To update it:**", "",
              "1. Open the code library: https://codelibrary.amlegal.com/codes/eastlyme/latest/overview",
              "2. Use its download or export option to get the whole Charter, Code of Ordinances and Special Laws, "
              "as **Word (.docx)** and **PDF**.",
              "3. Note the \u201ccurrent through\u201d line near the front (the new supplement and date).",
              "4. Add the files to the archive's `code` section (or hand them to whoever maintains it). Each "
              "chapter's History will then show exactly what changed.", "",
              f"Publisher's list: {w['url']}"]
    if os.environ.get("GITHUB_REPOSITORY") and shutil.which("gh"):
        subprocess.run(["gh", "label", "create", "code-update", "--color", "5319e7", "--force"], capture_output=True)
        r = subprocess.run(["gh", "issue", "create", "--title",
                            "New Code edition likely published: download the updated Charter and Code",
                            "--body", "\n".join(lines), "--label", "code-update"], capture_output=True, text=True)
        log("  edition alert: " + (r.stdout.strip() or r.stderr.strip()))
    else:
        log("  edition alert (not on GitHub):\n" + "\n".join(lines))
    notify("East Lyme: new Code edition likely published",
           "Download the updated Charter and Code (Word and PDF) from American Legal's code library.",
           priority="high", tags=["books"], click="https://codelibrary.amlegal.com/codes/eastlyme/latest/overview")
    done.append(sig)
    alerts.parent.mkdir(exist_ok=True)
    alerts.write_text(json.dumps(done, indent=1) + "\n", encoding="utf-8")


def write_new_ordinances(cfg: dict) -> None:
    """charter_code/new-ordinances.md: ordinances adopted since the last Code edition, from the publisher's
    Advance Legislative Service list, each linked to its archived text and original."""
    for w in cfg.get("watch", []):
        if not w.get("follow_links"):
            continue
        folder = ROOT / "records" / "watched" / w["slug"]
        info = load_json(folder / "rows.json", None)
        als = load_json(folder / f"{w['slug']}.json", None)
        if not info or not als:
            continue
        lines = ["# New ordinances not yet in the Code", "",
                 "> **Unofficial.** The Code is updated about once a year. Until then, American Legal Publishing "
                 "lists newly adopted ordinances in its Advance Legislative Service, linked to a copy of each. This "
                 "page is rebuilt automatically from that list whenever it changes. [Contents](README.md)", "",
                 f"**Publisher's list:** <{w['url']}>  ",
                 f"**List last changed:** {als.get('http_last_modified') or 'unknown'} (publisher's server date)  ",
                 f"**Archived copy of the list:** [text](../records/watched/{w['slug']}/{w['slug']}.md)"
                 + (f" · [original]({als['original_copy']})" if str(als.get("original_copy", "")).startswith("http") else ""), "",
                 "| Adopted (per list) | Ordinance | Archived copy | Publisher posted (server date) | First archived | Fingerprint |",
                 "|---|---|---|---|---|---|"]
        for row in info.get("rows", []):
            url = row.get("url")
            cell = posted = seen = fp = "—"
            if url:
                side = folder / "linked" / f"{safe_name(Path(urlparse(url).path).stem)}.json"
                m = load_json(side, None)
                if m:
                    orig = m.get("original_copy", "")
                    cell = (f"[text](../records/watched/{w['slug']}/linked/{side.stem}.md)"
                            + (f" · [original]({orig})" if str(orig).startswith("http") else "")
                            + f" · [publisher]({url})")
                    posted = m.get("http_last_modified") or "—"
                    seen = (m.get("first_seen_utc") or "")[:10]
                    fp = f"`{m['sha256'][:12]}`"
            subj = row["subject"].replace("|", "\\|")
            no = f"No. {row['number']}: " if row.get("number") else ""
            lines.append(f"| {row['adopted']} | {no}{subj} | {cell} | {posted} | {seen} | {fp} |")
        dup = [u for u in set(info.get("links_in_order", [])) if info["links_in_order"].count(u) > 1]
        lines += ["", "Notes:", "",
                  "- \u201cAdopted\u201d and the descriptions are as the publisher's list states them.",
                  "- \u201cPublisher posted\u201d is the last-modified date the publisher's server reports for each "
                  "file: when it was last uploaded, not necessarily when it first appeared.",
                  "- Fingerprints are SHA-256 hashes (first 12 characters shown); full values are in each file's "
                  "details and in the blockchain-stamped manifests."]
        if dup:
            lines.append("- More than one entry in the publisher's list links to the same file: "
                         + ", ".join(Path(urlparse(u).path).name for u in dup)
                         + ". That is how the publisher's list is linked; the entry's own ordinance text may not be posted.")
        if not info.get("mapped"):
            lines.append("- The links in the publisher's list couldn't be matched to its entries automatically this time, "
                         "so archived copies are listed below instead.")
            for u in info.get("links_in_order", []):
                lines.append(f"  - {u}")
        out = ROOT / "charter_code" / "new-ordinances.md"
        out.parent.mkdir(exist_ok=True)
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_master_index(cfg: dict, imported: set) -> None:
    lines = ["# Archived boards and commissions", "",
             "| Board or commission | Documents | Status |", "|---|---|---|"]
    for b in cfg["boards"]:
        bdir = ROOT / "records" / b["slug"]
        n = sum(1 for _ in bdir.rglob("*.json")) if bdir.exists() else 0
        status = "complete" if b["slug"] in imported else "import in progress"
        link = f"[{b['name']}]({b['slug']}/INDEX.md)" if n else b["name"]
        lines.append(f"| {link} | {n} | {status} |")
    out = ROOT / "records" / "README.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


def submit_wayback(f: Fetcher, items: list[str]) -> None:
    for item in items[:25]:
        url = item.rsplit(" — ", 1)[-1]
        try:
            time.sleep(10)
            r = f.s.get("https://web.archive.org/save/" + url, timeout=120)
            log(f"  wayback: requested capture of {url} (HTTP {r.status_code})")
        except Exception as e:
            log(f"  wayback failed for {url}: {e}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--max-new", type=int, default=0, help="stop after this many downloads (0 = no limit)")
    ap.add_argument("--recheck", action="store_true", help="re-download archived files to detect silent changes")
    ap.add_argument("--verify", type=int, default=0, help="re-check this many archived documents (rotating)")
    ap.add_argument("--time-budget", type=float, default=0, help="stop starting new downloads after N minutes")
    ap.add_argument("--force", action="store_true", help="run even if a full run happened recently")
    ap.add_argument("--quick", action="store_true", help="only check current agenda pages")
    sys.exit(run(ap.parse_args()))
