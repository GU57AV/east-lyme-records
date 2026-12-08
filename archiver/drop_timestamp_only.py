"""Unstage report pages whose only change is their "Updated ..." line.

Every run rebuilds the reports, so without this each page shows a new commit even when nothing in it
changed, which buries real changes in the history. Run after `git add`, before `git commit`.
"""

import re
import subprocess

STAMP = re.compile(r"(_Updated |Updated:|_Last updated|Generated )", re.I)


def git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def main():
    staged = [p for p in git("diff", "--cached", "--name-only", "--diff-filter=M").splitlines()
              if p.startswith("reports/") and p.endswith(".md")]
    dropped = []
    for path in staged:
        diff = git("diff", "--cached", "-U0", "--", path)
        changed = [line for line in diff.splitlines()
                   if line[:1] in "+-" and not line.startswith(("+++", "---"))]
        if changed and all(STAMP.search(line) for line in changed):
            git("restore", "--staged", "--worktree", "--", path)
            dropped.append(path)
    if dropped:
        print(f"Skipped {len(dropped)} report(s) with only a timestamp change: " + ", ".join(dropped))


if __name__ == "__main__":
    main()
