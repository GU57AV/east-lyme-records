#!/usr/bin/env python3
"""Write the full blockchain proofs table to manifests/PROOFS.md and the most recent few to README.md,
from manifests/*.txt and their .ots files.

For each manifest it shows the document count and, once the OpenTimestamps proof is complete,
the Bitcoin block that anchors it (linked to a public block explorer) and that block's time.
"""

from __future__ import annotations

import datetime as dt
import re
import subprocess
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
START, END = "<!-- proofs:start -->", "<!-- proofs:end -->"
EXPLORER = "https://mempool.space"
RECENT = 3  # rows shown on the README


def block_height(ots_file: Path) -> int | None:
    try:
        out = subprocess.run(["ots", "info", str(ots_file)], capture_output=True, text=True, timeout=60).stdout
    except Exception:
        return None
    heights = [int(h) for h in re.findall(r"BitcoinBlockHeaderAttestation\((\d+)\)", out)]
    return min(heights) if heights else None


def block_time(height: int) -> str | None:
    try:
        h = requests.get(f"{EXPLORER}/api/block-height/{height}", timeout=30).text.strip()
        ts = requests.get(f"{EXPLORER}/api/block/{h}", timeout=30).json()["timestamp"]
        return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except Exception:
        return None


def doc_count(manifest: Path) -> str:
    m = re.search(r"^# (\d+) documents", manifest.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else "?"


def table(limit: int | None = None, prefix: str = "") -> str:
    rows = ["| Manifest | Documents | Bitcoin block | Block time | Proof |", "|---|---|---|---|---|"]
    mans = [m for m in sorted((ROOT / "manifests").glob("*.txt"), reverse=True)]
    for man in mans[:limit]:
        ots = man.with_name(man.name + ".ots")
        rel = prefix + man.name
        if not ots.exists():
            rows.append(f"| [{man.stem}]({rel}) | {doc_count(man)} | not yet stamped | | |")
            continue
        h = block_height(ots)
        if h is None:
            rows.append(f"| [{man.stem}]({rel}) | {doc_count(man)} | pending (usually confirms within a few hours) | | "
                        f"[.ots]({rel}.ots) |")
        else:
            when = block_time(h) or "see block"
            rows.append(f"| [{man.stem}]({rel}) | {doc_count(man)} | [{h:,}]({EXPLORER}/block/{h}) | {when} | "
                        f"[.ots]({rel}.ots) |")
    if len(rows) == 2:
        rows.append("| _none yet_ | | | | |")
    return "\n".join(rows)


def main() -> None:
    full = table()
    (ROOT / "manifests" / "PROOFS.md").write_text(
        "# Blockchain proofs\n\n"
        "Every manifest of document fingerprints, newest first, and the Bitcoin block that anchors it. Click a block\n"
        "number to see it, and its time, on a public block explorer. Proofs start as \"pending\" and are completed\n"
        "automatically on a later run, usually within a few hours. How to check one yourself is in the\n"
        "[README](../README.md#the-blockchain-proofs-explained-simply).\n\n" + full + "\n", encoding="utf-8")
    readme = ROOT / "README.md"
    text = readme.read_text(encoding="utf-8")
    if START not in text:
        return
    recent = table(RECENT, "manifests/") + "\n\n[All proofs](manifests/PROOFS.md)"
    new = re.sub(re.escape(START) + r".*?" + re.escape(END), START + "\n" + recent + "\n" + END, text, flags=re.S)
    if new != text:
        readme.write_text(new, encoding="utf-8")


if __name__ == "__main__":
    main()
